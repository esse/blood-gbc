"""Tracker files, banked playback, music event delivery and actual APU samples."""

import json
import re

import numpy as np
import pytest
from conftest import DEBUG, FRAMES, STATUS, TRAP, pyboy
from libretro import Libretro
from pyboy import PyBoy
from test_import import embedded
from tracker import mod, uge

from blood_gbc import CompileError
from blood_gbc.cli import main
from blood_gbc.driver import build, new_project
from blood_gbc.gbs import import_project
from blood_gbc.music import generate, stream
from blood_gbc.music.formats import read_mod, read_uge
from blood_gbc.music.render import render

# A pulse at concert A, a second pulse, a user waveform and a noise voice.
ROWS = {
    0: {0: (33, 1, 6, 0), 1: (28, 1, 0, 0), 2: (21, 1, 0, 0), 3: (32, 1, 0, 0)},
    2: {0: (90, 0, 6, 3)},
    3: {0: (90, 0, 11, 1)},
}
MOD_ROWS = {
    0: {0: (428, 1, 0, 0), 1: (428, 2, 0, 0), 2: (856, 15, 0, 0), 3: (428, 16, 0, 0)},
    2: {0: (0, 0, 11, 0)},
}


def timeline(binary):
    frames = []
    for _, packet in stream.packets(binary):
        frames.append(dict(zip(packet[2::2], packet[3::2], strict=True)))
        frames.extend({} for _ in range(packet[0] - 1))
    return frames


@pytest.mark.parametrize("version", range(7))
def test_uge_versions_and_instruments(version):
    song = read_uge(uge({0: {0: (33, 1, 0, 0)}}, version=version))
    assert song.title == "SOUND CHECK"
    assert song.orders == [(0, 1, 2, 3)]
    stream_data, frames = render(song)
    assert frames == 384
    first = timeline(stream_data)[0]
    assert first[0x11] == 128 and first[0x12] == 192
    assert (first[0x14] & 7) * 256 + first[0x13] == 1750


def test_order_tempo_note_delay_panning_cut_and_macro():
    rows = {
        0: {0: (30, 1, 7, 2), 1: (90, 0, 8, 0xF1), 2: (90, 0, 5, 0x42), 3: (90, 0, 15, 4)},
        1: {0: (90, 0, 14, 1), 1: (90, 0, 13, 2)},
        64: {0: (90, 0, 6, 2)},  # skipped by the pattern break above
        65: {0: (30, 1, 6, 3), 1: (90, 0, 11, 2)},
    }
    song = read_uge(uge(rows, macro=True))
    data, frames = render(song)
    ticks = timeline(data)
    # Jump to pattern 2 and break into its second row, then jump back to its first.
    assert frames == 16
    # Subpattern offsets write pitch from tick zero. Only the trigger waits.
    assert ticks[0] == {
        0x10: 0,
        0x11: 128,
        0x12: 192,
        0x13: 158,
        0x14: 6,
        0x24: 0x42,
        0x25: 0xF1,
    }
    assert [f[0x13] + 256 * (f[0x14] & 7) for f in ticks[:4]] == [1694, 1714, 1732, 1694]
    assert [f[0x14] >> 7 for f in ticks[:4]] == [0, 0, 1, 0]
    assert ticks[5][0x12] == 0
    assert ticks[8][0] == 8 and ticks[12][0] == 4
    assert next(packet for loop, packet in stream.packets(data) if loop)[2:4] == bytes([0, 8])


def test_volume_pitch_and_mod_conversion():
    data, frames = render(read_mod(mod(MOD_ROWS)))
    assert frames == 21
    assert render(read_mod(mod(MOD_ROWS), convert_speed=False))[1] == 18
    first = timeline(data)[0]
    assert first[0x11] == 64 and first[0x16] == 128
    assert first[0x1A] == 128 and first[0x23] & 128
    assert len({first[i] for i in range(0x30, 0x40)}) > 6
    song = read_uge(
        uge(
            {
                0: {0: (24, 1, 12, 0x89), 1: (30, 1, 9, 64)},
                1: {0: (90, 0, 1, 3), 1: (90, 0, 2, 4)},
                2: {0: (32, 1, 3, 7), 1: (90, 0, 10, 1)},
                3: {0: (33, 1, 4, 0x14), 1: (90, 0, 0, 0x37)},
            },
            speed=3,
        )
    )
    ticks = timeline(render(song)[0])
    assert ticks[0][0x12] == 0x98 and ticks[0][0x16] == 64
    assert ticks[4][0x13] == (ticks[0][0x13] + 3) % 256
    assert ticks[4][0x18] == (ticks[0][0x18] - 4) % 256
    assert ticks[7][0x13] == (ticks[5][0x13] + 7) % 256 and ticks[6][0x17] == 0xB0
    assert 0x17 not in ticks[7]
    assert ticks[10][0x13] == (ticks[9][0x13] + 4) % 256
    assert ticks[10][0x18] != ticks[11][0x18]


@pytest.mark.parametrize(
    "body",
    [
        b"",
        bytes([1]),
        bytes([0, 0]),
        bytes([1, 1]),
        bytes([1, 1, 0x40, 0]),
        bytes([1, 1, 0, 16]),
        bytes([1, 2, 0x25, 0, 0x25, 0]),
    ],
)
def test_untrusted_music_cannot_write_other_io(body):
    with pytest.raises(CompileError):
        stream.assemble("Track", stream.HEADER.pack(stream.MAGIC, 0) + body, True)


def test_music_cli_and_invalid_data(tmp_path, capsys):
    source = tmp_path / "staff.uge"
    dest = source.with_suffix(".blood")
    source.write_bytes(uge(ROWS, timer=True, divider=241))
    assert main(["music", str(source), "--strict"]) == 1
    assert not dest.exists() and "256 Hz" in capsys.readouterr().err
    source.write_bytes(uge(ROWS, timer=True))
    assert main(["music", str(source), "--strict"]) == 0
    source.write_bytes(uge(ROWS))
    assert main(["music", str(source)]) == 0
    assert "game.music.play(1)" in capsys.readouterr().out
    assert main(["music", str(source), "--check"]) == 0
    dest.write_text("hand written")
    assert main(["music", str(source)]) == 1 and dest.read_text() == "hand written"
    for raw in (
        bytes([7, 0, 0, 0]),
        uge(ROWS, speed=0),
        uge(ROWS)[:-90],
        uge({0: {0: (97, 1, 0, 0)}}),
    ):
        with pytest.raises(CompileError):
            read_uge(raw)
    for raw in (b"", mod(MOD_ROWS)[:-1], mod({})[:1080] + b"8CHN" + bytes(1024)):
        with pytest.raises(CompileError):
            read_mod(raw)


@pytest.fixture(scope="module", params=["uge", "mod"])
def tracker_rom(request, tmp_path_factory):
    directory = tmp_path_factory.mktemp("track")
    project = directory / "game"
    new_project(project)
    source = directory / ("sound." + request.param)
    source.write_bytes(uge(ROWS) if request.param == "uge" else mod(MOD_ROWS))
    report = generate(source, project / "song.blood", "game.song", strict=True)
    assert report["frames"] in (21, 24)
    (project / "main.blood").write_text("""namespace game
pub fn main() {
    provide { gbc.Console } {
        game.song.play(1)
        for i in 0..400 {
            gbc.Console.present()
            gbc.Console.write(0, gbc.Console.music_active())
            gbc.Console.write(1, gbc.Console.music_cues())
            if i == 150 { gbc.Console.music_channels(1) }
            if i == 230 { gbc.Console.music_stop() }
        }
    }
}
""")
    return build(
        project, directory / "song.gbc", "AUDIO", banked=request.param == "uge"
    ), request.param


def test_pyboy_tracker_channels_and_stop(tracker_rom):
    path, kind = tracker_rom
    emu = PyBoy(str(path), window="null", sound_emulated=True, log_level="ERROR")
    try:
        emu.set_emulation_speed(0)
        emu.tick(160, False, True)
        assert emu.memory[0xFF26] & 15 == 15
        assert emu.memory[0xFF25] == 0xFF
        assert np.ptp(emu.sound.ndarray[:, 0]) > 0
        emu.tick(100, False, True)
        assert emu.memory[0xFF25] == 0x11
        samples = []
        for _ in range(24):
            emu.tick(1, False, True)
            samples.append(emu.sound.ndarray[:, 0].copy())
        pcm = np.concatenate(samples)
        # One pulse is routed to both speakers. Count rising and falling edges.
        hz = np.count_nonzero(np.diff(pcm > pcm.mean())) * 60 / 48
        assert abs(hz - (440 if kind == "uge" else 262)) < 9
        emu.tick(70, False, True)
        assert emu.memory[DEBUG] == 0 and emu.memory[TRAP] == 0
        assert emu.memory[0xFF26] & 128 == 0 and not emu.sound.ndarray.any()
    finally:
        emu.stop(save=False)


@pytest.mark.libretro
def test_tracker_libretro_samples(tracker_rom, core_path):
    path, kind = tracker_rom
    with Libretro(core_path, path, capture_audio=True) as other:
        other.advance(120)
        assert other.regions[0xC000][0x100] == 1
        assert np.std(np.frombuffer(bytes(other.audio), dtype=np.int16)) > 50
        other.advance(65)
        other.audio.clear()
        other.advance(30)
        pcm = np.frombuffer(bytes(other.audio), dtype=np.int16).reshape(-1, 2)
        assert np.std(pcm[:, 0]) > 50
        hz = np.count_nonzero(np.diff(pcm[:, 0] > pcm[:, 0].mean())) * 32768 / (2 * len(pcm))
        assert abs(hz - (440 if kind == "uge" else 262)) < 9
        other.advance(62)
        other.audio.clear()
        other.advance(8)
        assert other.regions[0xC000][0x100] == 0
        assert other.audio and not any(other.audio)


def test_music_event_callbacks_and_stop(tmp_path):
    def event(command, **args):
        return {"command": command, "args": args}

    handler = event("EVENT_SET_MUSIC_ROUTINE", routine=0)
    handler["children"] = {"true": [event("EVENT_INC_VALUE", variable="0")]}
    project = embedded(
        tmp_path,
        scene={
            "script": [
                handler,
                event("EVENT_MUSIC_PLAY", musicId="cue", loop=True),
                event("EVENT_MUTE_CHANNEL", channels=[0, 2]),
            ],
            "triggers": [
                {
                    "id": "quiet",
                    "x": 7,
                    "y": 10,
                    "width": 1,
                    "height": 1,
                    "script": [event("EVENT_MUSIC_STOP")],
                }
            ],
        },
    )
    path = tmp_path / "assets/music"
    path.mkdir()
    (path / "signal.uge").write_bytes(uge(ROWS))
    obj = json.loads(project.read_text())
    obj["music"] = [{"id": "cue", "filename": "signal.uge"}]
    project.write_text(json.dumps(obj))
    dest = tmp_path / "game"
    report = import_project(project, dest, strict=True)
    assert report["music"]["cue"]["frames"] == 24
    assert (dest / "track0.blood").is_file()
    with pyboy(build(dest, tmp_path / "port.gbc", "PORT", banked=True), frames=260) as emu:
        value = emu.memory[DEBUG + 5]
        assert value > 0 and emu.memory[0xC0F9] == 0xAA
        emu.tick(72, False, False)
        assert emu.memory[DEBUG + 5] == value + 3
        emu.button("right", delay=40)
        emu.tick(65, False, False)
        assert emu.memory[0xC0F0] == 0
        value = emu.memory[DEBUG + 5]
        emu.tick(72, False, False)
        assert emu.memory[DEBUG + 5] == value


def test_banked_stream_and_interrupt_during_non_yielding_code(tmp_path):
    # Force two >8 KiB far continuations. The program spends the entire song
    # inside a polling loop, so VBlank must run independently of present().
    data = bytearray(stream.HEADER.pack(stream.MAGIC, 0))
    packet = bytes([1, 16]) + bytes(v for i in range(16) for v in (0x30 + i, i))
    data.extend(packet * 500)
    data.extend([1, 1, 0, 4])
    src = tmp_path / "game.blood"
    src.write_text(
        """namespace game
pub fn main() {
    provide { gbc.Console } {
        gbc.Console.present()
        gbc.Console.music_play("""
        + stream.literal(data)
        + """, 0)
        while gbc.Console.music_active() != 0 {
            gbc.Console.write(0, 7)
        }
        gbc.Console.write(1, gbc.Console.music_cues())
    }
}
"""
    )
    path = build(src, tmp_path / "long.gbc", "LONG", banked=True)
    symbols = path.with_suffix(".sym").read_text()
    banks = set(re.findall(r"^([0-9a-f]+):[0-9a-f]+ Track0(?:_Part\d+)?$", symbols, re.MULTILINE))
    assert len(banks) >= 2
    with pyboy(path, frames=160) as emu:
        assert emu.memory[DEBUG] == 7 and emu.memory[STATUS] == 1
        emu.tick(390, False, False)
        assert emu.memory[STATUS] == 1
        emu.tick(70, False, False)
        assert emu.memory[STATUS : TRAP + 1] == [2, 0]
        assert emu.memory[DEBUG : DEBUG + 2] == [7, 4]
        assert emu.memory[FRAMES : FRAMES + 2] == [2, 0]
