import numpy as np
import pytest
from conftest import DEBUG, FRAMES, STATUS, TRAP, pyboy
from libretro import Libretro

BUTTONS = ("right", "left", "up", "down", "a", "b", "select", "start")
SEQUENCE = [(), ("a",), ("b",), ("left", "b", "a"), (), ("start",)]


def test_hello(rom):
    with pyboy(rom("hello")) as emu:
        assert emu.memory[STATUS] == 2
        assert bytes(emu.memory[0x98E3:0x98F0]) == b"HELLO, BLOOD!"
        assert bytes(emu.memory[0x9923:0x9931]) == b"GAME BOY COLOR"
        pixels, counts = np.unique(
            emu.screen.ndarray[:, :, :3].reshape(-1, 3), axis=0, return_counts=True
        )
        assert pixels.tolist() == [[24, 0, 72], [248, 248, 248]]
        assert counts.tolist() == [22687, 353]


def test_buttons_and_presentation_cadence(rom):
    with pyboy(rom("checks.video")) as emu:
        counter = int.from_bytes(bytes(emu.memory[FRAMES : FRAMES + 2]), "little")
        emu.tick(360, True, False)
        current = int.from_bytes(bytes(emu.memory[FRAMES : FRAMES + 2]), "little")
        assert current - counter == 360
        for bit, name in enumerate(BUTTONS):
            emu.button_press(name)
            emu.tick(6, True, False)
            assert emu.memory[DEBUG] == 1 << bit
            emu.button_release(name)
            emu.tick(6, True, False)
            if name != "start":
                assert emu.memory[DEBUG] == 0
        assert emu.memory[STATUS] == 2
        assert bytes(emu.memory[0x9800:0x9804]) == b"DONE"


def check_pixels(emu, buttons):
    pixels = emu.screen.ndarray
    x = 0 if "b" in buttons else 8
    color = [248, 248, 248] if "b" in buttons else [248, 0, 0]
    assert np.all(pixels[8:16, x : x + 8, :3] == color)
    assert np.all(pixels[8:16, x + 8 : x + 16, :3] == [0, 248, 0])
    if "b" in buttons:
        assert np.all(pixels[8:16, 24:32, :3] == [0, 248, 0])
    assert np.all(pixels[24:32, 40:48, :3] == [0, 0, 0 if "a" in buttons else 248])
    assert emu.memory[0xFE00:0xFE04] == [0 if "a" in buttons else 40, 48, 1, 0]
    assert emu.memory[TRAP] == 0


def replay(emu):
    prev = ()
    for buttons in SEQUENCE:
        for key in prev:
            emu.button_release(key)
        for key in buttons:
            emu.button_press(key)
        emu.tick(6, True, False)
        expected = sum(1 << BUTTONS.index(btn) for btn in buttons)
        assert emu.memory[DEBUG] == expected
        check_pixels(emu, buttons)
        yield buttons
        prev = buttons


def test_color_banks_scroll_oam_and_input(rom):
    with pyboy(rom("checks.video")) as emu:
        assert list(replay(emu)) == SEQUENCE


@pytest.mark.libretro
def test_libretro_framebuffer_parity(rom, core_path):
    path = rom("checks.video")
    with pyboy(path) as emu, Libretro(core_path, path) as other:
        other.advance(160)
        for buttons in replay(emu):
            other.advance(6, *buttons)
            assert other.regions[0xC000][0x100] == emu.memory[DEBUG]
            assert other.regions[0xC000][:4] == emu.memory[0xFE00:0xFE04]
            if 0xFE00 in other.regions:  # mGBA exposes OAM in addition to WRAM.
                assert other.regions[0xFE00][:4] == emu.memory[0xFE00:0xFE04]
            np.testing.assert_array_equal(other.rgb, emu.screen.ndarray[:, :, :3])
