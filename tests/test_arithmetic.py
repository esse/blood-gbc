"""Exercise the actual SM83 arithmetic with runtime inputs, including sign changes."""

import io
import os
import random
import struct

import pytest
from conftest import DEBUG, STATUS, TRAP, pyboy, submit


def arithmetic_oracle(x, y, bits):
    mask = (1 << bits) - 1
    a = x - (1 << bits) if x >> (bits - 1) else x
    b = y - (1 << bits) if y >> (bits - 1) else y
    quotient = (abs(a) // abs(b)) * (-1 if (a < 0) != (b < 0) else 1)
    count = y & (bits - 1)
    expected = [x + y, x - y, x * y, x // y, x % y]
    if bits == 8:
        expected += [
            x & y,
            x | y,
            x ^ y,
            x << count,
            x >> count,
            x < y,
            x >= y,
            a < b,
            a >> count,
            quotient,
            a - b * quotient,
        ]
    else:
        expected += [x << count, x >> count, x <= y, quotient, a - b * quotient, a >> count, a > b]
    return tuple(value & mask for value in expected)


def vectors(bits):
    rng = random.Random(42 + bits)
    mid = 1 << (bits - 1)
    limit = 2 * mid
    if bits == 8 and os.getenv("BLOOD_GBC_EXHAUSTIVE") == "1":
        # Both signed and unsigned division must be defined for this program.
        for x in range(limit):
            for y in range(1, limit):
                if (x, y) != (mid, limit - 1):
                    yield x, y
        return
    edges = [0, 1, 2, 3, 7, mid - 1, mid, mid + 1, limit - 2, limit - 1]
    samples = int(os.getenv("BLOOD_GBC_SAMPLES", "64"))
    for x in edges:
        for y in edges[1:]:
            if (x, y) != (mid, limit - 1):  # signed MIN / -1 traps even in wrapping mode
                yield x, y
    for _ in range(samples):
        x, y = rng.randrange(limit), rng.randrange(1, limit)
        if (x, y) != (mid, limit - 1):
            yield x, y


@pytest.mark.parametrize("bits", [8, 16, 32, 64])
def test_arithmetic(rom, bits):
    with pyboy(rom("checks.wide" if bits > 16 else "checks")) as emu:
        for x, y in vectors(bits):
            if bits <= 16:
                data = [x & 255, y & 255, x >> 8, y >> 8]
                result = submit(emu, bits // 8 - 1, data)
                actual = (
                    struct.unpack_from("<16B", result, 16)
                    if bits == 8
                    else struct.unpack_from("<12H", result, 32)
                )
            else:
                result = submit(emu, bits, struct.pack("<QQ", x, y))
                actual = struct.unpack_from("<12Q", result, 16)
            assert emu.memory[TRAP] == 0, (bits, x, y)
            assert actual == arithmetic_oracle(x, y, bits), (bits, x, y)
        emu.memory[DEBUG + 255] = 3
        emu.tick(5, False, False)
        assert emu.memory[STATUS] == 2


def test_parallel_phis_control_flow_and_array(rom):
    with pyboy(rom("checks")) as emu:
        for n in range(32):
            result = submit(emu, 2, [n, 0])
            assert emu.memory[TRAP] == 0
            assert list(result[64:67]) == [1, 2, 3, 1, 2][n % 3 : n % 3 + 3]
            x = (n + 2) & 31
            assert list(result[67:69]) == [x, x ^ 7]
            array = [9, 8, 7, 6, 5]
            array[n % 5] = 77
            assert list(result[69:74]) == array
            assert result[74] == {0: 10, 2: 20, 3: 30}.get(n, 40)


def test_checked_arithmetic_and_traps(rom):
    with pyboy(rom("checks")) as emu:
        for mode, x, y, value in [
            (3, 254, 1, 255),
            (4, 1, 1, 0),
            (5, 15, 17, 255),
            (6, 7, 2, 3),
            (7, 126, 1, 127),
            (8, 129, 1, 128),
            (9, 240, 8, 128),
            (9, 248, 250, 48),
            (10, 128, 1, 128),
            (11, 3, 0, 40),
            (12, 1, 7, 128),
            (13, 9, 9, 9),
        ]:
            result = submit(emu, mode, [x, y])
            assert emu.memory[TRAP] == 0, (mode, x, y)
            assert result[75] == value, (mode, x, y)
        state = io.BytesIO()
        emu.save_state(state)
        for mode, x, y, trap in [
            (3, 255, 1, 1),
            (4, 0, 1, 1),
            (5, 16, 16, 1),
            (6, 1, 0, 2),
            (7, 127, 1, 1),
            (7, 128, 255, 1),
            (8, 128, 1, 1),
            (8, 127, 255, 1),
            (9, 128, 255, 1),
            (9, 127, 2, 1),
            (9, 129, 2, 1),
            (10, 128, 255, 1),
            (11, 4, 0, 3),
            (12, 1, 8, 5),
            (13, 9, 8, 4),
        ]:
            state.seek(0)
            emu.load_state(state)
            submit(emu, mode, [x, y])
            assert emu.memory[STATUS : TRAP + 1] == [255, trap], (mode, x, y)


def test_struct_padding_generic_tuple_option_and_slices(rom):
    with pyboy(rom("checks.data")) as emu:
        assert emu.memory[STATUS] == 2
        # The checksum helper sees a whole slice, an empty slice and "RI".
        assert emu.memory[DEBUG : DEBUG + 11] == [7, 7, 6, 2, 33, 128, 7, 6, 152, 0, 191]


def bit_oracle(x, y, bits):
    mid = 1 << (bits - 1)
    mask = 2 * mid - 1
    a, b = ((v ^ mid) - mid for v in (x, y))
    shift = y % bits
    values = [
        (x << shift) | (x >> (bits - shift)),
        (x >> shift) | (x << (bits - shift)),
        bits - x.bit_length(),
        (x & -x).bit_length() - 1 if x else bits,
        x.bit_count(),
        int(f"{x:0{bits}b}"[::-1], 2),
        min(x + y, mask),
        max(-mid, min(a + b, mid - 1)),
    ]
    if bits == 8:
        values += [min(x * y, mask), max(-mid, min(a * b, mid - 1))]
    values.append(max(0, x - y))
    return tuple(value & mask for value in values)


def test_rotations_bit_counts_reverse_and_saturation(rom):
    with pyboy(rom("checks.bits")) as emu:
        for x in range(256):
            for y in (0, 1, 7, 8, 63, 128, 255, x):
                result = submit(emu, 8, [x, y])
                assert emu.memory[TRAP] == 0
                assert tuple(result[16:27]) == bit_oracle(x, y, 8), (x, y)
        rng = random.Random(64)
        values = [0, (1 << 64) - 1, (1 << 63) - 1, 1 << 63]
        values.extend(1 << i for i in range(64))
        values.extend(rng.getrandbits(64) for _ in range(64))
        for x in values:
            for y in (0, 1, 63, 64, rng.getrandbits(64)):
                result = submit(emu, 64, struct.pack("<QQ", x, y))
                assert emu.memory[TRAP] == 0
                assert struct.unpack_from("<9Q", result, 16) == bit_oracle(x, y, 64), (x, y)
