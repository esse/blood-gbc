"""Compare emitted registers with a local GB Studio hUGEDriver in PyBoy."""

import argparse
import re
import subprocess
import tempfile
from dataclasses import replace
from pathlib import Path

from pyboy import PyBoy
from test_music import timeline
from tracker import uge

from blood_gbc.driver import tool
from blood_gbc.music.formats import Step, read_uge
from blood_gbc.music.render import render

# A mailbox lets the host step the unmodified driver one call at a time.
ROM = """SECTION "Header", ROM0[$100]
    nop
    jp Begin
    ds $150 - @, 0
SECTION "Test", ROM0[$150]
Begin:
    di
    ld sp, $dfff
    xor a
    ld [$ffff], a
    ld [$cff0], a
    ldh [$ff26], a
    ld a, $80
    ldh [$ff26], a
    ld a, $77
    ldh [$ff24], a
    ld a, $ff
    ldh [$ff25], a
    ld hl, Song
    call hUGE_init
    ld a, $9a
    ld [$cff1], a
.step:
    ld a, [$cff0]
    and a
    jr z, .step
    call hUGE_dosound
    xor a
    ld [$cff0], a
    jr .step
Song:
    db {speed}
    dw Count, Order, Rest, Rest, Rest, Duty, Duty, Duty, Routines, Waves
Count: db 2
Order: dw Pattern
Rest: dw Empty
Duty: db 0,128,192
    dw {macro}
    db 128
Routines:
    REPT 16
    dw Callback
    ENDR
Callback: ret
Waves: ds 256,0
Empty:
    REPT 64
    db 90,0,0
    ENDR
"""


def run(root, command, *args):
    subprocess.run([tool(command), *args], check=True, cwd=root)


def assemble_driver(source, root):
    (root / "include").mkdir()
    for path in (
        "hUGEDriver.asm",
        "include/hUGE_note_table.inc",
        "include/hardware.inc",
        "include/hUGE.inc",
    ):
        text = (source / path).read_text()
        # RGBDS 1.0 requires DEF on old-style constant definitions.
        text = re.sub(
            r"^([ \t]*)(\S+)[ \t]+(EQU|EQUS)[ \t]+",
            r"\1DEF \2 \3 ",
            text,
            flags=re.MULTILINE | re.IGNORECASE,
        )
        (root / path).write_text(text)
    run(root, "rgbasm", "-E", "-o", "driver.o", "hUGEDriver.asm")


def reference(root, rows, macro, ticks, speed):
    code = [ROM.format(speed=speed, macro="MacroData" if macro else 0)]
    for label, sequence in (("Pattern", rows), ("MacroData", macro)):
        code.append(label + ":")
        for n in range(64):
            note, inst, fx, arg = sequence.get(n, (90, 0, 0, 0))
            code.append(f"    db {note | ((inst & 16) << 3)},{((inst & 15) << 4) | fx},{arg}")
    (root / "trace.asm").write_text("\n".join(code) + "\n")
    run(root, "rgbasm", "-o", "trace.o", "trace.asm")
    run(root, "rgblink", "-o", "trace.gb", "trace.o", "driver.o")
    run(root, "rgbfix", "-v", "-C", "-p", "0xff", "trace.gb")
    rom = root / "trace.gb"
    emu = PyBoy(str(rom), window="null", sound_emulated=True, log_level="ERROR")
    pitch = {0x13: 0, 0x14: 0}

    def write(register):
        pitch[register] = emu.register_file.A

    try:
        emu.set_emulation_speed(0)
        emu.tick(150, False, True)
        mem = emu.memory
        assert mem[0xCFF1] == 0x9A
        # The pitch registers are write-only. Observe the instructions that
        # update them, including those executed between retriggers.
        for match in re.finditer(rb"\xe0[\x13\x14]", rom.read_bytes()[:0x4000]):
            emu.hook_register(0, match.start(), write, match[0][1])
        for _ in range(ticks):
            mem[0xCFF0] = 1
            emu.tick(1, False, True)
            assert mem[0xCFF0] == 0
            yield pitch[0x13] + 256 * (pitch[0x14] & 7), mem[0xFF12], mem[0xFF25], mem[0xFF24]
    finally:
        emu.stop(save=False)


def compare(root, name, rows, *, ticks, macro=None, speed=4):
    song = read_uge(uge({i: {0: row} for i, row in rows.items()}, speed=speed))
    if macro:
        steps = []
        for n in range(64):
            note, jump, effect, param = macro.get(n, (90, 0, 0, 0))
            steps.append(Step(None if note == 90 else note - 36, jump, effect, param))
        song.instruments[0, 1] = replace(song.instruments[0, 1], macro=tuple(steps))
    data, _ = render(song)
    assert not song.warnings, song.warnings
    registers = {0x13: 0, 0x14: 0, 0x12: 0, 0x25: 255, 0x24: 119}
    emitted = timeline(data)
    for n, expected in enumerate(reference(root, rows, macro or {}, ticks, speed)):
        registers.update(emitted[n])
        result = (
            registers[0x13] + 256 * (registers[0x14] & 7),
            registers[0x12],
            registers[0x25],
            registers[0x24],
        )
        assert result == expected, (name, n, result, expected)
    print(f"{name} matched {ticks} driver ticks")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "driver", type=Path, help="directory containing hUGEDriver.asm and include/"
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        assemble_driver(args.driver, root)
        for start in (0, 36):
            compare(
                root,
                f"pitch {start}..{start + 35}",
                {i: (i + start, 1, 0, 0) for i in range(36)},
                ticks=36,
                speed=1,
            )
        compare(
            root,
            "row effects",
            {
                0: (24, 1, 1, 3),
                1: (90, 0, 2, 2),
                2: (35, 1, 3, 7),
                3: (33, 1, 4, 0x14),
                4: (90, 0, 0, 0x37),
                5: (90, 0, 10, 1),
                6: (35, 1, 7, 2),
                7: (90, 0, 14, 1),
                8: (90, 0, 12, 8),
                9: (90, 0, 10, 0x3F),
                10: (90, 0, 8, 7),
                11: (90, 0, 5, 0x42),
                12: (33, 1, 15, 7),
                13: (32, 0, 1, 1),
            },
            ticks=62,
        )
        compare(
            root,
            "instrument effects",
            {0: (24, 1, 0, 0)},
            macro={
                0: (36, 0, 1, 3),
                1: (90, 0, 1, 3),
                2: (90, 0, 2, 4),
                3: (42, 0, 4, 0x17),
                4: (90, 0, 10, 2),
                5: (90, 0, 5, 0x42),
                6: (90, 0, 8, 7),
                7: (90, 0, 12, 0x28),
                8: (40, 0, 0, 0),
                9: (90, 1, 0, 0x46),
            },
            ticks=48,
        )
        compare(
            root,
            "counter wrap",
            {i: (24 if not i else 90, 1 if not i else 0, 0, 0x37) for i in range(48)},
            ticks=278,
            speed=6,
        )


if __name__ == "__main__":
    main()
