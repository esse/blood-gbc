"""Import and play both GB Studio project formats through the real compiler."""

import json
import shutil

import numpy as np
import pytest
from conftest import DEBUG, FRAMES, ROOT, STATUS, TRAP, pyboy
from libretro import Libretro
from PIL import Image

from blood_gbc import CompileError
from blood_gbc.cli import main
from blood_gbc.driver import build
from blood_gbc.gbs import import_project
from blood_gbc.gbs.project import unpack

SAMPLE = ROOT / "samples/harbor"


@pytest.fixture(scope="module")
def harbor(tmp_path_factory):
    directory = tmp_path_factory.mktemp("harbor")
    project = directory / "game"
    report = import_project(SAMPLE, project, strict=True)
    assert report == json.loads((project / "import.json").read_text())
    assert report["warnings"] == []
    assert len(report["scenes"]) == 2
    assert report["scenes"][0]["width"] == 44
    assert report["variables"] == {"0": 0}
    assert (project / "room0.blood").is_file()
    assert (project / "room1.blood").is_file()
    path = build(project, directory / "harbor.gbc", "KITE HARBOR", banked=True)
    assert path.stat().st_size >= 65536
    return path


def sail(press, state):
    assert state() == [0, 5, 10, 0, 0, 0, 0, 0]
    yield "start"
    press("right", 30)
    assert state() == [0, 7, 10, 0, 0, 0, 0, 0]  # keeper blocks the way
    yield "blocked"
    press("a", 3)
    assert state()[4:6] == [1, 0]
    yield "talk"
    press("a", 3)
    assert state()[4:6] == [0, 1]  # a variable survives scene transitions
    yield "ticket"
    press("right", 90)
    assert 20 <= state()[1] < 32 and state()[6] == state()[1] - 9
    press("right", 200)
    assert state() == [1, 9, 14, 2, 1, 1, 0, 0]
    yield "arrival"
    press("a", 3)
    assert state() == [1, 9, 14, 2, 0, 1, 0, 0]
    yield "island"
    press("down", 25)
    assert state()[:3] == [0, 39, 10]
    # Wait for the return fade, then step south on the pier explicitly.
    press("down", 3)
    assert state()[:3] == [0, 39, 11]
    assert state()[4:8] == [0, 1, 24, 0]
    press("left", 260)
    assert state()[:3] == [0, 1, 11]  # return trip across the 32-tile seam
    yield "return"


def play_pyboy(emu):
    def press(key, n):
        emu.button_press(key)
        emu.tick(n, False, False)
        emu.button_release(key)
        emu.tick(25, True, False)
        assert emu.memory[STATUS : TRAP + 1] == [1, 0]

    for name in sail(press, lambda: emu.memory[DEBUG : DEBUG + 8]):
        if name == "talk":
            assert bytes(emu.memory[0x9C21:0x9C32]) == b"A ticket for you!"
        if name == "arrival":
            assert emu.memory[0xFE00] == 0  # player can't cover the text
        if name == "island":
            assert emu.memory[0xFE00] == 120
        yield name, emu.screen.ndarray[:, :, :3].copy()


@pytest.fixture(scope="module")
def playthrough(harbor):
    with pyboy(harbor, frames=220) as emu:
        return dict(play_pyboy(emu))


def test_imported_game(playthrough):
    assert len(playthrough) == 7
    assert len(np.unique(playthrough["start"].reshape(-1, 3), axis=0)) >= 17
    assert not np.array_equal(playthrough["island"], playthrough["start"])
    assert not np.array_equal(playthrough["talk"], playthrough["ticket"])


@pytest.mark.libretro
def test_imported_game_libretro(harbor, playthrough, core_path):
    with Libretro(core_path, harbor) as other:
        other.advance(220)
        ram = other.regions[0xC000]

        def press(name, n):
            other.advance(n, name)
            other.advance(25)
            assert ram[0xA0:0xA2] == [1, 0]

        for name in sail(press, lambda: ram[0x100:0x108]):
            np.testing.assert_array_equal(other.rgb, playthrough[name], err_msg=name)


def embedded(tmp_path, *, width=20, height=18, scene=None, settings=None):
    """Build a compact 3.x project with original, automatic-color tile data."""
    project = tmp_path / "harbor.gbsproj"
    assets = tmp_path / "assets"
    (assets / "backgrounds").mkdir(parents=True)
    (assets / "sprites").mkdir()
    image = Image.new("RGB", (8 * width, 8 * height), (248, 112, 96))
    for y in range(height):
        image.paste((32, 144, 104), (0, y * 8, width * 8, y * 8 + 1))
        if y % 2:
            image.paste((24, 40, 88), (0, y * 8 + 1, width * 8, y * 8 + 4))
    image.save(assets / "backgrounds" / "sea.png")
    shutil.copyfile(SAMPLE / "assets/sprites/keeper.png", assets / "sprites/actor.png")
    data = {
        "_version": "3.2.0",
        "name": "South",
        "backgrounds": [{"id": "sea", "filename": "sea.png", "autoColor": True}],
        "spriteSheets": [{"id": "player", "filename": "actor.png"}],
        "scenes": [
            {
                "id": "field",
                "backgroundId": "sea",
                "width": width,
                "height": height,
                "type": "TOPDOWN",
                **(scene or {}),
            }
        ],
        "settings": {
            "startX": 4,
            "startY": 10,
            "startMoveSpeed": 2,
            "playerSpriteSheetId": "player",
            **(settings or {}),
        },
    }
    project.write_text(json.dumps(data))
    return project


def test_import_cli_and_legacy_direct_build(tmp_path, capsys):
    scene = {
        "script": [
            {
                "command": "EVENT_SET_VALUE",
                "args": {"variable": "0", "value": {"type": "number", "value": 12}},
            },
            {
                "command": "EVENT_IF",
                "args": {
                    "condition": {
                        "type": "eq",
                        "valueA": {"type": "variable", "value": "0"},
                        "valueB": {"type": "number", "value": 12},
                    }
                },
                "children": {"true": [{"command": "EVENT_INC_VALUE", "args": {"variable": "0"}}]},
            },
        ],
        "triggers": [
            {
                "id": "counter",
                "x": 6,
                "y": 10,
                "width": 2,
                "height": 1,
                "script": [{"command": "EVENT_INC_VALUE", "args": {"variable": "0"}}],
                "leaveScript": [{"command": "EVENT_INC_VALUE", "args": {"variable": "0"}}],
            }
        ],
        "collisions": [0] * 208 + [4],
    }
    source = embedded(tmp_path, scene=scene)
    original = source.read_bytes()
    output = tmp_path / "package"
    assert main(["import-gbs", str(source), str(output), "--strict"]) == 0
    assert (output / "import.json").exists()
    assert main(["import-gbs", str(source), str(output)]) == 1
    assert "refusing to overwrite" in capsys.readouterr().err
    path = tmp_path / "legacy.gbc"
    assert main(["build", str(source), "--strict", "-o", str(path)]) == 0
    assert source.read_bytes() == original
    assert len(path.read_bytes()) == 32768
    with pyboy(path, frames=200) as emu:
        assert emu.memory[DEBUG + 5] == 13
        assert emu.screen.ndarray[0, 0, :3].tolist() == [32, 144, 104]
        assert emu.screen.ndarray[2, 0, :3].tolist() == [248, 112, 96]
        emu.button("right", delay=32)
        emu.tick(50, True, False)
        assert emu.memory[DEBUG + 1] == 6
        assert emu.memory[DEBUG + 5] == 14
        emu.button("left", delay=30)
        emu.tick(50, True, False)
        assert emu.memory[DEBUG + 1] == 0
        assert emu.memory[DEBUG + 5] == 15


def test_large_banked_vertical_map(tmp_path):
    # 18,000 tile/attribute bytes exceed one ROM bank. Start on a strip
    # boundary, then scroll through both a ROM band and a hardware map seam.
    source = embedded(tmp_path, width=100, height=90, settings={"startY": 27})
    path = tmp_path / "tall.gbc"
    assert main(["build", str(source), "--strict", "--mbc5", "-o", str(path)]) == 0
    with pyboy(path, frames=200) as emu:
        assert emu.memory[DEBUG + 7] == 18
        emu.button("down", delay=115)
        emu.tick(145, True, False)
        top = emu.memory[DEBUG + 7]
        assert top > 38
        assert emu.memory[0xFF42] == top * 8 % 256
        for y in range(18):
            color = [24, 40, 88] if (top + y) % 2 else [248, 112, 96]
            assert emu.screen.ndarray[y * 8 + 2, 0, :3].tolist() == color
        assert emu.memory[TRAP] == 0


def test_tilemap_layer_visibility_and_color(tmp_path):
    source = embedded(tmp_path)
    data = json.loads(source.read_text())
    folder = tmp_path / "assets/tilesets"
    folder.mkdir()
    img = Image.new("RGB", (16, 8), "#e0f8cf")
    img.paste("#071821", (8, 0, 16, 8))
    img.save(folder / "tiles.png")
    data["tilesets"] = [{"id": "tiles", "filename": "tiles.png"}]
    data["scenes"][0]["tilemap"] = {
        "tilesets": [{"id": "tiles", "width": 2, "height": 1}],
        "layers": [
            {"tiles": "1:a0"},
            {"visible": True, "tiles": "0;2"},
            {"visible": False, "tiles": "2:a0"},
        ],
    }
    source.write_text(json.dumps(data))
    out = tmp_path / "game"
    import_project(source, out, strict=True)
    with pyboy(build(out, tmp_path / "maps.gbc", "TILES"), frames=200) as emu:
        assert emu.screen.ndarray[0, 0, :3].tolist() == [224, 248, 200]
        assert emu.screen.ndarray[0, 8, :3].tolist() == [0, 24, 32]


def test_import_warnings_and_text_are_data(tmp_path):
    scene = {
        "type": "CUSTOM_TEST_ENGINE",
        "script": [
            {"command": "EVENT_RUN_SCRIPT", "args": {"script": "never execute this"}},
            {"command": "EVENT_TEXT", "args": {"text": 'hi " } \\n $UNSUPPORTED$ €'}},
        ],
    }
    source = embedded(tmp_path, scene=scene)
    out = tmp_path / "package"
    with pytest.raises(CompileError, match="EVENT_RUN_SCRIPT"):
        import_project(source, out, strict=True)
    assert not out.exists()
    report = import_project(source, out)
    assert len(report["warnings"]) == 4
    code = (out / "room0.blood").read_text()
    assert "never execute this" not in code
    assert r"\x22" in code and r"\x5c" in code and r"\x24" in code


@pytest.mark.parametrize(
    "filename", ["../sprites/actor.png", "/tmp/test.png", "missing.png", "link.png"]
)
def test_untrusted_or_missing_assets(tmp_path, filename):
    source = embedded(tmp_path)
    data = json.loads(source.read_text())
    data["backgrounds"][0]["filename"] = filename
    source.write_text(json.dumps(data))
    (tmp_path / "assets/backgrounds/link.png").symlink_to(tmp_path.parent / "outside.png")
    destination = tmp_path / "out"
    with pytest.raises(CompileError, match="(path|cannot load)"):
        import_project(source, destination)
    assert not destination.exists()


def test_bounded_map_decoding():
    assert unpack("0f!002+8010+", 19, "map") == [15, 0, 0] + [128] * 16
    assert unpack("1;z:2;1a", 4, "layer", tilemap=True) == [1, 35, 35, 46]
    for bad in ("ff", "00+", "00ffffff+", "00!7", "00gg+", "0f0+", [256], [-1]):
        with pytest.raises(CompileError):
            unpack(bad, 5, "map")


def test_dialogue_variables_and_legacy_comparison(tmp_path):
    scene = {
        "script": [
            {"command": "EVENT_SET_VALUE", "args": {"variable": "0", "value": -32768}},
            {"command": "EVENT_SET_VALUE", "args": {"variable": "L0", "value": 42}},
            {
                "command": "EVENT_IF_VALUE_COMPARE",
                "args": {"vectorX": "0", "operator": "<", "vectorY": "L0"},
                "children": {
                    "true": [
                        {
                            "command": "EVENT_TEXT",
                            "args": {"text": "Hi $L0$/$00$!\n$0$ ($1$)\nMax:$L0$"},
                        },
                    ]
                },
            },
            {"command": "EVENT_END"},
            {"command": "EVENT_INC_VALUE", "args": {"variable": "0"}},
        ]
    }
    source = embedded(tmp_path, scene=scene)
    out = tmp_path / "package"
    report = import_project(source, out, strict=True)
    assert report["variables"] == {"0": 0, "field:L0": 1, "1": 2}
    with pyboy(build(out, tmp_path / "dialogue.gbc", "FIELDS"), frames=260) as emu:
        assert emu.memory[DEBUG + 4] == 1
        for address, row in (
            (0x9C20, b"Hi 42/-32768!"),
            (0x9C40, b"-32768 (0)"),
            (0x9C60, b"Max:42"),
        ):
            assert bytes(emu.memory[address : address + 20]) == b"|" + row.ljust(18) + b"|"
        emu.button("a", delay=3)
        emu.tick(20, False, False)
        assert emu.memory[DEBUG + 4 : DEBUG + 6] == [0, 0]


def test_offscreen_actors_share_oam(tmp_path):
    actors = [
        {"id": f"actor_{i}", "x": i * 5 + 2, "y": i % 8 + 2, "spriteSheetId": "player"}
        for i in range(14)
    ]
    source = embedded(tmp_path, width=76, scene={"actors": actors})
    out = tmp_path / "package"
    report = import_project(source, out, strict=True)
    assert report["scenes"][0]["sprite_parts"] > 40
    path = build(out, tmp_path / "actors.gbc", "ACTORS", banked=True)
    with pyboy(path, frames=260) as emu:

        def visible():
            # Read published OAM. The WRAM mirror can be halfway through
            # clear_sprites() when the emulator stops between host frames.
            return {emu.memory[i] for i in range(0xFE00, 0xFEA0, 4)} - {0}

        def presents():
            return int.from_bytes(emu.memory[FRAMES : FRAMES + 2], "little")

        assert 24 in visible() and 64 not in visible()
        before = presents()
        emu.tick(120, False, False)
        assert (presents() - before) % 65536 >= 119
        before = presents()
        emu.button_press("right")
        emu.tick(500, False, False)
        assert (presents() - before) % 65536 >= 400
        emu.button_release("right")
        emu.tick(25, True, False)
        assert emu.memory[STATUS : TRAP + 1] == [1, 0]
        assert emu.memory[DEBUG + 1] == 74
        assert 64 in visible() and 24 not in visible()


def test_menus_input_switch_and_flags(tmp_path):
    def event(command, **args):
        return {"command": "EVENT_" + command, "args": args}

    def when(command, yes, **args):
        return {**event(command, **args), "children": {"true": [yes]}}

    scene = {
        "script": [
            event("CHOICE", variable="0", trueText="Sail", falseText="Stay"),
            when("IF_FALSE", event("STOP"), variable="0"),
            event(
                "MENU",
                variable="0",
                items=3,
                option1="Sea",
                option2="Hill",
                option3="Dock",
                cancelOnLastOption=True,
            ),
            {
                **event("SWITCH", variable="0", choices=2),
                "children": {
                    "true0": [event("SET_VALUE", variable="0", value=10)],
                    "true1": [event("SET_VALUE", variable="0", value=20)],
                    "false": [event("STOP")],
                },
            },
            event("SET_FLAGS", variable="1", flag1=True),
            event("ADD_FLAGS", variable="1", flag16=True),
            event("CLEAR_FLAGS", variable="1", flag1=True),
            when(
                "IF_FLAGS_COMPARE",
                event("VARIABLE_MATH", vectorX="0", operation="add", value=4),
                variable="1",
                flag=15,
            ),
            when(
                "IF_ACTOR_AT_POSITION",
                event("INC_VALUE", variable="0"),
                actorId="player",
                x=4,
                y=10,
            ),
            event("AWAIT_INPUT", input=["start", "select"]),
            when("IF_INPUT", event("INC_VALUE", variable="0"), input=["start"]),
        ]
    }
    source = embedded(tmp_path, scene=scene)
    out = tmp_path / "package"
    import_project(source, out, strict=True)
    with pyboy(build(out, tmp_path / "choices.gbc", "CHOICES", banked=True), frames=240) as emu:
        import io

        initial = io.BytesIO()
        emu.save_state(initial)

        def press(key):
            emu.button(key, delay=6)
            emu.tick(30, True, False)
            assert emu.memory[STATUS : TRAP + 1] == [1, 0]

        assert emu.memory[DEBUG + 4] == 2
        assert bytes(emu.memory[0x9C21:0x9C27]) == b"> Sail"
        press("down")
        assert bytes(emu.memory[0x9C41:0x9C47]) == b"> Stay"
        press("a")
        assert emu.memory[DEBUG + 4 : DEBUG + 6] == [0, 0]
        for keys, expected in [
            (("b",), 0),
            (("up", "a"), 0),
            (("a", "select"), 15),
            (("down", "a", "start"), 26),
        ]:
            initial.seek(0)
            emu.load_state(initial)
            press("a")
            assert bytes(emu.memory[0x9C21:0x9C26]) == b"> Sea"
            for key in keys:
                press(key)
            assert emu.memory[DEBUG + 4 : DEBUG + 6] == [0, expected]


def test_dialogue_contrast_in_a_full_palette_scene(tmp_path):
    source = embedded(
        tmp_path,
        scene={
            "tileColors": list(range(8)),
            "paletteIds": [f"slot{i}" for i in range(8)],
            "script": [{"command": "EVENT_TEXT", "args": {"text": "Hi!"}}],
        },
    )
    data = json.loads(source.read_text())
    data["backgrounds"][0]["autoColor"] = False
    data["palettes"] = [
        {
            "id": f"slot{i}",
            "colors": ["FFFFFF", "CCCCCC", "AAAAAA", "000000" if i == 3 else "FFFFFF"],
        }
        for i in range(8)
    ]
    source.write_text(json.dumps(data))
    out = tmp_path / "package"
    import_project(source, out, strict=True)
    with pyboy(build(out, tmp_path / "palette.gbc", "PALETTE"), frames=230) as emu:
        glyph = emu.screen.ndarray[112:120, 8:16, :3]
        assert np.unique(glyph.reshape(-1, 3), axis=0).tolist() == [[0, 0, 0], [248, 248, 248]]


def test_script_arrays_constants_and_checked_indexes(tmp_path):
    def number(n):
        return {"type": "number", "value": n}

    def variable(key, index=None):
        ref = {"type": "variable", "value": key}
        if index is not None:
            ref["index"] = index
        return ref

    def assign(key, value):
        return {"command": "EVENT_SET_VALUE", "args": {"variable": key, "value": value}}

    price = {"type": "constant", "value": "price"}
    items = variable("08")
    last = variable("8", variable("1"))
    add_to_total = {
        "command": "EVENT_VARIABLE_MATH",
        "args": {"vectorX": "0", "vectorY": "L0", "operation": "add", "other": "var"},
    }
    script = [
        assign("0", number(0)),
        assign("1", number(3)),
        {
            "command": "EVENT_ARRAY_SET",
            "args": {"array": items, "values": [number(3), price, number(5)]},
        },
        assign(last, number(8)),
        {
            "command": "EVENT_ARRAY_FOR_EACH",
            "args": {"array": "8", "variable": "L0"},
            "children": {"true": [add_to_total]},
        },
        {
            "command": "EVENT_IF_VALUE_IN_ARRAY",
            "args": {"array": "8", "value": price},
            "children": {"true": [{"command": "EVENT_INC_VALUE", "args": {"variable": "0"}}]},
        },
        assign(
            "0", {"type": "add", "valueA": variable("0"), "valueB": {"type": "len", "value": items}}
        ),
        assign("0", {"type": "add", "valueA": variable("0"), "valueB": last}),
    ]
    source = embedded(tmp_path, scene={"script": script})
    data = json.loads(source.read_text())
    data["variables"] = [{"id": 8, "name": "Inventory", "type": "array", "length": 4}]
    data["constants"] = [{"id": "price", "name": "Price", "value": 19}]
    source.write_text(json.dumps(data))
    out = tmp_path / "package"
    report = import_project(source, out, strict=True)
    assert report["arrays"] == {"8": {"field": "array_0", "length": 4}}
    assert report["constants"] == {"price": 19}
    with pyboy(build(out, tmp_path / "inventory.gbc", "INVENTORY", banked=True), frames=240) as emu:
        assert emu.memory[DEBUG + 5] == 3 + 19 + 5 + 8 + 1 + 4 + 8
        assert emu.memory[TRAP] == 0

    data["scenes"][0]["script"] = [assign(variable("8", number(4)), number(3))]
    source.write_text(json.dumps(data))
    with pytest.raises(CompileError, match="array index"):
        import_project(source, tmp_path / "invalid", strict=True)
    data["scenes"][0]["script"] = [assign("1", number(4)), assign(last, number(3))]
    source.write_text(json.dumps(data))
    trapped = tmp_path / "trapped"
    import_project(source, trapped, strict=True)
    from pyboy import PyBoy

    emu = PyBoy(
        str(build(trapped, tmp_path / "trap.gbc", "ARRAY TRAP")),
        window="null",
        sound_emulated=False,
        log_level="ERROR",
    )
    try:
        emu.set_emulation_speed(0)
        emu.tick(240, False, False)
        assert emu.memory[STATUS : TRAP + 1] == [255, 3]
    finally:
        emu.stop(save=False)


def test_split_variable_resource_and_budget(tmp_path):
    project = tmp_path / "source"
    shutil.copytree(SAMPLE, project)
    scene = project / "project/scenes/quay/scene.gbsres"
    values = project / "project/variables.gbsres"
    meta = json.loads(values.read_text())
    meta["variables"].append({"id": "2", "name": "Kit", "type": "array", "length": 8})
    meta["constants"] = [{"id": "count", "name": "Count", "value": 45}]
    values.write_text(json.dumps(meta))
    data = json.loads(scene.read_text())
    data["script"] = [
        {
            "command": "EVENT_ARRAY_SET",
            "args": {"array": "2", "values": [{"type": "constant", "value": "count"}]},
        }
    ]
    scene.write_text(json.dumps(data))
    report = import_project(project, tmp_path / "out", strict=True)
    assert report["arrays"]["2"]["length"] == 8
    assert report["constants"] == {"count": 45}
    meta["variables"].append({"id": "02", "name": "Duplicate", "type": "number"})
    values.write_text(json.dumps(meta))
    with pytest.raises(CompileError, match="duplicate variable id"):
        import_project(project, tmp_path / "duplicate", strict=True)
    meta["variables"].pop()
    meta["variables"][1]["length"] = 512
    values.write_text(json.dumps(meta))
    with pytest.raises(CompileError, match="512-word WRAM budget"):
        import_project(project, tmp_path / "invalid", strict=True)
