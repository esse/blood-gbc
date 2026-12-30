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
    dw Count, {orders}, Duty, Wave, Noise, Routines, Waves
Count: db 2
Order: dw Pattern
Rest: dw Empty
Duty: db 0,128,192
    dw {macro}
    db 128
Wave: db 0,32,0
    dw {macro}
    db 128
Noise: db 192
    dw {macro}
    db 0,0,0
Routines:
    REPT 16
    dw Callback
    ENDR
Callback: ret
Waves: {waves}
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


def reference(root, rows, macro, ticks, speed, channel):
    orders = ["Rest"] * 4
    orders[channel] = "Order"
    waves = "\n".join(f"    ds 16,{17 * i}" for i in range(16))
    code = [
        ROM.format(
            speed=speed, macro="MacroData" if macro else 0, orders=", ".join(orders), waves=waves
        )
    ]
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
    pitch = {}
    triggered = False
    lo = 0x13 + 5 * channel

    def write(register):
        nonlocal triggered
        if register == lo + 1 and emu.register_file.A & 128:
            triggered = True
        pitch[register] = emu.register_file.A

    def indirect_trigger(_):
        nonlocal triggered
        if emu.register_file.C == lo + 1:
            triggered = True

    try:
        emu.set_emulation_speed(0)
        emu.tick(150, False, True)
        mem = emu.memory
        assert mem[0xCFF1] == 0x9A
        # The pitch registers are write-only. Observe the instructions that
        # update them, including those executed between retriggers.
        code = rom.read_bytes()[:0x4000]
        for register in (lo, lo + 1):
            for match in re.finditer(re.escape(bytes([0xE0, register])), code):
                emu.hook_register(0, match.start(), write, register)
        # Volume slide also sets the trigger bit via an indirect LDH [C], A.
        for match in re.finditer(b"\xf2\xf6\x80\xe2", code):
            emu.hook_register(0, match.start() + 3, indirect_trigger, None)
        for _ in range(ticks):
            triggered = False
            mem[0xCFF0] = 1
            emu.tick(1, False, True)
            assert mem[0xCFF0] == 0
            reads = {
                reg: mem[0xFF00 + reg]
                for reg in (0x11, 0x12, 0x16, 0x17, 0x1C, 0x21, 0x22, 0x24, 0x25, 0x30)
            }
            yield (*settings(channel, pitch | reads), triggered)
    finally:
        emu.stop(save=False)


def settings(channel, registers):
    lo = 0x13 + 5 * channel
    if channel == 3:
        period = registers.get(0x22, 0)
    else:
        period = registers.get(lo, 0) + 256 * (registers.get(lo + 1, 0) & 7)
    envelope = registers.get(lo - 1, 0) & (0x60 if channel == 2 else 0xFF)
    timbre = 0
    if channel < 2:
        timbre = registers.get(lo - 2, 0) & 0xC0
    if channel == 2:
        timbre = registers.get(0x30, 0)
    return period, envelope, timbre, registers[0x25], registers[0x24]


def compare(root, name, rows, *, ticks, macro=None, speed=4, channel=0):
    waves = {i: bytes([i]) * 32 for i in range(16)}
    song = read_uge(uge({i: {channel: row} for i, row in rows.items()}, speed=speed, waves=waves))
    if macro:
        steps = []
        for n in range(64):
            note, jump, effect, param = macro.get(n, (90, 0, 0, 0))
            steps.append(Step(None if note == 90 else note - 36, jump, effect, param))
        key = (max(0, channel - 1), 1)
        song.instruments[key] = replace(song.instruments[key], macro=tuple(steps))
    data, _ = render(song)
    assert not song.warnings, song.warnings
    registers = {0x13: 0, 0x14: 0, 0x12: 0, 0x25: 255, 0x24: 119}
    emitted = timeline(data)
    for n, expected in enumerate(reference(root, rows, macro or {}, ticks, speed, channel)):
        registers.update(emitted[n])
        trigger = bool(emitted[n].get(0x14 + 5 * channel, 0) & 128)
        result = (*settings(channel, registers), trigger)
        assert result == expected, (name, n, result, expected)
    print(f"{name} matched {ticks} driver ticks")


def compare_voice(root, channel):
    def check(name, rows, ticks=28, *, macro=None, speed=4):
        compare(
            root,
            f"voice {channel + 1} {name}",
            dict(enumerate(rows)),
            ticks=ticks,
            channel=channel,
            macro=macro,
            speed=speed,
        )

    for start in (0, 36):
        check(
            f"pitch {start}..{start + 35}",
            [(i + start, 1, 0, 0) for i in range(36)],
            36,
            speed=1,
        )
    # Each triplet starts from a known instrument, applies one command,
    # then leaves a row empty to catch late changes to pitch or trigger.
    commands = [
        0x024,
        0x103,
        0x205,
        0x307,
        0x454,
        0x563,
        0x700,
        0x701,
        0x703,
        0x706,
        0x831,
        (0x940, 0x940, 0x905, 0x908)[channel],
        0xA03,
        0xA10,
        0xC00,
        0xC05,
        0xC78,
        0xCB0,
        0xE00,
        0xE01,
        0xE07,
    ]
    for kind, note, instrument in (("attack", 24, 1), ("legato", 24, 0), ("rest", 90, 0)):
        rows = []
        for command in commands:
            rows.extend(
                [(25, 1, 0, 0), (note, instrument, command >> 8, command & 255), (90, 0, 0, 0)]
            )
        check(f"effects on {kind}", rows, len(rows) * 4)
    check(
        "timbre and panning",
        [
            (20, 1, 0, 0),
            (22, 0, 8, 0xF5),
            (27, 1, 5, 0x52),
            (30, 1, 7, 2),
            (30, 1, 14, 2),
            (40, 1, 9, (64, 64, 3, 8)[channel]),
            (90, 0, 9, (128, 128, 5, 0)[channel]),
        ],
    )
    check(
        "volume",
        [
            (20, 1, 0, 0),
            (90, 0, 10, 2),
            (90, 0, 10, 0x20),
            (90, 0, 12, 0x31),
            (90, 0, 12, 0x0B),
            (90, 0, 10, 0x22),
            (90, 0, 14, 2),
        ],
    )
    check("arpeggio", [(20, 1, 0, 0x37), (22, 0, 0, 0x53), (22, 1, 0, 0x37)])
    check("vibrato", [(20, 1, 4, 0x36), (24, 0, 4, 0x52), (22, 1, 4, 0x37)])
    check("slides", [(24, 1, 1, 2), (90, 0, 2, 1), (34, 1, 3, 4), (90, 0, 3, 4)])
    check(
        "instrument cut",
        [(20, 1, 0, 0)],
        macro={0: (36, 0, 0, 0), 1: (90, 0, 14, 0), 4: (90, 0, 14, 3)},
    )
    check(
        "instrument delay",
        [(20, 1, 0, 0)],
        macro={i: (36 + i, 0, 7, p) for i, p in enumerate([0, 1, 2, 3, 1, 0, 6, 3])},
    )
    check(
        "offsets during delay and cut",
        [
            (30, 1, 7, 2),
            (90, 0, 14, 1),
            (30, 1, 7, 0),
            (24, 0, 7, 6),
            (27, 1, 14, 0),
            (24, 1, 0, 0),
        ],
        ticks=24,
        macro={0: (36, 0, 0, 0), 1: (37, 0, 0, 0), 2: (38, 1, 0, 0)},
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "driver", type=Path, help="directory containing hUGEDriver.asm and include/"
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        assemble_driver(args.driver, root)
        for channel in range(4):
            compare_voice(root, channel)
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
