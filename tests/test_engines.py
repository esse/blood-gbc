"""Playable controller, camera and event checks across three CGB implementations."""

import json

import numpy as np
import pytest
from conftest import DEBUG, FRAMES, STATUS, TRAP, pyboy
from libretro import Libretro
from PIL import Image
from test_import import embedded

from blood_gbc import CompileError
from blood_gbc.driver import build
from blood_gbc.gbs import import_project


def command(name, **args):
    return {"command": "EVENT_" + name, "args": args}


def on(key, *events, override=True):
    return {
        **command("SET_INPUT_SCRIPT", input=key, override=override),
        "children": {"true": list(events)},
    }


def switch(scene, x, y, direction="right"):
    return command("SWITCH_SCENE", sceneId=scene, x=x, y=y, direction=direction)


def engine_game(tmp_path):
    project = embedded(tmp_path, width=48, height=24)
    data = json.loads(project.read_text())
    # Each column and row has a distinguishable pattern, including both
    # sides of the wrapping 32-tile hardware map.
    path = tmp_path / "assets/backgrounds/sea.png"
    with Image.open(path) as src:
        image = src.copy()
    for x in range(48):
        for y in range(24):
            image.putpixel((8 * x + x % 8, 8 * y + 4 + y % 4), (32, 144, 104))
            image.putpixel((8 * x + x // 8, 8 * y + 1), (32, 144, 104))
    image.save(path)
    sheet = data["spriteSheets"][0]
    for name in ("cursor", "platform_player"):
        animations = [
            {"frames": [{"tiles": [{"sliceX": column * 8, "sliceY": 0}]}]}
            for column in (0, 1, 1, 0, 1, 0, 0, 1)
        ]
        data["spriteSheets"].append(
            {
                **sheet,
                "id": name,
                "states": [{"animationType": name, "animations": animations}],
            }
        )
    base = data["scenes"][0]

    def room(mode, *events, **kw):
        return {**base, "id": mode, "type": mode, "script": list(events), **kw}

    counter = command("INC_VALUE", variable="0")
    cells = [0] * (48 * 24)
    cells[13 * 48 : 14 * 48] = [15] * 48
    for y in range(7, 13):
        cells[y * 48 + 5] = 16
    cells[9 * 48 + 9 : 9 * 48 + 15] = [1] * 6
    # Sprint across the wrapping seam before hitting a one-sided wall.
    edge = [0] * len(cells)
    for y in range(24):
        edge[y * 48 + 44] = 4
    data["scenes"] = [
        room("LOGO", on(["start", "a"], switch("ADVENTURE", 4, 10))),
        room(
            "ADVENTURE",
            on("up", counter),
            on("b", command("REMOVE_INPUT_SCRIPT", input="up"), override=False),
            on("select", switch("POINTNCLICK", 4, 10)),
            collisions=edge,
            triggers=[
                {
                    "id": "touch",
                    "x": 33,
                    "y": 0,
                    "width": 1,
                    "height": 24,
                    "script": [counter],
                    "leaveScript": [counter],
                }
            ],
        ),
        room(
            "POINTNCLICK",
            on("select", switch("PLATFORM", 4, 12)),
            playerSpriteSheetId="cursor",
            triggers=[
                {"id": "hotspot", "x": 8, "y": 9, "width": 5, "height": 3, "script": [counter]}
            ],
        ),
        room(
            "PLATFORM",
            on("select", switch("SHMUP", 3, 10)),
            on("start", command("ACTOR_SET_POSITION", actorId="player", x=11, y=8)),
            collisions=cells,
            playerSpriteSheetId="platform_player",
        ),
        room(
            "SHMUP",
            on("select", switch("TOPDOWN", 5, 9)),
            on("b", command("ENGINE_FIELD_SET", engineFieldKey="shooter_scroll_speed", value=0)),
            on("a", command("ENGINE_FIELD_SET", engineFieldKey="shooter_scroll_speed")),
            on(
                "start",
                command("ENGINE_FIELD_STORE", engineFieldKey="shooter_scroll_speed", value="0"),
            ),
            triggers=[
                {
                    "id": "arrive",
                    "x": 21,
                    "y": 2,
                    "width": 1,
                    "height": 1,
                    "script": [counter],
                    "leaveScript": [counter],
                }
            ],
        ),
        room("TOPDOWN", on("start", switch("LOGO", 0, 0))),
    ]
    data["engineFieldValues"] = [
        {"id": "topdown_grid", "value": 16},
        {"id": "FEAT_ADVENTURE_RUN", "value": 1},
        {"id": "FEAT_PLATFORM_DOUBLE_JUMP", "value": 1},
        {"id": "SHOOTER_TRIGGER_ACTIVATION", "value": "ON_SCREEN_ENTER"},
        {"id": "SHOOTER_MOVEMENT_TYPE", "value": "MOVEMENT_TYPE_LOCK_PERPENDICULAR"},
    ]
    project.write_text(json.dumps(data))
    return project


@pytest.fixture(scope="module")
def controllers(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("controllers")
    src = engine_game(tmp_path)
    package = tmp_path / "port"
    report = import_project(src, package, strict=True)
    assert [r["engine"] for r in report["scenes"]] == [
        "LOGO",
        "ADVENTURE",
        "POINTNCLICK",
        "PLATFORM",
        "SHMUP",
        "TOPDOWN",
    ]
    return build(package, tmp_path / "controllers.gbc", "CONTROLLERS", banked=True)


def play(press, read):
    def state():
        data = read()
        # Tile and pixel positions, camera, engine, grounded and climbing.
        return (
            data[:8]
            + [int.from_bytes(data[i : i + 2], "little") for i in range(8, 16, 2)]
            + data[16:]
        )

    assert state()[12] == 1
    press(25, "right")
    assert state()[0:3] == [0, 0, 0]
    yield "logo"
    press(5, "start", wait=35)
    assert state()[0:3] == [1, 4, 10] and state()[12] == 2, state()
    press(2, "up")
    assert state()[5] == 1 and state()[9] == 80, state()
    press(3, "b")
    press(20, "up", "right")
    x, y = state()[8:10]
    assert 41 <= x < 50 and 63 <= y <= 71, state()
    press(280, "right", "b")
    assert state()[5] == 3 and state()[8:11:2] == [336, 224], state()
    press(170, "down")
    assert state()[9] == 184 and state()[11] == 48, state()
    yield "right edge"
    press(380, "left", "up", "b")
    assert state()[8:12] == [0, 0, 0, 0] and state()[5] == 5, state()
    yield "left edge"
    press(4, "select", wait=35)
    assert state()[:3] == [2, 4, 10] and state()[12] == 4, state()
    yield "cursor"
    press(20, "right")
    assert state()[5] == 5 and 8 <= state()[1] < 13, state()
    yield "hover"
    press(24, "a")
    assert state()[5] == 6, state()
    press(4, "select", wait=35)
    assert state()[12:] == [3, 1, 0] and state()[9] == 96, state()
    press(16, "up", wait=4)
    assert 72 <= state()[9] < 91 and state()[14] == 1, state()
    press(80, "down")
    assert state()[9] == 96, state()
    press(11, "a", wait=2)
    assert state()[9] < 71 and state()[13] == 0, state()
    takeoff = state()[9]
    press(10, "a", wait=2)
    assert state()[9] < takeoff - 20, state()
    press(80)
    assert state()[9] == 96 and state()[13] == 1, state()
    press(5, "start", wait=32)
    assert state()[9] == 64 and state()[13] == 1, state()
    press(4, "down", "a", wait=40)
    assert state()[9] == 96, state()
    press(250, "right")
    assert state()[8:11] == [368, 96, 224], state()
    yield "platform"
    press(4, "select", wait=40)
    assert state()[12] == 5 and 10 < state()[10] < 115 and state()[5] == 7, state()
    assert state()[8] - state()[10] == 24
    press(3, "b")
    stopped = state()[10]
    press(25)
    assert state()[10] == stopped
    press(4, "a")
    press(140, "right", "down")
    assert state()[8:12] == [248, 144, 224, 8] and state()[5] == 8, state()
    yield "shooter"
    press(3, "start")
    assert state()[5] == 32
    press(4, "select", wait=35)
    assert state()[0:3] == [5, 5, 9] and state()[12] == 0, state()
    press(2, "right", wait=20)
    assert state()[1] == 7 and state()[8:12] == [56, 72, 0, 0], state()
    press(4, "start", wait=35)
    assert state()[0:3] == [0, 0, 0] and state()[12] == 1, state()
    assert state()[8:12] == [0, 0, 0, 0] and state()[13:] == [0, 0], state()
    yield "return"


def play_pyboy(e):
    def press(n, *keys, wait=10):
        for key in keys:
            e.button_press(key)
        e.tick(n, False, False)
        for key in keys:
            e.button_release(key)
        e.tick(wait, True, False)
        assert e.memory[STATUS : TRAP + 1] == [1, 0]

    for name in play(press, lambda: e.memory[DEBUG : DEBUG + 19]):
        yield name, e.screen.ndarray[:, :, :3].copy()


@pytest.fixture(scope="module")
def scenes(controllers):
    with pyboy(controllers, frames=220) as e:
        assert e.memory[0xFF4D] & 128
        return dict(play_pyboy(e))


def test_camera_wrap_and_scene_changes(scenes, controllers):
    assert len(scenes) == 8
    np.testing.assert_array_equal(scenes["logo"], scenes["return"])
    with Image.open(controllers.parent / "assets/backgrounds/sea.png") as image:
        pixels = np.asarray(image)
        np.testing.assert_array_equal(scenes["logo"], pixels[:144, :160])
        # Exclude only the player's bounding box at each extreme.
        np.testing.assert_array_equal(scenes["right edge"][:128], pixels[48:176, 224:384])
        np.testing.assert_array_equal(scenes["left edge"][8:], pixels[8:144, :160])
    assert not np.array_equal(scenes["cursor"], scenes["hover"])


def rate_check(advance, frames):
    advance(5, "a")
    advance(35)
    advance(4, "select")
    advance(35)
    advance(4, "select")
    advance(35)
    before = frames()
    advance(80, "right")
    assert (frames() - before) % 65536 >= 79


def test_double_speed_platform_frames(controllers):
    with pyboy(controllers, frames=220) as e:

        def advance(n, *keys):
            for key in keys:
                e.button(key, delay=n)
            e.tick(n, False, False)

        rate_check(advance, lambda: int.from_bytes(e.memory[FRAMES : FRAMES + 2], "little"))
        assert e.memory[DEBUG + 16] == 3 and e.memory[DEBUG + 1] > 12


@pytest.mark.libretro
def test_scene_controllers_on_hardware_cores(controllers, scenes, core_path):
    with Libretro(core_path, controllers) as other:
        other.advance(220)
        ram = other.regions[0xC000]

        def press(n, *keys, wait=10):
            other.advance(n, *keys)
            other.advance(wait)
            assert ram[0xA0:0xA2] == [1, 0]

        for name in play(press, lambda: ram[0x100:0x113]):
            np.testing.assert_array_equal(other.rgb, scenes[name], err_msg=name)
        rate_check(other.advance, lambda: int.from_bytes(ram[0xA2:0xA4], "little"))
        assert ram[0x110] == 3 and ram[0x101] > 12


def test_validate_engine_configuration(tmp_path):
    source = embedded(tmp_path, scene={"type": "PLATFORM"})
    data = json.loads(source.read_text())
    for key, value in (
        ("plat_walk_vel", 65535),
        ("INPUT_PLATFORM_JUMP", "unknown"),
        ("FEAT_PLATFORM_RUN", 2),
    ):
        data["engineFieldValues"] = [{"id": key, "value": value}]
        source.write_text(json.dumps(data))
        with pytest.raises(CompileError, match=key):
            import_project(source, tmp_path / "port", strict=True)
        assert not (tmp_path / "port").exists()
