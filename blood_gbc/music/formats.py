"""Read the tracker formats used by GB Studio without loading external samples."""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass, field

from .. import CompileError


@dataclass(frozen=True, slots=True)
class Cell:
    note: int | None = None
    instrument: int = 0
    effect: int = 0
    param: int = 0


@dataclass(frozen=True, slots=True)
class Step:
    offset: int | None
    jump: int
    effect: int = 0
    param: int = 0


@dataclass(frozen=True)
class Instrument:
    length: int | None = None
    envelope: int = 0xF0
    duty: int = 2
    sweep: int = 0
    level: int = 1
    wave: int = 0
    short_noise: bool = False
    macro: tuple[Step, ...] = ()


@dataclass
class Song:
    title: str
    format: str
    instruments: dict[tuple[int, int], Instrument] = field(default_factory=dict)
    waves: list[bytes] = field(default_factory=list)
    patterns: dict[int, list[Cell]] = field(default_factory=dict)
    orders: list[tuple[int, ...]] = field(default_factory=list)
    speed: int = 6
    convert_speed: bool = False
    warnings: list[str] = field(default_factory=list)

    def warn(self, message):
        if message not in self.warnings:
            self.warnings.append(message)


class Reader:
    def __init__(self, data):
        self.data = data
        self.pos = 0

    def take(self, n):
        if self.pos + n > len(self.data):
            raise CompileError(f"truncated tracker data at byte {self.pos}")
        self.pos += n
        return self.data[self.pos - n : self.pos]

    def byte(self):
        return self.take(1)[0]

    def word(self):
        return int.from_bytes(self.take(4), "little")

    def text(self):
        field = self.take(256)
        return field[1 : field[0] + 1].decode("utf-8", errors="replace")


def uge_cell(reader, extended):
    note = reader.word()
    instrument = reader.word()
    if extended:
        reader.take(4)
    effect = reader.word()
    param = reader.byte()
    if (note > 71 and note != 90) or instrument > 15 or effect > 15:
        raise CompileError(f"invalid UGE note, instrument or effect at byte {reader.pos}")
    return Cell(None if note == 90 else note, instrument, effect, param)


def uge_instrument(reader, version):
    kind = reader.word()
    if kind > 2:
        raise CompileError(f"invalid UGE instrument type {kind}")
    reader.take(256)  # instrument name
    length = reader.word()
    limited = reader.byte()
    volume = min(15, reader.byte())
    down = reader.word()
    rate = reader.byte() & 7
    sweep_time, negative, shift = reader.word(), reader.word(), reader.word()
    duty, level, wave = reader.byte(), reader.word(), reader.word()
    steps = []
    if version >= 6:
        short_noise = reader.word()
        enabled = reader.byte()
        for _ in range(64):
            note = reader.word()
            reader.take(4)
            jump, effect, param = reader.word(), reader.word(), reader.byte()
            if enabled:
                if (note > 71 and note != 90) or jump > 64 or effect > 15:
                    raise CompileError("invalid UGE instrument subpattern")
                steps.append(Step(None if note == 90 else note - 36, jump, effect, param))
    else:
        reader.take(4)
        short_noise = reader.word()
        reader.take(4)
        if version >= 4:
            offsets = struct.unpack("6b", reader.take(6))
            if kind == 2 and any(offsets):
                steps = [Step(offset, 0) for offset in offsets]
    if kind == 1 and (wave > 15 or level > 3):
        raise CompileError("invalid UGE waveform index or output level")
    return kind, Instrument(
        length=length if limited else None,
        envelope=(volume << 4) | (8 if rate and not down else 0) | rate,
        duty=duty & 3,
        sweep=((sweep_time & 7) << 4) | (8 if negative else 0) | (shift & 7),
        level=level,
        wave=wave,
        short_noise=bool(short_noise),
        macro=tuple(steps),
    )


def read_uge(data: bytes) -> Song:
    """Read hUGETracker versions 0 through 6, including split channel orders."""
    r = Reader(data)
    version = r.word()
    if version > 6:
        raise CompileError(f"unsupported UGE version {version} (expected 0..6)")
    song = Song(r.text(), f"UGE {version}")
    r.take(512)  # author and comment
    for i in range(15 if version < 3 else 45):
        kind, voice = uge_instrument(r, version)
        song.instruments[kind, i % 15 + 1] = voice
    for _ in range(16):
        samples = r.take(32)
        if max(samples) > 15:
            raise CompileError("invalid four-bit UGE wave sample")
        song.waves.append(
            bytes((a << 4) | b for a, b in zip(samples[::2], samples[1::2], strict=True))
        )
        if version < 3:
            r.take(1)
    song.speed = r.word()
    if not 1 <= song.speed <= 255:
        raise CompileError("UGE ticks per row must be in 1..255")
    if version >= 6:
        timer, divider = r.byte(), r.word()
        if timer:
            song.warn(f"UGE timer divider {divider} uses the display VBlank clock")
    count = r.word()
    if not 1 <= count <= 4096:
        raise CompileError("expected 1..4096 UGE patterns")
    for n in range(count):
        key = r.word() if version >= 5 else n
        # Older GB Studio 3 exports sometimes wrote the same ID for every pattern.
        if version == 5 and key in song.patterns:
            key = n
        if key in song.patterns:
            raise CompileError(f"duplicate UGE pattern {key}")
        song.patterns[key] = [uge_cell(r, version >= 6) for _ in range(64)]
    orders = []
    for _ in range(4):
        count = r.word() - 1  # includes the channel's trailing unused order
        if not 1 <= count <= 1024 or (orders and count != len(orders[0])):
            raise CompileError("expected four equal UGE orders of 1..1024 entries")
        order = [r.word() for _ in range(count)]
        r.take(4)
        if any(key not in song.patterns for key in order):
            raise CompileError("UGE order references a missing pattern")
        orders.append(order)
    song.orders = list(zip(*orders, strict=True))
    # Trailing tracker routine source is deliberately never interpreted.
    return song


def mod_wave(index):
    """Synthesize eight 32-sample wave timbres for the GBT instrument slots."""
    values = []
    for n in range(32):
        x = n / 32
        sine = math.sin(2 * math.pi * x)
        triangle = 4 * abs(x - 0.5) - 1
        shapes = (
            (2 * x - 1 + sin(3 * x)) / 2,
            sine * sin(4 * x),
            2 * (x * 2 % 1) - 1,
            (2 * x - 1) * sin(3 * x),
            (triangle + (1 if n % 16 < 8 else -1)) / 2,
            2 * n / 31 - 1,
            1 if n < 16 else -1,
            sine,
        )
        values.append(round(7.5 * (1 + shapes[index])))
    return bytes((a << 4) | b for a, b in zip(values[::2], values[1::2], strict=True))


def sin(cycles):
    return math.sin(math.tau * cycles)


# MOD-only effects retained until playback order is known.
MOD_PAN = 16
MOD_TEMPO = 17


def mod_cell(data, channel, song):
    a, b, c, param = data
    period = (a & 15) * 256 + b
    instrument = (a & 0xF0) | (c >> 4)
    effect = c & 15
    note = None
    if period:
        note = min(71, max(0, round(12 * math.log2(1712 / period))))
    if instrument:
        low, high = ((1, 4), (1, 4), (8, 15), (16, 31))[channel]
        if not low <= instrument <= high:
            song.warn(
                f"MOD channel {channel + 1} expects instruments {low}..{high}, using the first slot for out-of-range instruments"
            )
            instrument = low
    if effect in (5, 6, 7, 8, 9):
        song.warn(f"MOD effect {effect:X} is unsupported")
        effect = param = 0
    elif effect == 11:
        param += 1
    elif effect == 12:
        if param:
            param = min(15, param * 15 // 64)
        else:
            effect = 14
    elif effect == 13:
        param = (param >> 4) * 10 + (param & 15) + 1
    elif effect == 14:
        sub = param >> 4
        if sub not in (8, 12, 13):
            song.warn(f"MOD extended effect E{sub:X} is unsupported")
            effect = param = 0
        else:
            effect = {8: MOD_PAN, 12: 14, 13: 7}[sub]
            param &= 15
    elif effect == 15 and param >= 32:
        effect = MOD_TEMPO
    return Cell(note, instrument, effect, param)


def read_mod(data: bytes, *, convert_speed=True) -> Song:
    """Import a four-channel, 31-instrument GBT-style MOD. PCM is not played."""
    if len(data) < 1084 or data[1080:1084] not in (b"M.K.", b"M!K!", b"4CHN", b"FLT4"):
        raise CompileError("expected a four-channel MOD with 31 instrument slots")
    title = data[:20].split(b"\0")[0].decode("latin-1")
    song = Song(title, "MOD", convert_speed=convert_speed)
    for i in range(1, 5):
        song.instruments[0, i] = Instrument(duty=i % 4)
    for i in range(8):
        song.waves.append(mod_wave(i))
        song.instruments[1, 8 + i] = Instrument(wave=i)
    for i in range(16):
        song.instruments[2, i + 16] = Instrument(short_noise=i < 8, envelope=0xF2)
    length = data[950]
    if not 1 <= length <= 128:
        raise CompileError("MOD order length must be in 1..128")
    order = data[952 : 952 + length]
    if max(order) >= 128:
        raise CompileError("MOD references an invalid pattern number")
    end = 1084 + 1024 * (max(order) + 1)
    sample_size = 2 * sum(int.from_bytes(data[i : i + 2], "big") for i in range(42, 950, 30))
    if end + sample_size > len(data):
        raise CompileError("truncated MOD pattern or sample data")
    for pattern in sorted(set(order)):
        for channel in range(4):
            start = 1084 + 1024 * pattern + channel * 4
            song.patterns[4 * pattern + channel] = [
                mod_cell(data[i : i + 4], channel, song) for i in range(start, start + 1024, 16)
            ]
    song.orders = [tuple(4 * p + i for i in range(4)) for p in order]
    return song
