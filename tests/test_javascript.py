"""Opt-in JavaScript runs at import time. Only checked events enter the cartridge."""

import json

import pytest
from conftest import run_controller
from test_engines import command, on
from test_import import embedded
from test_plugins import write

from blood_gbc import CompileError
from blood_gbc.cli import main
from blood_gbc.driver import build
from blood_gbc.gbs import import_project
from blood_gbc.gbs.event_js import Builtin, PluginError
from blood_gbc.gbs.js_runtime import JavaScript


def event(path, body, name="eventScore.js"):
    return write(
        path / name,
        'module.exports = {id: "EVENT_SCORE", compile(input, h) {' + body + "}};",
    )


@pytest.fixture(scope="module")
def cart(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("quickjs")
    folder = tmp / "plugins/Stars/events"
    # Compute field defaults and the event ID at module load time. Use
    # mutable state and a branch callback during two different invocations.
    write(
        folder / "eventAward.js",
        """
        import { readJSON, readText, readFile, l10n } from "plugin-api";
        import Bonus, { sum as total } from "./lib/prizes";
        import * as names from "./names";
        let invocation = 0;
        export const id = ["EVENT", names.event.toUpperCase()].join("_");
        export const fields = [{ type: "group", fields: [
          {key: "award", type: "number", label: l10n("VALUE"),
           defaultValue: readJSON("config.json").award},
          {key: "success", type: "events"}
        ]}];
        export async function compile(input, h) {
          const points = new Bonus(input.award);
          const numbers = [...readText("./scores.txt").matchAll(/\\d+/g)].map(m => +m[0]);
          const array = readFile("table.bin");
          const score = await Promise.resolve(total(numbers) + points.value() + array[2]);
          const step = ++invocation;
          if (h.entityType !== "scene" || h.sceneIndex !== 0) throw Error("missing scope");
          h.ifVariableTrue("1", () => {
            h.variableAdd("0", step * score);
            h.compileEvents(input.success);
          }, () => h.variableDec("0"));
        }
        """,
    )
    write(folder / "names.js", 'exports.event = "award";')
    write(folder / "lib/weights.json", [2, 4])
    write(
        folder / "lib/prizes.js",
        """
        const weights = require("./weights.json");
        export default class Bonus {
          #base;
          constructor(base) { this.#base = base; }
          value() { return this.#base * weights[0]; }
        }
        function add(xs) { return xs.reduce((a, b) => a + b, 0); }
        export {add as sum};
        """,
    )
    write(folder / "config.json", {"award": 4})
    write(folder / "scores.txt", "a=3 b=2")
    (folder / "table.bin").write_bytes(bytes([255, 0, 7]))
    source = embedded(
        tmp,
        scene={
            "script": [
                command("SET_VALUE", variable="0", value=0),
                command("SET_TRUE", variable="1"),
                {
                    **command("AWARD"),
                    "children": {"success": [command("INC_VALUE", variable="0")]},
                },
                on("a", command("AWARD", award=1)),
                on("b", command("SET_FALSE", variable="1")),
            ]
        },
    )
    with pytest.raises(CompileError):
        import_project(source, tmp / "untrusted", strict=True)
    port = tmp / "game"
    report = import_project(source, port, strict=True, javascript=True)
    assert report["plugins"]["Stars"]["events"] == {"EVENT_AWARD": "quickjs"}
    (tmp / "plugins").rename(tmp / "away")
    return build(port, tmp / "score.gbc", "QUICKJS", banked=True)


def play(press):
    assert press(5)[5] == 21
    press(5, "a")
    assert press(6)[5] == 49
    press(5, "b")
    press(6)
    press(5, "a")
    assert press(6)[5] == 48


def test_javascript_cartridge(cart):
    run_controller(cart, play)


@pytest.mark.libretro
def test_javascript_libretro(cart, core_path):
    run_controller(cart, play, core_path)


def test_cli_import_and_direct_build(tmp_path):
    project = embedded(tmp_path, scene={"script": [command("SCORE")]})
    folder = tmp_path / "plugins/API/events"
    event(folder, 'for (let i=0; i<5; i++) h.variableAdd("0", i);')
    port = tmp_path / "port"
    rom = tmp_path / "play.gbc"
    assert main(["import-gbs", str(project), str(port), "--javascript", "--strict"]) == 0
    assert json.loads((port / "import.json").read_text())["warnings"] == []
    assert main(["build", str(project), "-o", str(rom), "--javascript", "--strict"]) == 0
    assert main(["build", str(port), "--javascript"]) == 1

    def check(press):
        assert press(5)[5] == 10

    run_controller(rom, check)


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ("for (;;) {}", "interrupted|timed out"),
        ("function loop() { loop() } loop()", "stack"),
        ("return new Promise(() => {});", "did not settle"),
        ('throw Error("bad script")', "bad script"),
        ('return Promise.reject("bad task")', "bad task"),
        ('require("node:fs")', "unsupported JavaScript module"),
        ('require("plugin-api").readText("../config")', "leaves"),
        ('require("plugin-api").readJSON("/data.json")', "invalid plugin"),
        ('h.variableSetToValue("1", Infinity)', "invalid numeric"),
        ('for(let i=0; i<=4096; ++i) h.variableInc("0")', "limit exceeded"),
        ('h.variableInc("0"); h.unknownOperation()', "unsupported event helper"),
        ("h._stackPushConst(1)", "unbalanced"),
        ("h._stackPop(2)", "invalid plugin stack"),
        ('h._callNative("missing")', "unsupported native"),
        ('h.ifInput("a", async () => {})', "synchronously"),
        ('h.variableSetToValue("0", "x".repeat(1100000))', "oversized|memory"),
    ],
)
def test_errors_are_diagnostic_and_atomic(tmp_path, body, reason):
    project = embedded(tmp_path, scene={"script": [command("SCORE")]})
    event(tmp_path / "plugins/A/events", body)
    port = tmp_path / "port"
    with pytest.raises(CompileError, match=reason):
        import_project(project, port, strict=True, javascript=True)
    assert not port.exists()


def test_no_host_binding_and_separate_realms(tmp_path):
    one = event(
        tmp_path,
        """
        if ([typeof process,typeof fetch,typeof std,typeof Python].some(k=>k!=="undefined"))
          throw Error("unexpected ambient API");
        globalThis.leak = 7; h.variableInc("0");
        """,
    )
    two = event(
        tmp_path,
        'if (globalThis.leak) throw Error("leak"); h.variableDec("0");',
        "eventNext.js",
    )
    with JavaScript() as runtime:
        assert runtime.read_event(one).expand({}, {})[0]["command"] == "EVENT_INC_VALUE"
        assert runtime.read_event(two).expand({}, {})[0]["command"] == "EVENT_DEC_VALUE"


def test_async_module_graph_and_dynamic_import_in_cartridge(tmp_path):
    source = embedded(
        tmp_path, scene={"script": [command("AWARD"), command("AWARD"), command("MORE")]}
    )
    folder = tmp_path / "plugins/Stars/events"
    write(folder / "points.json", {"values": [3, 5]})
    write(
        folder / "lib/values.mjs",
        """
        export const { values: [base, bonus] } = (await import("../points.json")).default;
        export let times = 0;
        export function increment() { ++times; }
        export const origin = import.meta.url;
        """,
    )
    write(folder / "lib/index.mjs", 'export * from "./values.mjs";')
    write(folder / "barrel.js", 'export * as tools from "./lib";')
    write(
        folder / "eventAward.mjs",
        """
        const sum = tools.base + tools.bonus;
        import { tools } from "./barrel";
        import { times as count, increment } from "./lib";
        export const id = "EVENT_AWARD";
        export async function compile(input, h) {
          const mod = await import("./lib/" + "values.mjs");
          if (mod.origin !== "plugin://events/lib/values.mjs") throw Error("wrong url");
          if (mod !== await import("./lib/../lib/values")) throw Error("module reloaded");
          increment();
          await Promise.resolve();
          if (count !== tools.times) throw Error("stale named import");
          h.variableAdd("0", sum + count);
        }
        """,
    )
    write(
        folder / "eventMore.cjs",
        """
        module.exports = { id: "EVENT_MORE", async compile(input, h) {
          const { default: data } = await import("./points.json");
          h.variableAdd("0", data.values[0]);
        }};
        """,
    )
    port = tmp_path / "port"
    report = import_project(source, port, strict=True, javascript=True)
    assert set(report["plugins"]["Stars"]["events"]) == {"EVENT_AWARD", "EVENT_MORE"}
    rom = build(port, tmp_path / "modules.gbc", "MODULES", banked=True)

    def verify(press):
        assert press(5)[5] == 9 + 10 + 3

    run_controller(rom, verify)


def test_live_imports_keep_identity_scope_and_unbound_calls(tmp_path):
    write(
        tmp_path / "counter.js",
        """
        export let value = 0;
        export { value as default, value as "total count" };
        export function increment() {
          if (this !== undefined) throw Error("unexpected receiver");
          ++value;
        }
        """,
    )
    write(
        tmp_path / "barrel.mjs",
        """
        import { value as count } from "./counter";
        export { count };
        export { "total count" as total } from "./counter";
        """,
    )
    entry = write(
        tmp_path / "eventCounter.mjs",
        """
        import current, { increment as inc, "total count" as tally } from "./counter";
        import { count, total } from "./barrel";
        import * as ns from "./counter";
        export const id = "EVENT_COUNTER";
        function snapshot() { return { current, count, tally, total }; }
        export function compile(input, h) {
          if (inc !== ns.increment) throw Error("different functions");
          if ([99].map(count => count)[0] !== 99) throw Error("argument scope");
          { const count = 21; if (count !== 21) throw Error("block scope"); }
          const before = current;
          (inc)();
          inc?.();
          inc`tag`;
          if (!Object.values(snapshot()).every(n => n === input.goal && n === before + 3))
            throw Error("stale import");
          h.variableInc("0");
        }
        """,
    )
    with JavaScript() as runtime:
        handler = runtime.read_event(entry)
        for goal in (3, 6):
            assert handler.expand({"goal": goal}, {})[0]["command"] == "EVENT_INC_VALUE"


def test_deferred_access_in_circular_module_graph(tmp_path):
    write(
        tmp_path / "a.mjs",
        """
        import { double } from "./b";
        export let count = 0;
        export function advance() { ++count; return double(); }
        """,
    )
    write(
        tmp_path / "b.mjs",
        """
        import { count } from "./a";
        export function double() { return count * 2; }
        """,
    )
    entry = write(
        tmp_path / "eventLoop.mjs",
        """
        import { advance } from "./a";
        export const id = "EVENT_COUNTER";
        export function compile(input, h) {
          if (advance() !== 2 || advance() !== 4) throw Error("broken cycle");
          h.variableDec("0");
        }
        """,
    )
    with JavaScript() as runtime:
        assert runtime.read_event(entry).expand({}, {})[0]["command"] == "EVENT_DEC_VALUE"


def test_star_exports_defer_to_explicit_and_unambiguous_names(tmp_path):
    write(tmp_path / "left.js", "export const score = 2, level = 1, same = 4;")
    write(tmp_path / "right.js", "export const score = 5, bonus = 3, same = 6;")
    write(
        tmp_path / "all.mjs",
        """
        export * from "./left";
        export * from "./right";
        export { score } from "./right";
        export * from "./left.js";
        """,
    )
    entry = write(
        tmp_path / "eventResult.mjs",
        """
        import * as all from "./all";
        export const id = "EVENT_RESULT";
        export function compile(input, h) {
          if (all.score !== 5 || all.level !== 1 || all.bonus !== 3 || "same" in all)
            throw Error("wrong exports");
          h.variableInc("0");
        }
        """,
    )
    with JavaScript() as runtime:
        assert runtime.read_event(entry).expand({}, {})[0]["command"] == "EVENT_INC_VALUE"


@pytest.mark.parametrize(
    ("statement", "error"),
    [
        ('import { missing } from "./values";', "missing export missing"),
        ('import { value } from "./values"; value++;', "getter|read.only|setter"),
        ('import * as ns from "./values"; ns.value = 7;', "getter|read.only|setter"),
        ('import { value, value } from "./values";', "duplicate JavaScript import"),
        ('import { value } from "./values"; const value = 2;', "redeclaration"),
        ('export { missing } from "./values";', "missing export missing"),
    ],
)
def test_read_only_and_missing_imports(tmp_path, statement, error):
    write(tmp_path / "values.js", "export let value = 0;")
    entry = write(
        tmp_path / "eventInvalid.mjs",
        statement + 'export default { id: "EVENT_INVALID", compile() {} };',
    )
    with JavaScript() as runtime, pytest.raises(PluginError, match=error):
        runtime.read_event(entry)


@pytest.mark.parametrize(
    ("source", "error"),
    [
        ('await import("../outside.js");', "leaves"),
        ('await import("node:fs");', "unsupported JavaScript module"),
        ('await import("./missing");', "missing JavaScript module"),
        ('await Promise.reject(new Error("broken dependency"));', "broken dependency"),
        ("await new Promise(() => {});", "did not settle"),
        ("await Promise.resolve(); for (;;) {}", "interrupted|timed out"),
    ],
)
def test_async_imports_obey_worker_limits(tmp_path, source, error):
    write(tmp_path / "dependency.mjs", source)
    entry = write(
        tmp_path / "eventBroken.js",
        'import "./dependency.mjs"; export default { id: "EVENT_BROKEN", compile() {} };',
    )
    with JavaScript() as runtime, pytest.raises(PluginError, match=error):
        runtime.read_event(entry)


def test_local_files_cannot_follow_a_link_outside_event_folder(tmp_path):
    folder = tmp_path / "events"
    name = event(folder, 'h.variableInc("0");')
    write(tmp_path / "outside", "no")
    (folder / "linked").symlink_to(tmp_path / "outside")
    with JavaScript() as runtime, pytest.raises(PluginError, match="outside"):
        runtime.read_event(name)


def test_labels_projectiles_and_branch_actor(tmp_path):
    path = event(
        tmp_path,
        """
        const label = h.getNextLabel();
        const bullet = h.getProjectileIndex("spark", "", 4);
        h.actorSetActive("player");
        h.labelDefine(label);
        h.ifVariableTrue("0", () => {
          h.actorSetActive("enemy");
          if (bullet >= 0) h.launchProjectileInDirection(bullet, 1, 2, "left");
        });
        h.actorInvoke();
        h.labelGoto(label);
        """,
    )
    with JavaScript() as runtime:
        (loop,) = runtime.read_event(path).expand({}, {})
    assert isinstance(loop, Builtin) and loop["command"] == "EVENT_LOOP"
    condition, invoke = loop["children"]["true"]
    (shot,) = condition["children"]["true"]
    assert shot["command"] == "EVENT_LAUNCH_PROJECTILE"
    assert shot["args"]["spriteSheetId"] == "spark" and shot["args"]["actorId"] == "enemy"
    assert invoke["args"]["actorId"] == "player"


@pytest.mark.parametrize("kind", ["PLATFORM", "ADVENTURE"])
def test_state_helpers_translate_private_callbacks(tmp_path, kind):
    short = "plat" if kind == "PLATFORM" else "adv"
    mode = "PLATFORMER" if kind == "PLATFORM" else kind
    path = event(
        tmp_path,
        f"""
        h._setConstMemInt8("{short}_next_state", "{kind}_GROUND_STATE");
        const id = h._compileSubScript("state", input.body, "callback");
        for (const arg of ["{kind}_GROUND_INIT", "___bank_" + id, "_" + id])
          h._stackPushConst(arg);
        h._callNative("{short}_callback_attach");
        h._stackPop(3);
        h._stackPushConst("{kind}_GROUND_INIT");
        h._callNative("{short}_callback_detach");
        h._stackPop(1);
        """,
    )
    child = [command("INC_VALUE", variable="0")]
    with JavaScript() as runtime:
        state, attach, detach = runtime.read_event(path).expand({}, {"body": child})
    assert state["command"] == f"EVENT_{mode}_STATE_SET" and state["args"]["state"] == "ground"
    assert attach["command"] == f"EVENT_SET_{mode}_CALLBACK_SCRIPT"
    assert attach["children"]["script"] == child
    assert attach["args"]["event"] == detach["args"]["event"] == "groundStart"
    assert detach["command"] == f"EVENT_REMOVE_{mode}_CALLBACK_SCRIPT"


@pytest.mark.parametrize("runtime", [False, True])
def test_shared_helper_mapping_and_reset(tmp_path, runtime):
    project = embedded(tmp_path, scene={"script": [command("SCORE")]})
    data = json.loads(project.read_text())
    data["variables"] = [{"id": "4", "type": "array", "length": 3}]
    write(project, data)
    event(
        tmp_path / "plugins/Stars/events",
        """
        h.variableSetToValue("0", 0);
        h.variableSetToValue("L0", 2);
        h.arraySetToScriptValues("4", [2,3,7]);
        h.arrayForEach("1", "4", () => {
          h.variablesScriptValueOperation("0", ".ADD", {type:"variable", value:"1"});
        });
        h.variableAddFlags("2", 32771);
        h.variableClearFlags("2", 1);
        h.ifVariableBitwiseValue("2", ".B_AND", 32768, () => h.variableInc("0"));
        h.ifDeviceCGB(() => h.variableInc("0"));
        h.ifDeviceSGB(() => h.variableDec("0"));
        h.ifCurrentSceneIs(h.scene.id, () => h.variableInc("0"));
        h.ifValueInArray(7, "4", () => h.variableInc("0"));
        h.variableSetToTrue("3");
        h.ifVariableValue("3", ".EQ", 1, () => h.variableInc("0"));
        h.variableSetToFalse("3");
        h.ifVariableCompare("3", ".LT", "1", () => h.variableInc("0"));
        h.inputScriptSet("a",true,[
            {command:"EVENT_RESET_VARIABLES",args:{}},
            {command:"EVENT_SET_VALUE",args:{variable:"0",value:{type:"variable",value:"L0"}}},
            {command:"EVENT_IF_VALUE_IN_ARRAY",args:{array:"4",value:7},
             children:{true:[{command:"EVENT_INC_VALUE",args:{variable:"0"}}]}}
        ]);
        """,
    )
    out = tmp_path / "port"
    import_project(project, out, strict=True, javascript=runtime)
    rom = build(out, tmp_path / "arrays.gbc", "ARRAYS", banked=True)

    def verify(press):
        assert press(5)[5] == 18
        press(5, "a")
        assert press(6)[5] == 2

    run_controller(rom, verify)


def test_switch_menu_choice_and_actor_variable_helpers(tmp_path):
    path = event(
        tmp_path,
        """
        const {isConstScriptValue} = require("shared/lib/scriptValue/types");
        const values = [1,2].map(n => ({type:"number",value:n})).filter(isConstScriptValue);
        h.caseVariableConstValue("0", values.map(value => ({value,branch:[]})), []);
        h.textMenu("1", ["Go", "Stay"], "dialogue", true, false);
        h.textChoice("2", { trueText:"Yes", falseText:"No" });
        h.actorSetActive("npc");
        h.actorSetFrameToVariable("1");
        h.actorSetPositionToVariables("1", "2");
        h.actorMoveToVariables("2", "1", "pixels");
        """,
    )
    with JavaScript() as runtime:
        switch, menu, choice, frame, position, move = runtime.read_event(path).expand({}, {})
    assert switch["args"]["choices"] == 2 and switch["args"]["value1"]["value"] == 2
    assert menu["args"]["option2"] == "Stay" and not menu["args"]["cancelOnB"]
    assert choice["args"]["trueText"] == "Yes"
    assert frame["args"]["actorId"] == position["args"]["actorId"] == "npc"
    assert move["args"]["x"] == {"type": "variable", "value": "2"}
    assert move["args"]["units"] == "pixels"
