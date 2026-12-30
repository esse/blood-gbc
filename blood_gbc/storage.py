"""Overlay static activation records and spill recursive calls into dynamic WRAM."""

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


def aligned(offset: int, alignment: int) -> int:
    return (offset + alignment - 1) & -alignment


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
    def __init__(self, func: llvm.ValueRef, number: int, layout: Layout, group: int | None):
        self.fn = func
        suffix = re.sub("[^A-Za-z0-9_]", "_", display_name(func.name))
        self.label = f"Fn{number}_{suffix}" if number else "BloodMain"
        self.base = FRAME_BASE
        self.depth = 1
        self.size = 0
        self.group = group
        self.alignment = 1
        self.local_bytes = 0
        self.objects = {}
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
                    source = layout.source(ins)
                    n = layout.data.get_abi_size(source) * count.get_constant_value()
                    match = re.search(r", align (\d+)", str(ins))
                    alignment = int(match[1]) if match else layout.data.get_abi_alignment(source)
                    if alignment > 16:
                        raise CompileError("stack alignment exceeds 16 bytes")
                    self.alignment = max(self.alignment, alignment)
                    if group is not None:
                        # Keep pointers into an outer invocation valid when a
                        # recursive call reuses its scalar register slots.
                        slot = self.alloc(4)
                        self.slots[ins] = slot
                        self.local_bytes = aligned(self.local_bytes, alignment)
                        self.objects[slot] = self.local_bytes
                        self.local_bytes += max(n, 1)
                    else:
                        self.size = aligned(self.size, alignment)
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


def components(functions: list[llvm.ValueRef], edges: dict[str, set[str]]) -> list[list[str]]:
    """Kosaraju's second pass. Input is already in reverse DFS finish order."""
    callers = defaultdict(list)
    for name, targets in edges.items():
        for target in targets:
            callers[target].append(name)
    done = set()
    groups = []
    for fn in functions:
        if fn.name in done:
            continue
        members = []
        todo = [fn.name]
        while todo:
            name = todo.pop()
            if name not in done:
                done.add(name)
                members.append(name)
                todo.extend(callers[name])
        groups.append(members)
    return groups


def allocate(
    functions: list[llvm.ValueRef], layout: Layout, *, banked: bool = False
) -> dict[str, Frame]:
    names = {fn.name for fn in functions}
    edges = {
        fn.name: {
            callee(ins) for block in fn.blocks for ins in block.instructions if ins.opcode == "call"
        }
        & names
        for fn in functions
    }
    groups = components(functions, edges)
    recursive = {
        name: number
        for number, group in enumerate(groups)
        for name in group
        if len(group) > 1 or name in edges[name]
    }
    frames = {}
    for number, fn in enumerate(functions):
        try:
            frames[fn.name] = Frame(fn, number, layout, recursive.get(fn.name))
        except CompileError as err:
            raise CompileError(f"{display_name(fn.name)}: {err}") from err
    # A nested call can cross several recursive components. Keep the top of
    # the shared downward stack aligned after every spill or local allocation.
    alignment = max((frames[name].alignment for name in recursive), default=1)
    for name in recursive:
        frame = frames[name]
        frame.size = aligned(frame.size, alignment)
        frame.local_bytes = aligned(frame.local_bytes, alignment)
    for group in groups:
        members = [frames[name] for name in group]
        base = max(f.base for f in members)
        if members[0].group is None:
            base = aligned(base, members[0].alignment)
        depth = max(f.depth for f in members)
        end = base + max(f.size for f in members)
        need = end + max(f.local_bytes for f in members)
        if need > STACK_FLOOR:
            raise CompileError(
                f"WRAM exhausted in {display_name(group[0])}: "
                f"need {need - FRAME_BASE} bytes, budget {STACK_FLOOR - FRAME_BASE}"
            )
        # Reserve 64 bytes for runtime helpers. A banked call pushes a
        # return address, a saved bank and the invocation return address.
        max_depth = 32 if banked else 96
        if depth > max_depth:
            raise CompileError(f"call depth exceeds the {max_depth}-level cartridge stack limit")
        for frame in members:
            frame.base = base
            frame.depth = depth
            for target in edges[frame.fn.name]:
                child = frames[target]
                if frame.group is not None and child.group == frame.group:
                    continue
                child.base = max(child.base, end)
                child.depth = max(child.depth, depth + 1)
    return frames


def memory_sections(
    frames: dict[str, Frame], *, heap: bool = False, native_size: int = 0
) -> list[str]:
    end = max(f.base + f.size for f in frames.values())
    recursive = [f for f in frames.values() if f.group is not None]
    transfer = max(
        (max(f.result.size, sum(f.slots[arg].size for arg in f.fn.arguments)) for f in recursive),
        default=0,
    )
    reserved = 0
    native = []
    if native_size:
        # Keep every existing frame's alignment while moving the whole arena.
        alignment = max(16, *(f.alignment for f in frames.values()))
        reserved = aligned(native_size + 2 + 384, alignment)
        native = [
            f"wNative: ds {native_size}",
            "wNativeCanary: ds 2",
            f"wNativeStack: ds {reserved - native_size - 2}",
            "wNativeStackEnd:",
        ]
    start = reserved + end + transfer
    if heap:
        # Keep payloads at least 16-byte aligned, including the first one.
        start = aligned(start, 16)
    if start + max((f.local_bytes for f in recursive), default=0) > STACK_FLOOR:
        if native_size:
            raise CompileError(
                f"WRAM exhausted with {reserved} bytes reserved for the native engine"
            )
        raise CompileError("WRAM exhausted by recursive call storage")
    lines = [
        f'SECTION "Static frames", WRAM0[${FRAME_BASE:x}]',
        *native,
        f"wFramesBase: ds {end - FRAME_BASE}",
        f"wTransfer: ds {transfer}",
        f"DEF DynamicBase EQU ${start:x}",
        f'SECTION "CPU stack", WRAM0[${STACK_FLOOR:x}]',
        f"wStack: ds {0xE000 - STACK_FLOOR}",
    ]
    for f in frames.values():
        lines.append(f"DEF w{f.label} EQU ${f.base + reserved:x} ; {f.size} bytes")
    return lines
