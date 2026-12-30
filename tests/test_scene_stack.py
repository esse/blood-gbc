"""Leave and return to grid, continuous and scrolling rooms through saved states."""

import json

import pytest
from conftest import pyboy, run_controller
from test_engines import command, on, switch
from test_import import embedded
from test_scripts import add, assign

from blood_gbc.driver import build
from blood_gbc.gbs import import_project

PUSH = command("SCENE_PUSH_STATE")
POP = command("SCENE_POP_STATE")
RESET = command("SCENE_RESET_STATE")


def source(tmp):
    path = embedded(tmp, width=64)
    data = json.loads(path.read_text())
    folder = tmp / "plugins/Doors/events"
    folder.mkdir(parents=True)
    (folder / "eventDoor.js").write_text("""
module.exports = {
  id: "EVENT_DOOR",
  compile(i, h) {
    if (i.clear) { h.sceneResetState(); }
    else if (i.first) { h.scenePopAllState(0); }
    else if (i.back) { h.scenePopState(0); }
    else { h.scenePushState(); h.sceneSwitch(i.target, 5, 6, "left", 0); }
  }
};
""")
    base = data["scenes"][0]
    data["scenes"] = [
        {
            **base,
            "script": [
                add("0", 1),
                on("a", command("DOOR", target="walk")),
                on("b", POP, assign("0", 99)),
                on(
                    "select",
                    command("ACTOR_SET_POSITION", actorId="player", x=75, y=77, units="pixels"),
                ),
                on("start", switch("fly", 4, 10)),
            ],
        },
        {
            **base,
            "type": "ADVENTURE",
            "id": "walk",
            "script": [
                on("a", PUSH, switch("menu", 0, 0)),
                on("b", command("DOOR", back=True)),
                on("start", command("DOOR", clear=True)),
            ],
        },
        {
            **base,
            "type": "LOGO",
            "id": "menu",
            "script": [on("b", POP), on("a", command("DOOR", first=True))],
        },
        {
            **base,
            "type": "SHMUP",
            "id": "fly",
            "script": [
                on("a", PUSH, switch("menu", 0, 0)),
                on(
                    "b", command("ENGINE_FIELD_SET", engineFieldKey="shooter_scroll_speed", value=0)
                ),
                on("start", RESET, switch("field", 4, 10)),
            ],
        },
    ]
    path.write_text(json.dumps(data))
    return path


@pytest.fixture(scope="module")
def cart(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("scene-stack")
    project = tmp / "port"
    import_project(source(tmp), project, strict=True)
    return build(project, tmp / "stack.gbc", "ROOMS", banked=True)


def play(press):
    def tap(key, settle=35):
        press(3, key)
        return press(settle)

    # Pop on empty stays in the room and terminates the current script.
    assert tap("b")[:6] == [0, 4, 10, 3, 0, 1]
    field = tap("select")
    assert field[8:12] == [75, 0, 77, 0]
    assert tap("a")[:4] == [1, 5, 6, 1]
    press(17, "right")
    walk = press(12)
    assert walk[8] > 45 and walk[3] == 0
    assert tap("a")[0] == 2
    resumed = tap("b")
    assert resumed[:4] == walk[:4] and resumed[8:16] == walk[8:16]
    assert tap("a")[0] == 2
    first = tap("a")
    assert first[0] == 0 and first[5] == 2 and first[8:12] == field[8:12]
    assert tap("b")[5] == 2
    assert tap("a")[0] == 1
    tap("start")
    assert tap("b")[0] == 1
    assert tap("a")[0] == 2 and tap("a")[0] == 1


def flight(press):
    press(3, "start")
    press(134)
    press(5, "b")
    before = press(12)
    assert before[0] == 3 and before[6] > 18
    press(3, "a")
    assert press(45)[0] == 2
    press(3, "b")
    after = press(45)
    assert after[0] == 3 and after[8:16] == before[8:16]


@pytest.mark.parametrize("route", [play, flight])
def test_scene_stack(cart, route):
    run_controller(cart, route)


@pytest.mark.libretro
@pytest.mark.parametrize("route", [play, flight])
def test_scene_stack_cores(cart, route, core_path):
    run_controller(cart, route, core_path)


def test_grid_only_capacity(tmp_path):
    # The ninth push is ignored on a full stack. Pop restores the eighth
    # position. There are no motion or camera fields in a pure grid project.
    steps = []
    for x in range(1, 10):
        steps += [command("ACTOR_SET_POSITION", actorId="player", x=x, y=5), PUSH]
    path = embedded(
        tmp_path, scene={"script": [on("a", *steps, POP), on("b", command("SCENE_POP_ALL_STATE"))]}
    )
    dest = tmp_path / "out"
    import_project(path, dest, strict=True)
    assert not (dest / "controllers.blood").exists()
    with pyboy(build(dest, tmp_path / "game.gbc", "GRID")) as e:
        e.button("a", 3)
        e.tick(120, False, False)
        assert e.memory[0xC101] == 8
        e.button("b", 3)
        e.tick(40, False, False)
        assert e.memory[0xC101] == 1
