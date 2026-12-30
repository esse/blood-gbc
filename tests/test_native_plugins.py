"""Ordered engine overlays, compiled scene controllers and JavaScript event calls."""

from __future__ import annotations

import json

import pytest
from conftest import run_controller
from test_engines import command
from test_import import embedded
from test_native import needs_sdcc
from test_plugins import write

from blood_gbc import CompileError
from blood_gbc.cli import main
from blood_gbc.driver import build
from blood_gbc.gbs import import_project
from blood_gbc.gbs.native import alternate
from blood_gbc.native.compiler import generate

ENGINE = """#pragma bank 255
#include "actor.h"
#include "input.h"
#include "vm.h"
#include "collision.h"
#include "states/glider.h"

static UBYTE launch = 3;

void glider_init(void) BANKED {
    script_memory[VAR_FUEL] = launch;
    PLAYER.dir = DIR_RIGHT;
}

void glider_update(void) BANKED {
    if (INPUT_RIGHT) blood_dx = PLAYER.move_speed;
    if (INPUT_LEFT) blood_dx = -PLAYER.move_speed;
    if (INPUT_A_PRESSED && tile_at(9, 10) == COLLISION_ALL)
        script_memory[VAR_FUEL] += 7;
    if (INPUT_B_PRESSED) {
        actors[1].pos.x += PX_TO_SUBPX(8);
        actors[1].dir = DIR_LEFT;
        actors[1].hidden = TRUE;
    }
    if (actors[1].pos.x == TILE_TO_SUBPX(16) && actors[1].hidden)
        script_memory[VAR_FUEL] = 77;
    if (INPUT_START_PRESSED) {
        PLAYER.pos.x = TILE_TO_SUBPX(3);
        blood_change_scene(1);
    }
}

void event_fuel(SCRIPT_CTX * THIS) OLDCALL BANKED {
    WORD n = *(WORD *)VM_REF_TO_PTR(FN_ARG0);
    WORD idx = *(WORD *)VM_REF_TO_PTR(FN_ARG1);
    script_memory[idx] += n;
}

void add_bonus(void) { script_memory[0] += blood_arg(0); }
"""
EVENT = """
export const id = "EVENT_FUEL";
export async function compile(input, h) {
    const values = await Promise.resolve([input.count, 3]);
    const fuel = values.reduce((n, item) => n + item, 0);
    h._stackPushReference(input.variable);
    h._stackPushConst(fuel);
    h._callNative("event_fuel");
    h._stackPop(2);
    h.nativeCall("add_bonus", [2]);
}
"""


def flight(tmp):
    walls = [0] * 360
    walls[10 * 20 + 9] = 15
    p = embedded(
        tmp,
        scene={
            "type": "GLIDER",
            "collisions": walls,
            "actors": [{"id": "bird", "spriteSheetId": "player", "x": 15, "y": 1}],
            "script": [command("FUEL", count=8, variable="0")],
        },
    )
    data = json.loads(p.read_text())
    data["variables"] = [{"id": "0", "symbol": "var_fuel", "name": "Fuel"}]
    data["scenes"].append(
        {"id": "ground", "type": "TOPDOWN", "backgroundId": "sea", "width": 20, "height": 18}
    )
    write(p, data)
    plugins = tmp / "plugins"
    write(plugins / "Wings/plugin.json", {"order": 5})
    write(
        plugins / "Wings/engine/engine.json",
        {"sceneTypes": [{"key": "GLIDER", "files": ["src/states/glider.c"]}]},
    )
    write(plugins / "Wings/engine/src/states/glider.c", ENGINE)
    write(plugins / "Wings/events/eventFuel.js", EVENT)
    for name, order, old, new in [("Late", 10, 4, 5), ("Early", -1, 3, 4)]:
        write(plugins / name / "plugin.json", {"order": order})
        write(
            plugins / name / "engine/src/states/glider.c.patch",
            f"--- a/file.c\n+++ b/file.c\n@@ -7 +7 @@\n-static UBYTE launch = {old};\n+static UBYTE launch = {new};\n",
        )
    return p


@needs_sdcc
def test_unused_engine_sources_and_patches_are_excluded_but_shared_files_remain(tmp_path):
    source = flight(tmp_path)
    folder = tmp_path / "plugins/Spare/engine"
    write(
        folder / "engine.json",
        {
            "sceneTypes": [
                {
                    "key": "SPARE",
                    "files": [
                        "src/states/spare.c",
                        "include\\states\\spare.h",
                        "src/states/glider.c",
                        "src/shared.c",
                    ],
                }
            ],
            "bloodGbc": {"sources": ["src/shared.c"]},
        },
    )
    write(folder / "src/states/spare.c.patch", "this missing controller is unused")
    write(folder / "include/states/spare.h", "#error unused header")
    write(folder / "src/shared.c", "int shared(void) { return 7; }\n")
    write(
        folder / "src/shared.c.patch",
        "@@ -1 +1 @@\n-int shared(void) { return 7; }\n+int shared(void) { return 9; }\n",
    )
    port = tmp_path / "port"
    report = import_project(source, port, native=True, javascript=True, strict=True)["native"]
    record = next(p for p in report["plugins"] if p["plugin"] == "Spare")
    assert record["unused"] == ["include/states/spare.h", "src/states/spare.c.patch"]
    assert not (port / "native/include/states/spare.h").exists()
    assert "return 9" in (port / "native/src/shared.c").read_text()
    assert "launch = 5" in (port / "native/src/states/glider.c").read_text()
    data = json.loads(source.read_text())
    data["scenes"][1]["type"] = "SPARE"
    write(source, data)
    with pytest.raises(CompileError, match="missing patch target src/states/spare.c"):
        import_project(source, tmp_path / "active", native=True, javascript=True)


@pytest.fixture(scope="module")
def cart(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("flight")
    source = flight(tmp)
    out = tmp / "game"
    report = import_project(source, out, javascript=True, native=True, strict=True)
    assert report["warnings"] == []
    engine = report["native"]
    assert [r["plugin"] for r in engine["patches"]] == ["Early", "Late"]
    assert engine["controllers"] == {"GLIDER": "glider"}
    assert engine["events"] == {"event_fuel": 2, "add_bonus": 3}
    assert (out / "native/src/states/glider.c").read_text() == ENGINE.replace(
        "launch = 3", "launch = 5"
    )
    assert (tmp / "plugins/Wings/engine/src/states/glider.c").read_text() == ENGINE
    assert generate(out, check=True)["code_bytes"] == engine["code_bytes"]
    return build(out, tmp / "game.gbc", "NATIVE", banked=True)


def play(press):
    first = press(2)
    assert first[0:4] == [0, 4, 10, 0]
    assert first[5] == 18 and first[16] == 6
    wall = press(45, "right")
    assert wall[8:12] == [56, 0, 80, 0]
    assert press(14, "a")[5] == 25
    assert press(8, "b")[5] == 77
    end = press(30, "start")
    assert end[:3] == [1, 3, 10] and end[5] == 77 and end[16] == 0


@needs_sdcc
def test_native_plugin(cart):
    run_controller(cart, play)


@needs_sdcc
@pytest.mark.libretro
def test_native_plugin_libretro(cart, core_path):
    run_controller(cart, play, core_path)


@needs_sdcc
def test_base_engine_patch_and_alt_rules(tmp_path):
    source = embedded(tmp_path)
    base = tmp_path / "base"
    write(base / "engine.json", {"version": "4.3.0-e1"})
    original = '#include "vm.h"\nvoid topdown_init(void) { script_memory[0] = 6; }\nvoid topdown_update(void) {}\n'
    write(base / "src/states/topdown.c", original)
    folder = tmp_path / "plugins/patch"
    write(
        folder / "plugin.json",
        {
            "engineAltRules": [
                {"when": {"gbsVersion": ">=4"}, "use": "wrong"},
                {
                    "when": {
                        "gbsVersion": "^3.1.0",
                        "engineVersion": "4.3.0-e1",
                        "additionalPlugins": ["other"],
                    },
                    "use": "compat",
                },
            ]
        },
    )
    write(tmp_path / "plugins/other/plugin.json", {})
    write(folder / "engine/src/states/topdown.c.patch", "invalid default patch")
    write(
        folder / "engineAlt/compat/src/states/topdown.c.patch",
        "@@ -2 +2 @@\n-void topdown_init(void) { script_memory[0] = 6; }\n+void topdown_init(void) { script_memory[0] = 42; }\n",
    )
    output = tmp_path / "direct.gbc"
    assert (
        main(["build", str(source), "--engine", str(base), "--mbc5", "--strict", "-o", str(output)])
        == 0
    )
    assert (base / "src/states/topdown.c").read_text() == original
    seen = []
    run_controller(output, lambda press: seen.append(press(1)[5]))
    assert seen == [42]


@needs_sdcc
def test_global_hooks_and_static_event(tmp_path):
    source = embedded(tmp_path, scene={"script": [command("BONUS")]})
    folder = tmp_path / "plugins/P"
    write(
        folder / "engine/src/blood.c.patch",
        "@@ -3,2 +3,3 @@\n-void blood_init(void) {}\n-void blood_update(void) {}\n+void blood_init(void) { script_memory[0] = 1; }\n+void blood_update(void) { if (INPUT_A_PRESSED) ++script_memory[0]; }\n+void bonus(void) { script_memory[0] += blood_arg(0); }\n",
    )
    write(
        folder / "events/eventBonus.js",
        'module.exports = { id: "EVENT_BONUS", compile: (i, h) => { h.nativeCall("bonus", [9]); } };',
    )
    output = tmp_path / "out"
    assert main(["import-gbs", str(source), str(output), "--strict", "--native"]) == 0
    cart = build(output, tmp_path / "out.gbc", "HOOKS", banked=True)
    seen = []
    run_controller(cart, lambda press: seen.extend((press(3)[5], press(14, "a")[5])))
    assert seen == [10, 11]


def test_import_is_opt_in_and_transactional(tmp_path):
    project = flight(tmp_path)
    with pytest.raises(CompileError, match="native engine"):
        import_project(project, tmp_path / "disabled", strict=True)
    folder = tmp_path / "plugins/Late/engine/src/states"
    write(folder / "glider.c.patch", "@@ -2 +2 @@\n-not here\n+bad\n")
    with pytest.raises(CompileError, match="plugin Late.*patch context"):
        import_project(project, tmp_path / "conflict", javascript=True, native=True)
    assert not (tmp_path / "conflict").exists()
    assert not (tmp_path / "disabled").exists()
    assert (tmp_path / "plugins/Wings/engine/src/states/glider.c").read_text() == ENGINE


@pytest.mark.parametrize("name", ["../other", "/path", "..", "dir/../x"])
def test_alt_tree_cannot_escape(tmp_path, name):
    with pytest.raises(CompileError, match="path"):
        alternate(
            tmp_path / "engine", {"engineAltRules": [{"when": {}, "use": name}]}, set(), "4.1", None
        )


@pytest.mark.parametrize("function", ["__bad();", "not_found"])
def test_invalid_native_symbol(tmp_path, function):
    project = embedded(tmp_path, scene={"script": [command("NATIVE_CALL", function=function)]})
    write(tmp_path / "plugins/P/engine/src/lib.c", "void ok(void) {}\n")
    with pytest.raises(CompileError, match="native .*function"):
        import_project(project, tmp_path / "refused", native=True)
    assert not (tmp_path / "refused").exists()


@needs_sdcc
def test_ejected_scene_fields_and_direct_script_handles(tmp_path):
    source = embedded(
        tmp_path,
        scene={
            "type": "WIND",
            "script": [
                command("ENGINE_FIELD_STORE", engineFieldKey="wind", value="1"),
                command("ENGINE_FIELD_SET", engineFieldKey="wind", value=64),
                command("ENGINE_FIELD_STORE", engineFieldKey="wind", value="2"),
            ],
            "actors": [
                {
                    "id": "bird",
                    "x": 14,
                    "y": 8,
                    "spriteSheetId": "player",
                    "script": [command("INC_VALUE", variable="0")],
                }
            ],
            "triggers": [
                {
                    "id": "gust",
                    "x": 15,
                    "y": 12,
                    "width": 1,
                    "height": 1,
                    "script": [command("VARIABLE_MATH", vectorX="0", operation="add", value=10)],
                }
            ],
        },
    )
    base = tmp_path / "assets/engine"
    write(
        base / "engine.json",
        {
            "sceneTypes": [{"key": "WIND", "files": ["src/states/wind.c"]}],
            "fields": [
                {"key": "wind", "cType": "WORD", "defaultValue": 25},
                {"key": "GUST", "cType": "define", "defaultValue": 3},
            ],
        },
    )
    write(
        base / "src/states/wind.c",
        """
#include "blood_engine.h"
WORD wind;
void wind_init(void) { script_memory[0] = GUST; }
void wind_update(void) {
    if (script_memory[1] != 25 || script_memory[2] != 64 || wind != 64)
        script_memory[0] = 128;
    if (INPUT_A_PRESSED)
        script_execute(actors[1].script.bank, actors[1].script.ptr, 0, 0);
    if (INPUT_B_PRESSED) trigger_interact(0);
    if (INPUT_RIGHT) PLAYER.pos.x += 1;
    if (INPUT_LEFT) PLAYER.pos.x -= wind;
}
""",
    )
    out = tmp_path / "out"
    report = import_project(source, out, native=True, strict=True)
    assert report["native"]["fields"] == {"wind": 25}
    cart = build(out, tmp_path / "wind.gbc", "NATIVE FIELDS", banked=True)

    def play(press):
        assert press(1)[5] == 3
        assert press(12, "a")[5] == 4
        assert press(12, "b")[5] == 14
        assert 33 <= press(82, "right")[8] <= 35
        assert press(6, "left")[8] < 33

    run_controller(cart, play)


def test_native_define_must_be_data(tmp_path):
    source = embedded(tmp_path)
    root = tmp_path / "plugins/flight/engine"
    write(
        root / "engine.json",
        {"fields": [{"key": "WIND", "cType": "define", "defaultValue": "1; void other() {}"}]},
    )
    write(root / "src/flight.c", "int wind;\n")
    with pytest.raises(CompileError, match="native define"):
        import_project(source, tmp_path / "out", native=True)
