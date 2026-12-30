"""UGE channel-dependent effect 9, wave volume and instrument subpatterns."""

from dataclasses import replace

import numpy as np
import pytest
from conftest import DEBUG, TRAP
from libretro import Libretro
from pyboy import PyBoy
from test_music import timeline
from tracker import uge

from blood_gbc import CompileError
from blood_gbc.driver import build, new_project
from blood_gbc.music import generate, stream
from blood_gbc.music.formats import Step, read_uge
from blood_gbc.music.render import render

# One or two square cycles per wave table make selection measurable in the audio.
WAVES = {0: bytes([0] * 16 + [15] * 16), 1: bytes([0] * 8 + [15] * 8) * 2}
ROWS = {
    0: {0: (90, 0, 6, 0), 1: (28, 1, 0, 0), 2: (33, 1, 0, 0), 3: (36, 1, 0, 0)},
    1: {0: (90, 0, 6, 1), 2: (90, 0, 9, 1), 3: (90, 0, 9, 8)},
    2: {0: (90, 0, 6, 2), 2: (90, 0, 9, 0), 3: (90, 0, 9, 0)},
    3: {0: (90, 0, 11, 1)},
}


def test_voice_specific_timbre_and_waveform_upload_order():
    data, _ = render(read_uge(uge(ROWS, waves=WAVES, speed=1)))
    first, second, third, _ = timeline(data)
    assert first[0x16] == 128
    assert 0x16 not in second and 0x16 not in third
    assert first[0x22] & 8 == 0
    assert second[0x22] == first[0x22] | 8
    assert third[0x22] == first[0x22]
    assert [r[0x34] for r in (first, second, third)] == [0, 255, 0]
    for _, packet in list(stream.packets(data))[:3]:
        pairs = list(zip(packet[2::2], packet[3::2], strict=True))
        assert pairs.index((0x1A, 0)) < pairs.index((0x30, 0))
        assert pairs.index((0x3F, 255)) < pairs.index((0x1A, 128))
        assert pairs.index((0x1A, 128)) < next(i for i, (k, _) in enumerate(pairs) if k == 0x1E)


def test_invalid_wave_selection_is_reported(tmp_path):
    source = tmp_path / "invalid.uge"
    source.write_bytes(uge({0: {2: (33, 1, 9, 16)}}))
    with pytest.raises(CompileError, match="waveform 16"):
        generate(source, source.with_suffix(".blood"), "game.sound", strict=True)


def test_wave_levels_change_without_retrigger():
    rows = {i: {2: (33 if i == 0 else 90, 1 if i == 0 else 0, 12, i)} for i in range(16)}
    frames = timeline(render(read_uge(uge(rows, speed=1)))[0])
    assert [f[0x1C] >> 5 for f in frames[:16]] == [0] + [3] * 4 + [2] * 5 + [1] * 6
    assert all(0x1E not in frame for frame in frames[1:])


def test_subpatterns_change_timbre_levels_pan_and_volume():
    song = read_uge(uge({0: {0: (33, 1, 0, 0), 2: (33, 1, 0, 0), 3: (32, 1, 0, 0)}}, waves=WAVES))
    for kind, value in enumerate((0x40, 1, 8)):
        song.instruments[kind, 1] = replace(
            song.instruments[kind, 1],
            macro=(
                Step(0, 0, 9, value),
                Step(7, 0, 12, 6),
                Step(None, 0, 10, 2),
                Step(None, 0, 5, 0x52),
                Step(None, 0, 8, 0x41),
                Step(None, 0, 14, 0),
                Step(None, 0, 14, 3),
            ),
        )
    frames = timeline(render(song)[0])
    assert not song.warnings
    assert frames[0][0x11] == 0x40 and 0x16 not in frames[0]
    assert frames[0][0x34] == 255 and frames[0][0x22] & 8
    assert frames[1][0x12] == 0x60 and frames[1][0x1C] == 0x40
    # A02 slides the NR32 readback nibble (0xD), then writes just bits 5 and 6.
    assert frames[2][0x12] == 0x40 and frames[2][0x1C] == 0x20
    assert frames[2][0x13] == frames[1][0x13] != frames[0][0x13]
    assert frames[3] == {0x24: 0x52}
    assert frames[4] == {0x25: 0x41}
    # Instrument Exx only cuts on tick zero, regardless of its parameter.
    assert frames[5] == {}
    assert frames[6] == {0x12: 0, 0x1C: 0, 0x21: 0}


@pytest.fixture(scope="module")
def cart(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("waveform")
    project = tmp / "game"
    new_project(project)
    song = tmp / "check.uge"
    song.write_bytes(uge(ROWS, speed=64, waves=WAVES))
    generate(song, project / "song.blood", "game.song", strict=True)
    (project / "main.blood").write_text("""namespace game
pub fn main() {
    provide { gbc.Console } {
        game.song.play(1)
        gbc.Console.music_channels(4)
        for i in 0..800 {
            gbc.Console.present()
            let cue = gbc.Console.music_cues()
            if cue != 0 { gbc.Console.write(0, cue) }
        }
    }
}
""")
    return build(project, tmp / "waveform.gbc", "WAVEFORM", banked=True)


def verify_pitch(samples, hz, rate):
    assert np.std(samples) > 1
    spectrum = np.abs(np.fft.rfft(samples - samples.mean()))
    peak = np.argmax(spectrum) * rate / len(samples)
    assert abs(peak - hz) < 6, (hz, peak)


def test_pyboy_waveform_swap(cart):
    e = PyBoy(str(cart), window="null", sound_emulated=True, log_level="ERROR")
    try:
        e.set_emulation_speed(0)
        e.tick(90, False, True)
        for cue, hz in ((1, 220), (2, 440), (4, 220)):
            for _ in range(300):
                if e.memory[DEBUG] == cue and e.memory[TRAP] == 0:
                    break
                e.tick(1, False, True)
            assert e.memory[DEBUG] == cue
            assert e.memory[0xFF16] & 0xC0 == 0x80
            assert bool(e.memory[0xFF22] & 8) == (cue == 2)
            samples = []
            for _ in range(24):
                e.tick(1, False, True)
                samples.append(e.sound.ndarray[:, 0].copy())
            verify_pitch(np.concatenate(samples), hz, len(samples[0]) * 60)
    finally:
        e.stop(save=False)


@pytest.mark.libretro
def test_libretro_waveform_swap(cart, core_path):
    with Libretro(core_path, cart, capture_audio=True) as e:
        ram = e.regions[0xC000]
        e.advance(5)
        for cue, hz in ((1, 220), (2, 440), (4, 220)):
            for _ in range(300):
                if ram[0x100] == cue and ram[0xA1] == 0:
                    break
                e.advance(1)
            assert ram[0x100] == cue
            e.advance(2)
            e.audio.clear()
            e.advance(24)
            verify_pitch(np.frombuffer(bytes(e.audio), dtype=np.int16)[::2], hz, 32768)


def test_waveform_macro_during_delayed_first_trigger():
    song = read_uge(uge({0: {2: (33, 1, 7, 2)}}, waves=WAVES))
    song.instruments[1, 1] = replace(song.instruments[1, 1], macro=(Step(None, 0, 9, 1),))
    frames = timeline(render(song)[0])
    assert frames[0][0x34] == 255 and 0x1E not in frames[0]
    assert frames[2][0x1E] & 128


def test_waveform_macro_reenables_dac_before_a_simultaneous_pitch_change():
    song = read_uge(uge({0: {2: (33, 1, 0, 0)}}, waves=WAVES))
    macro = (Step(None, 0, 0, 0), Step(7, 0, 9, 1))
    song.instruments[1, 1] = replace(song.instruments[1, 1], macro=macro)
    data, _ = render(song)
    _, packet = list(stream.packets(data))[1]
    writes = list(zip(packet[2::2], packet[3::2], strict=True))
    assert writes[0] == (0x1A, 0)
    assert writes[16:18] == [(0x3F, 255), (0x1A, 128)]
    assert [reg for reg, _ in writes[18:]] == [0x1D, 0x1E]
    assert writes[-1][1] & 128
