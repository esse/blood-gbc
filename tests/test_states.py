"""State-specific input, physics and callback lifetimes in the imported game."""

import json

import pytest
from conftest import run_controller
from test_engines import command, on, switch
from test_import import embedded

from blood_gbc import CompileError
from blood_gbc.driver import build
from blood_gbc.gbs import import_project


def write(value):
    return command("SET_VALUE", variable="0", value=value)


def set_state(mode, name):
    return command(mode + "_STATE_SET", state=name)


def listen(mode, event, *body):
    return {
        **command("SET_" + mode + "_CALLBACK_SCRIPT", event=event),
        "children": {"script": list(body)},
    }


def remove(mode, event):
    return command("REMOVE_" + mode + "_CALLBACK_SCRIPT", event=event)


@pytest.fixture(scope="module")
def cart(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("states")
    path = embedded(tmp, width=48, settings={"startX": 16, "startDirection": "right"})
    data = json.loads(path.read_text())
    base = data["scenes"][0]
    adv, plat = "ADVENTURE", "PLATFORMER"
    add = command("INC_VALUE", variable="0")
    ground = [0] * (48 * 15) + [15] * (48 * 3)
    level = {**base, "type": "PLATFORM", "collisions": ground}
    data["scenes"] = [
        {
            **base,
            "type": adv,
            "script": [
                write(0),
                command("ACTOR_SET_MOVEMENT_SPEED", actorId="player", speed=2),
                listen(adv, "knockbackStart", write(1)),
                listen(adv, "knockbackEnd", write(2)),
                listen(adv, "groundStart", add),
                listen(adv, "blankStart", write(4)),
                listen(adv, "blankEnd", write(5)),
                listen(adv, "dashStart", write(7)),
                listen(adv, "dashEnd", write(8)),
                listen(adv, "dashReady", write(10)),
                on("a", set_state(adv, "knockback")),
                on("b", set_state(adv, "blank")),
                on("start", set_state(adv, "ground")),
                on("up", set_state(adv, "dash")),
                on("down", remove(adv, "dashReady")),
                on("select", switch("jump", 16, 14)),
            ],
        },
        {
            **level,
            "id": "jump",
            "script": [
                write(0),
                listen(plat, "jumpStart", write(11)),
                listen(plat, "jumpEnd", write(12)),
                listen(plat, "fallStart", add),
                listen(plat, "groundStart", write(14)),
                listen(plat, "runStart", write(15)),
                listen(plat, "knockbackStart", write(16)),
                listen(plat, "blankStart", write(17)),
                on("up", set_state(plat, "knockback")),
                on("down", set_state(plat, "blank")),
                on("start", set_state(plat, "ground")),
                on("left", command("SPRING")),
                on("select", switch("free", 16, 14)),
            ],
        },
        {
            **level,
            "id": "free",
            "script": [
                write(21),
                on("a", set_state(plat, "jump")),
                on("b", command("ENGINE_FIELD_STORE", engineFieldKey="plat_state", value="0")),
                on(
                    "start",
                    listen(plat, "jumpEnd", switch("done", 3, 10)),
                    listen(plat, "fallStart", write(99)),
                ),
            ],
        },
        {**base, "type": adv, "id": "done"},
    ]
    data["engineFieldValues"] = [
        {"id": "FEAT_ADVENTURE_DASH", "value": 1},
        {"id": "adv_dash_frames", "value": 8},
        {"id": "adv_dash_dist", "value": 512},
        {"id": "adv_dash_ready_frames", "value": 12},
        {"id": "plat_knockback_frames", "value": 15},
    ]
    plugins = tmp / "plugins/Jump/events"
    plugins.mkdir(parents=True)
    (plugins / "eventSpring.js").write_text(
        'module.exports = {id:"EVENT_SPRING", compile(i,h){h.playerBounce("high");}};'
    )
    path.write_text(json.dumps(data))
    out = tmp / "game"
    import_project(path, out, strict=True)
    return build(out, tmp / "states.gbc", "ACTIONS", banked=True)


def play(press):
    def x(s):
        return int.from_bytes(s[8:10], "little")

    assert press(5)[5] == 0
    hit = press(5, "a")
    assert hit[5] == 1 and x(hit) < 128
    normal = press(20)
    assert normal[5] == 3 and x(normal) == 113
    assert press(4, "b")[5] == 4
    assert x(press(20, "right")) == 113
    assert press(5, "start")[5] == 6
    assert press(5, "up")[5] == 7
    end = press(8)
    assert x(end) == 145 and end[5] == 9
    assert press(20)[5] == 10
    press(4, "down")
    press(6)
    press(4, "up")
    assert press(30)[5] == 9
    press(4, "select")
    s = press(60)
    assert s[0] == 1 and s[17] == 1
    assert press(5, "right", "b")[5] == 15
    assert press(6)[5] == 14
    s = press(5, "a")
    assert s[5] == 11 and s[10] < 112
    assert any(press(1)[5] == 13 for _ in range(35))
    assert press(54)[5] == 14
    s = press(5, "left")
    assert s[5] == 11 and s[10] < 101
    s = press(55)
    assert s[5] == 14
    hit = press(6, "up")
    assert hit[5] == 16 and x(hit) < x(s) and hit[10] < 110
    assert press(50)[5] == 14
    s = press(4, "down")
    assert s[5] == 17
    assert press(25, "right", "a")[8:12] == s[8:12]
    assert press(6, "start")[5] == 14
    press(5, "select")
    assert press(52)[5] == 21
    s = press(4, "a")
    assert s[5] == 21 and s[10] < 112
    assert press(3, "b")[5] == 2
    assert press(60)[5] == 2
    assert press(3, "b")[5] == 1
    press(4, "start")
    press(5)
    press(4, "a")
    result = press(70)
    assert result[0] == 3 and result[5] == 1


def test_transitions(cart):
    run_controller(cart, play)


@pytest.mark.libretro
def test_transitions_cores(cart, core_path):
    run_controller(cart, play, core_path)


@pytest.mark.parametrize(
    "event",
    [
        set_state("ADVENTURE", "bypass"),
        listen("ADVENTURE", "jumpStart", write(10)),
    ],
)
def test_bad_event(tmp_path, event):
    path = embedded(tmp_path, scene={"type": "ADVENTURE", "script": [event]})
    with pytest.raises(CompileError, match="unknown ADVENTURE"):
        import_project(path, tmp_path / "bad")


def test_disabled_state_warning(tmp_path):
    path = embedded(
        tmp_path, scene={"type": "ADVENTURE", "script": [set_state("ADVENTURE", "dash")]}
    )
    with pytest.raises(CompileError, match="FEAT_ADVENTURE_DASH is disabled"):
        import_project(path, tmp_path / "game", strict=True)
