"""Four-channel MOD effects in tracker units, before conversion to CGB registers."""

from __future__ import annotations

import math
from dataclasses import dataclass

from .voices import Channel, pitch

# A period of 428 corresponds to the C played by GBT pulse instrument 1.
PERIODS = tuple(round(1712 / 2 ** (note / 12)) for note in range(72))


def nearest(period):
    return min(71, max(0, round(12 * math.log2(1712 / period))))


def modulation(shape, phase):
    phase &= 63
    if shape & 3 == 0:
        return round(255 * math.sin(math.tau * phase / 64))
    if shape & 3 == 1:
        return 255 - 8 * phase
    if shape & 3 == 2:
        return 255 if phase < 32 else -255
    # Fixed pseudorandom waveform so repeated conversions are byte-identical.
    return ((phase * 137 + 17) * (phase * 73 + 23)) % 511 - 255


def remember(previous, value):
    """Either nonzero nibble of a modulation command can change independently."""
    return ((value & 240) or (previous & 240)) | ((value & 15) or (previous & 15))


@dataclass
class ModChannel(Channel):
    # Keep Amiga periods and 0..64 volume until the final register write.
    # Otherwise slow slides vanish when consecutive ticks round to one value.
    raw: int = 0
    target: int = 0
    gain: int = 64
    fine: int = 0
    glissando: bool = False
    porta: int = 0
    vibrato: int = 0
    vibrato_phase: int = 0
    vibrato_shape: int = 0
    tremolo: int = 0
    tremolo_phase: int = 0
    tremolo_shape: int = 0

    def frequency(self, period, steps, glissando):
        period = max(1, period)
        note = nearest(period)
        if self.index == 3:
            return 58 - 6 * (self.instrument % 8) + (note + steps - 24) // 3
        if steps or glissando or period == PERIODS[note]:
            period = 2048 - pitch(note + steps)
        else:
            period = (2048 - pitch(0)) * period / 1712
        return min(2047, max(0, round(2048 - period * 2 ** (-self.fine / 96))))

    def adjust_period(self, step):
        self.raw = max(PERIODS[-1], min(PERIODS[0], self.raw + step))

    def set_pan(self, writes, clock, value):
        clock.pan &= ~(0x11 << self.index)
        position = (0x10 if value <= 10 else 0) | (1 if value >= 5 else 0)
        clock.pan |= position << self.index
        writes[0x25] = clock.pan

    def command(self, clock, writes, code, param):
        if code == 3 and param:
            self.porta = param
        elif code == 4:
            self.vibrato = remember(self.vibrato, param)
        elif code == 7:
            self.tremolo = remember(self.tremolo, param)
        elif code == 8:
            self.set_pan(writes, clock, param >> 4)
        elif code == 11:
            clock.jump = param
        elif code == 12:
            self.gain = min(64, param)
        elif code == 13:
            clock.skip = (param >> 4) * 10 + (param & 15)
        elif code == 14:
            sub, value = param >> 4, param & 15
            if sub in (1, 2) and self.raw:
                self.adjust_period(-value if sub == 1 else value)
            elif sub == 3:
                self.glissando = bool(value)
            elif sub == 4:
                self.vibrato_shape = value
            elif sub == 5:
                self.fine = value - 16 if value >= 8 else value
            elif sub == 6:
                clock.pattern_loop(self.index, value)
            elif sub == 7:
                self.tremolo_shape = value
            elif sub == 8:
                self.set_pan(writes, clock, value)
            elif sub == 10:
                self.gain = min(64, self.gain + value)
            elif sub == 11:
                self.gain = max(0, self.gain - value)
            elif sub == 14:
                clock.hold = value
        elif code == 15:
            if param >= 32:
                clock.bpm = param
            elif param:
                clock.speed = param
            else:
                clock.stop = True

    def tick(self, song, writes, clock, cell, tick):
        code, param = cell.effect, cell.param
        extended = param >> 4 if code == 14 else None
        value = param & 15
        when = value if extended == 13 else 0
        attack = False
        if tick == when:
            if cell.instrument:
                self.instrument = cell.instrument
                self.gain = 64
                self.fine = 0
            if cell.note is not None:
                if code in (3, 5) and self.raw:
                    self.target = PERIODS[cell.note]
                else:
                    self.load(song, cell)
                    self.raw = PERIODS[cell.note]
                    if not self.vibrato_shape & 4:
                        self.vibrato_phase = 0
                    if not self.tremolo_shape & 4:
                        self.tremolo_phase = 0
                    attack = True
        if not tick:
            self.command(clock, writes, code, param)
        if not self.raw:
            return
        phase = tick % clock.speed
        if extended == 12 and tick == value:
            self.gain = 0
        if extended == 9 and value and tick and phase % value == 0:
            attack = True
        offset = 0
        if phase:
            if code in (1, 2):
                self.adjust_period(-param if code == 1 else param)
            elif code in (3, 5) and self.target:
                self.raw += max(-self.porta, min(self.porta, self.target - self.raw))
            elif code in (4, 6):
                amplitude = modulation(self.vibrato_shape, self.vibrato_phase)
                offset = math.trunc(amplitude * (self.vibrato & 15) / 128)
                self.vibrato_phase = (self.vibrato_phase + (self.vibrato >> 4)) & 63
            if code in (5, 6, 10):
                self.gain = min(64, max(0, self.gain + ((param >> 4) or -value)))
        gain = self.gain
        if code == 7 and phase:
            amplitude = modulation(self.tremolo_shape, self.tremolo_phase)
            gain = min(64, max(0, gain + math.trunc(amplitude * (self.tremolo & 15) / 64)))
            self.tremolo_phase = (self.tremolo_phase + (self.tremolo >> 4)) & 63
        steps = (0, param >> 4, value)[phase % 3] if code == 0 else 0
        self.period = self.frequency(self.raw + offset, steps, self.glissando and code in (3, 5))
        volume = (gain * 15 + 32) // 64
        if attack:
            self.volume = volume
            self.start(writes)
        elif volume != self.volume:
            self.write_volume(writes, volume, self.envelope if volume else 0)
            attack = self.index != 2
        self.tune(writes, self.period, attack)
