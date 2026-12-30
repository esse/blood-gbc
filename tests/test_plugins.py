"""Plugin packages are input data. No plugin code is loaded into a host runtime."""

import json
import shutil

import pytest
from conftest import DEBUG, STATUS, TRAP, pyboy
from test_engines import command, on
from test_import import embedded
from tracker import uge

from blood_gbc import CompileError
from blood_gbc.driver import build
from blood_gbc.gbs import import_project
from blood_gbc.gbs.event_js import PluginError, read_event

HANDLER = """
const l10n = require("../helpers/l10n").default;
const id = "EVENT_AWARD";
const fields = [
  { type: "group", fields: [
    { key: "delta", label: l10n("AMOUNT"), type: "number", defaultValue: 3 },
    { key: "score", type: "variable", defaultValue: "0" },
  ]},
  { key: "bonus", type: "events" }
];
const compile = (input, helpers) => {
  const { variableAdd: add, musicPlay, compileEvents } = helpers;
  const amount = input.double ? 2 * input.delta : input.delta;
  if (typeof amount === "number" && amount > 0) {
    add(input.score, amount);
  } else {
    helpers.variableDec(input.score);
  }
  if (input.track) musicPlay(input.track, true);
  compileEvents(input.bonus || []);
};
module.exports = { id, fields, compile };
"""

INCREMENT = command("INC_VALUE", variable="0")
PACK = "Studio/Flight Kit"


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data))
    return path


def plugin_project(tmp_path):
    project = embedded(tmp_path, scene={"type": "GLIDER"})
    data = json.loads(project.read_text())
    folder = tmp_path / "plugins" / PACK
    write(
        folder / "plugin.json",
        {"name": "Flight Kit", "version": "1.0", "id": "flight", "type": "eventsPlugin"},
    )
    write(folder / "events/eventAward.js", HANDLER)
    write(
        folder / "events/eventTalk.js",
        """
        module.exports = {
          id: "EVENT_TALK",
          compile({ message, value }, { textDialogue }) {
            textDialogue(`Hello ${message || "world"} ${value}`);
          }
        };
    """,
    )
    write(folder / "engine/engine.json", {"sceneTypes": [{"key": "GLIDER", "files": ["glider.c"]}]})
    write(folder / "engine/src/glider.c", "#error Native plugin code must never be compiled")
    write(
        folder / "blood-gbc.json",
        {
            "format": 1,
            "sceneTypes": {
                "GLIDER": {
                    "base": "ADVENTURE",
                    "init": [command("SET_VALUE", variable="0", value=1)],
                    "update": [
                        {
                            **command("IF_FALSE", variable="1"),
                            "children": {"true": [INCREMENT, command("SET_TRUE", variable="1")]},
                        }
                    ],
                }
            },
            "events": {
                "EVENT_REWARD": {
                    "defaults": {"double": True},
                    "script": [
                        {
                            **command("AWARD", double={"$arg": "double"}, track={"$arg": "track"}),
                            "children": {"bonus": [{"$children": "true"}]},
                        }
                    ],
                }
            },
        },
    )

    scene = data["scenes"][0]
    scene["script"] = [
        {**command("REWARD", track="tune"), "children": {"true": [INCREMENT]}},
        on("a", command("AWARD", delta=2), command("TALK", message="test", value="$00$")),
        on("b", command("AWARD", delta=0), command("MUSIC_STOP")),
    ]
    scene["actors"] = [
        {
            "id": "meter",
            "x": 14,
            "y": 12,
            "direction": "down",
            "updateScript": [
                {
                    **command("IF_FALSE", variable="2"),
                    "children": {"true": [INCREMENT, command("SET_TRUE", variable="2")]},
                }
            ],
        }
    ]
    write(tmp_path / "project/scenes/test/scene.gbsres", {"_resourceType": "scene", **scene})
    write(tmp_path / "project/settings.gbsres", {"_resourceType": "settings", **data["settings"]})
    write(
        tmp_path / "project/engine.gbsres",
        {
            "_resourceType": "engineFieldValues",
            "engineFieldValues": [{"id": "adv_walk_vel", "value": 8192}],
        },
    )
    for name, key, kind in (
        ("backgrounds", "backgrounds", "background"),
        ("sprites", "spriteSheets", "sprite"),
    ):
        asset = data[key][0]
        dest = folder / name / "a" / asset["filename"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(tmp_path / "assets" / name / asset["filename"], dest)
        write(dest.with_suffix(".png.gbsres"), {"_resourceType": kind, **asset})
    track = folder / "music/tones.uge"
    track.parent.mkdir()
    track.write_bytes(uge({0: {0: (33, 1, 0, 0)}}))
    write(
        track.with_suffix(".uge.gbsres"), {"_resourceType": "music", "id": "tune", "settings": {}}
    )
    write(project, {"_resourceType": "project", "_version": "4.3.0", "name": "Catch"})
    return project


def test_import_and_play_asset_event_and_scene_plugins(tmp_path):
    project = plugin_project(tmp_path)
    out = tmp_path / "port"
    report = import_project(project, out, strict=True)
    record = report["plugins"][PACK]
    assert record["assets"] == {"background": ["sea"], "sprite": ["player"], "music": ["tune"]}
    assert record["events"] == {
        "EVENT_AWARD": "javascript",
        "EVENT_TALK": "javascript",
        "EVENT_REWARD": "template",
    }
    assert record["sceneTypes"] == {"GLIDER": "ADVENTURE"}
    assert report["scenes"][0]["engine"] == "ADVENTURE"
    assert report["scenes"][0]["type"] == "GLIDER"
    assert report == json.loads((out / "import.json").read_text())
    # The generated package must no longer depend on the plugin directory.
    (tmp_path / "plugins").rename(tmp_path / "away")
    rom = build(out, tmp_path / "catch.gbc", "CATCH", banked=True)
    with pyboy(rom, frames=220) as e:

        def press(key, n=5):
            e.button(key, delay=n)
            e.tick(n + 15, True, False)
            assert e.memory[STATUS : TRAP + 1] == [1, 0]

        assert e.memory[DEBUG + 5] == 10  # init + award + child + engine tick + actor tick
        assert e.memory[0xC0F0] == 1
        press("a")
        assert e.memory[DEBUG + 4] == 1
        assert bytes(e.memory[0x9C21:0x9C2E]) == b"Hello test 12"
        press("a")
        assert e.memory[DEBUG + 4 : DEBUG + 6] == [0, 12]
        press("b")
        assert e.memory[DEBUG + 5] == 11 and e.memory[0xC0F0] == 0
        press("right", 30)
        assert e.memory[DEBUG + 1] >= 10


def test_embedded_plugin_paths_and_javascript_defaults(tmp_path):
    project = embedded(tmp_path, scene={"script": [command("AWARD", double=True)]})
    data = json.loads(project.read_text())
    data["backgrounds"][0]["plugin"] = PACK.replace("/", "\\")
    write(project, data)
    folder = tmp_path / "plugins" / PACK
    write(folder / "events/eventAward.js", HANDLER)
    shutil.move(tmp_path / "assets/backgrounds", folder / "backgrounds")
    out = tmp_path / "port"
    report = import_project(project, out, strict=True)
    assert report["plugins"][PACK]["assets"] == {"background": ["sea"]}
    assert "g.vars[0] = g.vars[0] + 6i16" in (out / "room0.blood").read_text()


@pytest.mark.parametrize(
    "body",
    [
        'require("fs").writeFileSync(PATH, "bad");',
        'helpers.appendRaw("VM_STOP");',
        "helpers.readFile(PATH);",
        'for (;;) { helpers.variableDec("0"); }',
        'const input2 = new Function("return process")();',
        "const recursion = () => recursion(); recursion();",
    ],
)
def test_unsupported_javascript_never_runs_or_partially_expands(tmp_path, body):
    project = embedded(tmp_path, scene={"script": [command("CUSTOM")]})
    marker = tmp_path / "executed"
    module = """
        module.exports = { id:"EVENT_CUSTOM", compile(input, helpers) {
          helpers.variableInc("0");
          BODY
        }};
    """.replace("BODY", body.replace("PATH", json.dumps(str(marker))))
    write(tmp_path / "plugins/demo/events/eventCustom.js", module)
    report = import_project(project, tmp_path / "ok")
    assert report["variables"] == {} and "EVENT_CUSTOM" in report["warnings"][0]
    with pytest.raises(CompileError, match="EVENT_CUSTOM"):
        import_project(project, tmp_path / "refused", strict=True)
    assert not (tmp_path / "refused").exists() and not marker.exists()


def test_no_top_level_effects_and_native_fallback_warning(tmp_path):
    project = embedded(tmp_path, scene={"type": "CUSTOM"})
    folder = tmp_path / "plugins/demo"
    path = tmp_path / "marker"
    write(
        folder / "events/eventBad.js",
        f'require("fs").writeFileSync({json.dumps(str(path))},"bad");\n' + HANDLER,
    )
    write(folder / "engine/engine.json", {"sceneTypes": [{"key": "CUSTOM"}]})
    write(folder / "engine/src/main.c", "void main() {}")
    report = import_project(project, tmp_path / "ok")
    warnings = "\n".join(report["warnings"])
    assert "native engine" in warnings and "top-down" in warnings and "top-level" in warnings
    assert not path.exists()
    with pytest.raises(CompileError, match="native engine"):
        import_project(project, tmp_path / "strict", strict=True)


def test_plugin_duplicate_id_and_unsafe_paths(tmp_path):
    project = embedded(tmp_path)
    folder = tmp_path / "plugins"
    write(folder / "a/events/eventDemo.js", HANDLER)
    write(folder / "b/events/eventDemo.js", HANDLER)
    with pytest.raises(CompileError, match="duplicate plugin event"):
        import_project(project, tmp_path / "refused")
    (folder / "a/events/eventDemo.js").unlink()
    unsafe = folder / "a/events/eventLink.js"
    unsafe.symlink_to(__file__)
    with pytest.raises(CompileError, match="leaves the project"):
        import_project(project, tmp_path / "refused")
    unsafe.unlink()
    data = json.loads(project.read_text())
    for name in ("../assets", "/tmp", "demo/../etc", "C:\\escape", "x/./y"):
        data["backgrounds"][0]["plugin"] = name
        write(project, data)
        with pytest.raises(CompileError, match="invalid plugin"):
            import_project(project, tmp_path / "refused")


def test_adapter_errors_are_bounded(tmp_path):
    project = embedded(tmp_path, scene={"script": [command("LOOP")]})
    path = tmp_path / "plugins/loop/blood-gbc.json"
    for adapter, message in (
        ({"sceneTypes": {"SKY": "UNKNOWN"}}, "invalid scene adapter"),
        ({"sceneTypes": {"PLATFORM": "LOGO"}}, "duplicate plugin scene"),
        ({"events": {"EVENT_LOOP": [command("LOOP")]}}, "event nesting"),
        ({"format": 9}, "unsupported blood-gbc.json"),
        (
            {"events": {"EVENT_LOOP": [command("INC_VALUE", variable={"$arg": "bad"})]}},
            "missing plugin argument",
        ),
    ):
        write(path, adapter)
        with pytest.raises(CompileError, match=message):
            import_project(project, tmp_path / "port", strict=True)
        assert not (tmp_path / "port").exists()


def test_javascript_conditionals_children_and_helpers(tmp_path):
    js = write(
        tmp_path / "eventTest.js",
        """
        const id = "EVENT_TEST";
        function compile(input, h) {
            const {ifScriptValue, actorSetActive, actorSetDirection} = h;
            actorSetActive(input.actorId);
            actorSetDirection(input.direction || "right");
            if (!input.enabled) return;
            h.waitScriptValue({ type: "number", value: 2+3 }, "frames");
            ifScriptValue(input.condition, input["true"], input.false);
        }
        exports.id = id;
        exports.compile = compile;
    """,
    )
    plugin = read_event(js)
    args = {"actorId": "player", "condition": {"type": "variable", "value": "1"}}
    branches = {"true": [INCREMENT], "false": []}
    events = plugin.expand({**args, "enabled": True}, branches)
    assert [item["command"] for item in events] == [
        "EVENT_ACTOR_SET_DIRECTION",
        "EVENT_WAIT",
        "EVENT_IF",
    ]
    assert events[0]["args"] == {"actorId": "player", "direction": "right"}
    assert events[1]["args"]["frames"] == {"type": "number", "value": 5}
    assert events[2]["children"] == branches
    assert len(plugin.expand(args, branches)) == 1
    write(js, "module.exports = {")
    with pytest.raises(PluginError, match="invalid JavaScript"):
        read_event(js)
    write(js, " " * 262145)
    with pytest.raises(PluginError, match="exceeds"):
        read_event(js)


def test_override_calls_builtin_and_preserves_channel_mask(tmp_path):
    project = embedded(tmp_path, scene={"script": [command("MUTE_CHANNEL", channels=[1, 3])]})
    write(
        tmp_path / "plugins/demo/events/eventMuteChannel.js",
        """
        const compile = ({channels}, {musicSetMuteMask}) =>
          musicSetMuteMask(channels.includes(0), channels.indexOf(1) > -1, false, channels.includes(3));
        module.exports = {id: "EVENT_MUTE_CHANNEL", compile};
    """,
    )
    import_project(project, tmp_path / "port", strict=True)
    room = (tmp_path / "port/room0.blood").read_text()
    assert room.count("gbc.Console.music_channels(10)") == 1


def test_editor_math_is_static_and_bounded(tmp_path):
    module = write(
        tmp_path / "eventNumber.js",
        """
        module.exports = {id: "EVENT_NUMBER", compile(input, h) {
            const lo = Math.min(input.a, Math.ceil(-1.5));
            const hi = Math.max(input.b, Math.floor(2.5));
            h.variableAdd("0", Math.abs(lo) + hi);
            h.variableAdd("1", Math.round(input.a));
        }};
        """,
    )
    handler = read_event(module)
    for a, b, values in ((-1.5, 3, [4.5, -1]), (0.49999999999999994, 1, [3, 0]), (1.5, 1, [3, 2])):
        events = handler.expand({"a": a, "b": b}, {})
        assert [event["args"]["value"] for event in events] == values
    for value in (True, "2", 2**53):
        with pytest.raises(PluginError, match="numeric arguments"):
            handler.expand({"a": value, "b": 1}, {})


def test_local_control_flow_and_camera_helpers(tmp_path):
    path = write(
        tmp_path / "eventView.js",
        """
        module.exports = { id:"EVENT_VIEW", compile(input,h) {
            let time = 3;
            if (input.time) { time = Math.ceil(Number(input.time) * 60); }
            let x = true, y = false;
            switch(input.direction){
                case "y": x = false;
                case "both": y = true; break;
                case "off": return;
                default: { let time = 100; time = 99; }
            }
            h.cameraShakeScriptValue(x, y, time, 4);
            h.cameraLock(Number(input.speed),["x"],["left"]);
            h.variableSetToValue(String(12),Boolean(input.enabled) ? 1 : 0);
        }};
    """,
    )
    event = read_event(path)
    for name, result in (("x", "horizontal"), ("y", "vertical"), ("both", "diagonal")):
        shake, lock, flag = event.expand({"direction": name, "time": "0.25", "speed": "1.5"}, {})
        assert shake["args"] == {
            "shakeDirection": result,
            "units": "frames",
            "frames": 15,
            "magnitude": 4,
        }
        assert lock["args"] == {"speed": 1.5, "axis": ["x"], "preventScroll": ["left"]}
        assert flag["args"] == {"variable": "12", "value": 0}
    assert event.expand({"direction": "off"}, {}) == []
    assert event.expand({"speed": 0}, {})[0]["args"]["frames"] == 3
    with pytest.raises(PluginError, match="Number"):
        event.expand({"speed": "Infinity"}, {})


@pytest.mark.parametrize(
    "body",
    [
        "input.key = 8;",
        "h.key = 8;",
        "global = 8;",
        "const x=1; x=2;",
        "let result={n:1}; result.n = 2;",
        "let env=process; env.exit();",
    ],
)
def test_writes_are_confined_to_local_bindings(tmp_path, body):
    path = write(
        tmp_path / "eventWrite.js",
        'module.exports = {id:"EVENT_WRITE", compile(input,h){' + body + "}};",
    )
    data = {"key": 1}
    with pytest.raises(PluginError):
        read_event(path).expand(data, {})
    assert data == {"key": 1}
