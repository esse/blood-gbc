from contextlib import contextmanager
from functools import cache
from pathlib import Path

import pytest
from libretro import find_core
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
def pyboy(path, frames=160):
    emu = PyBoy(str(path), window="null", sound_emulated=False, log_level="ERROR", randomize=True)
    try:
        emu.set_emulation_speed(0)
        emu.tick(frames, True, False)
        assert emu.memory[STATUS] in (1, 2), (
            f"boot failed, PC={emu.register_file.PC:#x}, status={emu.memory[STATUS]}, "
            f"trap={emu.memory[TRAP]}"
        )
        yield emu
    finally:
        emu.stop(save=False)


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
