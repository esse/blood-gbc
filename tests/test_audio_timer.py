"""Timer clock accuracy, shared clip ownership and single-pass loop boundaries."""

import pytest
from conftest import DEBUG, STATUS, TRAP
from libretro import Libretro
from pyboy import PyBoy
from test_clips import pulse
from tracker import uge

from blood_gbc.driver import build, new_project
from blood_gbc.music import generate, sound


def timed_game(directory, divider, double, clip):
    game = directory / "game"
    new_project(game)
    track = directory / "paced.uge"
    # Cue spacing always exceeds one display frame so no two cues coalesce.
    speed = 8 if divider == 240 else 4
    rows = {n: {0: (33 if n == 0 else 90, 1 if n == 0 else 0, 6, 0)} for n in range(64)}
    track.write_bytes(uge(rows, speed=speed, timer=True, divider=divider))
    report = generate(track, game / "paced.blood", "game.paced", strict=True)
    assert report["ticks"] == 64 * speed and report["timer_divider"] == divider
    track.write_bytes(uge({0: {0: (33, 1, 0, 0)}, 1: {0: (90, 0, 11, 1)}}, speed=8))
    generate(track, game / "regular.blood", "game.regular", strict=True)
    if clip:
        vgm = directory / "borrow.vgm"
        vgm.write_bytes(pulse())
        sound.generate(vgm, game / "borrow.blood", "game.borrow", strict=True)
    (game / "main.blood").write_text(
        """namespace game
pub fn main() {
    provide { gbc.Console } {
        game.paced.play(0)
        DOUBLE
        let elapsed = 0u16
        let cues = 0u8
        while gbc.Console.music_active() != 0 {
            gbc.Console.present()
            elapsed += 1
            if gbc.Console.music_cues() != 0 { cues += 1 }
            CLIP
        }
        gbc.Console.write(0, (elapsed & 255).to_u8())
        gbc.Console.write(1, (elapsed >> 8).to_u8())
        gbc.Console.write(2, cues)
        game.regular.play(0)
        let count = 0u8
        while gbc.Console.music_active() != 0 {
            gbc.Console.present()
            count += 1
        }
        gbc.Console.write(3, count)
        gbc.Console.write(4, 99)
    }
}
""".replace("DOUBLE", "gbc.Console.double_speed()" if double else "").replace(
            "CLIP", "if elapsed == 18 { game.borrow.play(1) }" if clip else ""
        )
    )
    return build(game, directory / "paced.gbc", "PACED", banked=clip), report["frames"]


@pytest.fixture(scope="module", params=[(0, False, False), (211, True, True), (240, False, True)])
def paced(tmp_path_factory, request):
    return timed_game(tmp_path_factory.mktemp("timer"), *request.param)


def verify(debug, expected):
    assert debug[4] == 99, debug
    assert abs(debug[0] + 256 * debug[1] - expected) <= 3, (debug, expected)
    assert debug[2] == 64
    assert 16 <= debug[3] <= 18


def test_pyboy_timer(paced):
    path, frames = paced
    e = PyBoy(str(path), window="null", sound_emulated=True, log_level="ERROR", randomize=True)
    try:
        e.set_emulation_speed(0)
        e.tick(frames + 200, False, True)
        verify(e.memory[DEBUG : DEBUG + 5], frames)
        assert e.memory[STATUS : TRAP + 1] == [2, 0]
        assert e.memory[0xFF07] & 4 == 0
    finally:
        e.stop(save=False)


@pytest.mark.libretro
def test_core_timer(paced, core_path):
    path, frames = paced
    with Libretro(core_path, path) as e:
        e.advance(frames + 120)
        verify(e.read_wram(DEBUG, 5), frames)
        assert e.read_wram(STATUS, 2) == bytes([2, 0])


@pytest.fixture(scope="module")
def fading_loop(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("fading")
    game = tmp / "game"
    new_project(game)
    track = tmp / "loop.uge"
    # Two-tick introduction, then jump back to the second order. The
    # instrument is never retriggered by a new note in the repeating section.
    track.write_bytes(
        uge(
            {
                0: {0: (33, 1, 13, 1)},
                64: {0: (90, 0, 10, 1), 1: (90, 0, 6, 0)},
                65: {0: (90, 0, 11, 2)},
            },
            speed=2,
        )
    )
    report = generate(track, game / "fade.blood", "game.fade", strict=True)
    assert report["frames"] == 6
    (game / "main.blood").write_text("""namespace game
pub fn main() {
    provide { gbc.Console } {
        gbc.Console.present()
        game.fade.play(0)
        let count = 0u8
        while gbc.Console.music_active() != 0 {
            gbc.Console.present()
            count += 1
        }
        gbc.Console.write(0, count)
        game.fade.play(1)
        let cues = 0u8
        for i in 0..110 {
            gbc.Console.present()
            if gbc.Console.music_cues() != 0 { cues += 1 }
        }
        gbc.Console.write(1, cues)
        gbc.Console.write(2, gbc.Console.music_active())
        while gbc.Console.buttons() == 0 { gbc.Console.present() }
    }
}
""")
    return build(game, tmp / "fade.gbc", "FADE", banked=True)


def test_pyboy_fading_loop(fading_loop):
    e = PyBoy(str(fading_loop), window="null", sound_emulated=True, log_level="ERROR")
    try:
        e.set_emulation_speed(0)
        e.tick(260, False, True)
        assert e.memory[DEBUG : DEBUG + 3] == [7, 27, 1]
        assert e.memory[0xFF12] == 0 and not e.sound.ndarray.any()
    finally:
        e.stop(save=False)


@pytest.mark.libretro
def test_core_fading_loop(fading_loop, core_path):
    with Libretro(core_path, fading_loop, capture_audio=True) as e:
        e.advance(155)
        assert e.read_wram(DEBUG, 3) == bytes([7, 27, 1])
        e.audio.clear()
        e.advance(12)
        assert e.audio and not any(e.audio)
