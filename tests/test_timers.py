"""Timer dispatch is synchronous, scene-local and independent of controller pause."""

import json

import pytest
from conftest import run_controller
from test_engines import command, on, switch
from test_import import embedded

from blood_gbc import CompileError
from blood_gbc.driver import build
from blood_gbc.gbs import import_project
from blood_gbc.gbs.timers import interval


def timer(slot, *body, **args):
    return {**command("SET_TIMER_SCRIPT", timer=slot, **args), "children": {"script": list(body)}}


def add(amount):
    return command("VARIABLE_MATH", vectorX="0", operation="add", value=amount)


def value(n):
    return command("SET_VALUE", variable="0", value=n)


def disable(slot):
    return command("TIMER_DISABLE", timer=slot)


@pytest.fixture(scope="module")
def cart(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("timers")
    path = embedded(tmp, width=48)
    data = json.loads(path.read_text())
    base = data["scenes"][0]
    alarms = [
        {**command("CLOCK"), "children": {"script": [add(1)]}},
        timer(2, add(2), duration=0.5),
        timer(3, add(8), units="frames", frames=48),
        timer(4, add(32), units="frames", frames=64),
    ]
    stop = [disable(i) for i in range(1, 5)]
    data["scenes"] = [
        {
            **base,
            "type": "ADVENTURE",
            "script": [
                value(0),
                command("SCENE_UPDATE_PAUSE"),
                on("a", value(0), *alarms),
                on("b", *stop, command("SCENE_UPDATE_RESUME")),
                on("start", command("TIMER_RESTART", timer=2)),
                on(
                    "up",
                    *stop,
                    value(0),
                    timer(
                        1,
                        add(10),
                        command("WAIT", units="frames", frames=36),
                        add(1),
                        disable(1),
                        duration=0.25,
                    ),
                ),
                on("select", switch("grid", 4, 10)),
            ],
        },
        {
            **base,
            "id": "grid",
            "script": [value(50), on("a", timer(1, switch("end", 4, 10)), timer(2, value(99)))],
        },
        {**base, "id": "end"},
    ]
    events = tmp / "plugins/Bell/events"
    events.mkdir(parents=True)
    (events / "eventClock.js").write_text("""
        module.exports={id:"EVENT_CLOCK", compile(input,h) {
            h.sceneUpdatePause();
            h.timerScriptSet(16,input.script,"",1);
        }};
    """)
    path.write_text(json.dumps(data))
    out = tmp / "game"
    import_project(path, out, strict=True)
    return build(out, tmp / "timers.gbc", "COUNTERS", banked=True)


def play(press):
    def changes(n):
        old = 0
        values = []
        for _ in range(n):
            new = press(1, "right")[5]
            if new != old:
                values.append(new - old)
                old = new
        return values

    assert press(39, "right")[8] == 32
    press(4, "a")
    assert changes(132)[:8] == [1, 3, 9, 35, 1, 11, 1, 35]
    assert press(6)[8] == 32
    stopped = press(6, "b")
    assert press(25, "right")[8] > 32
    assert press(50)[5] == stopped[5]
    press(4, "a")
    for _ in range(23):
        if press(1)[5] == 1:
            break
    else:
        pytest.fail("first timer did not fire")
    press(4, "start")
    assert press(16)[5] == 2
    assert press(16)[5] == 13
    press(5, "up")
    assert press(19)[5] == 10
    assert press(80)[5] == 11
    press(5, "a")
    press(8)
    press(4, "select")
    s = press(88, "right")
    assert s[0] == 1 and s[1] > 4 and s[5] == 50
    press(8)
    press(4, "a")
    s = press(98)
    assert s[0] == 2 and s[5] == 50


def test_script_timers(cart):
    run_controller(cart, play)


@pytest.mark.libretro
def test_script_timers_cores(cart, core_path):
    run_controller(cart, play, core_path)


def test_timer_values():
    assert [
        interval({"units": "frames", "frames": i}) for i in (0, 23, 24, 39, 40, 3600, 65535)
    ] == [1, 1, 2, 2, 3, 225, 255]
    assert interval({"duration": 0.5}) == 2
    assert interval({"duration": 0.39}) == 2
    with pytest.raises(CompileError, match="timer"):
        interval({"duration": float("inf")})


@pytest.mark.parametrize(
    "event",
    [
        timer(0),
        timer(5),
        timer(1, units="ticks"),
        timer(1, duration=-1),
        timer(1, frames=0.1, units="frames"),
    ],
)
def test_bad_timer(tmp_path, event):
    path = embedded(tmp_path, scene={"script": [event]})
    with pytest.raises(CompileError, match="timer"):
        import_project(path, tmp_path / "bad")
