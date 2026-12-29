"""Header, battery, call bank selection and restoration with actual CPU execution."""

import re
from io import BytesIO

import pytest
from conftest import DEBUG, ROOT, STATUS, pyboy
from libretro import Libretro
from pyboy import PyBoy

from blood_gbc import CompileError
from blood_gbc.driver import assemble, build, new_project, validate_rom


def test_header_and_checksums(rom):
    path = rom("hello")
    data = path.read_bytes()
    assert len(data) == 32768
    assert data[0x100:0x104] == bytes.fromhex("00 C3 50 01")
    assert data[0x134:0x13E] == b"BLOOD TEST"
    assert data[0x143] == 0xC0
    assert data[0x147:0x14A] == bytes(3)
    checksum = 0
    for byte in data[0x134:0x14D]:
        checksum = (checksum - byte - 1) % 256
    assert data[0x14D] == checksum
    assert (
        int.from_bytes(data[0x14E:0x150], "big") == (sum(data[:0x14E]) + sum(data[0x150:])) % 65536
    )
    for offset in (0x100, 0x134, 0x143, 0x147, 0x148, 0x149, 0x14D, 0x150, 0x7FFF):
        corrupt = bytearray(data)
        corrupt[offset] ^= 1
        with pytest.raises(CompileError):
            validate_rom(corrupt)
    # A byte swap preserves the global checksum and sits outside the header sum.
    corrupt = bytearray(data)
    corrupt[0x104], corrupt[0x105] = corrupt[0x105], corrupt[0x104]
    with pytest.raises(CompileError, match="logo"):
        validate_rom(corrupt)


@pytest.fixture(scope="module")
def counter_rom(tmp_path_factory):
    path = tmp_path_factory.mktemp("counter") / "counter.gbc"
    return build(ROOT / "examples/counter", path, "COUNTER", banked=True)


def boot_counter(path, previous, count):
    save = BytesIO()
    emu = PyBoy(
        BytesIO(path.read_bytes()),
        ram_file=BytesIO(previous),
        window="null",
        sound_emulated=False,
        log_level="ERROR",
        randomize=True,
    )
    try:
        emu.set_emulation_speed(0)
        emu.tick(160, True, False)
        assert emu.memory[STATUS] == 2
        assert emu.memory[DEBUG] == count
        assert bytes(emu.memory[0x992B:0x992E]) == f"{count:03}".encode()
    finally:
        emu.stop(ram_file=save)
    assert len(save.getvalue()) == 32768
    assert list(save.getvalue()[0x1FFF::8192]) == [0xBC, 1, count, 255 ^ count]
    return save.getvalue()


def test_save_across_three_cold_boots(counter_rom):
    data = counter_rom.read_bytes()
    assert data[0x147] == 0x1B and data[0x149] == 3
    save = bytes([0xFF]) * 32768
    for count in (1, 2, 3):
        save = boot_counter(counter_rom, save, count)
    # A missing complementary byte makes the record invalid on cold boot.
    boot_counter(counter_rom, save[:-1] + b"\0", 1)


@pytest.mark.libretro
def test_battery_interoperability(counter_rom, core_path):
    # Preserve data outside the four counter fields through a complete round trip.
    initial = bytes(range(256)) * 128
    saved = boot_counter(counter_rom, initial, 1)
    with Libretro(core_path, counter_rom) as other:
        assert len(other.save_ram) == len(saved)
        other.save_ram[:] = saved
        other.advance(150)
        assert other.regions[0xC000][0x100] == 2
        saved = bytes(other.save_ram)
    assert list(saved[0x1FFF::8192]) == [0xBC, 1, 2, 253]
    final = boot_counter(counter_rom, saved, 3)
    expected = bytearray(initial)
    expected[0x1FFF::8192] = bytes([0xBC, 1, 3, 252])
    assert final == expected


@pytest.fixture(scope="module")
def automatic_rom(tmp_path_factory):
    # Force four functions larger than half a bank. Writes before and after the
    # nested calls make incorrect selection *and* incorrect restoration visible.
    project = tmp_path_factory.mktemp("banks") / "game"
    new_project(project)
    source = ["namespace game"]
    for j in range(4):
        source.append(f"fn write{j}() needs {{ gbc.Console }} {{")
        source.extend(f"    gbc.Console.write({j}, {(i + j) % 256})" for i in range(670))
        if j:
            source.append(f"    write{j - 1}()")
        source += [f"    gbc.Console.write({j + 4}, {j + 210})", "}"]
    source.append("pub fn main() { provide { gbc.Console } { write3() } }")
    (project / "main.blood").write_text("\n".join(source))
    return build(project, project / "banks.gbc", "BANK TEST", banked=True)


@pytest.fixture(scope="module", params=[False, True], ids=["automatic", "bank511"])
def banked_rom(automatic_rom, tmp_path_factory, request):
    path = automatic_rom
    if request.param:
        # Force the innermost callee into the last MBC5 bank. Both the call
        # and return must change bit 8 without changing the resident trampoline.
        work = tmp_path_factory.mktemp("last-bank")
        assembly, count = re.subn(
            r'^(SECTION "Fn[0-9]+_game_game_write0", ROMX)$',
            r"\1, BANK[511]",
            path.with_suffix(".asm").read_text(),
            flags=re.MULTILINE,
        )
        assert count == 1
        assemble(assembly, "BANK 511", work, banked=True)
        path = work / "game.gbc"
    data = path.read_bytes()
    size = 8 if request.param else 2
    assert len(data) == 32768 << size
    assert data[0x147:0x14A] == bytes([0x1B, size, 3])
    symbols = path.with_suffix(".sym").read_text()
    banks = re.findall(r"^([0-9a-f]+):[0-9a-f]+ Fn\d+_game_game_write\d+$", symbols, re.MULTILINE)
    assert len(set(banks)) == 4
    if request.param:
        assert "1ff" in banks
    return path


def test_banked_calls(banked_rom):
    with pyboy(banked_rom) as emu:
        assert emu.memory[STATUS] == 2
        assert emu.memory[DEBUG : DEBUG + 8] == [157, 158, 159, 160, 210, 211, 212, 213]


@pytest.mark.libretro
def test_banked_calls_libretro(banked_rom, core_path):
    with Libretro(core_path, banked_rom) as other:
        other.advance(100)
        assert other.regions[0xC000][0xA0] == 2
        assert other.regions[0xC000][0x100:0x108] == [157, 158, 159, 160, 210, 211, 212, 213]
