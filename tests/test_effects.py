"""Measure borrowed tracker channels before, during and after a sound effect."""

import json

import numpy as np
import pytest
from conftest import DEBUG, STATUS, TRAP
from libretro import Libretro
from pyboy import PyBoy
from test_engines import command, on
from test_import import embedded
from tracker import uge

from blood_gbc import CompileError
from blood_gbc.driver import build
from blood_gbc.gbs import import_project

FRAMES = 0xC0D8
MUSIC = 0xC0F0


@pytest.fixture(scope="module")
def effects(tmp_path_factory):
    directory = tmp_path_factory.mktemp("effects")
    play = command("MUSIC_PLAY", musicId="cue", loop=True)
    source = embedded(
        directory,
        scene={
            "type": "LOGO",
            "script": [
                play,
                on(
                    "a",
                    command(
                        "SOUND_PLAY_EFFECT",
                        type="tone",
                        frequency=660,
                        duration=1,
                        priority="high",
                        wait=False,
                    ),
                ),
                on(
                    "b",
                    command(
                        "SOUND_PLAY_EFFECT",
                        type="beep",
                        pitch=6,
                        duration=0.25,
                        priority="low",
                        wait=False,
                    ),
                ),
                on(
                    "up",
                    command("SOUND_PLAY_EFFECT", type="crash", duration=0.5, wait=True),
                    command("INC_VALUE", variable="0"),
                ),
                on("select", command("MUSIC_STOP")),
                on("start", play),
            ],
        },
    )
    path = directory / "assets/music"
    path.mkdir()
    # Retrigger the pulse frequently enough that the effect has to mask
    # several writes and preserve the tracker's current register values.
    (path / "signal.uge").write_bytes(uge({0: {0: (33, 1, 0, 0)}, 1: {0: (90, 0, 11, 1)}}))
    obj = json.loads(source.read_text())
    obj["music"] = [{"id": "cue", "filename": "signal.uge"}]
    source.write_text(json.dumps(obj))
    dest = directory / "game"
    import_project(source, dest, strict=True)
    return build(dest, directory / "effects.gbc", "EFFECTS", banked=True)


def exercise(press, read, measure):
    assert read(MUSIC) == 1
    assert abs(measure() - 440) < 10
    press("a")
    assert read(FRAMES + 1) == 2 and read(FRAMES + 2) == 0x10
    assert 52 <= read(FRAMES) <= 58
    press("b")
    assert read(FRAMES + 1) == 2 and read(FRAMES + 2) == 0x10
    assert abs(measure() - 660) < 13
    press(None, 45)
    assert read(FRAMES) == 0 and read(FRAMES + 3) == 0 and read(MUSIC) == 1
    assert abs(measure() - 440) < 10
    press("a")
    press("select")
    assert read(MUSIC) == 0 and read(FRAMES) > 0
    assert abs(measure() - 660) < 13
    press(None, 60)
    assert read(FRAMES) == 0 and read(MUSIC) == 0
    press("b")
    assert read(FRAMES + 2) == 0x20 and read(FRAMES + 3) == 0x88
    press(None, 20)
    assert read(FRAMES) == 0
    press("up")
    assert read(FRAMES) > 0 and read(DEBUG + 5) == 0
    press(None, 35)
    assert read(FRAMES) == 0 and read(DEBUG + 5) == 1
    press("start")
    assert read(MUSIC) == 1 and abs(measure() - 440) < 10
    assert read(STATUS) == 1 and read(TRAP) == 0


def test_pyboy_effect_priority_and_restore(effects):
    e = PyBoy(str(effects), window="null", sound_emulated=True, log_level="ERROR")
    try:
        e.set_emulation_speed(0)
        e.tick(205, False, True)

        def press(name, n=6):
            if name:
                e.button(name, delay=3)
            e.tick(n, False, True)

        def measure():
            samples = []
            for _ in range(20):
                e.tick(1, False, True)
                samples.append(e.sound.ndarray[:, 0].copy())
            pcm = np.concatenate(samples)
            return np.count_nonzero(np.diff(pcm > pcm.mean())) * 60 / 40

        exercise(press, lambda address: e.memory[address], measure)
    finally:
        e.stop(save=False)


@pytest.mark.libretro
def test_effect_libretro(effects, core_path):
    with Libretro(core_path, effects, capture_audio=True) as other:
        other.advance(165)
        ram = other.regions[0xC000]

        def press(name, n=6):
            if name:
                other.advance(3, name)
                n -= 3
            other.advance(n)

        def measure():
            other.audio.clear()
            other.advance(20)
            samples = np.frombuffer(bytes(other.audio), dtype=np.int16).reshape(-1, 2)[:, 0]
            return np.count_nonzero(np.diff(samples > samples.mean())) * 32768 / (2 * len(samples))

        exercise(press, lambda address: ram[address - 0xC000], measure)


@pytest.mark.parametrize("strict", [False, True])
def test_unresolved_sound_id_is_diagnosed(tmp_path, strict):
    project = embedded(
        tmp_path, scene={"script": [command("SOUND_PLAY_EFFECT", type="custom.wav")]}
    )
    with pytest.raises(CompileError, match="external sound asset"):
        import_project(project, tmp_path / "out", strict=strict)
