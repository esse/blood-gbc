"""Lower verified, scalarized LLVM functions to native RGBDS assembly."""

from __future__ import annotations

import re
from contextlib import ExitStack
from pathlib import Path

from llvmlite import binding as llvm

from . import CompileError
from .asm import Asm, Value, data_lines
from .font import font_bytes
from .ir import Layout, callee, display_name, entry_point, load_ir, reachable
from .storage import Frame, allocate, memory_sections

# A packed argument buffer is shared with the leaf routines in runtime.asm.
# Check the actual LLVM types before binding a symbol from an extern service.
ABI = {
    "gbc_present": "void ()",
    "gbc_screen_off": "void ()",
    "gbc_buttons": "i8 ()",
    "gbc_scroll": "void (i8, i8)",
    "gbc_bg_color": "void (i8, i16)",
    "gbc_obj_color": "void (i8, i16)",
    "gbc_tiles": "void (i8, ptr, i32)",
    "gbc_tiles_alt": "void (i8, ptr, i32)",
    "gbc_map": "void (i8, i8, i8, ptr, i32)",
    "gbc_pulse": "void (i16, i8, i8)",
    "gbc_noise": "void (i8, i8, i8)",
    "gbc_silence": "void ()",
    "gbc_cell": "void (i8, i8, i8, i8)",
    "gbc_text": "void (i8, i8, i8, ptr, i32)",
    "gbc_sprite": "void (i8, i8, i8, i8, i8)",
    "gbc_hide": "void (i8)",
    "gbc_save_read": "i8 (i16)",
    "gbc_save_write": "void (i16, i8)",
    "gbc_read": "i8 (i8)",
    "gbc_write": "void (i8, i8)",
}

TRAPS = {
    "integer_overflow": 1,
    "division_by_zero": 2,
    "bounds_check": 3,
    "assertion_failed": 4,
    "shift_out_of_bounds": 5,
}


def literal_bytes(g: llvm.ValueRef) -> bytes:
    # llvmlite exposes global initializers only through LLVM's canonical printer.
    text = str(g)
    match = re.search(r'constant \[(\d+) x i8\] (?:c"((?:[^"\\]|\\.)*)"|zeroinitializer)', text)
    if not match:
        raise CompileError(f"unsupported global data @{g.name}; use a byte literal")
    size = int(match[1])
    if size > 32768:
        raise CompileError(f"literal @{g.name} is too large for this cartridge")
    if match[2] is None:
        return bytes(size)
    data = re.sub(
        rb"\\([a-fA-F0-9]{2}|\\)",
        lambda m: b"\\" if m[1] == b"\\" else bytes([int(m[1], 16)]),
        match[2].encode("ascii"),
    )
    if len(data) != size:
        raise CompileError(f"malformed literal @{g.name}")
    return data


class Lowering(Asm):
    def __init__(
        self, module: llvm.ModuleRef, layout: Layout, frames: dict[str, Frame], banked: bool
    ):
        super().__init__()
        self.module = module
        self.banked = banked
        self.layout = layout
        self.frames = frames
        self.literals = {}
        self.globals = {g.name: g for g in module.global_variables}

    def value(self, operand: llvm.ValueRef) -> Value:
        if operand in self.frame.slots:
            return self.frame.slots[operand]
        kind = operand.value_kind
        if kind == llvm.ValueKind.constant_int:
            return Value(self.layout.size(operand.type), operand.get_constant_value())
        if kind in (
            llvm.ValueKind.constant_pointer_null,
            llvm.ValueKind.constant_aggregate_zero,
            llvm.ValueKind.undef_value,
            llvm.ValueKind.poison_value,
        ):
            # Unspecified aggregate padding can be zero, like the payload of a
            # poison arm that was not selected.
            return Value(self.layout.size(operand.type), 0)
        if kind == llvm.ValueKind.global_variable:
            if operand.name not in self.literals:
                data = literal_bytes(self.globals[operand.name])
                self.literals[operand.name] = (f"Literal{len(self.literals)}", data)
            return Value(4, self.literals[operand.name][0], address=True)
        raise CompileError(f"unsupported operand {str(operand).strip()[:200]}")

    def function(self, frame: Frame) -> None:
        self.frame = frame
        self.label(frame.label)
        self.blocks = {block: f".b{i}" for i, block in enumerate(frame.fn.blocks)}
        self.phis = {
            block: [ins for ins in block.instructions if ins.opcode == "phi"]
            for block in frame.fn.blocks
        }
        for block in frame.fn.blocks:
            self.label(self.blocks[block])
            for ins in block.instructions:
                if ins.opcode in ("alloca", "phi") or ins in frame.omit:
                    continue
                try:
                    self.instruction(ins)
                except CompileError as err:
                    raise CompileError(
                        f"{display_name(frame.fn.name)} / {block.name}: {err}\n"
                        f"  {str(ins).strip()[:220]}"
                    ) from err

    def edge(self, src, dest):
        # Phi operands are read in parallel on the incoming edge. Most
        # assignments are independent. Snapshot sources when a backedge
        # reuses a phi destination, including cyclic swaps.
        pending = []
        for phi in self.phis[dest]:
            index = list(phi.incoming_blocks).index(src)
            incoming = self.value(list(phi.operands)[index])
            target = self.value(phi)
            if incoming != target:
                pending.append((target, incoming))
        overwritten = {target for target, _ in pending}
        offset = 0
        for i, (target, incoming) in enumerate(pending):
            if incoming in overwritten:
                temp = self.frame.phi.part(offset, target.size)
                self.copy(temp, incoming)
                pending[i] = (target, temp)
                offset += target.size
        for target, incoming in pending:
            self.copy(target, incoming)
        self.emit(f"jp {self.blocks[dest]}")

    def instruction(self, ins: llvm.ValueRef) -> None:
        op = ins.opcode
        args = list(ins.operands)
        out = self.frame.slots.get(ins)
        if op == "call":
            self.call(ins, out, args[:-1])
        elif op == "ret":
            if args:
                self.copy(self.frame.result, self.value(args[0]))
            self.emit("ret")
        elif op == "br":
            if len(args) == 1:
                self.edge(ins.block, args[0])
            else:
                # The LLVM C API enumerates false before true.
                skip = self.fresh()
                self.load(self.value(args[0]))
                self.emit("or a", f"jp z, {skip}")
                self.edge(ins.block, args[2])
                self.label(skip)
                self.edge(ins.block, args[1])
        elif op == "unreachable":
            self.emit("ld a, 255", "jp Trap")
        elif op == "select":
            other, end = self.fresh(), self.fresh()
            self.load(self.value(args[0]))
            self.emit("or a", f"jp z, {other}")
            self.copy(out, self.value(args[1]))
            self.emit(f"jp {end}")
            self.label(other)
            self.copy(out, self.value(args[2]))
            self.label(end)
        elif op in ("load", "store", "getelementptr", "extractvalue", "insertvalue"):
            self.memory(ins, out, args)
        elif op in ("trunc", "sext", "zext", "freeze", "bitcast"):
            self.cast(ins, out, args[0])
        else:
            from .integer import operation

            operation(self, ins, out, *map(self.value, args))

    def call(self, ins, out, args):
        name = callee(ins)
        if name in self.frames:
            frame = self.frames[name]
            for arg, param in zip(args, frame.fn.arguments, strict=True):
                self.copy(frame.slots[param], self.value(arg))
            if self.banked:
                self.emit(f"ld bc, BANK({frame.label})", f"ld hl, {frame.label}", "call BankCall")
            else:
                self.emit(f"call {frame.label}")
            if out:
                self.copy(out, frame.result)
        elif name in ABI:
            if name.startswith("gbc_save_") and not self.banked:
                raise CompileError(f"{name} requires --mbc5 for battery-backed RAM")
            actual = str(self.module.get_function(name).global_value_type)
            if actual != ABI[name]:
                raise CompileError(f"expected {name} with type {ABI[name]}, got {actual}")
            offset = 0
            for arg in args:
                value = self.value(arg)
                self.copy(Value(value.size, f"wArgs + {offset}"), value)
                offset += value.size
            self.emit(f"call {name}")
            if out:
                self.save(out)
        elif name.startswith("__blood_trap_") or name == "llvm.trap":
            trap = name.removeprefix("__blood_trap_").removesuffix("_id")
            self.emit(f"ld a, {TRAPS.get(trap, 254)}", "jp Trap")
        elif name.startswith(
            ("llvm.lifetime.", "llvm.assume", "llvm.experimental.noalias.scope.decl")
        ):
            return
        elif name.startswith("llvm."):
            from .integer import intrinsic

            intrinsic(self, name, out, *map(self.value, args))
        else:
            raise CompileError(f"unavailable host function @{name}; use the gbc.Console ABI")

    def cast(self, ins, out, arg):
        src = self.value(arg)
        n = min(src.size, out.size)
        if str(ins.type) == "i1":
            self.load(src)
            self.emit("and 1")
            self.save(out)
            return
        if ins.opcode == "sext":
            self.load(src, n - 1)
            if str(arg.type) == "i1":
                self.emit("rrca")
                n = 0
            else:
                self.emit("rlca")
            self.emit("sbc a, a")
            for i in range(n, out.size):
                self.save(out, i)
        elif out.size > n:
            self.copy(out.part(n, out.size - n), Value(out.size - n, 0))
        if n:
            self.copy(out.part(0, n), src.part(0, n))

    def memory(self, ins, out, args):
        op = ins.opcode
        if op == "getelementptr":
            self.gep(ins, out, args)
        elif op in ("extractvalue", "insertvalue"):
            typ = args[0].type
            offset = 0
            indexes = re.search(r"((?:, \d+)+)$", str(ins))
            if not indexes:
                raise CompileError("cannot resolve aggregate indexes")
            for index in indexes[1].split(", ")[1:]:
                typ, step = self.layout.index(typ, int(index))
                offset += step
            if op == "extractvalue":
                self.copy(out, self.value(args[0]).part(offset, out.size))
            else:
                self.copy(out, self.value(args[0]))
                src = self.value(args[1])
                self.copy(out.part(offset, src.size), src)
        else:
            if " atomic " in str(ins) or " volatile " in str(ins):
                raise CompileError("atomic/volatile memory operations are unsupported")
            pointer = self.value(args[-1])
            val = out if op == "load" else self.value(args[0])
            if pointer.address:
                direct = Value(val.size, pointer.place)
                if op == "load":
                    self.copy(val, direct)
                else:
                    self.copy(direct, val)
            else:
                self.pair("hl", pointer)
                for i in range(val.size):
                    if op == "load":
                        self.emit("ld a, [hli]")
                        self.save(val, i)
                    else:
                        self.load(val, i)
                        self.emit("ld [hli], a")

    def gep(self, ins, out, args):
        base = self.value(args[0])
        offset, variables = self.layout.gep(ins)
        offset &= 65535
        self.pair("hl", base)
        if offset:
            self.emit(f"ld de, {offset}", "add hl, de")
        for index, scale in variables:
            self.pair("de", self.value(index))
            # LLVM's GEP sign-extends narrow indexes to the pointer width.
            if index.type.type_width < 16:
                self.emit(
                    "ld a, e",
                    "rrca" if index.type.type_width == 1 else "rlca",
                    "sbc a, a",
                    "ld d, a",
                )
                if index.type.type_width == 1:
                    self.emit("ld e, a")
            while scale:
                if scale & 1:
                    self.emit("add hl, de")
                scale >>= 1
                if scale:
                    self.emit("sla e", "rl d")
        self.emit("ld a, l")
        self.save(out)
        self.emit("ld a, h")
        self.save(out, 1)
        self.copy(out.part(2, 2), Value(2, 0))


def compile_ir(directory: Path, *, banked: bool = False) -> str:
    with ExitStack() as resources:
        module = load_ir(directory, resources)
        functions = reachable(module, entry_point(module))
        layout = Layout(module, functions, resources)
        return emit_program(module, functions, layout, banked)


def emit_program(module, functions, layout, banked) -> str:
    frames = allocate(functions, layout, banked=banked)
    asm = Lowering(module, layout, frames, banked)
    for frame in frames.values():
        if banked:
            asm.lines.append(f'SECTION "{frame.label}", ROMX')
        asm.function(frame)
        # Proven non-escaping literals can share the active code bank.
        for label, data in frame.constants.items():
            asm.label(label)
            asm.lines.extend(data_lines(data))
    if banked:
        asm.lines.append('SECTION "Resident helpers and shared literals", ROM0')
    if asm.helpers:
        from .integer import emit_helpers

        emit_helpers(asm)
    asm.label("Font")
    asm.lines.extend(data_lines(font_bytes()))
    asm.label("FontEnd")
    for label, data in asm.literals.values():
        asm.label(label)
        asm.lines.extend(data_lines(data))
    runtime = Path(__file__).with_name("runtime.asm").read_text()
    if banked:
        runtime = "DEF BANKED EQU 1\n" + runtime + Path(__file__).with_name("mbc5.asm").read_text()
    return "\n".join([*memory_sections(frames), runtime, *asm.lines, ""])
