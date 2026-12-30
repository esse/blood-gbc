"""One GB Studio project using the C patch, JavaScript worker and tracker timer."""

import runpy

import pytest
from conftest import ROOT, run_controller
from test_native import needs_sdcc

from blood_gbc.driver import build
from blood_gbc.gbs import import_project


@pytest.fixture(scope="module")
def cart(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("crosswind")
    prepare = runpy.run_path(str(ROOT / "samples/crosswind/prepare.py"))["prepare"]
    source = prepare(tmp / "project")
    game = tmp / "game"
    report = import_project(source, game, strict=True, native=True, javascript=True)
    assert report["native"]["patches"] == [{"plugin": "Airbrake", "target": "src/states/shmup.c"}]
    assert report["native"]["events"] == {"set_weather": 2}
    assert [s["engine"] for s in report["scenes"]] == ["LOGO", "NATIVE", "TOPDOWN"]
    assert report["music"]["aerogram"]["timer_divider"] == 192
    assert report["music"]["aerogram"]["ticks"] == 896
    return build(game, tmp / "crosswind.gbc", "CROSSWIND", banked=True)


def play(advance):
    def x(frame):
        return frame[8] + 256 * frame[9]

    def wait(check, limit=120):
        for _ in range(limit // 4):
            state = advance(4)
            if check(state):
                return state
        raise AssertionError(state)

    assert advance(1)[:6] == [0] * 6
    advance(5, "start")
    assert advance(24)[4] == 1
    advance(5, "a")
    flight = wait(lambda f: f[0] == 1 and f[16] == 6)
    slow = advance(32, "b")
    fast = advance(32)
    assert 0 < x(slow) - x(flight) <= 5, (flight, slow)
    assert x(fast) - x(slow) >= 9, (slow, fast)
    # The scene script loads the actual signed wind profile from JavaScript.
    # No vertical input has been supplied yet.
    gust = advance(38, "b")
    assert 67 <= gust[10] < 80, gust
    for i, (target, y) in enumerate(((128, 80), (256, 48), (392, 80)), 1):
        state = wait(lambda f, target=target: x(f) >= target - 90, 460)
        for _ in range(24):
            if abs(state[10] - y) <= 3:
                break
            state = advance(4, "b", "up" if state[10] > y else "down")
        assert abs(state[10] - y) <= 3, state
        advance(5, "a")
        wait(lambda f, i=i: f[5] == i)
    summit = wait(lambda f: f[0] == 2, 420)
    assert summit[1:3] == [5, 12] and summit[5] == 3
    advance(45, "right")
    assert advance(15)[1] == 11
    for _ in range(2):
        advance(5, "a")
        assert advance(16)[4:6] == [1, 3]
    advance(5, "a")
    assert advance(90)[:6] == [0] * 6


@needs_sdcc
def test_crosswind(cart):
    run_controller(cart, play)


@pytest.mark.libretro
@needs_sdcc
def test_crosswind_libretro(cart, core_path):
    run_controller(cart, play, core_path)
