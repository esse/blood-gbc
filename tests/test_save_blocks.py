"""SRAM transfers must reject invalid spans before altering battery data."""

import binascii
import struct
from io import BytesIO

import pytest
from conftest import DEBUG, STATUS, TRAP
from pyboy import PyBoy

from blood_gbc import CompileError
from blood_gbc.driver import build


def source(tmp_path, body):
    src = tmp_path / "blocks.blood"
    src.write_text(
        """namespace game
@overflow(wrap)
pub fn main() {
    provide { gbc.Console } {
        let words: [i16; 4] = [-1, 257, -32768, 32767]
"""
        + body
        + """
        gbc.Console.write(24, words[0].to_u8())
        gbc.Console.write(25, words[1].to_u8())
        gbc.Console.write(26, (words[2].to_u16() >> 8).to_u8())
        gbc.Console.write(27, (words[3].to_u16() >> 8).to_u8())
    }
}
"""
    )
    return src


def run(rom, expected_trap=0):
    save = BytesIO()
    emu = PyBoy(
        BytesIO(rom.read_bytes()),
        ram_file=BytesIO(b"\x96" * 32768),
        window="null",
        sound_emulated=False,
        log_level="ERROR",
    )
    try:
        emu.set_emulation_speed(0)
        emu.tick(280, False, False)
        assert emu.memory[TRAP] == expected_trap
        assert emu.memory[STATUS] == (255 if expected_trap else 2)
        data = bytes(emu.memory[DEBUG : DEBUG + 28])
    finally:
        emu.stop(ram_file=save)
    return data, save.getvalue()


def test_save_word_roundtrip_and_crc(tmp_path):
    src = source(
        tmp_path,
        """
        for i in 0..4 {
            let at = i.to_u16() * 8192
            gbc.Console.save_write_words(at + 8184, mut words)
            let crc = gbc.Console.save_crc16(at, 8192)
            gbc.Console.write((2*i).to_u8(), crc.to_u8())
            gbc.Console.write((2*i + 1).to_u8(), (crc >> 8).to_u8())
            words[0] += 1
        }
        let empty = gbc.Console.save_crc16(32767, 0)
        gbc.Console.write(8, empty.to_u8())
        gbc.Console.write(9, (empty >> 8).to_u8())
        for j in 0..4 { words[j] = 0 }
        gbc.Console.save_read_words(8184, mut words)
    """,
    )
    rom = build(src, tmp_path / "blocks.gbc", "BLOCKS", banked=True)
    data, save = run(rom)
    for i in range(4):
        bank = b"\x96" * 8184 + struct.pack("<4h", i - 1, 257, -32768, 32767)
        assert save[8192 * i : 8192 * (i + 1)] == bank
        assert int.from_bytes(data[2 * i : 2 * i + 2], "little") == binascii.crc_hqx(bank, 65535)
    assert data[8:10] == b"\xff\xff"
    assert list(data[24:]) == [255, 1, 128, 127]


@pytest.mark.parametrize(
    "line",
    [
        "gbc.Console.save_write_words(8185, mut words)",
        "gbc.Console.save_read_words(32761, mut words)",
        "gbc.Console.write(0, gbc.Console.save_crc16(8191, 2).to_u8())",
        "gbc.Console.write(0, gbc.Console.save_crc16(256, 65535).to_u8())",
    ],
)
def test_bad_save_range(tmp_path, line):
    src = source(tmp_path, line)
    with pytest.raises(CompileError, match="requires --mbc5"):
        build(src, tmp_path / "flat.gbc", "BAD RANGE")
    rom = build(src, tmp_path / "blocks.gbc", "BAD RANGE", banked=True)
    _, save = run(rom, 6)
    assert save == b"\x96" * 32768
