"""Plugin-supplied scripts, parameter binding and prefab instance isolation."""

import json

import pytest
from conftest import pyboy, run_controller
from test_engines import command, on
from test_import import embedded

from blood_gbc import CompileError
from blood_gbc.driver import build
from blood_gbc.gbs import import_project


def variable(name, index=None):
    value = {"type": "variable", "value": name}
    if index is not None:
        value["index"] = index
    return value


def assign(name, value):
    return command("SET_VALUE", variable=name, value=value)


def add(name, value):
    return command("VARIABLE_MATH", vectorX=name, operation="add", value=value)


def script(key, modes, *body):
    return {
        "_resourceType": "script",
        "id": key,
        "name": key,
        "actors": {"0": {"id": "0", "name": "Character"}},
        "variables": {
            f"V{i}": {
                "id": f"V{i}",
                "name": f"Input {i}",
                "passByReference": v,
                **({"length": 3} if v == "array" else {}),
            }
            for i, v in enumerate(modes)
        },
        "script": list(body),
    }


def project(tmp):
    source = embedded(tmp)
    data = json.loads(source.read_text())
    root = tmp / "plugins/Fleet"
    (root / "events").mkdir(parents=True)
    (root / "events/eventAward.js").write_text("""
module.exports = {
  id: "EVENT_AWARD",
  compile(input, helpers) { helpers.callScript("outer", input); }
};
""")
    inner = script(
        "inner",
        [True, True],
        command("INC_VALUE", variable="V0"),
        add("V1", variable("V0")),
        command("ACTOR_SET_DIRECTION", actorId="0", direction="up"),
        command("END"),
        assign("V1", 120),
    )
    outer = script(
        "outer",
        [True, False, "array", True, True],
        command(
            "CALL_CUSTOM_EVENT",
            customEventId="inner",
            **{"$actor[0]$": "0", "$variable[V0]$": "V1", "$variable[V1]$": variable("V0")},
        ),
        assign("V4", 0),
        command("INC_VALUE", variable="V3"),
        add("V0", variable("V2", 1)),
        command("INC_VALUE", variable=variable("V2", 2)),
        on("a", command("TEXT", text="Input $V1$")),
    )
    for item in (inner, outer):
        (root / (item["id"] + ".gbsres")).write_text(json.dumps(item))
    reward = {"id": "reward", **add("0", 2)}
    group = {**command("GROUP"), "children": {"true": [reward]}}
    prefab = {
        "_resourceType": "actorPrefab",
        "id": "crew",
        "spriteSheetId": "player",
        "startScript": [group],
    }
    (root / "crew.gbsres").write_text(json.dumps(prefab))
    trigger = {"_resourceType": "triggerPrefab", "id": "port", "script": [group]}
    (root / "port.gbsres").write_text(json.dumps(trigger))
    data["variables"] = [{"id": "8", "type": "array", "length": 3}]
    scene = data["scenes"][0]
    scene["script"] = [
        assign("0", 2),
        assign("1", 5),
        assign("2", 1),
        command("ARRAY_SET", array="8", values=[1, 10, 7]),
        command(
            "AWARD",
            **{
                "$actor[0]$": "captain",
                "$variable[V0]$": variable("0"),
                "$variable[V1]$": "1",
                "$variable[V2]$": variable("8"),
                "$variable[V3]$": variable("8", variable("2")),
                "$variable[V4]$": "2",
            },
        ),
        add("0", variable("1")),
        add("0", variable("8", 2)),
        on("b", command("ACTOR_GET_DIRECTION", actorId="captain", direction="0")),
    ]

    def overrides(value):
        return {"reward": {"id": "reward", "args": {"value": value}}}

    scene["actors"] = [
        {
            "id": "captain",
            "prefabId": "crew",
            "x": 14,
            "y": 10,
            "prefabScriptOverrides": overrides(4),
        },
        {"id": "sailor", "prefabId": "crew", "x": 15, "y": 12},
    ]
    scene["triggers"] = [
        {
            "id": "arrive",
            "prefabId": "port",
            "x": 7,
            "y": 10,
            "width": 1,
            "height": 1,
            "prefabScriptOverrides": overrides(9),
        }
    ]
    source.write_text(json.dumps(data))
    return source


@pytest.fixture(scope="module")
def cart(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("scripts")
    out = tmp / "port"
    result = import_project(project(tmp), out, strict=True)
    # Private V1 and the captured subscript of the V3 reference.
    assert result["script_arguments"] == 2
    assert result["variables"] == {"0": 0, "1": 1, "2": 2}
    assert (out / "room0.blood").read_text().count("g.arguments[") >= 5
    return build(out, tmp / "scripts.gbc", "FLEET", banked=True)


def play(press):
    # 2 + 6 + 11 + 5 + 8 from nested calls and array aliases. The two
    # prefab instances add 4 and 2 independently.
    assert press(5)[5] == 38
    press(23, "right")
    assert press(16)[5] == 47
    press(4, "b")
    assert press(10)[5] == 2


def test_script_calls(cart):
    run_controller(cart, play)
    with pyboy(cart, frames=220) as e:
        e.button("a", delay=5)
        e.tick(18, True, False)
        assert e.memory[0xC104] == 1
        assert bytes(e.memory[0x9C21:0x9C28]) == b"Input 6"


@pytest.mark.libretro
def test_script_call_cores(cart, core_path):
    run_controller(cart, play, core_path)


@pytest.mark.parametrize(
    "kind,message",
    [
        ("short", "at least 3 elements"),
        ("absent", "missing argument"),
        ("recursive", "recursive custom script"),
        ("duplicate", "duplicate script parameter"),
        ("stale", "missing prefab event"),
    ],
)
def test_bad_calls(tmp_path, kind, message):
    src = project(tmp_path)
    data = json.loads(src.read_text())
    script_path = tmp_path / "plugins/Fleet/outer.gbsres"
    outer = json.loads(script_path.read_text())
    if kind == "short":
        data["variables"][0]["length"] = 2
    if kind == "absent":
        del data["scenes"][0]["script"][4]["args"]["$variable[V1]$"]
    if kind == "recursive":
        outer["script"] = [command("CALL_CUSTOM_EVENT", customEventId="outer")]
    if kind == "duplicate":
        outer["variables"]["V9"] = outer["variables"]["V1"]
    if kind == "stale":
        data["scenes"][0]["actors"][0]["prefabScriptOverrides"] = {"other": {"args": {}}}
    src.write_text(json.dumps(data))
    script_path.write_text(json.dumps(outer))
    with pytest.raises(CompileError, match=message):
        import_project(src, tmp_path / "bad", strict=True)
    assert not (tmp_path / "bad").exists()
