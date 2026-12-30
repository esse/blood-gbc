"""Actor interactions, activation flags and relative-position plugin helpers."""

import json

import pytest
from conftest import run_controller
from test_engines import command, on, switch
from test_import import embedded
from test_scripts import add, assign, script, variable

from blood_gbc import CompileError
from blood_gbc.driver import build
from blood_gbc.gbs import import_project


def source(tmp):
    path = embedded(tmp, width=216)
    data = json.loads(path.read_text())
    root = tmp / "plugins/Contacts/events"
    root.mkdir(parents=True)
    (root / "eventInvoke.js").write_text("""
module.exports = {
  id: "EVENT_TALK",
  compile(i, h) {
    h.actorSetActive(i.actorId);
    h.actorInvoke();
  }
};
""")
    (root / "eventTest.js").write_text("""
module.exports = {
  id: "EVENT_TEST",
  compile(i, h) {
    if (h.entityType === "actor" && h.entity.id === "ace") {
      h.actorSetActive("$self$");
      h.ifActorAtPositionByScriptValues("$self$", 56, 48, i.true, i.false, "pixels");
      h.ifActorDirectionScriptValue("$self$", "left", i.true, i.false);
      h.ifActorRelativeToActor("up", "player", i.true, i.false);
      h.ifActorDistanceScriptValueFromActor("player", i.radius, ".EQ", "$self$", i.true, i.false);
    }
  }
};
""")
    (root / "eventGate.js").write_text("""
module.exports = {
  id: "EVENT_GATE",
  compile(i, h) {
    if (i.open) {
      h.actorDeactivate("gate");
      h.actorShow("gate");
    } else {
      h.actorActivate("gate");
    }
  }
};
""")
    data["customEvents"] = [script("call", [], command("TALK", actorId="0"), add("0", 2))]
    paths = {"true": [add("0", 1)], "false": [add("0", 20)]}
    near = {
        "id": "ace",
        "spriteSheetId": "player",
        "x": 7,
        "y": 6,
        "script": [
            command("ACTOR_SET_DIRECTION", actorId="$self$", direction="left"),
            {**command("TEST", radius=variable("1")), "children": paths},
            command("ACTOR_INVOKE", actorId="far"),
            add("0", 10),
        ],
    }
    far = {
        "id": "far",
        "spriteSheetId": "player",
        "x": 205,
        "y": 10,
        "script": [
            {
                **command(
                    "IF_ACTOR_DISTANCE_FROM_ACTOR",
                    actorId="$self$",
                    otherActorId="player",
                    distance=181,
                    operator=">",
                ),
                "children": paths,
            },
            {
                **command(
                    "IF_ACTOR_RELATIVE_TO_ACTOR",
                    actorId="$self$",
                    otherActorId="ace",
                    operation="right",
                ),
                "children": paths,
            },
            command("END"),
            assign("0", 100),
        ],
    }
    room = data["scenes"][0]
    room.update(
        actors=[near, far],
        script=[
            assign("0", 0),
            assign("1", 5),
            on(
                "a",
                assign("0", 0),
                command("CALL_CUSTOM_EVENT", customEventId="call", **{"$actor[0]$": "ace"}),
            ),
            on("b", assign("1", 4)),
            on("start", switch("dock", 4, 10)),
        ],
    )
    data["scenes"].append(
        {
            **room,
            "id": "dock",
            "actors": [{"id": "gate", "spriteSheetId": "player", "x": 6, "y": 10}],
            "script": [
                on("a", command("GATE", open=True)),
                on("b", command("GATE", open=False)),
                on(
                    "select",
                    command("ACTOR_HIDE", actorId="gate"),
                    command("ACTOR_DEACTIVATE", actorId="gate"),
                    command("ACTOR_ACTIVATE", actorId="gate"),
                ),
                on("start", switch("field", 4, 10)),
            ],
        }
    )
    path.write_text(json.dumps(data))
    return path


@pytest.fixture(scope="module")
def cart(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("actor-health")
    project = tmp / "game"
    import_project(source(tmp), project, strict=True)
    return build(project, tmp / "calls.gbc", "ACTOR CALLS", banked=True)


def play(press):
    def tap(key, settle=14):
        press(3, key)
        return press(settle)

    # Count four helper conditions, two built-in checks, and both callers
    # resuming after END. A distance of 201 tiles needs widened squares.
    assert tap("a")[5] == 18
    tap("b")
    assert tap("a")[5] == 37
    assert tap("start", 50)[0] == 1
    assert tap("right")[1] == 4
    tap("a")
    tap("b")
    assert tap("right")[1] == 4
    tap("a")
    assert tap("right")[1] == 5  # show cannot undo deactivation
    assert tap("start", 50)[0] == 0
    assert tap("start", 50)[0] == 1
    assert tap("right")[1] == 4  # scene-local state reset
    tap("select")
    assert tap("right")[1] == 5  # activate cannot undo hide


def test_pyboy_actor_helpers(cart):
    run_controller(cart, play)


@pytest.mark.libretro
def test_libretro_actor_helpers(cart, core_path):
    run_controller(cart, play, core_path)


def test_invoke_cycle_diagnostic(tmp_path):
    path = source(tmp_path)
    data = json.loads(path.read_text())
    data["scenes"][0]["actors"][1]["script"] = [command("ACTOR_INVOKE", actorId="ace")]
    path.write_text(json.dumps(data))
    with pytest.raises(CompileError, match="recursive actor invocation"):
        import_project(path, tmp_path / "strict", strict=True)
    result = import_project(path, tmp_path / "non-strict")
    assert len(result["warnings"]) == 1
    assert "recursive actor invocation" in result["warnings"][0]
