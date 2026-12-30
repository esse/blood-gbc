from contextlib import contextmanager
from functools import cache
from io import BytesIO
from pathlib import Path

import pytest
from libretro import Libretro, find_core
from pyboy import PyBoy

from blood_gbc.driver import build

ROOT = Path(__file__).resolve().parents[1]
STATUS, TRAP, FRAMES, DEBUG = 0xC0A0, 0xC0A1, 0xC0A2, 0xC100


@pytest.fixture(scope="session")
def rom(tmp_path_factory):
    directory = tmp_path_factory.mktemp("roms")

    @cache
    def compile_program(name):
        return build(ROOT, directory / f"{name}.gbc", "BLOOD TEST", f"{name}.main")

    return compile_program


@contextmanager
def pyboy(path, frames=160, *, battery=None):
    emu = PyBoy(
        str(path) if battery is None else BytesIO(path.read_bytes()),
        ram_file=None if battery is None else BytesIO(battery.getvalue()),
        window="null",
        sound_emulated=False,
        log_level="ERROR",
        randomize=True,
    )
    try:
        emu.set_emulation_speed(0)
        emu.tick(frames, True, False)
        assert emu.memory[STATUS] in (1, 2), (
            f"boot failed, PC={emu.register_file.PC:#x}, status={emu.memory[STATUS]}, "
            f"trap={emu.memory[TRAP]}"
        )
        yield emu
    finally:
        if battery is None:
            emu.stop(save=False)
        else:
            emu.stop(ram_file=battery)


def submit(emu, mode, data, limit=30):
    """Submit operands; only the code on the cartridge writes the result."""
    memory = emu.memory
    assert memory[DEBUG + 255] == 2
    memory[DEBUG : DEBUG + len(data)] = list(data)
    memory[DEBUG + 254] = mode
    memory[DEBUG + 255] = 1
    for _ in range(limit):
        emu.tick(1, False, False)
        if memory[DEBUG + 255] == 2 or memory[STATUS] == 255:
            return bytes(memory[DEBUG : DEBUG + 256])
    pytest.fail(f"timeout in mode {mode} with {data!r}, PC={emu.register_file.PC:#x}")


@pytest.fixture(params=["mgba", "gambatte"])
def core_path(request):
    name = request.param
    if (path := find_core(name)) is None:
        pytest.skip(f"install libretro-{name} or set {name.upper()}_CORE")
    return path


def run_controller(cart, play, core=None, *, save=None):
    """Run a joypad-only route and expose the generated controller's debug bytes."""
    if core is not None:
        with Libretro(core, cart) as other:
            if save is not None:
                other.save_ram[:] = save
            other.advance(220)
            ram = other.regions[0xC000]

            def advance(n, *keys):
                other.advance(n, *keys)
                assert ram[0xA0:0xA2] == [1, 0]
                return ram[0x100:0x113]

            play(advance)
            return bytes(other.save_ram) if save is not None else None
    battery = None if save is None else BytesIO(save)
    with pyboy(cart, frames=220, battery=battery) as e:
        held = set()

        def press(n, *keys):
            for key in held.difference(keys):
                e.button_release(key)
            for key in set(keys) - held:
                e.button_press(key)
            held.clear()
            held.update(keys)
            e.tick(n, False, False)
            assert e.memory[STATUS : TRAP + 1] == [1, 0]
            return e.memory[DEBUG : DEBUG + 19]

        play(press)
    return battery.getvalue() if battery is not None else None
