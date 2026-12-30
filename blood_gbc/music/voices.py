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


def uge_noise(note, short=False):
    """Convert the driver's byte-sized noise note to its NR43 polynomial."""
    value = (63 - note) & 255
    result = value
    if value >= 7:
        shift = (value >> 2) - 1
        result = ((shift & 15) << 4) | (shift >> 4) | 4 | (value & 3)
    return result | (8 if short else 0)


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
    retrigger: bool = False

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

    def arpeggio(self, clock, param):
        clock.phase_mask = 255
        phase = ((clock.counter - 1) & 255) % 3
        return pitch(self.note + (param & 15, param >> 4, 0)[phase])

    def vibrato(self, clock, param):
        clock.phase_mask |= (1 << (param >> 4).bit_length()) - 1
        amount = 0 if (clock.counter & (param >> 4)) else param & 15
        return min(2047, pitch(self.note) + amount)

    def effect(self, song, writes, clock, code, param, tick, *, macro=False):
        """Apply a row effect or an instrument step. Return whether to key on."""
        first = macro or tick == 0
        moving = macro or tick != 0
        if code == 0 and param:
            # hUGEDriver selects an interval using a wrapping, song-wide byte.
            self.period = self.arpeggio(clock, param)
        elif code in (1, 2) and moving:
            change = param if code == 1 else -param
            self.period = min(2047, max(0, self.period + change))
        elif code == 3:
            if not moving:
                self.destination = self.note_pitch(self.note)
            else:
                self.slide(param)
                attack, self.retrigger = self.retrigger, False
                return attack
        elif code == 4 and moving:
            self.period = self.vibrato(clock, param)
        elif code == 5 and first:
            writes[0x24] = param & 0x77
        elif code == 6 and first:
            if param > 3:
                song.warn(f"music routine {param} is outside 0..3")
            else:
                writes[0] = writes.get(0, 0) | (1 << param)
        elif code == 7:
            # A row suppresses its initial trigger. A subpattern can also
            # retrigger at tick zero and never queues a later key-on.
            return (macro or tick != 0) and tick == param and self.retrigger
        elif code == 8 and first:
            writes[0x25] = param
        elif code == 10 and first:
            # The driver slides the high nibble read back from hardware.
            # On NR32 bits 7 and 4 read as one, only bits 6 and 5 stick.
            high = 9 | (wave_level(self.volume) << 1) if self.index == 2 else self.volume
            volume = min(15, max(0, high - (param & 15)) + (param >> 4))
            self.write_volume(writes, LEVELS[(volume >> 1) & 3] if self.index == 2 else volume)
            return self.index != 2 or self.retrigger
        elif code == 11 and first:
            clock.jump = param - 1 if param else clock.order + 1
            if clock.skip is None:
                clock.skip = 0
        elif code == 12 and first:
            # Pulse Cxy combines x with the envelope, noise replaces it.
            envelope = (self.envelope if self.index < 2 else 0) | (param >> 4)
            level = param & 15
            if self.index == 2 and param and not level:
                level = 1  # The swapped byte is nonzero even for Cx0.
            self.write_volume(writes, level, envelope)
            return self.index != 2 and self.retrigger
        elif code == 13 and first:
            clock.skip = param - 1 if param else None
        elif code == 14 and tick == (0 if macro else param):
            self.cut(writes)
        elif code == 15 and first:
            clock.speed = param or 256
        return False

    def tick(self, song, writes, clock, cell, tick):
        code = cell.effect
        attack = False
        if tick == 0 and cell.note is not None:
            previous = self.period
            self.retrigger = bool(cell.instrument)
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


class NoiseChannel(Channel):
    """hUGE keeps the base polynomial separate from temporary NR43 writes."""

    def write_noise(self, writes, polynomial, trigger=False):
        self.polynomial = polynomial & 255
        writes[0x22] = self.polynomial
        if trigger:
            writes[0x23] = 128 | (64 if self.voice.length is not None else 0)

    def noise_effect(self, song, writes, clock, code, param, tick, *, macro=False):
        # Pitch effects use the same word arithmetic as the pulse voices,
        # then convert the low byte to a noise note. Only tone portamento
        # updates the stored period. Other slides always start from that word.
        moving = macro or tick != 0
        trigger = False
        if code == 0 and param:
            note = self.arpeggio(clock, param)
        elif code in (1, 2) and moving:
            note = self.period + (param if code == 1 else -param)
        elif code == 3:
            if not moving:
                self.destination = pitch(self.note)
                return
            self.slide(param)
            note = self.period
            trigger, self.retrigger = self.retrigger, False
        elif code == 4 and moving:
            note = self.vibrato(clock, param)
        elif code == 9:
            if macro or not tick:
                self.timbre(song, writes, param)
            return
        else:
            attack = self.effect(song, writes, clock, code, param, tick, macro=macro)
            if (code in (10, 12) and (macro or not tick)) or (
                code == 7 and moving and tick == param
            ):
                self.write_noise(writes, self.period, attack)
            return
        self.write_noise(writes, uge_noise(note, self.voice.short_noise), trigger)

    def tick(self, song, writes, clock, cell, tick):
        new = tick == 0 and cell.note is not None
        if new:
            self.note = cell.note
            self.retrigger = bool(cell.instrument)
            if cell.instrument:
                self.load(song, cell)
                self.start(writes)
            self.period = uge_noise(self.note, self.retrigger and self.voice.short_noise)
        self.noise_effect(song, writes, clock, cell.effect, cell.param, tick)
        if new and cell.effect not in (3, 7):
            self.write_noise(writes, self.period, self.retrigger)
        step = self.macro_step()
        if step:
            if step.offset is not None:
                self.write_noise(writes, uge_noise(self.note + step.offset, self.voice.short_noise))
            if step.effect or step.param:
                self.noise_effect(song, writes, clock, step.effect, step.param, tick, macro=True)
