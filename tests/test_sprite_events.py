"""Measure runtime sprite replacements and actor effects on the LCD."""

import json

import numpy as np
import pytest
from conftest import pyboy, run_controller
from libretro import Libretro
from test_actors import position
from test_animations import source
from test_engines import command, on
from test_hitboxes import move
from test_plugins import write

from blood_gbc import CompileError
from blood_gbc.driver import build
from blood_gbc.gbs import import_project


def prepare(tmp):
    path = source(tmp)
    data = json.loads(path.read_text())
    scene = data["scenes"][0]
    data["scenes"] = [scene]
    original = data["spriteSheets"][0]
    # Use different state indices for Run, and a state unique to the new sheet.
    states = original["states"]
    data["spriteSheets"].append(
        {
            **original,
            "id": "coat",
            "boundsWidth": 6,
            "boundsHeight": 8,
            "states": [
                {**states[2], "name": "", "id": "coat-idle"},
                {**states[4], "name": "Lift", "id": "coat-lift"},
                {**states[5], "name": "Run", "id": "coat-run"},
            ],
        }
    )
    folder = tmp / "plugins/FX/events"
    for name, body in {
        "CHANGE": """
            h.actorSetActive("box");
            h.actorSetSprite("coat");
            h.playerSetSprite("coat");
        """,
        "HIDE": "h.spritesHide();",
        "SHOW": "h.spritesShow();",
        "SPLIT": 'h.actorFXSplitOut("box", 8, 2, "pixels");',
        "JOIN": 'h.actorFXSplitIn("box", 1, 2, "tiles");',
        "FLASH": 'h.actorFXFlicker("player", 7);',
    }.items():
        write(
            folder / f"event{name}.js",
            'module.exports = {id:"EVENT_' + name + '",compile(input,h){' + body + "}};",
        )
    scene["script"] = [
        on("a", command("CHANGE")),
        on(
            "b",
            command("PLAYER_SET_SPRITE", spriteSheetId="player"),
            command("ACTOR_SET_SPRITE", actorId="box", spriteSheetId="player"),
        ),
        on("up", command("HIDE")),
        on("down", command("SHOW")),
        on(
            "select",
            command("ACTOR_SET_STATE", actorId="box", spriteStateId="coat-lift"),
            command("ACTOR_SET_STATE", actorId="player", spriteStateId="Run"),
        ),
        on("right", command("SPLIT")),
        on("left", command("JOIN")),
        on("start", command("FLASH")),
    ]
    write(path, data)
    return path


@pytest.fixture(scope="module")
def cart(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("sprite_fx")
    path = prepare(tmp)
    static, quick = tmp / "static", tmp / "quick"
    report = import_project(path, static, strict=True)
    import_project(path, quick, strict=True, javascript=True)
    assert report["scenes"][0]["sprite_parts"] == 2
    assert report["scenes"][0]["custom_collision_boxes"]
    assert [s["sheets"] for s in report["scenes"][0]["sprite_states"]] == [
        ["player", "coat"],
        ["player", "coat"],
    ]
    assert (static / "room0.blood").read_bytes() == (quick / "room0.blood").read_bytes()
    return build(quick, tmp / "sprite.gbc", "SPRITE FX", banked=True)


def play(press):
    def sample(n, *keys):
        black = np.all(press(n, *keys) == 0, axis=2)
        left = np.flatnonzero(black[:, :80].any(axis=0))
        right = np.flatnonzero(black[:, 80:].any(axis=0))
        return len(left), len(right), (int(right[0]) + 80 if len(right) else -1)

    def tap(key):
        sample(5, key)
        return sample(6)

    def trace(key, column):
        # The cores may spend different numbers of video frames on one update.
        # Compare successive changes of position/visibility in order.
        seq = []
        for n in range(34):
            value = sample(1, *([key] if n < 3 else []))[column]
            if not seq or value != seq[-1]:
                seq.append(value)
        return seq

    assert sample(3) == (1, 1, 96)
    assert tap("a") == (3, 3, 96)
    assert tap("select") == (8, 7, 96)
    assert tap("up") == (0, 0, -1)
    assert tap("down") == (8, 7, 96)
    assert tap("b") == (1, 1, 96)
    assert trace("right", 2) == [96, 98, 94, 100, 92, 102, 90, -1]
    assert trace("left", 2) == [-1, 104, 88, 102, 90, 100, 92, 98, 94, 96]
    assert trace("start", 0) == [1, 0, 1, 0, 1]
    assert sample(5) == (1, 1, 96)


def test_pyboy_sprite_events(cart):
    with pyboy(cart, frames=220) as emu:

        def press(n, *keys):
            for key in keys:
                emu.button(key, delay=n)
            emu.tick(n, True, False)
            return emu.screen.ndarray[:, :, :3]

        play(press)


@pytest.mark.libretro
def test_libretro_sprite_events(cart, core_path):
    with Libretro(core_path, cart) as core:
        core.advance(220)

        def press(n, *keys):
            core.advance(n, *keys)
            return core.rgb

        play(press)


def test_swapping_sheets_also_replaces_collision_bounds(tmp_path):
    path = prepare(tmp_path)
    data = json.loads(path.read_text())
    data["settings"]["startMoveSpeed"] = 4
    data["scenes"][0]["script"] = [
        on(
            key,
            command("ACTOR_SET_POSITION", actorId="player", x=4, y=10),
            command("PLAYER_SET_SPRITE", spriteSheetId=sheet),
            move("player", 110),
            position("player"),
        )
        for key, sheet in (("a", "coat"), ("b", "player"))
    ]
    write(path, data)
    port = tmp_path / "port"
    import_project(path, port, strict=True)
    rom = build(port, tmp_path / "bounds.gbc", "BOUNDS", banked=True)

    def verify(press):
        for key, width in (("a", 6), ("b", 16)):
            press(4, key)
            assert press(85)[5] == 96 - width

    run_controller(rom, verify)


@pytest.mark.parametrize(
    "event, error",
    [
        (command("ACTOR_EFFECTS", actorId="player", effect="splitOut", speed=0), "nonzero"),
        (command("ACTOR_EFFECTS", actorId="player", effect="flicker", time=-2), "duration"),
        (command("PLAYER_SET_SPRITE", spriteSheetId="missing"), "missing sprite"),
    ],
)
def test_bad_sprite_event_is_diagnostic(tmp_path, event, error):
    path = prepare(tmp_path)
    data = json.loads(path.read_text())
    data["scenes"][0]["script"] = [event]
    write(path, data)
    with pytest.raises(CompileError, match=error):
        import_project(path, tmp_path / "out", strict=True)
