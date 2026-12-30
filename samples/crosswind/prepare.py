"""Stage a three-scene practice route with the original Sky Relay assets."""

from __future__ import annotations

import argparse
import json
import shutil
import tempfile
from pathlib import Path

from blood_gbc.driver import build
from blood_gbc.gbs import import_project
from blood_gbc.music.formats import Reader, uge_instrument

HERE = Path(__file__).resolve().parent
BASE = HERE.parent / "sky-relay"


def edit(file, update):
    data = json.loads(file.read_text())
    update(data)
    file.write_text(json.dumps(data, indent=2) + "\n")


def title(scene):
    for event in scene["script"]:
        if event["command"] != "EVENT_SET_INPUT_SCRIPT":
            continue
        path = event["children"]["true"]
        path[-1]["args"].update(sceneId="flight", x=3, y=10)
        path.insert(
            -1,
            {
                "id": event["id"] + "_wind",
                "command": "EVENT_TEXT",
                "args": {
                    "text": "Up/down to steer\nA signal B brake\nSelect to save",
                    "closeButton": "a",
                    "closeWhen": "key",
                },
            },
        )
    scene["script"].append(
        {
            "id": "resumeFlight",
            "command": "EVENT_SET_INPUT_SCRIPT",
            "args": {"input": ["select"], "override": True},
            "children": {
                "true": [
                    {
                        "id": "checkFlight",
                        "command": "EVENT_IF_SAVED_DATA",
                        "args": {"saveSlot": 0},
                        "children": {
                            "true": [
                                {
                                    "id": "loadFlight",
                                    "command": "EVENT_LOAD_DATA",
                                    "args": {"saveSlot": 0},
                                }
                            ],
                            "false": [
                                {
                                    "id": "emptyFlight",
                                    "command": "EVENT_TEXT",
                                    "args": {
                                        "text": "No flight saved.\nPress Select in\nflight to save."
                                    },
                                }
                            ],
                        },
                    }
                ]
            },
        }
    )


def flight(scene):
    scene["_index"] = 1
    scene["script"].insert(
        0,
        {
            "id": "setWeather",
            "command": "EVENT_WIND_PROFILE",
            "args": {"profile": "ridge", "strength": 2},
        },
    )


def prepare(target):
    """Build a new editable project without writing to the source assets."""
    if target.exists():
        raise FileExistsError(f"choose a new destination for the practice project: {target}")
    project = target / "project"
    (project / "scenes").mkdir(parents=True)
    for folder in ("assets", "plugins", "project/palettes"):
        shutil.copytree(BASE / folder, target / folder)
    for plugin in sorted((HERE / "plugins").iterdir()):
        shutil.copytree(plugin, target / "plugins" / plugin.name)
    for name in ("engine", "settings", "variables"):
        shutil.copyfile(BASE / f"project/{name}.gbsres", project / f"{name}.gbsres")
    for name in ("title", "flight", "summit"):
        folder = Path("project/scenes") / name
        shutil.copytree(BASE / folder, target / folder)
    source = target / "project.gbsproj"
    shutil.copyfile(BASE / "project.gbsproj", source)
    edit(
        source,
        lambda data: data.update(name="Sky Relay Crosswind", notes="Signal all three beacons."),
    )
    edit(project / "scenes/title/scene.gbsres", title)
    edit(
        project / "variables.gbsres",
        lambda data: data["variables"].append(
            {"id": "2", "type": "number", "name": "Wind phase", "symbol": "var_wind_phase"}
        ),
    )
    edit(project / "scenes/flight/scene.gbsres", flight)
    edit(project / "scenes/summit/scene.gbsres", lambda scene: scene.update(_index=2))

    # Use the same score at 64 Hz. Only the UGE 6 clock fields change.
    music = target / "plugins/Relay/music/aerogram.uge"
    score = bytearray(music.read_bytes())
    reader = Reader(score)
    if reader.word() != 6:
        raise ValueError("the practice route requires a UGE 6 score")
    reader.take(3 * 256)
    for _ in range(45):
        uge_instrument(reader, 6)
    reader.take(16 * 32 + 4)
    score[reader.pos : reader.pos + 5] = bytes([1, 192, 0, 0, 0])
    music.write_bytes(score)
    return source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--export", type=Path, help="write the practice project to a new directory")
    group.add_argument("--build", type=Path, help="build a playable .gbc file")
    args = parser.parse_args()
    if args.export:
        print(prepare(args.export))
        return
    with tempfile.TemporaryDirectory(prefix="blood-crosswind-") as work:
        source = prepare(Path(work) / "crosswind")
        game = Path(work) / "game"
        import_project(source, game, strict=True, native=True, javascript=True)
        print(build(game, args.build, "CROSSWIND", banked=True))


if __name__ == "__main__":
    main()
