"""Move packed scalar tuples such as the two results of Blood's f32.sin_cos."""

import re
import struct

from . import CompileError, floating
from .asm import Value
from .ir import llvm


def literal(layout, operand):
    # LLVM's C API exposes vector constants as canonical IR text in llvmlite.
    typ = operand.type
    size = layout.size(typ)
    lane = next(iter(typ.elements))
    width = layout.size(lane)
    body = str(operand).removeprefix(f"{typ} ")
    if body.startswith("splat (") and body.endswith(")"):
        items = [body[7:-1]] * typ.element_count
    else:
        items = body.removeprefix("<").removesuffix(">").split(", ")
    if len(items) != typ.element_count:
        raise CompileError(f"invalid vector constant {operand}")
    bits = 0
    for i, item in enumerate(items):
        token = item.removeprefix(f"{lane} ")
        if token in ("undef", "poison"):
            continue
        try:
            if lane.type_kind == llvm.TypeKind.integer:
                value = int(token) % (1 << (8 * width))
            elif token.startswith("0xH"):
                value = int(token[3:], 16)
            else:
                number = (
                    struct.unpack(">d", bytes.fromhex(token[2:]))[0]
                    if token.startswith("0x")
                    else float(token)
                )
                value = floating.constant(width, number).place
        except (ValueError, KeyError, OverflowError, struct.error) as error:
            raise CompileError(f"unsupported vector constant {operand}") from error
        bits |= value << (8 * width * i)
    return Value(size, bits)


def rearrange(asm, ins, out, args):
    typ = args[0].type
    count = typ.element_count
    left = asm.value(args[0])
    width = left.size // count
    if ins.opcode == "shufflevector":
        # The shuffle mask is no longer an operand in modern LLVM.
        right = asm.value(args[1])
        lanes = ins.type.element_count
        mask = str(ins).rsplit(f", <{lanes} x i32> ", 1)[-1]
        if mask == "zeroinitializer":
            indexes = ["0"] * lanes
        else:
            indexes = re.findall(r"i32 (\d+|undef|poison)", mask)
        if len(indexes) != lanes:
            raise CompileError("unsupported vector shuffle mask")
        for i, text in enumerate(indexes):
            index = 0 if text in ("undef", "poison") else int(text)
            source = left if index < count else right
            if index >= 2 * count:
                raise CompileError("shuffle lane out of range")
            asm.copy(out.part(i * width, width), source.part(index % count * width, width))
        return
    if args[-1].value_kind != llvm.ValueKind.constant_int:
        raise CompileError("expected a constant vector index")
    offset = width * args[-1].get_constant_value()
    if ins.opcode == "extractelement":
        asm.copy(out, left.part(offset, width))
    else:
        asm.copy(out, left)
        asm.copy(out.part(offset, width), asm.value(args[1]))
