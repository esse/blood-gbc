"""Small original control sequences for the MOD and UGE tracker interpreters."""

from dataclasses import replace

import pytest
from test_music import timeline
from tracker import mod, uge

from blood_gbc import CompileError
from blood_gbc.music import stream
from blood_gbc.music.formats import Step, read_mod, read_uge
from blood_gbc.music.render import render
from blood_gbc.music.voices import pitch


def periods(frames):
    current = None
    result = []
    for frame in frames:
        if 0x13 in frame:
            current = frame[0x13] + 256 * (frame[0x14] & 7)
        result.append(current)
    return result


def tracker_rows(rows):
    song = read_mod(mod({n: {0: row} for n, row in enumerate(rows)}), convert_speed=False)
    data, elapsed = render(song)
    assert not song.warnings
    assert elapsed == len(rows) * 6
    return timeline(data)[:elapsed]


def test_mod_combined_portamento_and_volume_memory():
    frames = tracker_rows(
        [
            (428, 1, 12, 32),
            (320, 0, 3, 5),
            (0, 0, 5, 0x20),
            (0, 0, 10, 0x01),
            (0, 0, 11, 0),
        ]
    )
    values = periods(frames)
    assert values[0] == values[6] == pitch(24)
    assert values[6] < values[11] == values[12] < values[17]
    assert all(0x12 not in frame for frame in frames[6:12])
    assert [frame[0x12] >> 4 for frame in frames if 0x12 in frame] == [8, 9, 10, 9]


def test_mod_vibrato_tremolo_and_restoring_the_unmodulated_pitch():
    frames = tracker_rows(
        [
            (428, 1, 12, 32),
            (0, 0, 4, 0x84),
            (0, 0, 6, 0x02),
            (0, 0, 7, 0x84),
            (0, 0, 11, 0),
        ]
    )
    values = periods(frames)
    assert len(set(values[6:12])) > 2
    assert len(set(values[12:18])) > 2
    assert values[18:30] == [pitch(24)] * 12
    assert len({frame[0x12] for frame in frames[18:24] if 0x12 in frame}) > 1
    assert frames[23][0x12] == 0x50 and 0x12 not in frames[24]


def test_mod_fine_commands_glissando_and_wave_shapes():
    frames = tracker_rows(
        [
            (428, 1, 14, 0x14),
            (0, 0, 14, 0x24),
            (0, 0, 14, 0x57),
            (0, 0, 14, 0x31),
            (320, 0, 3, 2),
            (0, 0, 14, 0x42),
            (0, 0, 4, 0xC4),
            (0, 0, 14, 0x72),
            (0, 0, 7, 0xC4),
            (0, 0, 11, 0),
        ]
    )
    values = periods(frames)
    assert values[0] > values[6] == pitch(24)
    assert values[12] > values[6]
    assert len(set(values[24:30])) == 1
    assert len(set(values[37:42])) == 2
    assert any(frame.get(0x12, 240) < 240 for frame in frames[49:54])


def test_mod_retrigger_pan_fine_volume_cut_and_delay():
    frames = tracker_rows(
        [
            (428, 1, 8, 255),
            (0, 0, 14, 0x92),
            (0, 0, 14, 0xB8),
            (0, 0, 14, 0xA4),
            (0, 0, 14, 0x80),
            (0, 0, 14, 0xC3),
            (350, 1, 14, 0xD4),
            (0, 0, 11, 0),
        ]
    )
    assert frames[0][0x25] == 0xEF and frames[24][0x25] == 0xFE
    assert [n for n in range(6, 12) if frames[n].get(0x14, 0) & 128] == [8, 10]
    assert frames[12][0x12] == 0xD0 and frames[18][0x12] == 0xE0
    assert frames[33][0x12] == 0
    assert not any(frames[36:40])
    assert frames[40][0x12] == 240 and frames[40][0x14] & 128


def test_loop_counters_hold_and_tracker_tick_resampling():
    rows = {
        0: {0: (428, 1, 14, 0x60)},
        1: {0: (0, 0, 14, 0x62)},
        2: {0: (0, 0, 14, 0xE3)},
        3: {0: (0, 0, 11, 0)},
    }
    # Two rows three times, a four-row hold and a final jump, 66 MOD ticks.
    assert render(read_mod(mod(rows)))[1] == 79
    data, length = render(read_mod(mod(rows), convert_speed=False))
    assert length == 66
    assert [n for n, packet in enumerate(timeline(data)[:length]) if 0x11 in packet] == [0, 12, 24]
    # The high-tempo row still applies all five slide ticks, including
    # updates that land on the same display frame.
    fast = {0: {0: (428, 1, 1, 4), 1: (0, 0, 15, 250)}, 1: {0: (0, 0, 11, 0)}}
    song = read_mod(mod(fast))
    packed, count = render(song)
    assert count == 7
    assert periods(timeline(packed))[2] > pitch(24) + 20
    assert timeline(packed)[0][0x14] & 128
    # Two hundred fifty 50 Hz ticks must not repeatedly lose 0.2 frames/row.
    source = mod({0: {0: (0, 0, 15, 5)}, 49: {0: (0, 0, 11, 0)}})
    assert render(read_mod(source))[1] == 300


def test_mod_unsupported_sample_commands_are_explicit():
    song = read_mod(mod({0: {0: (0, 0, 9, 1), 1: (0, 0, 14, 0), 2: (0, 0, 14, 0xF1)}}))
    assert len(song.warnings) == 3
    assert "sample" in song.warnings[0]
    assert "E0" in song.warnings[1] and "EF" in song.warnings[2]


def test_uge_noise_keeps_temporary_slides_separate_from_tone_portamento():
    rows = {
        0: {3: (24, 1, 1, 2)},
        1: {3: (90, 0, 2, 1)},
        2: {3: (34, 1, 3, 4)},
        3: {3: (90, 0, 3, 4)},
    }
    frames = timeline(render(read_uge(uge(rows, speed=4)))[0])
    polynomial, trace = 0, []
    for frame in frames[:16]:
        polynomial = frame.get(0x22, polynomial)
        trace.append(polynomial)
    # NR43 measured one tick at a time with the GB Studio driver.
    assert trace[:8] == [0x87, 0xC6, 0xC6, 0xC6, 0xC6, 0xD7, 0xD7, 0xD7]
    assert trace[8:] == [0xD7, 0x47, 0x37, 0x27, 0x27, 0x17, 0x07, 0xF6]


def test_uge_subpattern_delay_retriggers_only_on_matching_row_ticks():
    song = read_uge(uge({0: {0: (24, 1, 0, 0)}}, speed=4))
    macro = tuple(Step(i, 0, 7, p) for i, p in enumerate([0, 1, 2, 3, 1, 0, 6, 3]))
    song.instruments[0, 1] = replace(song.instruments[0, 1], macro=macro)
    frames = timeline(render(song)[0])
    assert not song.warnings
    assert [i for i, f in enumerate(frames[:12]) if f.get(0x14, 0) & 128] == [0, 1, 2, 3, 7]


@pytest.mark.parametrize("delay", [0, 4, 6])
@pytest.mark.parametrize("instrument", [0, 1])
def test_uge_skipped_delay_does_not_sound_on_later_rests(delay, instrument):
    rows = {
        0: {0: (25, 1, 0, 0)},
        1: {0: (24, instrument, 7, delay)},
        3: {0: (90, 0, 1, 3)},
    }
    frames = timeline(render(read_uge(uge(rows, speed=4)))[0])
    assert periods(frames)[:13] == [pitch(25)] * 13
    assert all(0x14 not in frame for frame in frames[4:13])
    # The driver's stored period still supplies the next slide.
    assert periods(frames)[13] == pitch(24) + 3


@pytest.mark.parametrize("instrument", [0, 1])
def test_uge_immediate_cut_writes_pitch_with_the_notes_high_mask(instrument):
    rows = {0: {0: (25, 1, 0, 0)}, 1: {0: (24, instrument, 14, 0)}}
    frames = timeline(render(read_uge(uge(rows, speed=4)))[0])
    assert frames[4][0x12] == 0
    assert periods(frames)[4] == pitch(24)
    assert frames[4][0x14] >> 7 == instrument


def test_uge_wave_legato_timbre_and_volume_slide_have_distinct_triggers():
    rows = {0: {2: (25, 1, 0, 0)}, 1: {2: (24, 0, 9, 5)}, 2: {2: (25, 0, 10, 3)}}
    song = read_uge(uge(rows, speed=4, waves={5: bytes([5]) * 32}))
    frames = timeline(render(song)[0])
    assert frames[4][0x30] == 0x55
    assert not frames[4][0x1E] & 128
    assert frames[8][0x1E] & 128


def test_uge_slides_legato_envelope_and_global_counter():
    rows = {
        0: {0: (24, 1, 1, 3)},
        1: {0: (90, 0, 2, 2)},
        2: {0: (35, 1, 3, 7)},
        3: {0: (33, 1, 4, 0x14)},
        4: {0: (90, 0, 0, 0x37)},
        5: {0: (90, 0, 10, 1)},
        6: {0: (35, 1, 7, 2)},
        7: {0: (90, 0, 14, 1)},
        8: {0: (90, 0, 12, 8)},
        9: {0: (32, 0, 0, 0)},
    }
    frames = timeline(render(read_uge(uge(rows, speed=4)))[0])
    # Reference trace from the driver's actual low/high writes and NR12.
    assert periods(frames)[:20] == [
        1546,
        1549,
        1552,
        1555,
        1555,
        1553,
        1551,
        1549,
        1549,
        1556,
        1563,
        1570,
        1750,
        1750,
        1754,
        1750,
        1849,
        1798,
        1750,
        1849,
    ]
    assert [frames[i][0x12] for i in (20, 24, 29, 32)] == [176, 192, 0, 128]
    assert frames[26][0x14] & 128
    assert not frames[36][0x14] & 128 and 0x12 not in frames[36]


def test_uge_subpattern_pitch_speed_and_silence_runs():
    song = read_uge(uge({0: {0: (24, 1, 0, 0)}, 1: {0: (90, 0, 11, 1)}}, speed=6))
    song.instruments[0, 1] = replace(
        song.instruments[0, 1],
        macro=(
            Step(0, 0, 1, 3),
            Step(None, 0, 1, 3),
            Step(None, 0, 2, 4),
            Step(6, 0, 4, 0x17),
            Step(None, 0, 15, 7),
        ),
    )
    data, ticks = render(song)
    assert not song.warnings and ticks == 14
    assert periods(timeline(data))[:4] == [1549, 1552, 1548, 1546]
    long, ticks = render(read_uge(uge({0: {0: (90, 0, 15, 0), 1: (90, 0, 11, 1)}})))
    assert ticks == 256 and [p[0] for _, p in stream.packets(long)] == [255, 1]


def test_once_end_and_steady_loop_are_independent():
    rows = {
        0: {0: (33, 1, 0, 0)},
        64: {0: (90, 0, 10, 1)},
        65: {0: (90, 0, 11, 2)},
    }
    data, first = render(read_uge(uge(rows, speed=1)))
    size, loop, stop, divisor = stream.header(data)
    assert first == 66 and divisor == 0 and stop < loop < len(data) - size
    assert [f[0x12] for f in timeline(data) if 0x12 in f] == [v << 4 for v in range(12, -1, -1)]
    lines = stream.assemble("Track", data, True)
    assert lines.count("    db 0, 0") == 2


@pytest.mark.parametrize("stop,divisor", [(0, 0), (1, 0), (5, 0), (4, 15), (4, 257)])
def test_bad_extended_audio_headers(stop, divisor):
    data = stream.EXTENDED.pack(stream.EXT_MAGIC, 0, stop, divisor) + bytes([1, 1, 0, 1])
    with pytest.raises(CompileError):
        stream.assemble("Track", data, False)
