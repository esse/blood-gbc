"""Load Blood's checked LLVM shards and select the freestanding program."""

from __future__ import annotations

import re
from contextlib import ExitStack
from pathlib import Path

from llvmlite import binding as llvm

from . import CompileError
from .heap import heap_call
from .strings import string_call

TARGET = "wasm32-unknown-unknown"


def display_name(symbol: str) -> str:
    return symbol.split("$")[1] if symbol.startswith("blood$") else symbol


def callee(ins: llvm.ValueRef) -> str:
    fn = list(ins.operands)[-1]
    if fn.value_kind != llvm.ValueKind.function:
        raise CompileError(f"indirect calls are unsupported: {str(ins).strip()}")
    return fn.name


def load_ir(directory: Path, resources: ExitStack) -> llvm.ModuleRef:
    """Link the modules in one context. Never execute Blood's bootstrap script."""
    # A diagnostic traceback or the DFS closure can hold a module in a cycle.
    # LLVM requires the module to be destroyed *before* its owning context,
    # regardless of Python's garbage collection order.
    context = resources.enter_context(llvm.create_context())
    paths = sorted(directory.glob("*.ll"))
    if not paths:
        raise CompileError(f"no Blood LLVM shards in {directory}")
    try:
        combined = None
        for path in paths:
            shard = resources.enter_context(llvm.parse_assembly(path.read_text(), context=context))
            shard.verify()
            if shard.triple != TARGET:
                raise CompileError(f"{path.name}: expected {TARGET} IR, got {shard.triple}")
            if combined is None:
                combined = shard
            else:
                combined.link_in(shard)
        combined.verify()
        return combined
    except RuntimeError as err:
        raise CompileError(f"invalid Blood IR ({path.name}): {err}") from err


def entry_point(module: llvm.ModuleRef) -> str:
    # Blood's host stub also sets argc/argv and flushes stdio. Only the call to
    # the user's checked function belongs on the handheld.
    try:
        main = module.get_function("main")
    except NameError as err:
        raise CompileError("no main wrapper in Blood IR; select an executable entry") from err
    targets = [
        callee(ins)
        for block in main.blocks
        for ins in block.instructions
        if ins.opcode == "call" and callee(ins).startswith("blood$")
    ]
    if len(targets) != 1:
        raise CompileError("cannot identify the Blood entry in the main wrapper")
    fn = module.get_function(targets[0])
    if list(fn.arguments) or str(fn.global_value_type.get_function_return()) != "i8":
        raise CompileError("use a parameterless pub fn main() with no host services or failures")
    return targets[0]


def reachable(module: llvm.ModuleRef, root: str) -> list[llvm.ValueRef]:
    """Scalarize locals and return callers before callees for static frames."""
    # Keep LLVM's source data layout, but run target-independent passes only.
    # A second SROA pass folds the descriptor Blood creates for byte literals.
    passes = llvm.create_new_function_pass_manager()
    for _ in range(2):
        passes.add_sroa_pass()
        passes.add_sccp_pass()
        passes.add_instruction_combine_pass()
        passes.add_simplify_cfg_pass()
    passes.add_lower_switch_pass()
    passes.add_dead_code_elimination_pass()
    passes.add_instruction_namer_pass()

    done = set()
    order = []
    with passes, llvm.create_pass_builder(None, llvm.create_pipeline_tuning_options()) as builder:

        def visit(name: str) -> None:
            if name in done:
                return
            fn = module.get_function(name)
            if fn.is_declaration:
                raise CompileError(f"missing definition for {display_name(name)}")
            passes.run(fn, builder)
            done.add(name)
            for block in fn.blocks:
                for ins in block.instructions:
                    if ins.opcode == "call":
                        target = callee(ins)
                        if heap_call(target) or string_call(target):
                            continue
                        if target.startswith("blood$std.rt.") and not target.startswith(
                            "blood$std.rt.mem_replace_"
                        ):
                            raise CompileError(
                                f"{display_name(name)} needs the host runtime "
                                f"({display_name(target)}); use supported cartridge operations and gbc.Console"
                            )
                        if target.startswith(
                            (
                                "blood$",
                                "__blood_drop_",
                                "__blood_clone_",
                                "__blood_retain_",
                                "__blood_buf_cow_",
                                "__blood_dispose_cell_",
                            )
                        ):
                            visit(target)
            order.append(fn)

        visit(root)
    module.verify()
    return order[::-1]


def memory_type(ins: llvm.ValueRef) -> str:
    """Recover an opaque pointer instruction's source type, absent from llvmlite's API."""
    rest = str(ins).split(f" = {ins.opcode} ", 1)[1]
    rest = re.sub(r"^(?:(?:inbounds|nuw|nusw) )+", "", rest)
    depth = 0
    for i, char in enumerate(rest):
        if char in "[{<":
            depth += 1
        elif char in "]}>":
            depth -= 1
        elif char == "," and not depth:
            return rest[:i]
    return rest


class Layout:
    """Query LLVM for the original alignment, member offsets and array strides."""

    def __init__(
        self, module: llvm.ModuleRef, functions: list[llvm.ValueRef], resources: ExitStack
    ):
        self.data = resources.enter_context(llvm.create_target_data(module.data_layout))
        # Ask LLVM to resolve each spelling exactly once. Pointer fields keep
        # their 32-bit size in aggregates even though SM83 addresses are 16-bit.
        names = sorted(
            {
                memory_type(ins)
                for fn in functions
                for block in fn.blocks
                for ins in block.instructions
                if ins.opcode in ("alloca", "getelementptr")
            }
        )
        lines = [str(t) for t in module.struct_types if t.name]
        lines.extend(f"@t{i} = external global {name}" for i, name in enumerate(names))
        context = resources.enter_context(llvm.create_context())
        self.types_module = resources.enter_context(
            llvm.parse_assembly("\n".join(lines), context=context)
        )
        self.types = dict(
            zip(
                names,
                (g.global_value_type for g in self.types_module.global_variables),
                strict=True,
            )
        )

    def source(self, ins: llvm.ValueRef) -> llvm.TypeRef:
        return self.types[memory_type(ins)]

    def size(self, typ: llvm.TypeRef) -> int:
        if typ.type_kind == llvm.TypeKind.void:
            return 0
        if typ.type_kind == llvm.TypeKind.integer:
            if typ.type_width != 1 and (typ.type_width % 8 or typ.type_width > 64):
                raise CompileError(f"unsupported integer type {typ}")
            return (typ.type_width + 7) // 8
        if typ.type_kind in (llvm.TypeKind.half, llvm.TypeKind.float, llvm.TypeKind.double):
            return self.data.get_abi_size(typ)
        if typ.is_pointer:
            return 4
        if typ.type_kind == llvm.TypeKind.vector:
            element = next(iter(typ.elements))
            size = self.size(element) * typ.element_count
            if str(element) == "i1" or size != self.data.get_abi_size(typ):
                raise CompileError(f"unsupported packed or padded vector {typ}")
            return size
        if typ.is_struct or typ.is_array:
            return self.data.get_abi_size(typ)
        raise CompileError(f"unsupported type {typ}; use a scalar or fixed-size data")

    def index(self, typ: llvm.TypeRef, index: int) -> tuple[llvm.TypeRef, int]:
        if typ.is_struct:
            return list(typ.elements)[index], self.data.get_element_offset(typ, index)
        if typ.is_array or typ.type_kind == llvm.TypeKind.vector:
            item = next(iter(typ.elements))
            return item, index * self.data.get_abi_size(item)
        raise CompileError(f"cannot index into {typ}")

    def gep(self, ins: llvm.ValueRef) -> tuple[int, list]:
        """Split a typed pointer offset into constant bytes and scaled indexes."""
        typ = self.source(ins)
        offset = 0
        variables = []
        for i, index in enumerate(list(ins.operands)[1:]):
            fixed = index.value_kind == llvm.ValueKind.constant_int
            if i == 0:
                scale = self.data.get_abi_size(typ)
            elif typ.is_array or typ.type_kind == llvm.TypeKind.vector:
                typ, scale = self.index(typ, 1)
            elif typ.is_struct and fixed:
                typ, delta = self.index(typ, index.get_constant_value())
                offset += delta
                continue
            else:
                raise CompileError(f"unsupported index into {typ}")
            if fixed:
                offset += index.get_constant_value(signed_int=True) * scale
            else:
                variables.append((index, scale))
        return offset, variables
