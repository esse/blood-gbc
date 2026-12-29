"""One interactive program combining Vec, recursive calls and f32 arithmetic."""

import math
import os
import re

import pytest
from conftest import DEBUG, FRAMES, STATUS, TRAP, pyboy
from libretro import Libretro


def exercise(read, advance):
    expected = [round(60 * math.cos(i * math.pi / 64)) for i in range(33)]
    assert read(32, 65) == expected
    tick = read(0, 1)[0]
    advance(128)
    assert read(0, 4) == [(tick + 128) % 256, 1, 0, 0]
    advance(4, "a")
    advance(6)
    assert read(2, 3) == [1]
    stopped = read(0, 1)[0]
    advance(5, "b")
    advance(5)
    advance(5, "right")
    advance(5)
    assert read(0, 4) == [stopped, 2, 1, 1]
    advance(3, "a")
    advance(6)
    before = read(0, 1)[0]
    advance(30)
    assert read(0, 4) == [(before - 60) % 256, 2, 0, 1]
    advance(6, "start")
    advance(12)


def test_orbits_runs_at_display_rate_and_returns_heap(rom):
    path = rom("orbits")
    assembly = path.with_suffix(".asm").read_text()
    base = int(re.search(r"DEF DynamicBase EQU \$([a-f0-9]+)", assembly)[1], 16)
    with pyboy(path, frames=440) as emu:

        def read(start, end):
            return emu.memory[DEBUG + start : DEBUG + end]

        def advance(frames, *keys):
            for name in keys:
                emu.button(name, delay=frames)
            emu.tick(frames, True, False)

        assert int.from_bytes(bytes(emu.memory[0xC0C0:0xC0C2]), "little") > base
        assert bytes(emu.memory[0x9821:0x982B]) == b"ORBIT DESK"
        frames = int.from_bytes(bytes(emu.memory[FRAMES : FRAMES + 2]), "little")
        emu.tick(360, False, False)
        assert int.from_bytes(bytes(emu.memory[FRAMES : FRAMES + 2]), "little") == frames + 360
        if os.getenv("BLOOD_GBC_SOAK") == "1":
            # Run for one entire 16-bit counter period. Each checkpoint is
            # also an integer number of orbits, so every pixel must repeat.
            emu.tick(1, True, False)
            image = emu.screen.ndarray.copy()
            tick = read(0, 1)
            bounds = emu.memory[0xC0C0:0xC0C4]
            for step in range(1, 17):
                emu.tick(4096, True, False)
                expected = (frames + 361 + step * 4096) % 65536
                assert int.from_bytes(bytes(emu.memory[FRAMES : FRAMES + 2]), "little") == expected
                assert read(0, 1) == tick
                assert emu.memory[0xC0C0:0xC0C4] == bounds
                assert (emu.screen.ndarray == image).all()
        exercise(read, advance)
        assert emu.memory[STATUS : TRAP + 1] == [2, 0]
        assert int.from_bytes(bytes(emu.memory[0xC0C0:0xC0C2]), "little") == base
        assert emu.memory[0xC0C2:0xC0C4] == [0, 0xDF]


@pytest.mark.libretro
def test_orbits_libretro(rom, core_path):
    with Libretro(core_path, rom("orbits")) as other:
        other.advance(440)
        ram = other.regions[0xC000]
        exercise(lambda start, end: ram[0x100 + start : 0x100 + end], other.advance)
        assert ram[0xA0:0xA2] == [2, 0]
