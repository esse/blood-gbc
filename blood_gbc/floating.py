"""SM83 lowering for Blood's IEEE binary16, binary32 and binary64 operations."""

import re
import struct

from . import CompileError
from .asm import Asm, Value

OPS = {"fadd": "Add", "fsub": "Sub", "fmul": "Mul", "fdiv": "Div", "frem": "Rem"}
UNARY = {"ceil", "floor", "trunc", "sqrt"}
CONVERSIONS = {"sitofp", "uitofp", "fptosi", "fptoui", "fpext", "fptrunc"}
HALF_HELPERS = {"__truncsfhf2": 4, "__truncdfhf2": 8}
PREDICATES = {
    # Bits for less, equal, greater and unordered, respectively.
    "false": 0,
    "olt": 1,
    "oeq": 2,
    "ole": 3,
    "ogt": 4,
    "one": 5,
    "oge": 6,
    "ord": 7,
    "uno": 8,
    "ult": 9,
    "ueq": 10,
    "ule": 11,
    "ugt": 12,
    "une": 13,
    "uge": 14,
    "true": 15,
}


def constant(size: int, value: float) -> Value:
    data = struct.pack({2: "<e", 4: "<f", 8: "<d"}[size], value)
    return Value(size, int.from_bytes(data, "little"))


def supports(name: str) -> bool:
    return (
        name in HALF_HELPERS
        or any(name.startswith(f"llvm.{op}.") for op in UNARY)
        or name.startswith(
            ("llvm.fptosi.sat.", "llvm.fptoui.sat.", "llvm.fabs.", "llvm.copysign.", "llvm.fma.")
        )
    )


def generate(a: Asm, op: str, out: Value, args: list[Value], text: str = "") -> None:
    if op in HALF_HELPERS:
        # Blood uses the compiler-rt ABI, returning binary16 bits in an i32.
        if len(args) != 1 or args[0].size != HALF_HELPERS[op] or out.size != 4:
            raise CompileError(f"invalid signature for {op}")
        a.copy(out.part(2, 2), Value(2, 0))
        out = out.part(0, 2)
        op = "fptrunc"
    x = args[0]
    if op.startswith("llvm."):
        op = op.split(".")[1]
    if op in ("fneg", "fabs", "copysign"):
        a.copy(out, x)
        last = out.size - 1
        if op == "copysign":
            a.load(args[1], last)
            a.emit("and $80", "ld b, a")
        a.load(out, last)
        a.emit("xor $80" if op == "fneg" else "and $7f")
        if op == "copysign":
            a.emit("or b")
        a.save(out, last)
        return
    a.floating = True

    def setting(key: str, value: int):
        a.emit(f"ld a, {value}", f"ld [wF{key}], a")

    if op in ("sitofp", "uitofp"):
        setting("Width", out.size)
        setting("Signed", int(op == "sitofp"))
        a.copy(Value(x.size, "wFX"), x)
        if x.size < 8:
            if op == "sitofp":
                a.load(x, x.size - 1)
                a.emit("rlca", "sbc a, a")
            else:
                a.emit("xor a")
            for i in range(x.size, 8):
                a.emit(f"ld [wFX + {i}], a")
        a.emit("call FPFromInt")
    else:
        setting("Width", x.size)
        a.copy(Value(x.size, "wFX"), x)
        if len(args) >= 2:
            a.copy(Value(x.size, "wFY"), args[1])
        if op in OPS:
            a.emit(f"call FP{OPS[op]}")
        elif op == "fma":
            a.fma = True
            a.copy(Value(x.size, "wFZ"), args[2])
            a.emit("call FPFma")
        elif op in UNARY:
            a.emit(f"call FP{op.title()}")
        elif op == "fcmp":
            predicate = re.search(r"\bfcmp (\w+) ", text)
            if not predicate or predicate[1] not in PREDICATES:
                raise CompileError(f"unsupported float predicate in {text}")
            mask = PREDICATES[predicate[1]]
            a.emit("call FPCompare", f"and {mask}", "add $ff", "sbc a, a", "and 1")
            a.save(out)
            return
        elif op in ("fptoui", "fptosi"):
            signed = int(op == "fptosi")
            setting("Signed", signed)
            setting("Limit", out.size * 8 - signed)
            a.emit("call FPToInt")
        elif op in ("fpext", "fptrunc"):
            a.emit("call FPUnpack")
            setting("Width", out.size)
            a.emit("call FPPack")
        else:
            raise CompileError(f"unsupported floating-point operation {op}")
    a.copy(out, Value(out.size, "wFX"))
