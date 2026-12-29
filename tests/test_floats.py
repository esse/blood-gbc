"""Bit-for-bit differential tests of software floating point on the SM83."""

import ctypes
import ctypes.util
import math
import os
import random
import struct
from itertools import islice

import numpy as np
import pytest
from conftest import ROOT, TRAP, pyboy, submit

from blood_gbc.driver import build


def raw(value):
    return int.from_bytes(value.tobytes(), "little")


def as_float(bits, width):
    return np.array(bits, dtype=f"<u{width // 8}").view(f"<f{width // 8}")[()]


def cases(width):
    dtype = np.float32 if width == 32 else np.float64
    info = np.finfo(dtype)
    inf = dtype(np.inf)
    nan = dtype(np.nan)
    values = [
        0,
        -0.0,
        1,
        -1,
        0.125,
        -17.5,
        3.125,
        10.1,
        127.9,
        -128.51,
        255.5,
        2**31,
        -(2**63),
        2**64,
        info.tiny,
        info.smallest_subnormal,
        info.max,
        inf,
        -inf,
        nan,
    ]
    for i, x in enumerate(values):
        for y in (values[(i + 1) % len(values)], -3, 0.0, -0.0, inf, x):
            yield raw(dtype(x)), raw(dtype(y))
    for x, y in (
        (1, info.eps / 2),
        (1 + info.eps, info.eps / 2),
        (info.max, -info.max),
        (info.tiny, -info.smallest_subnormal),
        (info.smallest_subnormal, 2),
        (3 * info.smallest_subnormal, 2),
        (info.max, info.tiny),
        (info.max, 1.75),
        (info.tiny, 3),
        (info.max, 2),
        (info.tiny, info.max),
    ):
        yield raw(dtype(x)), raw(dtype(y))
    rng = random.Random(349 + width)
    for _ in range(int(os.environ.get("BLOOD_GBC_FLOAT_SAMPLES", "100"))):
        yield rng.getrandbits(64), rng.getrandbits(64)


def saturate(x, bits, signed):
    if math.isnan(x):
        return 0
    limit = 1 << (bits - signed)
    if x == np.inf:
        return limit - 1
    if x == -np.inf:
        return -limit if signed else 0
    return min(limit - 1, max(-limit if signed else 0, int(x)))


def check_fp(emu, a, b, width):
    mask = (1 << width) - 1
    x, y = as_float(a & mask, width), as_float(b & mask, width)
    dtype, other = (np.float32, np.float64) if width == 32 else (np.float64, np.float32)
    result = submit(emu, width, struct.pack("<QQ", a, b), limit=200)
    assert emu.memory[TRAP] == 0
    with np.errstate(all="ignore"):
        values = {
            "add": x + y,
            "sub": x - y,
            "mul": x * y,
            "div": x / y,
            "rem": np.fmod(x, y),
            "neg": -x,
            "abs": abs(x),
            "convert": other(x),
            "to_u64": saturate(x, 64, False),
            "to_i64": saturate(x, 64, True) % 2**64,
            "from_u64": dtype(np.uint64(a)),
            "from_i64": dtype(np.int64(a - 2**64 if a >> 63 else a)),
        }

        def compare(op, expected, actual):
            key = (op, width, hex(a), hex(b), x, y)
            if isinstance(expected, int):
                assert actual == expected, key
            elif np.isnan(expected):
                assert np.isnan(as_float(actual, expected.itemsize * 8)), key
            else:
                assert actual == raw(expected), (key, hex(actual), hex(raw(expected)))

        for (op, expected), actual in zip(
            values.items(), struct.unpack_from("<12Q", result, 16), strict=True
        ):
            compare(op, expected, actual)
        assert result[112:114] == bytes([saturate(x, 8, False), saturate(x, 8, True) % 256])
        assert result[114:120] == bytes(map(int, (x < y, x <= y, x > y, x >= y, x == y, x != y)))
        truncated = np.trunc(x)
        delta = x - truncated
        rounded = truncated
        if abs(delta) >= 0.5:
            rounded += np.copysign(dtype(1), x)
        unary = [np.floor(x), np.ceil(x), np.trunc(x), np.sqrt(x), rounded]
        for i, value in enumerate(unary):
            compare(f"unary {i}", value, struct.unpack_from("<Q", result, 128 + i * 8)[0])
        assert result[168] == np.isnan(x)
        compare(
            "constants", x * dtype(1.6) - dtype(0.125), int.from_bytes(result[120:128], "little")
        )


@pytest.mark.parametrize("width", [32, 64])
def test_software_float(rom, width):
    with pyboy(rom("checks.floats")) as emu:
        for a, b in cases(width):
            check_fp(emu, a, b, width)


@pytest.mark.libretro
def test_float_libretro(rom, core_path):
    from libretro import Libretro

    path = rom("checks.floats")
    with pyboy(path) as emu, Libretro(core_path, path) as other:
        other.advance(160)
        for width in (32, 64):
            for x, y in (
                (-3.5, 0.125),
                (13.625, 7.875),
                (0.0, -0.0),
                (1e-38, 2.5),
                (np.inf, np.nan),
            ):
                dtype = np.float32 if width == 32 else np.float64
                data = struct.pack("<QQ", raw(dtype(x)), raw(dtype(y)))
                expected = submit(emu, width, data, limit=200)
                assert emu.memory[TRAP] == 0
                assert other.submit(width, data) == expected


def half_cases():
    # Every class boundary, both sides of a halfway value, and signed zeros.
    for a in (0, 0x8000, 1, 0x3FF, 0x400, 0x3C00, 0x7BFF, 0x7C00, 0xFC00, 0xFE00):
        for b in (0, 0x8000, 0x4000, 0x3C01, 0x7C00, 0x7E00, a):
            yield a, b
    for value in (1 + 2**-11, 1 + 3 * 2**-11, 2**-25, -(2**-25), 65520):
        for delta in (-1, 0, 1):
            yield raw(np.float32(value)) + delta, raw(np.float64(value)) + delta
    if os.getenv("BLOOD_GBC_ALL_HALVES") == "1":
        # Sweep every binary16 encoding in each operand, pairing complementary
        # encodings. Also exercise the narrowing paths in the same submission.
        for i in range(65536):
            x, y = as_float(i, 16), as_float(65535 - i, 16)
            a = (raw(np.float32(x)) & ~65535) | i
            b = (raw(np.float64(y)) & ~65535) | (65535 - i)
            yield a, b
    rng = random.Random(1603)
    for _ in range(int(os.environ.get("BLOOD_GBC_FLOAT_SAMPLES", "100"))):
        yield rng.getrandbits(64), rng.getrandbits(64)


def test_half_precision(rom):
    with pyboy(rom("checks.precision")) as emu, np.errstate(all="ignore"):
        for a, b in half_cases():
            x, y = as_float(a & 65535, 16), as_float(b & 65535, 16)
            values = (
                x + y,
                x - y,
                x * y,
                x / y,
                np.float32(x),
                np.float16(as_float(a & 0xFFFFFFFF, 32)),
                np.float16(as_float(b, 64)),
            )
            data = submit(emu, 16, struct.pack("<QQQ", a, b, 0))
            assert emu.memory[TRAP] == 0
            for i, (expected, actual) in enumerate(
                zip(values, struct.unpack_from("<7Q", data, 24), strict=True)
            ):
                if np.isnan(expected):
                    assert np.isnan(as_float(actual, 8 * expected.itemsize))
                else:
                    assert actual == raw(expected), (
                        i,
                        hex(a),
                        hex(b),
                        hex(raw(expected)),
                        hex(actual),
                    )
            assert data[80:82] == bytes([int(x < y), int(x == y)])


def fma_cases(dtype):
    info = np.finfo(dtype)
    eps = info.eps
    for x, y, z in (
        (1 + eps, 1 - eps, -1),
        (1 + eps, 1 + eps, -(1 + 2 * eps)),
        (info.max, 2, -info.max),
        (info.max, 2, info.max),
        (info.tiny, eps / 2, info.smallest_subnormal),
        (info.tiny, eps, -info.smallest_subnormal),
        (info.tiny, 0.5, -info.tiny),
        (info.max, eps, -info.max),
        (info.max, 1, -info.max),
        (-1, 0.5, 0.5),
        (1, 1, eps / 2),
        (1 + eps, 1, eps / 2),
        (0, -0.0, -0.0),
        (-0.0, 1, 0),
        (0, -1, 13),
        (-1, 2, 0),
        (0, np.inf, 1),
        (np.inf, 3, -np.inf),
        (np.inf, -np.inf, -np.inf),
        (3, 5, np.inf),
        (np.nan, 1, 2),
        (1, 2, np.nan),
    ):
        yield tuple(raw(dtype(value)) for value in (x, y, z))
    width = info.bits
    rng = random.Random(493 + width)
    for n in range(int(os.environ.get("BLOOD_GBC_FLOAT_SAMPLES", "100"))):
        a, b, c = (rng.getrandbits(width) for _ in range(3))
        if n % 3 == 0:
            # Close cancellation exposes low product bits lost by an unfused implementation.
            c = raw(-(as_float(a, width) * as_float(b, width)))
        yield a, b, c


@pytest.mark.parametrize("width", [32, 64])
def test_fused_multiply_add(rom, width):
    libm = ctypes.CDLL(ctypes.util.find_library("m"))
    host, scalar, dtype = (
        (libm.fmaf, ctypes.c_float, np.float32)
        if width == 32
        else (libm.fma, ctypes.c_double, np.float64)
    )
    host.argtypes = [scalar] * 3
    host.restype = scalar
    with pyboy(rom("checks.precision")) as emu, np.errstate(all="ignore"):
        for bits in fma_cases(dtype):
            expected = dtype(host(*(as_float(value, width) for value in bits)))
            data = submit(emu, width, struct.pack("<QQQ", *bits))
            assert emu.memory[TRAP] == 0
            actual = int.from_bytes(data[24:32], "little")
            if np.isnan(expected):
                assert np.isnan(as_float(actual, width))
            else:
                assert actual == raw(expected), (
                    width,
                    tuple(map(hex, bits)),
                    hex(raw(expected)),
                    hex(actual),
                )


@pytest.mark.libretro
def test_precision_libretro(rom, core_path):
    from libretro import Libretro

    path = rom("checks.precision")
    with pyboy(path) as emu, Libretro(core_path, path) as other:
        other.advance(160)
        for width, operands in (
            (16, [(0x3C00, 0xBC01, 0), (0x03FF, 1, 0), (0x7BFF, 0xFC00, 0)]),
            (32, fma_cases(np.float32)),
            (64, fma_cases(np.float64)),
        ):
            for bits in islice(operands, 12):
                data = struct.pack("<QQQ", *bits)
                expected = submit(emu, width, data)
                assert emu.memory[TRAP] == 0
                assert other.submit(width, data) == expected


def test_blood_trigonometry_and_extrema(tmp_path):
    """Run Blood's library implementations, including a packed pair return."""
    path = build(ROOT, tmp_path / "angles.gbc", "ANGLES", "checks.angles.main", banked=True)
    values = [
        (0.0, 1.0),
        (-0.0, -0.0),
        (-0.0, 0.0),
        (0.0, -0.0),
        (1.0, 0.5),
        (-1.0, 3.0),
        (math.pi / 2, -math.pi),
        (2**32, 1.0),
        (1e-39, -0.0),
        (1e24, -17.0),
        (np.finfo(np.float32).max, 4),
        (math.inf, 9.0),
        (-math.inf, -1.0),
        (4.0, math.nan),
        (math.nan, 0.0),
    ]
    rng = random.Random(273)
    values.extend(
        (as_float(rng.getrandbits(32), 32), as_float(rng.getrandbits(32), 32)) for _ in range(24)
    )
    with pyboy(path) as emu, np.errstate(all="ignore"):
        for a, b in values:
            x, y = np.float32(a), np.float32(b)
            data = submit(emu, 1, struct.pack("<QQ", raw(x), raw(y)), limit=160)
            assert emu.memory[TRAP] == 0
            results = struct.unpack_from("<8Q", data, 16)
            # Host math uses doubles, rounded to binary32 for comparison.
            sine = math.sin(x) if np.isfinite(x) else math.nan
            cosine = math.cos(x) if np.isfinite(x) else math.nan
            low, high = np.fmin(x, y), np.fmax(x, y)
            if x == 0 and y == 0:
                low = as_float(raw(x) | raw(y), 32)
                high = as_float(raw(x) & raw(y), 32)
            propagate = np.isnan(x) or np.isnan(y)
            expected = (
                sine,
                cosine,
                math.atan2(y, x),
                low,
                high,
                math.nan if propagate else low,
                math.nan if propagate else high,
                np.copysign(x, y),
            )
            for i, (want, bits) in enumerate(zip(expected, results, strict=True)):
                if np.isnan(want):
                    assert np.isnan(as_float(bits, 32))
                else:
                    reference = raw(np.float32(want))
                    assert bits == reference, (i, x, y, hex(bits), hex(reference))
            assert data[80] == np.isfinite(x)
