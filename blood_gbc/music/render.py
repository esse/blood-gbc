"""Execute tracker rows and encode the introduction and repeating section."""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction

from .. import CompileError
from . import stream
from .formats import Song
from .mod import ModChannel
from .voices import Channel, NoiseChannel

MAX_FRAMES = 60 * 60 * 60 * 2  # two hours at the display clock


@dataclass
class Clock:
    speed: int
    order: int = 0
    row: int = 0
    counter: int = 0
    phase_mask: int = 0
    bpm: int = 125
    pan: int = 0xFF
    remainder: Fraction = Fraction()
    hold: int = 0
    jump: int | None = None
    skip: int | None = None
    repeat: int | None = None
    stop: bool = False
    markers: list[int] = field(default_factory=lambda: [0] * 4)
    remaining: list[int] = field(default_factory=lambda: [0] * 4)

    def position(self):
        return self.order, self.row, tuple(self.remaining)

    def state(self, channels):
        return (
            self.speed,
            self.bpm,
            self.pan,
            self.remainder,
            self.counter & self.phase_mask,
            tuple(self.markers),
            tuple(tuple(vars(channel).values()) for channel in channels),
        )

    def pattern_loop(self, channel, count):
        if not count:
            self.markers[channel] = self.row
            return
        left = self.remaining[channel]
        self.remaining[channel] = left - 1 if left else count
        if self.remaining[channel]:
            self.repeat = self.markers[channel]

    def advance(self, song):
        if self.skip is not None and self.skip >= 64:
            raise CompileError("tracker pattern break outside rows 1..64")
        if self.jump is not None or self.skip is not None or self.row == 63 and self.repeat is None:
            self.order = self.jump if self.jump is not None else self.order + 1
            self.row = self.skip or 0
            if self.order >= len(song.orders):
                if self.order > len(song.orders):
                    song.warn(f"position jump outside the order list at {self.order + 1}")
                self.order = 0
            self.markers = [0] * 4
            self.remaining = [0] * 4
        else:
            self.row = self.repeat if self.repeat is not None else self.row + 1
        self.jump = self.skip = self.repeat = None
        self.hold = 0


def packet(song, writes):
    pairs = [(0, writes[0])] if 0 in writes else []
    # A macro may request a new waveform after changing pitch or level.
    # Always disable the DAC and finish the upload before enabling or triggering it.
    waveform = writes.get(-1)
    for reg, value in writes.items():
        if waveform is not None and (reg == -1 or 0x1A <= reg <= 0x1E):
            pairs.append((0x1A, 0))
            pairs.extend(enumerate(song.waves[waveform], start=0x30))
            pairs.append((0x1A, writes[0x1A]))
            waveform = None
        if reg > 0 and not (reg == 0x1A and -1 in writes):
            pairs.append((reg, value))
    if len(pairs) > stream.MAX_WRITES:
        raise CompileError("too many APU writes in one frame")
    return bytes([1, len(pairs), *(n for pair in pairs for n in pair)])


def row_packets(song, clock, channels, cells):
    """Run effects on tracker ticks. Only the resulting writes are resampled."""
    writes = {}
    tick = 0
    duration = 1
    while True:
        for channel, cell in zip(channels, cells, strict=True):
            channel.tick(song, writes, clock, cell, tick)
        if song.format == "MOD":
            if not tick:
                ticks = clock.speed * (1 + clock.hold)
                time = Fraction(ticks * (150 if song.convert_speed else 125), clock.bpm)
                time += clock.remainder
                frames = int(time)
                clock.remainder = time - frames
                if not frames:
                    song.warn("MOD row is shorter than one display frame")
                    frames = 1
            duration = (tick + 1) * frames // ticks - tick * frames // ticks
            done = tick + 1 == ticks
        else:
            clock.counter = (clock.counter + 1) & 255
            done = tick + 1 == clock.speed
            if not done and tick >= 255:
                raise CompileError("instrument speed change prevents the row from finishing")
        if duration:
            yield writes, duration
            writes = {}
        if done:
            return
        tick += 1


def write_row(song, clock, channels, data):
    cells = [song.patterns[p][clock.row] for p in song.orders[clock.order]]
    last = None
    total = 0
    for writes, duration in row_packets(song, clock, channels, cells):
        total += duration
        if writes or last is None or data[last] + duration > 255:
            last = len(data)
            data.extend(packet(song, writes))
            data[last] = duration
        else:
            data[last] += duration
    return total


def trim_loop(data, starts, index):
    # A note at the top of a pattern often replaces all incoming state. If
    # whole passes are identical, rotate the loop back over those duplicates.
    while index:
        before = data[starts[index - 1] : starts[index]]
        if before != data[starts[-2] : starts[-1]]:
            break
        del data[starts[-2] :]
        starts.pop()
        index -= 1
    return starts[index]


def render(song: Song) -> tuple[bytes, int]:
    """Compile the first traversal, then find the repeating playback state."""
    if song.format == "MOD":
        channels = [ModChannel(i) for i in range(4)]
    else:
        channels = [Channel(0), Channel(1), Channel(2), NoiseChannel(3)]
    clock = Clock(song.speed)
    limit = 7200 * 4096 // song.timer_divisor if song.timer_divisor else MAX_FRAMES
    data = bytearray()
    visited = {}
    anchor = None
    states = {}
    starts = []
    elapsed = 0
    while True:
        position = clock.position()
        if anchor is None and position in visited:
            anchor = position
            starts.append(visited[position])
            first = elapsed
        if anchor is None:
            visited[position] = len(data)
        elif position == anchor:
            state = clock.state(channels)
            starts.append(len(data))
            if state in states:
                loop = trim_loop(data, starts, states[state])
                stop = starts[1]
                break
            states[state] = len(starts) - 1
        elapsed += write_row(song, clock, channels, data)
        if len(data) + stream.EXTENDED.size > stream.MAX_BYTES or elapsed > limit:
            if anchor is not None:
                # A nonconvergent slide or very long phase cycle must not
                # invalidate a playable first traversal.
                song.warn("loop state exceeds the playback budget, repeating the last full pass")
                del data[starts[-1] :]
                loop, stop = starts[-2], starts[1]
                break
            if elapsed > limit:
                raise CompileError("tracker sequence exceeds two hours")
            raise CompileError("compiled music stream exceeds 2 MiB")
        if clock.stop:
            loop, stop, first = 0, len(data), elapsed
            break
        clock.advance(song)
    if stop == len(data) and not song.timer_divisor:
        prefix = stream.HEADER.pack(stream.MAGIC, loop)
    else:
        prefix = stream.EXTENDED.pack(stream.EXT_MAGIC, loop, stop, song.timer_divisor)
    return prefix + data, first
