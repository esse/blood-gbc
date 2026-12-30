"""Actor cutscenes, coordinate queries and collisions from GB Studio and plugins."""

import json

import pytest
from conftest import run_controller
from test_engines import command, on, switch
from test_import import embedded

from blood_gbc import CompileError
from blood_gbc.driver import build
from blood_gbc.gbs import import_project


def position(actor, units="pixels"):
    return command("ACTOR_GET_POSITION", actorId=actor, vectorX="0", vectorY="1", units=units)


def source(tmp):
    path = embedded(tmp, width=48, settings={"startDirection": "right"})
    data = json.loads(path.read_text())
    base = data["scenes"][0]
    walls = [0] * (48 * 18)
    walls[10 * 48 + 13] = 15
    box = {
        "id": "box",
        "spriteSheetId": "player",
        "direction": "left",
        "x": 6,
        "y": 10,
        "moveSpeed": 3,
        "script": [command("ACTOR_PUSH"), position("$self$")],
    }
    plugins = tmp / "plugins/FX/events"
    plugins.mkdir(parents=True)
    (plugins / "eventSlide.js").write_text("""
module.exports = {
  id: "EVENT_SLIDE",
  compile(i, h) {
    h.actorSetActive("box");
    if (i.push) {
      h.actorPush(true);
    } else {
      h.actorSetMovementSpeed(1.5);
      h.actorMoveRelativeByScriptValues("box", -5, -13, [], "diagonal", "pixels", ["x", "y"]);
    }
    h.actorGetPosition("0", "1", "pixels");
  }
};
""")
    (plugins / "eventGate.js").write_text("""
module.exports = {
  id: "EVENT_GATE",
  compile(i, h) {
    h.actorSetActive("gate");
    h.actorSetCollisions(false);
    h.actorSetActive("player");
    h.actorSetMovementSpeed(4);
    h.actorMoveToScriptValues("player", 245, 62, ["actors"], "horizontal", "pixels", []);
    h.actorGetDirection("0");
  }
};
""")
    gate = {
        "id": "gate",
        "spriteSheetId": "player",
        "coordinateType": "pixels",
        "x": 154,
        "y": 62,
        "updateScript": [command("INC_VALUE", variable="0")],
    }
    data["scenes"] = [
        {
            **base,
            "actors": [box],
            "collisions": walls,
            "script": [
                position("box"),
                on("b", command("SLIDE", push=True)),
                on("select", command("SLIDE", push=False)),
                on("up", command("ACTOR_GET_DIRECTION", actorId="box", direction="0")),
                on(
                    "down",
                    command(
                        "SET_VALUE",
                        variable="0",
                        value={"type": "property", "target": "box", "property": "pypos"},
                    ),
                ),
                on("start", switch("dock", 4, 10)),
            ],
        },
        {
            **base,
            "id": "dock",
            "type": "ADVENTURE",
            "actors": [gate],
            "script": [
                command("ACTOR_STOP_UPDATE", actorId="gate"),
                command("ACTOR_SET_POSITION", actorId="player", x=35, y=77, units="pixels"),
                command("ACTOR_SET_MOVEMENT_SPEED", actorId="player", speed=4),
                on(
                    "a",
                    command(
                        "ACTOR_MOVE_TO",
                        actorId="player",
                        x=245,
                        y=62,
                        units="pixels",
                        moveType="diagonal",
                        collideWith=["actors"],
                    ),
                    position("player"),
                ),
                on("b", command("GATE")),
                on(
                    "select",
                    command("ACTOR_SET_POSITION_RELATIVE", actorId="player", x=-1, y=1),
                    position("player", "tiles"),
                ),
                on("up", command("ACTOR_START_UPDATE", actorId="gate")),
                on("down", command("ACTOR_STOP_UPDATE", actorId="gate")),
                on("start", switch("grid", 2, 3)),
            ],
        },
        {
            **base,
            "id": "grid",
            "script": [
                command("ACTOR_SET_POSITION_RELATIVE", actorId="player", units="pixels", x=3, y=2),
                on(
                    "a",
                    command("ACTOR_MOVE_TO", actorId="player", x=35, y=7, moveType="vertical"),
                    command(
                        "ACTOR_MOVE_RELATIVE",
                        actorId="player",
                        units="pixels",
                        x=-17,
                        y=-5,
                        lockDirection=["x", "y"],
                    ),
                    command("ACTOR_GET_DIRECTION", actorId="player", direction="0"),
                ),
                on(
                    "b",
                    command(
                        "ACTOR_SET_DIRECTION",
                        actorId="player",
                        direction={"type": "variable", "value": "0"},
                    ),
                    command("ACTOR_SET_MOVEMENT_SPEED", actorId="player", speed=0.5),
                ),
                on("start", switch("field", 4, 10)),
            ],
        },
    ]
    path.write_text(json.dumps(data))
    return path


@pytest.fixture(scope="module")
def cart(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("actors")
    out = tmp / "port"
    record = import_project(source(tmp), out, strict=True)
    assert record["variables"] == {"0": 0, "1": 1}
    assert (out / "travel.blood").is_file()
    return build(out, tmp / "actors.gbc", "ACTORS", banked=True)


def play(press):
    def tap(key, settle=12):
        press(4, key)
        return press(settle)

    assert press(5)[5] == 48
    assert tap("a", 28)[5] == 64  # push two tiles at 3 px/tick
    assert tap("b", 36)[5] == 88  # push against the wall, including the final partial step
    assert tap("select", 30)[5] == 83
    assert tap("down")[5] == 67
    assert tap("up")[5] == 3  # lockDirection preserved left
    dock = tap("start", 50)
    assert dock[0] == 1 and dock[8:12] == [35, 0, 77, 0]
    blocked = tap("a", 94)
    assert blocked[5] == 138 and blocked[8:12] == [138, 0, 62, 0]
    open_gate = tap("b", 110)
    assert open_gate[5] == 1 and open_gate[8:14] == [245, 0, 62, 0, 173, 0]
    shifted = tap("select", 30)
    assert shifted[5] == 29 and shifted[8:12] == [237, 0, 70, 0]
    assert tap("up")[5] > 4
    counter = tap("down")[5]
    assert press(20)[5] == counter
    grid = tap("start", 45)
    assert grid[0] == 2 and grid[8:12] == [19, 0, 26, 0]
    travel = tap("a", 200)
    assert travel[5] == 1 and travel[8:12] == [7, 1, 51, 0]
    assert tap("b")[3] == 0
    press(3, "right")
    assert press(40)[8:12] == [15, 1, 51, 0]
    assert tap("start", 50)[5] == 48


def test_scripted_travel(cart):
    run_controller(cart, play)


@pytest.mark.libretro
def test_scripted_travel_cores(cart, core_path):
    run_controller(cart, play, core_path)


@pytest.mark.parametrize(
    "arg,value",
    [
        ("collideWith", ["everything"]),
        ("lockDirection", ["z"]),
        ("units", "meters"),
        ("moveType", "float"),
    ],
)
def test_invalid_move(tmp_path, arg, value):
    path = embedded(
        tmp_path,
        scene={"script": [command("ACTOR_MOVE_TO", actorId="player", x=2, y=3, **{arg: value})]},
    )
    with pytest.raises(CompileError):
        import_project(path, tmp_path / "out")


@pytest.mark.parametrize("engine", ["TOPDOWN", "ADVENTURE"])
def test_scoped_plugins_and_single_controller(tmp_path, engine):
    # The plugin can address its owning actor without embedding a project ID.
    events = tmp_path / "plugins/FX/events"
    events.mkdir(parents=True)
    (events / "eventShift.js").write_text("""
module.exports = {
  id: "EVENT_SHIFT",
  compile(input, helpers) {
    const {entity, entityType, sceneIndex, scene, actorSetActive, actorPush} = helpers;
    if (entityType === "actor" && entity.id !== undefined && sceneIndex === 0 && scene.id === "field") {
      actorSetActive(entity.id);
      actorPush(false);
    }
  }
};
""")
    macro = {
        "format": 1,
        "events": {
            "EVENT_SAMPLE": [
                command(
                    "ACTOR_GET_POSITION",
                    actorId={"$entity": "id"},
                    vectorX="0",
                    vectorY="1",
                    units="pixels",
                ),
                command("VARIABLE_MATH", vectorX="0", operation="add", value={"$scene": "width"}),
            ]
        },
    }
    (events.parent / "blood-gbc.json").write_text(json.dumps(macro))
    actor = {
        "id": "parcel",
        "x": 6,
        "y": 10,
        "spriteSheetId": "player",
        "moveSpeed": 2,
        "script": [command("SHIFT"), command("SAMPLE")],
    }
    path = embedded(
        tmp_path, scene={"type": engine, "actors": [actor]}, settings={"startDirection": "right"}
    )
    out = tmp_path / "game"
    import_project(path, out, strict=True)
    cart = build(out, tmp_path / "scope.gbc", "SCOPE", banked=True)

    def play(press):
        assert press(5)[5] == 0
        press(5, "a")
        assert press(45)[5] == 64 + 20

    run_controller(cart, play)
