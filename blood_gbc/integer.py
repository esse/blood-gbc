"""SM83 integer lowering and on-demand multi-precision arithmetic routines."""

from __future__ import annotations

import re

from . import CompileError
from .asm import Asm, Value


def alu(a: Asm, op: str, dest: Value, x: Value, y: Value) -> None:
    """Perform low byte first. LD (including stores) preserves the carry flag."""
    for i in range(dest.size):
        opcode = {"add": "adc a,", "sub": "sbc a,"}.get(op, op) if i else op
        if isinstance(y.place, int):
            operand = y.byte(i)
        else:
            a.load(y, i)
            a.emit("ld b, a")
            operand = "b"
        a.load(x, i)
        a.emit(f"{opcode} {operand}")
        a.save(dest, i)


def boolean(a: Asm, condition: str) -> None:
    end = a.fresh()
    a.emit("ld a, 1", f"jr {condition}, {end}", "xor a")
    a.label(end)


def compare(a: Asm, pred: str, x: Value, y: Value, signbit: int = 128) -> str:
    """Set flags and return the SM83 condition code for a true result."""
    if pred.endswith(("gt", "le")):
        x, y = y, x
    condition = {"eq": "z", "ne": "nz", "lt": "c", "ge": "nc", "gt": "c", "le": "nc"}[pred[-2:]]
    done = a.fresh()
    for i in reversed(range(x.size)):
        # Flip the top bit so signed integers sort in unsigned byte order.
        flip = i == x.size - 1 and pred.startswith("s")
        if isinstance(y.place, int):
            operand = str(int(y.byte(i)) ^ (signbit if flip else 0))
        else:
            a.load(y, i)
            if flip:
                a.emit(f"xor {signbit}")
            a.emit("ld b, a")
            operand = "b"
        a.load(x, i)
        if flip:
            a.emit(f"xor {signbit}")
        a.emit(f"cp {operand}")
        if i:
            a.emit(f"jp nz, {done}")
    a.label(done)
    return condition


def shift_one(a: Asm, val: Value, op: str) -> None:
    left = op in ("sla", "rl")
    a.emit(f"ld hl, {val.place} + {0 if left else val.size - 1}", f"{op} [hl]")
    for _ in range(val.size - 1):
        a.emit("inc hl" if left else "dec hl", "rl [hl]" if left else "rr [hl]")


def shift(a: Asm, op: str, dest: Value, x: Value, y: Value) -> None:
    code = {"shl": "sla", "lshr": "srl", "ashr": "sra"}[op]
    if dest.size == 1 and isinstance(y.place, int) and y.place < 8:
        a.load(x)
        for _ in range(y.place):
            a.emit("add a" if op == "shl" else f"{code} a")
        a.save(dest)
        return
    a.copy(dest, x)
    if y.place == 1:
        shift_one(a, dest, code)
        return
    loop, end = a.fresh(), a.fresh()
    a.load(y)
    a.emit("or a", f"jp z, {end}", "ld b, a")
    a.label(loop)
    shift_one(a, dest, code)
    a.emit("dec b", f"jp nz, {loop}")
    a.label(end)


def operation(a: Asm, ins, dest: Value, *values: Value) -> None:
    op = ins.opcode
    if op in ("add", "sub", "xor", "and", "or"):
        alu(a, op, dest, *values)
        if str(ins.type) == "i1" and op in ("add", "sub"):
            a.emit("and 1")
            a.save(dest)
    elif op == "icmp":
        match = re.search(r"icmp (?:samesign )?(\w+) (\w+)", str(ins))
        if not match:
            raise CompileError("unsupported comparison")
        cond = compare(a, match[1], *values, signbit=1 if match[2] == "i1" else 128)
        boolean(a, cond)
        a.save(dest)
    elif op in ("shl", "ashr", "lshr"):
        shift(a, op, dest, *values)
    elif op in ("mul", "udiv", "sdiv", "urem", "srem"):
        product_or_quotient(a, op, dest, *values)
    else:
        raise CompileError(f"unsupported instruction '{op}'")


def arithmetic_with_flag(a: Asm, op: str, result: Value, x: Value, y: Value) -> None:
    """Store the wrapped low bits and leave a Boolean overflow flag in A."""
    n = x.size
    if op[1:] == "mul":
        product_or_quotient(a, op, result, x, y)
        a.emit("ld a, [wOverflow]")
        return
    alu(a, op[1:], result, x, y)
    if op[0] == "u":
        a.emit("ld a, 0", "adc a, 0")
    else:
        # Add: (x ^ r) & (y ^ r). Subtract: (x ^ r) & (x ^ y).
        a.load(result, n - 1)
        a.emit("ld b, a")
        a.load(x, n - 1)
        a.emit("ld c, a", "xor b", "ld d, a")
        a.load(y, n - 1)
        a.emit("xor c" if op == "ssub" else "xor b", "and d", "rlca", "and 1")


def saturating(a: Asm, op: str, out: Value, x: Value, y: Value) -> None:
    arithmetic_with_flag(a, op, out, x, y)
    end = a.fresh()
    a.emit("or a", f"jp z, {end}")
    if op.startswith("u"):
        a.copy(out, Value(out.size, -1 if op == "uadd" else 0))
    else:
        # With signed overflow, the left operand's sign selects MIN or MAX.
        negative = a.fresh()
        top = 1 << (out.size * 8 - 1)
        a.load(x, out.size - 1)
        a.emit("bit 7, a", f"jp nz, {negative}")
        a.copy(out, Value(out.size, top - 1))
        a.emit(f"jp {end}")
        a.label(negative)
        a.copy(out, Value(out.size, top))
    a.label(end)


def funnel(a: Asm, left: bool, out: Value, x: Value, y: Value, count: Value) -> None:
    """Shift the concatenation x:y, taking the high (left) or low (right) half."""
    n = out.size
    if n not in (1, 2, 4, 8):
        raise CompileError("funnel shifts require 8, 16, 32 or 64 bits")
    loop, end = a.fresh(), a.fresh()
    rotate = x == y
    if rotate:
        a.copy(out, x)
    else:
        pair = Value(n * 2, "wX")
        a.copy(pair.part(0, n), y)
        a.copy(pair.part(n, n), x)
    a.load(count)
    a.emit(f"and {n * 8 - 1}", f"jp z, {end}", "ld b, a")
    a.label(loop)
    if rotate:
        # Seed carry with the outgoing bit before walking the bytes in order.
        a.load(out, n - 1 if left else 0)
        a.emit("rlca" if left else "rrca")
        shift_one(a, out, "rl" if left else "rr")
    else:
        shift_one(a, pair, "sla" if left else "srl")
    a.emit("dec b", f"jp nz, {loop}")
    a.label(end)
    if not rotate:
        a.copy(out, pair.part(n if left else 0, n))


def bit_count(a: Asm, op: str, out: Value, src: Value) -> None:
    """Count set bits or scan from one end up to the first set bit."""
    end = a.fresh()
    a.emit("ld c, 0")
    for pos in range(src.size):
        loop = a.fresh()
        a.load(src, src.size - pos - 1 if op == "ctlz" else pos)
        a.emit("ld b, 8")
        a.label(loop)
        a.emit("add a" if op == "ctlz" else "srl a")
        if op == "ctpop":
            skip = a.fresh()
            a.emit(f"jr nc, {skip}", "inc c")
            a.label(skip)
        else:
            a.emit(f"jp c, {end}", "inc c")
        a.emit("dec b", f"jr nz, {loop}")
    a.label(end)
    a.emit("ld a, c")
    a.save(out)
    if out.size > 1:
        a.copy(out.part(1, out.size - 1), Value(out.size - 1, 0))


def reverse_bits(a: Asm, out: Value, src: Value) -> None:
    for pos in range(src.size):
        loop = a.fresh()
        a.load(src, pos)
        a.emit("ld c, a", "ld b, 8", "xor a")
        a.label(loop)
        a.emit("srl c", "rla", "dec b", f"jr nz, {loop}")
        a.save(out, src.size - pos - 1)


def intrinsic(a: Asm, name: str, out: Value, *args: Value) -> None:
    match = re.fullmatch(r"llvm.([us](?:add|sub|mul)).with.overflow.i\d+", name)
    if match:
        n = args[0].size
        arithmetic_with_flag(a, match[1], out.part(0, n), *args)
        a.save(out, n)
    elif name.startswith(("llvm.uadd.sat.", "llvm.usub.sat.", "llvm.sadd.sat.", "llvm.ssub.sat.")):
        saturating(a, name.split(".")[1], out, *args)
    elif name.startswith(("llvm.fshl.", "llvm.fshr.")):
        funnel(a, name.startswith("llvm.fshl."), out, *args)
    elif name.startswith(("llvm.ctpop.", "llvm.ctlz.", "llvm.cttz.")):
        bit_count(a, name.split(".")[1], out, args[0])
    elif name.startswith("llvm.bitreverse."):
        reverse_bits(a, out, args[0])
    elif name.startswith(("llvm.umin.", "llvm.umax.", "llvm.smin.", "llvm.smax.")):
        op = name.split(".")[1]
        x, y = args
        cond = compare(a, op[0] + ("lt" if op[1:] == "min" else "gt"), x, y)
        take_x, done = a.fresh(), a.fresh()
        a.emit(f"jp {cond}, {take_x}")
        a.copy(out, y)
        a.emit(f"jp {done}")
        a.label(take_x)
        a.copy(out, x)
        a.label(done)
    elif name.startswith("llvm.abs."):
        a.copy(out, args[0])
        done = a.fresh()
        a.load(out, out.size - 1)
        a.emit("bit 7, a", f"jp z, {done}")
        negate(a, out)
        a.label(done)
    elif name.startswith("llvm.bswap."):
        for i in range(out.size):
            a.load(args[0], out.size - i - 1)
            a.save(out, i)
    elif name.startswith(("llvm.memcpy.", "llvm.memmove.", "llvm.memset.")):
        memory_intrinsic(a, name, *args)
    else:
        raise CompileError(f"unsupported LLVM intrinsic {name}")


def memory_intrinsic(a, name, dest, src, count, volatile):
    if volatile.place != 0:
        raise CompileError("volatile memory operations are unsupported")
    if count.place == 0:
        return
    done = a.fresh()
    for i in range(2, count.size):
        if count.byte(i) != "0":
            a.load(count, i)
            a.emit("or a", "jp nz, BadArgument")
    a.pair("bc", count)
    a.emit("ld a, b", "or c", f"jp z, {done}")
    a.pair("hl", dest)
    if name.startswith("llvm.memset."):
        a.load(src)
        a.emit("ld d, a")
        loop = a.fresh()
        a.label(loop)
        a.emit("ld a, d", "ld [hli], a", "dec bc", "ld a, b", "or c", f"jr nz, {loop}")
    else:
        a.pair("de", src)
        if name.startswith("llvm.memmove."):
            a.emit("call Move")
            a.helpers.add(("Move", 0))
        else:
            a.emit("call Copy")
    a.label(done)


def short_product(a: Asm, out: Value, x: Value, y: Value) -> bool:
    """Small strides are common even in 64-bit Blood range and slice indexes."""
    if isinstance(x.place, int):
        x, y = y, x
    if isinstance(y.place, int) and 1 <= y.place <= 255:
        bits = bin(y.place)[3:]
        if out.size == 1:
            a.load(x)
            a.emit("ld b, a")
            for bit in bits:
                a.emit("add a")
                if bit == "1":
                    a.emit("add b")
            a.save(out)
        else:
            a.copy(out, x)
            for bit in bits:
                shift_one(a, out, "sla")
                if bit == "1":
                    alu(a, "add", out, out, x)
        return True
    if out.size != 1:
        return False
    a.load(x)
    a.emit("ld b, a")
    a.load(y)
    a.emit("ld c, a", "xor a")
    for bit in range(8):
        skip = a.fresh()
        a.emit("srl c", f"jr nc, {skip}", "add b")
        a.label(skip)
        if bit != 7:
            a.emit("sla b")
    a.save(out)
    return True


def product_or_quotient(a, op, out, x, y):
    if op == "mul" and short_product(a, out, x, y):
        return
    n = out.size
    signed = op.startswith("s")
    mul = op.endswith("mul")
    kind = ("Signed" if signed else "Unsigned") + ("Mul" if mul else "Div")
    a.helpers.add((kind, n))
    a.copy(Value(n, "wX"), x)
    a.copy(Value(n, "wY"), y)
    a.emit(f"call {kind}{n}")
    a.copy(out, Value(n, "wProduct" if mul or op.endswith("rem") else "wX"))


def negate(a, val):
    a.emit(f"ld hl, {val.place}")
    for i in range(val.size):
        a.emit("ld a, 0", "sbc a, [hl]" if i else "sub [hl]", "ld [hli], a")


def signed_inputs(a, x, y):
    # Bit 0 signs the product/quotient. Bit 1 signs the remainder.
    a.emit("xor a", "ld [wSign], a")
    for value, mask in ((x, 3), (y, 1)):
        done = a.fresh()
        a.load(value, value.size - 1)
        a.emit("bit 7, a", f"jp z, {done}")
        negate(a, value)
        a.emit("ld a, [wSign]", f"xor {mask}", "ld [wSign], a")
        a.label(done)


def sign_result(a, val, bit):
    done = a.fresh()
    a.emit("ld a, [wSign]", f"bit {bit}, a", f"jp z, {done}")
    negate(a, val)
    a.label(done)


def multiply(a: Asm, n: int, signed: bool) -> None:
    """Accumulate the double-width product so checked multiply retains overflow."""
    x = Value(n * 2, "wX")
    y = Value(n, "wY")
    product = Value(n * 2, "wProduct")
    a.copy(x.part(n, n), Value(n, 0))
    a.copy(product, Value(2 * n, 0))
    a.emit(f"ld c, {n * 8}")
    a.label(".loop")
    shift_one(a, y, "srl")
    a.emit("jp nc, .skip")
    alu(a, "add", product, product, x)
    a.label(".skip")
    shift_one(a, x, "sla")
    a.emit("dec c", "jp nz, .loop")
    if signed:
        sign_result(a, product, 0)
        a.load(product, n - 1)
        a.emit("rlca", "sbc a, a", "ld b, a")
    else:
        a.emit("ld b, 0")
    for i in range(n, n * 2):
        a.load(product, i)
        a.emit("cp b", "jr nz, .overflow")
    a.emit("xor a", "jr .flag")
    a.label(".overflow")
    a.emit("ld a, 1")
    a.label(".flag")
    a.emit("ld [wOverflow], a", "ret")


def divide(a: Asm, n: int, signed: bool) -> None:
    """Restoring division. Shift dividend out of wX and quotient bits back in."""
    x, y, rem = (Value(n, label) for label in ("wX", "wY", "wProduct"))
    compare(a, "ne", y, Value(n, 0))
    a.emit("ld a, 2", "jp z, Trap")
    a.copy(rem, Value(n, 0))
    a.emit(f"ld c, {8 * n}")
    a.label(".loop")
    shift_one(a, x, "sla")
    shift_one(a, rem, "rl")
    a.emit("jp c, .subtract")
    compare(a, "ult", rem, y)
    a.emit("jp c, .skip")
    a.label(".subtract")
    alu(a, "sub", rem, rem, y)
    a.emit("ld hl, wX", "set 0, [hl]")
    a.label(".skip")
    a.emit("dec c", "jp nz, .loop")
    if signed:
        sign_result(a, x, 0)
        sign_result(a, rem, 1)
    a.emit("ret")


def emit_helpers(a: Asm) -> None:
    for kind, size in sorted(a.helpers):
        if kind == "Move":
            # Use a backwards copy when the destination follows the source.
            a.label("Move")
            a.emit(
                "ld a, l",
                "sub e",
                "ld a, h",
                "sbc a, d",
                "jp c, Copy",
                "add hl, bc",
                "push hl",
                "ld h, d",
                "ld l, e",
                "add hl, bc",
                "pop de",
            )
            a.label(".loop")
            a.emit(
                "dec de",
                "dec hl",
                "ld a, [hl]",
                "ld [de], a",
                "dec bc",
                "ld a, b",
                "or c",
                "jr nz, .loop",
                "ret",
            )
            continue
        a.label(f"{kind}{size}")
        signed = kind.startswith("Signed")
        if signed:
            signed_inputs(a, Value(size, "wX"), Value(size, "wY"))
        if kind.endswith("Mul"):
            multiply(a, size, signed)
        else:
            divide(a, size, signed)
