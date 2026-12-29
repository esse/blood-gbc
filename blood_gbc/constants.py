"""Recognize fully initialized, read-only byte arrays that can live in ROM."""

from __future__ import annotations

from collections import defaultdict

from llvmlite import binding as llvm

from .ir import Layout, callee


def rom_arrays(fn: llvm.ValueRef, layout: Layout) -> tuple[dict, set]:
    """Promote only arrays with a complete, unambiguous entry-block initializer.

    Blood sometimes lowers a byte literal to hundreds of scalar stores. Moving it
    into ROM is safe if all addresses are known and the only readers are our
    read-only, non-retaining console routines. Escapes and mutations opt out.
    """
    entry = next(fn.blocks)
    order = {ins: pos for pos, ins in enumerate(entry.instructions)}
    roots = [
        ins
        for ins in order
        if ins.opcode == "alloca"
        and layout.source(ins).is_array
        and str(next(iter(layout.source(ins).elements))) == "i8"
        and next(ins.operands).value_kind == llvm.ValueKind.constant_int
        and next(ins.operands).get_constant_value() == 1
    ]
    if not roots:
        return {}, set()
    uses = defaultdict(list)
    for block in fn.blocks:
        for ins in block.instructions:
            for arg in ins.operands:
                if arg.type.is_pointer:
                    uses[arg].append(ins)

    constants = {}
    omit = set()
    for root in roots:
        size = layout.source(root).element_count
        values = {}
        stores = set()
        last_write = -1
        first_read = len(order)
        aliases = [(root, 0)]
        valid = True
        while aliases and valid:
            ptr, index = aliases.pop()
            for user in uses[ptr]:
                args = list(user.operands)
                if user.opcode == "getelementptr" and user in order:
                    delta, variables = layout.gep(user)
                    if variables:
                        valid = False
                        break
                    aliases.append((user, index + delta))
                elif (
                    user.opcode == "store"
                    and user in order
                    and args[0].value_kind == llvm.ValueKind.constant_int
                    and str(args[0].type) == "i8"
                    and 0 <= index < size
                    and index not in values
                    and "volatile" not in str(user)
                    and "atomic" not in str(user)
                ):
                    last_write = max(last_write, order[user])
                    values[index] = args[0].get_constant_value()
                    stores.add(user)
                elif user.opcode == "call" and callee(user) in {
                    "gbc_tiles",
                    "gbc_tiles_alt",
                    "gbc_text",
                    "gbc_map",
                    "gbc_blit",
                    "gbc_lookup",
                    "gbc_metasprite",
                    "gbc_window",
                }:
                    if user in order:
                        first_read = min(first_read, order[user])
                else:
                    valid = False
                    break
        if valid and len(values) == size and size and last_write < first_read:
            constants[root] = bytes(values[i] for i in range(size))
            omit.update(stores)
    return constants, omit
