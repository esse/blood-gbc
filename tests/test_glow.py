"""Input-only playthrough of all three lakes, a reset and the replay path."""

import io

import pytest
from conftest import DEBUG, STATUS, TRAP, pyboy
from libretro import Libretro

ROUTES = ["LURL", "ULDLURURURL", "URLDLULUR"]
DIRECTIONS = {"L": "left", "R": "right", "U": "up", "D": "down"}


def solve(press, state):
    assert state() == [4, 6, 0, 0, 0]
    press("up")
    assert state() == [4, 4, 0, 0, 0]  # lily blocks the next cell
    press("b")
    press("left")
    assert state() == [0, 6, 4, 0, 0]
    press("b")
    for number, route in enumerate(ROUTES):
        assert state() == [4, 6, 0, number, 0]
        for direction in route:
            press(DIRECTIONS[direction])
        assert state() == [4, 0, 7, number, 1]
        if number < 2:
            press("a")


def test_gameplay(rom):
    path = rom("glow")
    with pyboy(path) as emu:

        def press(name):
            emu.button_press(name)
            emu.tick(3, False, False)
            emu.button_release(name)
            emu.tick(40, True, False)
            assert emu.memory[TRAP] == 0

        def state():
            return emu.memory[DEBUG : DEBUG + 5]

        assert bytes(emu.memory[0x9801:0x980A]) == b"WISP LAKE"
        assert len(emu.screen.image.getcolors()) >= 20
        solve(press, state)
        final = io.BytesIO()
        emu.save_state(final)
        press("a")
        assert state() == [4, 6, 0, 0, 0]
        final.seek(0)
        emu.load_state(final)
        press("start")
        assert emu.memory[STATUS] == 2
        assert bytes(emu.memory[0x9A21:0x9A33]) == b"THANKS FOR PLAYING"


@pytest.mark.libretro
def test_gameplay_libretro(rom, core_path):
    with Libretro(core_path, rom("glow")) as other:
        other.advance(120)
        ram = other.regions[0xC000]

        def press(name):
            other.advance(3, name)
            other.advance(40)
            assert ram[0xA1] == 0

        def state():
            return ram[0x100:0x105]

        solve(press, state)
        press("a")
        assert state() == [4, 6, 0, 0, 0]
