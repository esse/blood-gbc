"""Static activation records for the acyclic Blood call graph."""

from __future__ import annotations

import heapq
import re
from collections import defaultdict

from llvmlite import binding as llvm

from . import CompileError
from .asm import Value
from .constants import rom_arrays
from .ir import Layout, callee, display_name

FRAME_BASE = 0xC300
STACK_FLOOR = 0xDF00


def temporary_lifetimes(fn: llvm.ValueRef) -> dict:
    """Last-use positions for values that never outlive their defining block.

    A phi reads its sources on incoming edges. Reserve all of those values
    permanently, along with address-taken objects and values used across blocks.
    """
    last = {}
    permanent = set()
    for block in fn.blocks:
        local = set()
        for index, ins in enumerate(block.instructions):
            if ins.opcode in ("alloca", "phi"):
                permanent.add(ins)
            elif ins.type.type_kind != llvm.TypeKind.void:
                last[ins] = index
                local.add(ins)
            for src in ins.operands:
                if src.value_kind != llvm.ValueKind.instruction:
                    continue
                if ins.opcode == "phi" or src not in local or src in permanent:
                    permanent.add(src)
                else:
                    last[src] = index
    return {ins: pos for ins, pos in last.items() if ins not in permanent}


class Frame:
    def __init__(self, func: llvm.ValueRef, number: int, layout: Layout):
        self.fn = func
        suffix = re.sub("[^A-Za-z0-9_]", "_", display_name(func.name))
        self.label = f"Fn{number}_{suffix}" if number else "BloodMain"
        self.base = FRAME_BASE
        self.depth = 1
        self.size = 0
        self.slots = {}
        self.phi_bytes = 0
        self.constants = {}
        immutable, self.omit = rom_arrays(func, layout)
        last_use = temporary_lifetimes(func)
        self.result = self.alloc(layout.size(func.global_value_type.get_function_return()))
        for arg in func.arguments:
            self.slots[arg] = self.alloc(layout.size(arg.type))
        for block in func.blocks:
            phis = 0
            for ins in block.instructions:
                if ins in immutable:
                    label = f"{self.label}_Data{len(self.constants)}"
                    self.constants[label] = immutable[ins]
                    self.slots[ins] = Value(4, label, address=True)
                elif ins.opcode == "getelementptr":
                    base = self.slots.get(next(ins.operands))
                    delta, variables = layout.gep(ins)
                    if base and base.address and not variables:
                        self.slots[ins] = Value(4, f"{base.place} + ({delta})", address=True)
                        self.omit.add(ins)
                    elif ins not in last_use:
                        self.slots[ins] = self.alloc(4)
                elif ins.opcode == "alloca":
                    count = next(ins.operands)
                    if count.value_kind != llvm.ValueKind.constant_int:
                        raise CompileError("dynamic stack allocations are unsupported")
                    n = layout.data.get_abi_size(layout.source(ins)) * count.get_constant_value()
                    obj = self.alloc(max(n, 1))
                    self.slots[ins] = Value(4, obj.place, address=True)
                elif ins.type.type_kind != llvm.TypeKind.void and ins not in last_use:
                    size = layout.size(ins.type)
                    self.slots[ins] = self.alloc(size)
                    if ins.opcode == "phi":
                        phis += size
            self.phi_bytes = max(self.phi_bytes, phis)
        self.phi = self.alloc(self.phi_bytes)
        # Reuse slots of like size only after the last read. A destination must
        # stay distinct from its input during multi-instruction SM83 sequences.
        base = self.size
        for block in func.blocks:
            pools = defaultdict(list)
            cursor = base
            for index, ins in enumerate(block.instructions):
                if ins not in last_use or ins in self.omit:
                    continue
                size = layout.size(ins.type)
                pool = pools[size]
                if pool and pool[0][0] < index:
                    _, offset = heapq.heappop(pool)
                else:
                    offset = cursor
                    cursor += size
                self.slots[ins] = Value(size, f"w{self.label} + {offset}")
                heapq.heappush(pool, (last_use[ins], offset))
            self.size = max(self.size, cursor)

    def alloc(self, size: int) -> Value:
        offset = self.size
        self.size += size
        return Value(size, f"w{self.label} + {offset}")


def allocate(
    functions: list[llvm.ValueRef], layout: Layout, *, banked: bool = False
) -> dict[str, Frame]:
    frames = {}
    for number, fn in enumerate(functions):
        try:
            frames[fn.name] = Frame(fn, number, layout)
        except CompileError as err:
            raise CompileError(f"{display_name(fn.name)}: {err}") from err
    for frame in frames.values():
        end = frame.base + frame.size
        if end > STACK_FLOOR:
            raise CompileError(
                f"WRAM exhausted in {display_name(frame.fn.name)}: "
                f"need {end - FRAME_BASE} bytes, budget {STACK_FLOOR - FRAME_BASE}"
            )
        # Reserve 64 bytes for runtime helpers. A banked call pushes a
        # return address, a saved bank and the invocation return address.
        max_depth = 32 if banked else 96
        if frame.depth > max_depth:
            raise CompileError(f"call depth exceeds the {max_depth}-level cartridge stack limit")
        for block in frame.fn.blocks:
            for ins in block.instructions:
                if ins.opcode == "call" and (child := frames.get(callee(ins))):
                    # Siblings may share storage, a live caller and callee never do.
                    child.base = max(child.base, end)
                    child.depth = max(child.depth, frame.depth + 1)
    return frames


def memory_sections(frames: dict[str, Frame]) -> list[str]:
    end = max(f.base + f.size for f in frames.values())
    lines = [
        f'SECTION "Static frames", WRAM0[${FRAME_BASE:x}]',
        f"wFramesBase: ds {end - FRAME_BASE}",
        f'SECTION "CPU stack", WRAM0[${STACK_FLOOR:x}]',
        f"wStack: ds {0xE000 - STACK_FLOOR}",
    ]
    for f in frames.values():
        lines.append(f"DEF w{f.label} EQU ${f.base:x} ; {f.size} bytes")
    return lines
