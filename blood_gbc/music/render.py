"""Resolve tracker order, effects and instruments into frame-timed APU writes."""

from __future__ import annotations

from dataclasses import dataclass, field

from .. import CompileError
from . import stream
from .formats import MOD_PAN, MOD_TEMPO, Instrument, Song

# hUGE pitch index 33 is concert A on the pulse channels. The same period
# gives the wave oscillator one octave below a pulse oscillator.
PERIODS = tuple(round(2048 - 131072 / (440 * 2 ** ((i - 33) / 12))) for i in range(72))
LEVELS = (0, 15, 8, 4)
MAX_FRAMES = 60 * 60 * 60 * 2  # two hours at the display clock


def pitch(note):
    return PERIODS[min(len(PERIODS) - 1, max(0, note))]


def wave_level(volume):
    # The tracker exposes four-bit volume, but NR32 has only three nonzero levels.
    return 0 if not volume else 3 if volume < 5 else 2 if volume < 10 else 1


def noise(note, short):
    # Four steps per octave once the low three divisor bits are exhausted.
    value = max(0, 63 - note)
    divisor = value if value < 8 else 4 + value % 4
    shift = max(0, value // 4 - 1)
    return (min(13, shift) << 4) | (8 if short else 0) | divisor


@dataclass
class Channel:
    index: int
    voice: Instrument = field(default_factory=Instrument)
    instrument: int = 0
    note: int = 0
    period: int = 0
    destination: int = 0
    volume: int = 0
    envelope: int = 0
    macro: int = 0
    playing: bool = False
    last_pitch: int = -1
    polynomial: int = 0
    macro_shift: int | None = None

    def load(self, song, cell):
        kind = max(0, self.index - 1)
        if cell.instrument:
            self.instrument = cell.instrument
        if not self.instrument:
            self.instrument = (1, 1, 8, 16)[self.index] if song.format == "MOD" else 1
        self.voice = song.instruments.get((kind, self.instrument), Instrument())
        self.envelope = self.voice.envelope & 15
        self.volume = LEVELS[self.voice.level] if self.index == 2 else self.voice.envelope >> 4
        self.note = cell.note
        if song.format == "MOD" and self.index == 3:
            self.note = 58 - 6 * (self.instrument % 8) + (self.note - 24) // 3
        self.period = pitch(self.note)
        self.macro = 0
        self.macro_shift = None
        self.playing = True

    def start(self, writes, update_wave):
        i, voice = self.index, self.voice
        length = voice.length or 0
        envelope = (self.volume << 4) | self.envelope
        if i < 2:
            if i == 0:
                writes[0x10] = voice.sweep
            writes[0x11 + i * 5] = (voice.duty << 6) | (length & 63)
            writes[0x12 + i * 5] = envelope
        elif i == 2:
            if update_wave:
                # The wave RAM must be written with the DAC off. Special key
                # -1 is expanded before NR30 below when serializing this tick.
                writes[-1] = voice.wave
            writes[0x1A] = 0x80
            writes[0x1B] = length & 255
            writes[0x1C] = wave_level(self.volume) << 5
        else:
            writes[0x20] = length & 63
            writes[0x21] = envelope

    def tune(self, writes, period, start):
        i = self.index
        if period == self.last_pitch and not start:
            return
        self.last_pitch = period
        high = 0x80 if start else 0
        if self.voice.length is not None:
            high |= 64
        if i == 3:
            self.polynomial = noise(period, self.voice.short_noise)
            writes[0x22] = self.polynomial
            if start:
                writes[0x23] = high
        else:
            lo = 0x13 + 5 * i
            writes[lo] = period & 255
            writes[lo + 1] = high | (period >> 8)

    def cut(self, writes):
        self.playing = False
        writes[(0x12, 0x17, 0x1A, 0x21)[self.index]] = 0

    def timbre(self, song, writes, param):
        # Effect 9 has a different destination on each type of hardware voice.
        if self.index < 2:
            writes[0x11 + self.index * 5] = param
        elif self.index == 2:
            if param >= len(song.waves):
                song.warn(f"waveform {param} is outside 0..15")
                return
            writes[-1] = param
            if self.playing:
                writes[0x1A] = 128
                self.tune(writes, self.last_pitch, True)
        else:
            self.polynomial = (self.polynomial & ~8) | param
            writes[0x22] = self.polynomial

    def macro_step(self):
        steps = self.voice.macro
        if self.macro >= len(steps):
            return None
        step = steps[self.macro]
        self.macro = step.jump - 1 if step.jump else self.macro + 1
        if step.offset is not None:
            self.macro_shift = step.offset
        return step

    def set_volume(self, value):
        self.volume = value & 15
        if value >> 4:
            self.envelope = value >> 4

    def slide_volume(self, param):
        self.volume = min(15, max(0, self.volume + (param >> 4) - (param & 15)))

    def tick(self, song, writes, cell, tick):
        code, param = cell.effect, cell.param
        delay = param if code == 7 else 0
        attack = tick == delay and cell.note is not None
        if attack and code == 3 and self.playing:
            self.destination = pitch(cell.note)
            attack = False
        elif attack:
            self.load(song, cell)
        if code == 6 and tick == 0:
            cue(song, writes, param)
        if code == 14 and tick == param:
            self.cut(writes)
        timbre = param if code == 9 and tick == 0 else None
        if self.playing:
            volume_change = False
            if code == 12 and tick == 0:
                self.set_volume(param)
                volume_change = True
            if code == 10 and tick:
                self.slide_volume(param)
                volume_change = True
            if tick and code in (1, 2):
                change = param if code == 1 else -param
                self.period = min(2047, max(0, self.period + change))
            elif tick and code == 3 and self.destination:
                self.period += min(param, max(-param, self.destination - self.period))

            step = self.macro_step()
            shift = self.macro_shift
            if code == 0 and param:
                shift = (0, param >> 4, param & 15)[tick % 3]
            if step and (step.effect or step.param):
                effect, value = step.effect, step.param
                if effect == 0:
                    shift = (0, value >> 4, value & 15)[tick % 3]
                elif effect == 5:
                    writes[0x24] = value & 0x77
                elif effect == 6:
                    cue(song, writes, value)
                elif effect == 8:
                    writes[0x25] = value
                elif effect == 9:
                    timbre = value
                elif effect == 10:
                    self.slide_volume(value)
                    volume_change = True
                elif effect == 12:
                    self.set_volume(value)
                    volume_change = True
                elif effect == 14 and value == 0:
                    self.cut(writes)
                else:
                    song.warn(f"unsupported instrument subpattern effect {effect:X}")

            retrigger = attack or (volume_change and self.index != 2)
            if self.playing and retrigger:
                self.start(writes, attack)
            elif self.playing and volume_change:
                writes[0x1C] = wave_level(self.volume) << 5
            period = self.period
            if self.index == 3:
                period = self.note + (shift or 0)
            elif shift is not None:
                period = pitch(self.note + shift)
            elif code == 4 and tick // max(1, param >> 4) % 2:
                period = min(2047, period + (param & 15))
            if self.playing:
                self.tune(writes, period, retrigger)
        if timbre is not None:
            self.timbre(song, writes, timbre)


def cue(song, writes, routine):
    if routine > 3:
        song.warn(f"music routine {routine} is outside 0..3")
    else:
        writes[0] = writes.get(0, 0) | (1 << routine)


def packet(song, writes):
    pairs = []
    # A macro may request a new waveform after changing pitch or level.
    # Always disable the DAC and finish the upload before enabling or triggering it.
    waveform = writes.get(-1)
    for reg, value in writes.items():
        if waveform is not None and (reg == -1 or 0x1A <= reg <= 0x1E):
            pairs.append((0x1A, 0))
            pairs.extend(enumerate(song.waves[waveform], start=0x30))
            waveform = None
        if reg != -1:
            pairs.append((reg, value))
    if len(pairs) > stream.MAX_WRITES:
        raise CompileError("too many APU writes in one frame")
    return bytes([1, len(pairs), *(n for pair in pairs for n in pair)])


def render(song: Song) -> tuple[bytes, int]:
    """Visit each reachable row once. A repeated position is the loop target."""
    channels = [Channel(i) for i in range(4)]
    speed = song.speed
    bpm = 125
    order = row = frames = 0
    pan = 0xFF
    data = bytearray()
    visited = {}
    while (order, row) not in visited:
        visited[order, row] = len(data)
        cells = [song.patterns[p][row] for p in song.orders[order]]
        writes = {}
        jump = skip = None
        for i, cell in enumerate(cells):
            code, param = cell.effect, cell.param
            if code == 5:
                writes[0x24] = param & 0x77
            elif code == 8:
                pan = writes[0x25] = param
            elif code == MOD_PAN:
                pan &= ~(0x11 << i)
                pan |= ((0x10 if param <= 10 else 0) | (1 if param >= 5 else 0)) << i
                writes[0x25] = pan
            elif code == 11:
                jump = param - 1 if param else order + 1
            elif code == 13:
                skip = max(0, param - 1)
            elif code == 15:
                speed = param or 1
            elif code == MOD_TEMPO:
                bpm = param
        ratio = (1.2 if song.convert_speed else 1) * 125 / bpm
        ticks = min(255, max(1, int(speed * ratio + 0.5)))
        if frames + ticks > MAX_FRAMES:
            raise CompileError("tracker sequence exceeds two hours")
        frames += ticks
        for tick in range(ticks):
            for channel, cell in zip(channels, cells, strict=True):
                channel.tick(song, writes, cell, tick)
            if 0x25 in writes:
                pan = writes[0x25]
            if tick == 0 or writes:
                last = len(data)
                data.extend(packet(song, writes))
                writes.clear()
            else:
                data[last] += 1
        if len(data) + stream.HEADER.size > stream.MAX_BYTES:
            raise CompileError("compiled music stream exceeds 2 MiB")
        if skip is not None and skip >= 64:
            raise CompileError("tracker pattern break outside rows 1..64")
        if jump is not None or skip is not None or row == 63:
            order = jump if jump is not None else order + 1
            row = skip or 0
            if order >= len(song.orders):
                if order > len(song.orders):
                    song.warn(f"position jump outside the order list at {order + 1}")
                order = 0
        else:
            row += 1
    return stream.HEADER.pack(stream.MAGIC, visited[order, row]) + data, frames
