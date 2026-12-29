"""Inspect native PPU output, APU samples, bad arguments and the crash display."""

import io

import numpy as np
from conftest import STATUS, TRAP, pyboy
from pyboy import PyBoy


def test_map_and_visible_fault_codes(rom):
    with pyboy(rom("checks.hardware")) as emu:
        assert bytes(emu.memory[0x98A3:0x98A5]) == b"XY"
        assert bytes(emu.memory[0x98C3:0x98C5]) == b"Z!"
        assert emu.memory[0x98A5] == emu.memory[0x98C2] == 0
        assert emu.memory[1, 0x98A3:0x98A5] == [0, 1]
        assert emu.memory[1, 0x98C3:0x98C5] == [2, 3]
        t_address = 0x8000 + ord("T") * 16
        original_t = emu.memory[t_address : t_address + 16]
        state = io.BytesIO()
        emu.save_state(state)
        for key in ["up", "left", "right"]:
            state.seek(0)
            emu.load_state(state)
            emu.button_press(key)
            emu.tick(14, True, False)
            emu.button_release(key)
            assert emu.memory[STATUS : TRAP + 1] == [255, 6]
            assert bytes(emu.memory[0x9906:0x990D]) == b"TRAP 06"
            assert emu.memory[0x8000:0x8010] == [0] * 16
            assert emu.memory[t_address : t_address + 16] == original_t
            assert len(emu.screen.image.getcolors()) == 2


def test_apu_pulse_noise_and_silence(rom):
    emu = PyBoy(str(rom("checks.hardware")), window="null", sound_emulated=True, log_level="ERROR")
    try:
        emu.set_emulation_speed(0)
        emu.tick(160, False, True)
        for key, channel in [("a", 0x02), ("b", 0x08)]:
            emu.button_press(key)
            emu.tick(2, False, True)
            emu.button_release(key)
            emu.tick(2, False, True)
            assert emu.memory[0xFF26] & 15 == channel
            samples = emu.sound.ndarray
            assert np.ptp(samples[:, 0]) > 0
            np.testing.assert_array_equal(samples[:, 0], samples[:, 1])
            if key == "a":
                emu.tick(15, False, True)  # Hardware length counter expires.
            else:
                emu.button_press("down")
                emu.tick(4, False, True)
                assert emu.memory[0xFF26] & 0x80 == 0
            assert not emu.sound.ndarray.any()
    finally:
        emu.stop(save=False)
