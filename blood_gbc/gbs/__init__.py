"""Generate standalone, editable Blood packages from GB Studio projects."""

import json
import tempfile
from pathlib import Path

from .. import CompileError
from ..driver import new_project
from .emit import Room, main_module
from .project import load


def import_project(source: Path, destination: Path, *, strict=False) -> dict:
    if destination.exists() or destination.is_symlink():
        raise CompileError(f"refusing to overwrite {destination}; choose a new directory")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".import-") as tmp:
        stage = Path(tmp) / "game"
        new_project(stage)
        where = source.name
        try:
            project = load(source)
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
                        "width": room.bg.width,
                        "height": room.bg.height,
                        "actors": len(scene["actors"]),
                        "triggers": len(scene["triggers"]),
                        "sprite_parts": room.slots,
                        "background_tiles": len(room.bg.bitmap) // 16,
                        "sprite_tiles": len(room.graphics.sprites.bitmap) // 16,
                    }
                )
            where = "start settings"
            (stage / "main.blood").write_text(main_module(project))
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
            "arrays": project.arrays,
            "constants": {
                key: item.get("value") for key, item in project.assets["constant"].items()
            },
            "warnings": project.warnings,
        }
        (stage / "import.json").write_text(json.dumps(report, indent=2) + "\n")
        stage.rename(destination)
    return report
