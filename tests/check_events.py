"""Run locally supplied GB Studio JavaScript handlers in original test rooms."""

from __future__ import annotations

import argparse
import json
import shutil
import tempfile
from pathlib import Path

import test_sprite_events as sprites
from conftest import run_controller
from libretro import find_core
from test_engines import command, on
from test_event_loops import add, block, count, set_value, variable
from test_hitboxes import box
from test_import import embedded

from blood_gbc.driver import build
from blood_gbc.gbs import import_project
from blood_gbc.gbs.event_js import PluginError
from blood_gbc.gbs.js_runtime import JavaScript

MOVEMENT = (
    "Loop",
    "LoopFor",
    "LoopWhile",
    "ActorSetCollisionBox",
    "ActorMoveTo",
    "ActorCollisionsDisable",
    "ActorCollisionsEnable",
    "ActorInvoke",
    "ActorSetPosition",
)
SPRITES = ("ActorSetSprite", "PlayerSetSprite", "SpritesShow", "SpritesHide", "ActorEffects")


def movement_room(base):
    path = embedded(base, settings={"startDirection": "right", "startMoveSpeed": 4})
    data = json.loads(path.read_text())
    actor = "sign"
    walk = command(
        "ACTOR_MOVE_TO",
        actorId="player",
        x=10,
        y=10,
        collideWith=["actors"],
        moveType="horizontal",
        units="tiles",
        lockDirection=[],
    )
    home = command("ACTOR_SET_POSITION", actorId="player", x=4, y=10, units="tiles")
    data["scenes"][0].update(
        actors=[{"id": actor, "spriteSheetId": "player", "x": 8, "y": 10, "script": [add(3)]}],
        script=[
            set_value("0", 0),
            count("1", 1, "<=", 5, "+=", 1, add(variable("1"))),
            block(
                "LOOP_WHILE",
                command("DEC_VALUE", variable="0"),
                condition={"type": "gt", "valueA": variable("0"), "valueB": 12},
            ),
            box("player", 0, 0, 8, 8),
            on("right", walk),
            on("b", command("ACTOR_COLLISIONS_DISABLE", actorId=actor), walk),
            on("left", home, command("ACTOR_COLLISIONS_ENABLE", actorId=actor)),
            on("up", walk),
            on("down", home),
            on("a", command("ACTOR_INVOKE", actorId=actor)),
            on("select", block("LOOP", block("IF_INPUT", add(2), command("END"), input="start"))),
        ],
    )
    path.write_text(json.dumps(data))
    return path


def movement_route(press):
    def tap(key):
        press(5, key)
        return press(40)

    assert press(5)[5] == 12
    assert [tap(key)[1] for key in ("right", "b", "left", "up", "down")] == [7, 10, 4, 7, 4]
    assert [tap(key)[5] for key in ("a", "select", "start")] == [15, 15, 17]


def sprite_room(base):
    path = sprites.prepare(base)
    data = json.loads(path.read_text())
    data["scenes"][0]["script"] = [
        on(
            "a",
            command("ACTOR_SET_SPRITE", actorId="box", spriteSheetId="coat"),
            command("PLAYER_SET_SPRITE", spriteSheetId="coat"),
        ),
        on(
            "b",
            command("ACTOR_SET_SPRITE", actorId="box", spriteSheetId="player"),
            command("PLAYER_SET_SPRITE", spriteSheetId="player"),
        ),
        on(
            "select",
            command("ACTOR_SET_STATE", actorId="box", spriteStateId="coat-lift"),
            command("ACTOR_SET_STATE", actorId="player", spriteStateId="Run"),
        ),
        on("up", command("HIDE_SPRITES")),
        on("down", command("SHOW_SPRITES")),
        on(
            "right",
            command(
                "ACTOR_EFFECTS",
                actorId="box",
                effect="splitOut",
                distance=8,
                speed=2,
                units="pixels",
            ),
        ),
        on(
            "left",
            command(
                "ACTOR_EFFECTS", actorId="box", effect="splitIn", distance=1, speed=2, units="tiles"
            ),
        ),
        on(
            "start",
            command(
                "ACTOR_EFFECTS", actorId="player", effect="flicker", timeUnits="frames", frames=7
            ),
        ),
    ]
    path.write_text(json.dumps(data))
    return path


def verify(events, names, prepare, cores):
    with tempfile.TemporaryDirectory(prefix="blood-event-") as work:
        base = Path(work)
        source = prepare(base)
        direct = base / "direct"
        import_project(source, direct, strict=True)
        folder = base / "plugins/reference/events"
        folder.mkdir(parents=True)
        for name in names:
            module = events / f"event{name}.js"
            shutil.copyfile(module, folder / module.name)
        port = base / "quickjs"
        report = import_project(source, port, strict=True, javascript=True)
        handlers = report["plugins"]["reference"]["events"]
        assert len(handlers) == len(names) and set(handlers.values()) == {"quickjs"}
        print(f"Testing {len(names)} handlers against the built-in events")
        # A handler can implement a for loop with a while and explicit step.
        # Drive both cartridges through the same position, score and LCD checks.
        for game in (direct, port):
            rom = build(game, base / f"{game.name}.gbc", "EVENT ROUTE", banked=True)
            for label, core in cores.items():
                if prepare is movement_room:
                    run_controller(rom, movement_route, core)
                elif core:
                    sprites.test_libretro_sprite_events(rom, core)
                else:
                    sprites.test_pyboy_sprite_events(rom)
                print(prepare.__name__, game.name, label, "passed")


def inventory(folder):
    loaded = expanded = 0
    paths = sorted(folder.glob("event*.js"))
    with JavaScript() as runtime:
        for path in paths:
            try:
                event = runtime.read_event(path)
                loaded += 1
                event.expand({}, {})
                expanded += 1
            except PluginError as exc:
                print(path.name, str(exc))
    print(f"{loaded}/{len(paths)} modules loaded, {expanded} expanded with default inputs")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("events", type=Path, help="trusted GB Studio src/lib/events directory")
    parser.add_argument(
        "--inventory", action="store_true", help="also try every event with its defaults"
    )
    args = parser.parse_args()
    cores = {"pyboy": None}
    for name in ("mgba", "gambatte"):
        if (core := find_core(name)) is None:
            parser.error(f"missing {name} core, run make test-all first")
        cores[name] = core
    if args.inventory:
        inventory(args.events)
    verify(args.events, MOVEMENT, movement_room, cores)
    verify(args.events, SPRITES, sprite_room, cores)


if __name__ == "__main__":
    main()
