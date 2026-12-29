"""Call cycles, addressable recursive locals and dynamic WRAM bounds."""

import io
import os
import random

import pytest
from conftest import ROOT, STATUS, TRAP, pyboy, submit

from blood_gbc.driver import build


@pytest.fixture(scope="module", params=[False, True], ids=["plain", "mbc5"])
def recursive_rom(request, tmp_path_factory):
    path = tmp_path_factory.mktemp("recursion") / "recursion.gbc"
    return build(ROOT, path, "RECURSION", "checks.recursion.main", banked=request.param)


def test_recursive_calls_and_mutable_ancestors(recursive_rom):
    with pyboy(recursive_rom) as emu:
        a, b = 0, 1
        for n in range(14):
            result = submit(emu, 0, [n], limit=300)
            assert emu.memory[TRAP] == 0
            assert int.from_bytes(result[1:3], "little") == a
            assert result[3:5] == bytes([1 - n % 2, 100 + n])
            assert int.from_bytes(result[5:7], "little") == n * (n + 1)
            assert emu.memory[0xC0C2:0xC0C4] == [0, 0xDF]
            a, b = b, a + b
        assert submit(emu, 2, [4], limit=100)[1] == 1
        assert submit(emu, 1, [24], limit=100)[1] == 24


def test_dynamic_stack_guards(recursive_rom):
    with pyboy(recursive_rom) as emu:
        state = io.BytesIO()
        emu.save_state(state)
        for mode, depth in [(1, 200), (2, 20)]:
            state.seek(0)
            emu.load_state(state)
            submit(emu, mode, [depth], limit=160)
            assert emu.memory[STATUS : TRAP + 1] == [255, 8]
            assert bytes(emu.memory[0x9906:0x990D]) == b"TRAP 08"


def test_heap_grow_clone_nested_drops_and_reuse(rom):
    with pyboy(rom("checks.heap")) as emu:
        baseline = emu.memory[0xC0C0:0xC0C4]
        assert baseline[0] % 16 == 0
        for n in [0, 1, 2, 4, 8, 9, 64, 127, 255, 7] * 2:
            result = submit(emu, 0, [n], limit=350)
            assert emu.memory[TRAP] == 0
            assert int.from_bytes(result[1:3], "little") == 500 + n * (n + 1) // 2
            assert result[3:6] == bytes([n, 9, n or 9])
            assert emu.memory[0xC0C0:0xC0C4] == baseline
        for n in (0, 1, 5, 11, 40, 9):
            result = submit(emu, 1, [n], limit=350)
            assert emu.memory[TRAP] == 0
            assert int.from_bytes(result[1:3], "little") == 1024 * n + n * (n - 1) // 2
            assert emu.memory[0xC0C0:0xC0C4] == baseline
        for n in (1, 4, 10):
            result = submit(emu, 2, [n], limit=350)
            assert emu.memory[TRAP] == 0
            assert int.from_bytes(result[1:3], "little") == 1 + n * (n + 1) // 2
            assert emu.memory[0xC0C0:0xC0C4] == baseline
        assert submit(emu, 3, [5], limit=80)[1] == 0
        assert emu.memory[0xC0C0:0xC0C4] == baseline


def test_heap_exhaustion_and_wide_requests(rom):
    with pyboy(rom("checks.heap")) as emu:
        state = io.BytesIO()
        emu.save_state(state)
        for mode, count in [(3, 32), (3, 128), (4, 1), (5, 30)]:
            state.seek(0)
            emu.load_state(state)
            submit(emu, mode, [count], limit=350)
            assert emu.memory[STATUS : TRAP + 1] == [255, 7]
            assert bytes(emu.memory[0x9906:0x990D]) == b"TRAP 07"


def test_recursive_enums_and_nested_vectors(rom):
    with pyboy(rom("checks.owned")) as emu:
        baseline = emu.memory[0xC0C0:0xC0C4]
        for n in (0, 1, 4, 5, 6, 3, 0, 6):
            length = 5 * n
            result = submit(emu, 0, [length], limit=300)
            assert emu.memory[TRAP] == 0
            assert int.from_bytes(result[1:3], "little") == length * (length + 1) // 2
            assert emu.memory[0xC0C0:0xC0C4] == baseline
            assert submit(emu, 1, [n], limit=600)[1] == 2**n
            assert emu.memory[TRAP] == 0
            assert emu.memory[0xC0C0:0xC0C4] == baseline
            result = submit(emu, 2, [n + 1], limit=200)
            assert result[1:4] == bytes([100, 0, n])
            assert emu.memory[TRAP] == 0
            assert emu.memory[0xC0C0:0xC0C4] == baseline


def test_inline_and_owned_strings(tmp_path):
    path = build(ROOT, tmp_path / "strings.gbc", "STRINGS", "checks.strings.main", banked=True)
    with pyboy(path) as emu:
        baseline = emu.memory[0xC0C0:0xC0C4]
        for n in (0, 1, 3, 4, 5, 12, 24, 32, 14, 2):
            result = submit(emu, 0, [n], limit=400)
            assert emu.memory[TRAP] == 0
            value = b"start-" + b"hello" * n
            assert result[16:26] == bytes(
                [1, 0, len(value) + 1, len(value), (value + b".")[6], 46, value[-1], 107, 0, 97]
            )
            assert emu.memory[0xC0C0:0xC0C4] == baseline
        for n in (0, 9, 10, 222, 65535, 2**32 - 1, 2**63, 2**64 - 1):
            result = submit(emu, 1, n.to_bytes(8, "little"), limit=300)
            assert emu.memory[TRAP] == 0
            assert bytes(emu.memory[0x9800 : 0x9800 + result[16]]) == f"Score: {n}".encode()
            assert emu.memory[0xC0C0:0xC0C4] == baseline


@pytest.mark.libretro
@pytest.mark.parametrize(
    "program,inputs",
    [
        ("checks.heap", [(0, 125), (1, 23), (2, 8)]),
        ("checks.owned", [(0, 16), (1, 4), (2, 5)]),
        ("checks.recursion", [(0, 10), (1, 24), (2, 4)]),
    ],
)
def test_dynamic_memory_libretro(rom, core_path, program, inputs):
    from libretro import Libretro

    path = rom(program)
    with pyboy(path) as emu, Libretro(core_path, path) as other:
        other.advance(160)
        ram = other.regions[0xC000]
        baseline = ram[0xC0:0xC4]
        for mode, value in inputs:
            expected = submit(emu, mode, [value], limit=400)
            assert emu.memory[TRAP] == 0
            assert other.submit(mode, bytes([value])) == expected
            assert ram[0xC0:0xC4] == baseline


@pytest.fixture(scope="module")
def allocator(tmp_path_factory):
    path = tmp_path_factory.mktemp("allocator") / "raw.gbc"
    return build(ROOT / "tests/fixtures/allocator", path, "ALLOCATOR", from_ir=True)


def allocator_trace(request, read, write):
    """Compare every first-fit decision to a host model, including cross-bank payloads."""
    rng = random.Random(230029)

    def top():
        return int.from_bytes(read(0xC0C0, 2), "little")

    base = top()
    live = {}
    crossed = False
    steps = 4096 if os.getenv("BLOOD_GBC_SOAK") == "1" else 384
    for step in range(steps):
        count, size = rng.randint(1, 63), rng.randint(1, 11)
        length = count * size
        span = (16 + length + 8 + 15) & ~15
        expected = base + 16
        for address in sorted(live):
            if expected + span <= address:
                break
            expected = address + live[address][0]
        if live and (expected + span - 16 > 0xDF00 or rng.random() < 0.405):
            address = rng.choice(list(live))
            request(2, address.to_bytes(2, "little"))
            del live[address]
        else:
            data = (
                request(1, bytes([count, size]))
                if step % 2 == 0
                else request(0, length.to_bytes(2, "little"))
            )
            address = int.from_bytes(data[2:4], "little")
            assert address == expected and address % 16 == 0
            assert read(address, length + 8) == bytes(length + 8)
            tag = rng.randbytes(length)
            write(address, tag)
            live[address] = (span, tag)
            crossed |= address < 0xD000 < address + length
        assert read(TRAP, 1) == bytes(1)
        assert top() == max((p - 16 + span for p, (span, _) in live.items()), default=base)
        for ptr, (_, tag) in live.items():
            assert read(ptr, len(tag) + 8) == tag + bytes(8)
    for ptr in live:
        request(2, ptr.to_bytes(2, "little"))
    assert top() == base
    assert crossed


def test_allocator_fragmentation_and_guards(allocator):
    with pyboy(allocator) as emu:

        def write(address, data):
            emu.memory[address : address + len(data)] = list(data)

        allocator_trace(
            lambda mode, data: submit(emu, mode, data),
            lambda address, size: bytes(emu.memory[address : address + size]),
            write,
        )


@pytest.mark.libretro
def test_allocator_libretro(allocator, core_path):
    from libretro import Libretro

    with Libretro(core_path, allocator) as other:
        other.advance(160)
        allocator_trace(other.submit, other.read_wram, other.write_wram)


def test_allocator_invalid_requests(allocator):
    with pyboy(allocator) as emu:
        submit(emu, 2, [0, 0])  # free(NULL)
        ptr = submit(emu, 0, [64, 0])[2:4]
        submit(emu, 0, [1, 0])  # live end sentinel after a free
        snapshot = io.BytesIO()
        emu.save_state(snapshot)
        for mode, value, trap in [
            (2, ptr, 9),
            (2, [0, 192], 9),
            (1, [255, 255], 7),
            (0, [255, 255], 7),
        ]:
            snapshot.seek(0)
            emu.load_state(snapshot)
            submit(emu, 2, ptr)
            assert emu.memory[TRAP] == 0
            submit(emu, mode, value)
            assert emu.memory[STATUS : TRAP + 1] == [255, trap]


def test_editable_byte_buffers(tmp_path):
    path = build(ROOT, tmp_path / "vecbuf.gbc", "VECBUF", "checks.vecbuf.main", banked=True)
    with pyboy(path) as emu:
        baseline = emu.memory[0xC0C0:0xC0C4]
        for n in (0, 1, 2, 4, 17, 25, 68, 128, 255, 13, 0):
            expected = bytearray([9] + [7] * n) + b"boat\x34\x12"
            removed = expected.pop(2)
            result = submit(emu, 0, [n], limit=1200)
            assert emu.memory[TRAP] == 0
            assert result[1:6] == bytes(
                [removed, expected[0], len(expected) % 256, expected[-1], expected[1]]
            )
            assert result[6:11] == b"\x01XYZ\x01"
            assert emu.memory[0xC0C0:0xC0C4] == baseline


def test_specialized_vec_sort(tmp_path):
    path = build(ROOT, tmp_path / "sort.gbc", "SORT", "checks.sort.main", banked=True)
    with pyboy(path) as emu:
        baseline = emu.memory[0xC0C0:0xC0C4]
        for n in (0, 1, 13, 32, 33, 75, 257):
            expected = bytes(sorted((i * 97 + 11) % 256 for i in range(n)))
            result = submit(emu, 0, n.to_bytes(2, "little"), limit=12000)
            assert emu.memory[TRAP] == 0
            assert result[8 : 8 + min(n, 240)] == expected[:240]
            h = 0
            for value in expected:
                h = (h * 31 + value) & 0xFFFF
            assert int.from_bytes(result[2:4], "little") == h
            assert emu.memory[0xC0C0:0xC0C4] == baseline
