"""Lower Blood's small, borrowed and owned string operations."""

from . import CompileError
from .asm import Asm, Value
from .heap import narrow

STRINGS = {
    "push_u64": ("StringDecimal", ("Place",)),
    "str_copy_bytes": ("StringBuild", ("Left", "Length")),
    "str_clone_val": ("StringBuild", ("Left", "Length")),
    "str_join": ("StringJoin", ("Place", "Other")),
    "str_push_bytes": ("StringPush", ("Place", "Right", "Count")),
    "str_push_slow_place": ("StringPush", ("Place", "Right", "Count")),
    "str_reserve": ("StringReserve", ("Place", "Spare")),
    "str_clear": ("StringClear", ("Place",)),
    "str_cap": ("StringLeft", ("Place",)),
    "str_with_capacity": ("StringBuild", ("Spare",)),
    "str_equal": ("StringEqual", ("Place", "Other")),
    "memcmp": ("StringCompare", ("Left", "Right", "Count")),
    "bcmp": ("StringCompare", ("Left", "Right", "Count")),
}


def string_call(symbol):
    if symbol.startswith("blood$std.text.push_u64$"):
        return "push_u64"
    if symbol in ("memcmp", "bcmp"):
        return symbol
    if symbol.startswith("__blood_sso_pack"):
        return "str_copy_bytes"
    if symbol.startswith("blood$std.rt.str_"):
        key = symbol.split("$")[1].removeprefix("std.rt.")
        if key in STRINGS:
            return key
    return None


def generate(a: Asm, name, out, args):
    routine, fields = STRINGS[name]
    if len(args) < len(fields):
        raise CompileError(f"unexpected call signature for {name}")
    a.emit("call StringInit")
    for field, value in zip(fields, args[: len(fields)], strict=True):
        a.copy(Value(2, "wStr" + field), narrow(a, value))
    if name == "push_u64":
        a.copy(Value(8, "wStrNumber"), args[1])
    a.emit(f"call {routine}")
    if name in ("memcmp", "bcmp"):
        a.save(out)
        a.emit("rlca", "sbc a, a")
        for i in range(1, out.size):
            a.save(out, i)
    elif name == "str_equal":
        a.save(out)
    elif name == "str_cap":
        a.emit("ld a, l")
        a.save(out)
        a.emit("ld a, h")
        a.save(out, 1)
        a.copy(out.part(2, 6), Value(6, 0))
    elif name in ("str_clear", "str_reserve", "push_u64"):
        if out:
            a.copy(out, Value(out.size, 0))
    else:
        a.copy(out, Value(24, "wStrOut"))
