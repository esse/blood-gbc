"""Game Boy hardware voices and hUGETracker instrument and row effects."""

from dataclasses import dataclass, field

from .formats import Instrument

# hUGE pitch index 33 is concert A on the pulse channels. The same period
# gives the wave oscillator one octave below a pulse oscillator.
PERIODS = tuple(round(2048 - 131072 / (440 * 2 ** ((i - 33) / 12))) for i in range(72))
# The driver's lookup table deviates from equal-temperament rounding here.
_CORRECTIONS = {1: 156, 2: 262, 7: 710, 9: 854, 24: 1546, 61: 1988}
PERIODS = tuple(_CORRECTIONS.get(i, value) for i, value in enumerate(PERIODS))
LEVELS = (0, 15, 8, 4)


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
        self.period = self.note_pitch(self.note)
        self.macro = 0
        self.playing = True

    def note_pitch(self, note):
        return note if self.index == 3 else pitch(note)

    def start(self, writes):
        i, voice = self.index, self.voice
        length = voice.length or 0
        envelope = (self.volume << 4) | self.envelope
        if i < 2:
            if i == 0:
                writes[0x10] = voice.sweep
            writes[0x11 + i * 5] = (voice.duty << 6) | (length & 63)
            writes[0x12 + i * 5] = envelope
        elif i == 2:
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
            # A second pitch change can land on the trigger's display
            # frame in fast MODs. Keep that key-on when merging the writes.
            high |= writes.get(lo + 1, 0) & 0x80
            writes[lo + 1] = high | (period >> 8)

    def cut(self, writes):
        self.playing = False
        self.volume = self.envelope = 0
        writes[(0x12, 0x17, 0x1C, 0x21)[self.index]] = 0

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
                # A delayed first note has no pitch to retrigger yet.
                if self.last_pitch >= 0:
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
        return step

    def write_volume(self, writes, volume, envelope=0):
        self.volume = volume
        self.envelope = envelope
        if self.index == 2:
            writes[0x1C] = wave_level(volume) << 5
        else:
            writes[(0x12, 0x17, 0, 0x21)[self.index]] = (volume << 4) | envelope
        if self.instrument:
            self.playing = True

    def slide(self, step):
        self.period += min(step, max(-step, self.destination - self.period))

    def effect(self, song, writes, clock, code, param, tick, *, macro=False):
        """Apply a row effect or an instrument step. Return whether to key on."""
        first = macro or tick == 0
        moving = macro or tick != 0
        if code == 0 and param:
            # hUGEDriver selects an interval using a wrapping, song-wide byte.
            clock.phase_mask = 255
            phase = ((clock.counter - 1) & 255) % 3
            offset = (param & 15, param >> 4, 0)[phase]
            self.period = self.note_pitch(self.note + offset)
        elif code in (1, 2) and moving:
            change = param if code == 1 else -param
            self.period = min(2047, max(0, self.period + change))
        elif code == 3:
            if not moving:
                self.destination = self.note_pitch(self.note)
            elif self.destination:
                self.slide(param)
        elif code == 4 and moving:
            clock.phase_mask |= (1 << (param >> 4).bit_length()) - 1
            amount = 0 if (clock.counter & (param >> 4)) else param & 15
            self.period = min(2047, self.note_pitch(self.note) + amount)
        elif code == 5 and first:
            writes[0x24] = param & 0x77
        elif code == 6 and first:
            if param > 3:
                song.warn(f"music routine {param} is outside 0..3")
            else:
                writes[0] = writes.get(0, 0) | (1 << param)
        elif code == 7:
            if macro:
                song.warn("note delay is unsupported inside an instrument subpattern")
            elif tick and tick == param:
                return True
        elif code == 8 and first:
            writes[0x25] = param
        elif code == 10 and first:
            volume = max(0, self.volume - (param & 15)) + (param >> 4)
            self.write_volume(writes, min(volume, 15))
            return self.index != 2
        elif code == 11 and first:
            clock.jump = param - 1 if param else clock.order + 1
            if clock.skip is None:
                clock.skip = 0
        elif code == 12 and first:
            # Pulse Cxy combines x with the envelope, noise replaces it.
            envelope = (self.envelope if self.index < 2 else 0) | (param >> 4)
            self.write_volume(writes, param & 15, envelope)
            return self.index != 2
        elif code == 13 and first:
            clock.skip = param - 1 if param else None
        elif code == 14 and (tick == param if not macro else param == 0):
            self.cut(writes)
        elif code == 15 and first:
            clock.speed = param or 256
        return False

    def tick(self, song, writes, clock, cell, tick):
        code = cell.effect
        attack = False
        if tick == 0 and cell.note is not None:
            previous = self.period
            if cell.instrument:
                self.load(song, cell)
                self.start(writes)
            else:
                # A note with no instrument is legato, even mid-subpattern.
                self.note = cell.note
                self.period = self.note_pitch(self.note)
            if code == 3:
                self.period = previous
            elif code != 7:
                attack = bool(cell.instrument)
        attack |= self.effect(song, writes, clock, code, cell.param, tick)
        timbre = cell.param if code == 9 and not tick else None
        step = self.macro_step()
        if step:
            if step.offset is not None:
                self.period = self.note_pitch(self.note + step.offset)
            if step.effect == 9:
                timbre = step.param
            elif step.effect or step.param:
                attack |= self.effect(
                    song, writes, clock, step.effect, step.param, tick, macro=True
                )
        if self.playing and (code != 7 or tick >= cell.param and cell.param):
            self.tune(writes, self.period, attack)
        if timbre is not None:
            self.timbre(song, writes, timbre)
