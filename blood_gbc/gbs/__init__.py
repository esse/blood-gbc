"""Generate standalone, editable Blood packages from GB Studio projects."""

import json
import tempfile
from contextlib import nullcontext
from pathlib import Path

from .. import CompileError
from ..driver import PACKAGE, new_project
from ..music import convert, sound
from . import boxes, camera
from .actors import module as actor_module
from .emit import Room, main_module
from .engines import controller_module
from .js_runtime import JavaScript
from .project import load
from .shots import module as projectile_module


def import_project(
    source: Path,
    destination: Path,
    *,
    strict=False,
    javascript=False,
    native=False,
    engine: Path | None = None,
) -> dict:
    if destination.exists() or destination.is_symlink():
        raise CompileError(f"refusing to overwrite {destination}; choose a new directory")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with (
        tempfile.TemporaryDirectory(dir=destination.parent, prefix=".import-") as tmp,
        JavaScript() if javascript else nullcontext() as runtime,
    ):
        stage = Path(tmp) / "game"
        new_project(stage)
        where = source.name
        try:
            project = load(source, runtime=runtime, native=native, engine=engine)
            rooms = []
            for index, scene in enumerate(project.scenes):
                where = scene["label"]
                room = Room(project, index)
                filename = f"room{index}.blood"
                (stage / filename).write_text(room.render())
                rooms.append(
                    {
                        "file": filename,
                        "id": scene["id"],
                        "name": scene.get("name", ""),
                        "type": scene.get("type", "TOPDOWN"),
                        "engine": scene["mode"],
                        "width": room.bg.width,
                        "height": room.bg.height,
                        "camera_bounds": dict(
                            zip(("left", "right", "top", "bottom"), room.bounds, strict=True)
                        ),
                        "parallax": [
                            {"row": row, "height": height, "speed": speed}
                            for row, height, speed in room.layers
                        ],
                        "actors": len(scene["actors"]),
                        "custom_collision_boxes": room.boxed,
                        "triggers": len(scene["triggers"]),
                        "projectiles": len(room.events.shots),
                        "sprite_parts": room.slots,
                        "sprite_states": room.events.animations.layout(),
                        "background_tiles": len(room.bg.bitmap) // 16,
                        "sprite_tiles": len(room.graphics.sprites.bitmap) // 16,
                    }
                )
            tracks = {}
            for key, module in project.tracks.items():
                where = f"music {key!r}"
                settings = project.asset("music", key).get("settings", {})
                text, track = convert(
                    project.asset_path("music", key),
                    f"game.{module}",
                    convert_speed=not settings.get("disableSpeedConversion"),
                )
                filename = module + ".blood"
                (stage / filename).write_text(text)
                tracks[key] = {"file": filename, **track}
                for warning in track["warnings"]:
                    project.warn(f"{where}: {warning}")
            sounds = []
            for (key, slot), module in project.clips.items():
                where = f"sound {key!r}"
                text, clip = sound.convert(project.asset_path("sound", key), f"game.{module}", slot)
                filename = module + ".blood"
                (stage / filename).write_text(text)
                sounds.append({"id": key, "effect": slot, "file": filename, **clip})
                for warning in clip["warnings"]:
                    project.warn(f"{where}: {warning}")
            where = "start settings"
            if project.modes != {"TOPDOWN"}:
                (stage / "controllers.blood").write_text(controller_module(project))
            if project.camera_controls:
                controls = (PACKAGE / "template/camera.blood").read_text()
                (stage / "camera.blood").write_text(
                    controls + "\n" + camera.viewport(project) + "\n"
                )
            if project.hitboxes:
                (stage / "boxes.blood").write_text(boxes.module(project))
            if project.travel:
                (stage / "travel.blood").write_text(actor_module(project))
            if project.animation_slots:
                (stage / "animations.blood").write_text(
                    (PACKAGE / "template/animations.blood").read_text()
                )
            if project.shots:
                (stage / "projectiles.blood").write_text(projectile_module())
            main, checkpoints = main_module(project, rooms)
            (stage / "main.blood").write_text(main)
            if checkpoints:
                (stage / "checkpoints.blood").write_text(checkpoints)
            if project.native:
                where = "native engine"
                (stage / "native_bridge.blood").write_text(project.native.module(project))
                native_report = project.native.materialize(project, stage)
        except (
            ValueError,
            KeyError,
            TypeError,
            IndexError,
            AttributeError,
            OverflowError,
            RecursionError,
            CompileError,
        ) as err:
            raise CompileError(f"{where}: {err}") from err
        if strict and project.warnings:
            raise CompileError("strict GB Studio import stopped\n" + "\n".join(project.warnings))
        report = {
            "name": project.name,
            "version": project.version,
            "scenes": rooms,
            "variables": project.variables,
            "script_arguments": project.script_words,
            "arrays": project.arrays,
            **({"saves": project.save_layout} if project.saves else {}),
            "music": tracks,
            "sounds": sounds,
            "plugins": project.plugins.inventory,
            **({"native": native_report} if project.native else {}),
            "constants": {
                key: item.get("value") for key, item in project.assets["constant"].items()
            },
            "warnings": project.warnings,
        }
        (stage / "import.json").write_text(json.dumps(report, indent=2) + "\n")
        stage.rename(destination)
    return report
