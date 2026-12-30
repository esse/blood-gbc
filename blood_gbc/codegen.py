"""Lower verified, scalarized LLVM functions to native RGBDS assembly."""

from __future__ import annotations

import re
from contextlib import ExitStack
from pathlib import Path

from llvmlite import binding as llvm

from . import CompileError, floating, strings
from .asm import Asm, Value, data_lines
from .font import font_bytes
from .heap import generate as generate_heap
from .heap import heap_call
from .ir import Layout, callee, display_name, entry_point, load_ir, reachable
from .music import sound, stream
from .native import image
from .storage import Frame, allocate, memory_sections

# A packed argument buffer is shared with the leaf routines in runtime.asm.
# Check the actual LLVM types before binding a symbol from an extern service.
SCENE_ABI = {
    "gbc_blit": "void (i8, i8, i8, i8, i8, i16, ptr, i32)",
    "gbc_lookup": "i8 (i16, ptr, i32)",
    "gbc_window": "void (i8, i8, ptr, i32)",
    "gbc_clear_sprites": "void ()",
    "gbc_metasprite": "void (i8, i8, i8, ptr, i32)",
}
MUSIC_ABI = {
    "gbc_sound_play": "void (ptr, i32, i8)",
    "gbc_effect": "void (i8, i16, i8, i8)",
    "gbc_music_play": "void (ptr, i32, i8)",
    "gbc_music_stop": "void ()",
    "gbc_music_active": "i8 ()",
    "gbc_music_channels": "void (i8)",
    "gbc_music_cues": "i8 ()",
}
ABI = {
    **MUSIC_ABI,
    "gbc_native_call": "void (ptr, i32, i8, ptr, i32, ptr, i32)",
    **SCENE_ABI,
    "gbc_present": "void ()",
    "gbc_palette_step": "void (ptr, i32, i8, i8)",
    "gbc_double_speed": "void ()",
    "gbc_screen_off": "void ()",
    "gbc_buttons": "i8 ()",
    "gbc_frames": "i16 ()",
    "gbc_divider": "i8 ()",
    "gbc_on_gba": "i8 ()",
    "gbc_seed": "void (i16)",
    "gbc_random_word": "i16 ()",
    "gbc_random_state": "i16 ()",
    "gbc_parallax": "void (i8, i8, i8, i8, i8)",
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
    "gbc_save_read_words": "void (i16, ptr, i32)",
    "gbc_save_write_words": "void (i16, ptr, i32)",
    "gbc_save_crc16": "i16 (i16, i16)",
    "gbc_read": "i8 (i8)",
    "gbc_write": "void (i8, i8)",
}
RUNTIME_ABI = {
    "__blood_cell_alloc": "ptr (i64, i64, ptr)",
    "__blood_rt_trap": "void (i8, i64)",
    "malloc": "ptr (i32)",
    "calloc": "ptr (i32, i32)",
    "free": "void (ptr)",
    "memcmp": "i32 (ptr, ptr, i32)",
    "bcmp": "i32 (ptr, ptr, i32)",
    "__truncsfhf2": "i32 (float)",
    "__truncdfhf2": "i32 (double)",
}

TRAPS = {
    "integer_overflow": 1,
    "division_by_zero": 2,
    "bounds_check": 3,
    "assertion_failed": 4,
    "shift_out_of_bounds": 5,
    "arena_out_of_memory": 7,
}


def literal_bytes(g: llvm.ValueRef, limit=32768) -> bytes:
    # llvmlite exposes global initializers only through LLVM's canonical printer.
    text = str(g)
    match = re.search(r'constant \[(\d+) x i8\] (?:c"((?:[^"\\]|\\.)*)"|zeroinitializer)', text)
    if not match:
        raise CompileError(f"unsupported global data @{g.name}; use a byte literal")
    size = int(match[1])
    if size > limit:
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
        self.recursive = any(f.group is not None for f in frames.values())
        self.literals = {}
        self.scenes = False
        self.double_speed = False
        self.console_services = set()
        self.parallax = False
        self.palette_step = False
        self.music = False
        self.effects = False
        self.native = None
        self.tracks = {}
        self.clips = {}
        self.strings = False
        self.heap = False
        self.floating = False
        self.fma = False
        self.globals = {g.name: g for g in module.global_variables}

    def value(self, operand: llvm.ValueRef) -> Value:
        if operand in self.frame.slots:
            return self.frame.slots[operand]
        kind = operand.value_kind
        if kind == llvm.ValueKind.constant_expr:
            # Allocation sites in Blood's wasm32 ABI are opaque i32 tags.
            match = re.fullmatch(r"ptr inttoptr \(i32 (-?\d+) to ptr\)", str(operand))
            if match:
                return Value(4, int(match[1]) & 0xFFFFFFFF)
            cast = re.fullmatch(r"i(32|64) ptrtoint \(ptr @([.\w$]+) to i(?:32|64)\)", str(operand))
            if cast and cast[2] in self.globals:
                address = self.value(self.globals[cast[2]])
                return Value(int(cast[1]) // 8, address.place, address=True)
        if kind == llvm.ValueKind.constant_fp:
            return floating.constant(self.layout.size(operand.type), operand.get_constant_value())
        if kind == llvm.ValueKind.constant_int:
            return Value(self.layout.size(operand.type), operand.get_constant_value())
        if kind in (llvm.ValueKind.constant_vector, llvm.ValueKind.constant_data_vector):
            from .vectors import literal

            return literal(self.layout, operand)
        if kind in (
            llvm.ValueKind.constant_pointer_null,
            llvm.ValueKind.constant_aggregate_zero,
            llvm.ValueKind.undef_value,
            llvm.ValueKind.poison_value,
        ):
            # Unspecified aggregate padding can be zero, like the payload of a
            # poison arm that was not selected.
            return Value(self.layout.size(operand.type), 0)
        if kind == llvm.ValueKind.function and operand.name.startswith("qfnthunk_"):
            # Specializations such as Vec.sort can still construct an unused
            # comparator descriptor after Blood resolves all calls directly.
            # Give each thunk a stable, distinct non-null identity in ROM0.
            # callee() rejects any actual indirect invocation during traversal.
            token = self.literals.setdefault(operand.name, (f"Thunk{len(self.literals)}", b"\0"))
            return Value(4, token[0], address=True)
        if kind == llvm.ValueKind.global_variable:
            if operand.name not in self.literals:
                data = (
                    bytes(8)
                    if operand.name == "__blood_buf_empty"
                    else literal_bytes(self.globals[operand.name])
                )
                self.literals[operand.name] = (f"Literal{len(self.literals)}", data)
            return Value(4, self.literals[operand.name][0], address=True)
        raise CompileError(f"unsupported operand {str(operand).strip()[:200]}")

    def function(self, frame: Frame) -> None:
        self.frame = frame
        self.local_literals = {}
        self.label(frame.label)
        if self.recursive:
            # SP starts at $E000. Every Blood function is entered by a call.
            # Guard even non-recursive callees following a recursive descent.
            self.emit("ld hl, sp + 0", "ld a, l", "cp 64", "jp c, RecOverflow")
        if frame.local_bytes:
            self.emit(f"ld bc, {frame.local_bytes}", "call RecReserve")
            previous = 0
            for slot, offset in frame.objects.items():
                if offset != previous:
                    self.emit(f"ld de, {offset - previous}", "add hl, de")
                self.emit("ld a, l")
                self.save(slot)
                self.emit("ld a, h")
                self.save(slot, 1)
                self.emit("xor a")
                self.save(slot, 2)
                self.save(slot, 3)
                previous = offset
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
        if op in ("insertelement", "extractelement", "shufflevector"):
            from .vectors import rearrange

            rearrange(self, ins, out, args)
            return
        # A packed tuple is storage, not one wide integer or float. Never
        # accidentally perform arithmetic across independent vector lanes.
        if ins.type.is_vector and op not in (
            "call",
            "phi",
            "extractvalue",
            "bitcast",
            "freeze",
            "load",
            "select",
        ):
            raise CompileError(f"unsupported vector operation {op}")
        if op == "select" and args[0].type.is_vector:
            raise CompileError("unsupported vector selection mask")
        if op == "call":
            self.call(ins, out, args[:-1])
        elif op == "ret":
            if args:
                self.copy(self.frame.result, self.value(args[0]))
            if self.frame.local_bytes:
                self.emit(f"ld bc, {self.frame.local_bytes}", "call RecRelease")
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
        elif op in floating.OPS or op in floating.CONVERSIONS or op in ("fcmp", "fneg"):
            floating.generate(self, op, out, [self.value(arg) for arg in args], str(ins))
        elif op in ("trunc", "sext", "zext", "freeze", "bitcast", "inttoptr", "ptrtoint"):
            self.cast(ins, out, args[0])
        else:
            from .integer import operation

            operation(self, ins, out, *map(self.value, args))

    def call(self, ins, out, args):
        name = callee(ins)
        if name.startswith("llvm.") and (
            ins.type.is_vector or any(arg.type.is_vector for arg in args)
        ):
            raise CompileError(f"unsupported vector intrinsic {name}")
        expected = ABI.get(name) or RUNTIME_ABI.get(name)
        if expected:
            actual = str(self.module.get_function(name).global_value_type)
            if actual != expected:
                raise CompileError(f"expected {name} with type {expected}, got {actual}")
        if name in self.frames:
            frame = self.frames[name]
            nested = frame.group is not None and frame.group == self.frame.group
            if nested and self.frame.size:
                self.emit(
                    f"ld bc, {self.frame.size}",
                    "call RecReserve",
                    f"ld de, w{self.frame.label}",
                    "call Copy",
                )
            # All members of a cycle overlay one another. Stage the complete
            # argument list before replacing any of the caller's slots.
            offset = 0
            for arg, param in zip(args, frame.fn.arguments, strict=True):
                dest = frame.slots[param]
                if nested:
                    dest = Value(dest.size, f"wTransfer + {offset}")
                    offset += dest.size
                self.copy(dest, self.value(arg))
            if nested and offset:
                self.copy(
                    Value(offset, f"w{frame.label} + {frame.result.size}"),
                    Value(offset, "wTransfer"),
                )
            if self.banked:
                self.emit(f"ld bc, BANK({frame.label})", f"ld hl, {frame.label}", "call BankCall")
            else:
                self.emit(f"call {frame.label}")
            result = frame.result
            if nested:
                if out:
                    result = Value(out.size, "wTransfer")
                    self.copy(result, frame.result)
                if self.frame.size:
                    self.emit(
                        f"ld bc, {self.frame.size}",
                        "call RecRelease",
                        f"ld hl, w{self.frame.label}",
                        "call Copy",
                    )
            if out:
                self.copy(out, result)
        elif operation := strings.string_call(name):
            self.heap = True
            self.strings = True
            strings.generate(self, operation, out, [self.value(arg) for arg in args])
        elif operation := heap_call(name):
            self.heap = True
            generate_heap(self, operation, out, [self.value(arg) for arg in args])
        elif name in ABI:
            self.console_services.add(name)
            self.scenes |= name in SCENE_ABI
            self.parallax |= name == "gbc_parallax"
            self.palette_step |= name == "gbc_palette_step"
            self.double_speed |= name == "gbc_double_speed"
            self.music |= name in MUSIC_ABI
            self.effects |= name in ("gbc_effect", "gbc_sound_play")
            if name == "gbc_native_call":
                self.native_call(*args)
                return
            if name in ("gbc_music_play", "gbc_sound_play"):
                self.play_audio(name, *args)
                return
            if name.startswith("gbc_save_") and not self.banked:
                raise CompileError(f"{name} requires --mbc5 for battery-backed RAM")
            offset = 0
            for arg in args:
                # A console leaf consumes its slice before changing banks.
                # Place even large literal maps next to the caller. Escaping
                # pointers still resolve through the resident literal table.
                if self.banked and arg.value_kind == llvm.ValueKind.global_variable:
                    if arg.name not in self.local_literals:
                        label = f"{self.frame.label}_String{len(self.local_literals)}"
                        self.local_literals[arg.name] = Value(4, label, address=True)
                        self.frame.constants[label] = literal_bytes(self.globals[arg.name])
                    value = self.local_literals[arg.name]
                else:
                    value = self.value(arg)
                self.copy(Value(value.size, f"wArgs + {offset}"), value)
                offset += value.size
            self.emit(f"call {name}")
            if out:
                # Byte results use A. Word results return low in A, high in B.
                self.save(out)
                if out.size == 2:
                    self.emit("ld a, b")
                    self.save(out, 1)
        elif name == "__blood_rt_trap":
            # The generated recursive-enum disposal stack calls this on OOM.
            code = self.value(args[0])
            self.emit(f"ld a, {7 if code.place == 7 else 254}", "jp Trap")
        elif name.startswith("__blood_trap_") or name == "llvm.trap":
            trap = name.removeprefix("__blood_trap_").removesuffix("_id")
            self.emit(f"ld a, {TRAPS.get(trap, 254)}", "jp Trap")
        elif name.startswith(
            ("llvm.lifetime.", "llvm.assume", "llvm.experimental.noalias.scope.decl")
        ):
            return
        elif floating.supports(name):
            floating.generate(self, name, out, [self.value(arg) for arg in args])
        elif name.startswith("llvm."):
            from .integer import intrinsic

            intrinsic(self, name, out, *map(self.value, args))
        else:
            raise CompileError(f"unavailable host function @{name}; use the gbc.Console ABI")

    def native_call(self, source, length, entry, state, count, variables, size):
        if (
            source.value_kind != llvm.ValueKind.global_variable
            or length.value_kind != llvm.ValueKind.constant_int
        ):
            raise CompileError("native_call requires a constant native image byte literal")
        raw = literal_bytes(self.globals[source.name], image.MAX_LITERAL + 1)
        if length.get_constant_value() > len(raw):
            raise CompileError("native image exceeds its source literal")
        payload = image.Image.decode(raw[: length.get_constant_value()])
        if self.native and payload != self.native:
            raise CompileError("only one native engine image is allowed per cartridge")
        self.native = payload
        self.load(self.value(entry))
        self.emit("ld [wNative], a")
        for pointer, words, required, offset in (
            (state, count, payload.fields, 2),
            (variables, size, payload.variables, 6),
        ):
            ptr, n = self.value(pointer), self.value(words)
            for value in (ptr, n):
                if not value.address:
                    for high in range(2, value.size):
                        self.load(value, high)
                        self.emit("and a", "jp nz, BadArgument")
            self.pair("hl", ptr)
            self.pair("bc", n)
            self.emit(f"ld de, {required}", "call NativeCheck")
            for index, reg in enumerate("lhcb", offset):
                self.emit(f"ld a, {reg}", f"ld [wNative + {index}], a")
        self.emit("call NativeInvoke")

    def play_audio(self, name, source, length, option):
        kind = "sound" if name == "gbc_sound_play" else "music"
        if (
            source.value_kind != llvm.ValueKind.global_variable
            or length.value_kind != llvm.ValueKind.constant_int
        ):
            raise CompileError(f"{name[4:]} requires a complete, constant {kind} byte literal")
        raw = literal_bytes(self.globals[source.name], stream.MAX_LITERAL + 1)
        size = length.get_constant_value()
        if size > len(raw):
            raise CompileError(f"{kind} data exceeds its source literal")
        data = stream.decode(raw[:size])
        if name == "gbc_sound_play":
            label = self.clips.setdefault(data, f"SoundClip{len(self.clips)}")
            # assemble_packets validates the voice mask against every write.
            mask = data[4] if len(data) >= 5 else 0
            self.emit(f"ld d, {mask * 17}")
        else:
            label = self.tracks.setdefault(data, f"Track{len(self.tracks)}")
            divisor = stream.header(data)[3]
            # D holds TMA + 1, reserving zero for the display clock.
            self.emit(f"ld d, {257 - divisor if divisor else 0}")
        self.load(self.value(option))
        self.emit(f"ld hl, {label}", f"ld bc, BANK({label})", f"call {name}")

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
    for data, label in asm.tracks.items():
        asm.lines.extend(stream.assemble(label, data, banked))
    for data, label in asm.clips.items():
        asm.lines.extend(stream.assemble_packets(label, sound.packets(data), banked))
    runtime = Path(__file__).with_name("runtime.asm").read_text()
    for service in ("frames", "divider", "on_gba", "seed", "random_word", "random_state"):
        if "gbc_" + service in asm.console_services:
            runtime = f"DEF USE_{service.upper()} EQU 1\n" + runtime
    if asm.double_speed:
        runtime = "DEF DOUBLE_SPEED EQU 1\n" + runtime
    if asm.palette_step:
        runtime += Path(__file__).with_name("fade.asm").read_text()
    if asm.parallax:
        runtime = (
            "DEF PARALLAX EQU 1\n" + runtime + Path(__file__).with_name("parallax.asm").read_text()
        )
    if asm.music:
        runtime = "DEF MUSIC EQU 1\n" + runtime + Path(__file__).with_name("music.asm").read_text()
    if asm.effects:
        runtime = (
            "DEF EFFECTS EQU 1\n" + runtime + Path(__file__).with_name("effects.asm").read_text()
        )
    if asm.clips:
        runtime = (
            "DEF SOUND_CLIPS EQU 1\n" + runtime + Path(__file__).with_name("clips.asm").read_text()
        )
    timed = any(stream.header(data)[3] for data in asm.tracks)
    if timed:
        runtime = "DEF TIMER_MUSIC EQU 1\n" + runtime
    if timed or asm.clips:
        runtime = (
            "DEF AUDIO_TIMER EQU 1\n"
            + runtime
            + Path(__file__).with_name("audio_timer.asm").read_text()
        )
    if asm.scenes:
        runtime = (
            "DEF SCENES EQU 1\n" + runtime + Path(__file__).with_name("scenes.asm").read_text()
        )
    if asm.floating:
        runtime += Path(__file__).with_name("float.asm").read_text()
    if asm.fma:
        runtime += Path(__file__).with_name("fma.asm").read_text()
    if asm.recursive or asm.heap:
        runtime = "DEF DYNAMIC EQU 1\n" + runtime
    if asm.recursive:
        runtime += Path(__file__).with_name("recursion.asm").read_text()
    if asm.heap:
        runtime += Path(__file__).with_name("heap.asm").read_text()
    if asm.strings:
        runtime += Path(__file__).with_name("strings.asm").read_text()
    if banked:
        runtime = "DEF BANKED EQU 1\n" + runtime + Path(__file__).with_name("mbc5.asm").read_text()
        blocks = ("save_read_words", "save_write_words", "save_crc16")
        used = [name for name in blocks if "gbc_" + name in asm.console_services]
        if used:
            flags = "".join(f"DEF USE_{name.upper()} EQU 1\n" for name in used)
            runtime = flags + runtime + Path(__file__).with_name("save_blocks.asm").read_text()
    if asm.native:
        runtime = (
            asm.native.defines() + runtime + Path(__file__).with_name("native.asm").read_text()
        )
        asm.native.emit(asm, banked)
    memory = memory_sections(frames, heap=asm.heap, native_size=asm.native.ram if asm.native else 0)
    return "\n".join([*memory, runtime, *asm.lines, ""])
