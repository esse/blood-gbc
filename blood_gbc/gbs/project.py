"""Read GB Studio 3 single-file and 4 split JSON resources without running project code."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from .. import CompileError

if TYPE_CHECKING:
    from .native import Engine
    from .plugins import Plugins

DIRECTIONS = ("right", "left", "up", "down")
MODES = ("TOPDOWN", "LOGO", "ADVENTURE", "PLATFORM", "POINTNCLICK", "SHMUP")
ASSET_DIRS = {
    "background": "backgrounds",
    "sprite": "sprites",
    "tileset": "tilesets",
    "music": "music",
    "sound": "sounds",
}
# Lookup names in the embedded format and folder names under assets/.
COLLECTIONS = {
    "scene": "scenes",
    "background": "backgrounds",
    "tileset": "tilesets",
    "sprite": "spriteSheets",
    "palette": "palettes",
    "actorPrefab": "actorPrefabs",
    "triggerPrefab": "triggerPrefabs",
    "script": "customEvents",
    "variable": "variables",
    "constant": "constants",
    "music": "music",
    "sound": "sounds",
}


def number(value, where: str, high=255, low=0) -> int:
    if isinstance(value, str) and re.fullmatch(r"-?\d{1,8}", value):
        value = int(value)
    if type(value) not in (int, float) or not low <= value <= high or int(value) != value:
        raise CompileError(f"{where} must be an integer in {low}..{high}")
    return int(value)


def objects(value, where: str) -> list[dict]:
    if not isinstance(value, list) or not all(isinstance(obj, dict) for obj in value):
        raise CompileError(f"{where} must be an array of objects")
    return value


def variable_id(key):
    """Treat numeric IDs, editor IDs and zero-padded dialogue fields alike."""
    if type(key) is int:
        key = str(key)
    if isinstance(key, str) and re.fullmatch("[0-9]+", key):
        return key.lstrip("0") or "0"
    return key


def direction(value) -> int:
    if isinstance(value, dict) and value.get("type") == "direction":
        value = value.get("value")
    if value not in DIRECTIONS:
        raise CompileError(f"unknown facing direction {value!r}")
    return DIRECTIONS.index(value)


def unpack(value, size: int, field: str, *, tilemap=False) -> list[int]:
    """Decode bounded 8-bit hex RLE or the base-36 tilemap layer encoding."""
    if value is None or value == "" or value == []:
        return [0] * size
    if isinstance(value, list):
        if len(value) > size:
            raise CompileError(f"{field} exceeds the scene dimensions")
        result = [number(n, field, 0xFFFFFF if tilemap else 255) for n in value]
    elif isinstance(value, str):
        result = []
        pos = 0
        while pos < len(value):
            if tilemap:
                match = re.compile(
                    r"([0-9a-z]{1,6})(?::([0-9a-z]{1,6}))?(?:;|$)", re.IGNORECASE
                ).match(value, pos)
            else:
                match = re.compile(r"([0-9a-f]{2})(?:!|([0-9a-f]{1,6})\+)", re.IGNORECASE).match(
                    value, pos
                )
            if not match:
                raise CompileError(f"invalid compressed {field} at character {pos}")
            base = 36 if tilemap else 16
            n, count = int(match[1], base), int(match[2] or "1", base)
            if not count or count > size - len(result):
                raise CompileError(f"invalid run length for {field} at character {pos}")
            result.extend([n] * count)
            pos = match.end()
    else:
        raise CompileError(f"{field} must be an array or a compressed string")
    # Editors may omit the unused end of a color or collision map.
    result.extend([0] * (size - len(result)))
    return result


def apply_prefab(project, kind, instance, label):
    prefab = project.asset(kind + "Prefab", instance["prefabId"])
    overrides = instance.get("prefabScriptOverrides", {})
    if not isinstance(overrides, dict):
        raise CompileError(f"{label}: expected a prefab override map")
    unused = set(overrides)

    def expand(script, depth=0):
        if depth > 24:
            raise CompileError("prefab event nesting exceeds 24 levels")
        out = []
        for event in objects(script, "prefab script"):
            item = event.copy()
            key = item.get("id")
            if key in overrides:
                row = overrides[key]
                if not isinstance(row, dict) or not isinstance(row.get("args"), dict):
                    raise CompileError(f"invalid prefab arguments for event {key!r}")
                item["args"] = {**item.get("args", {}), **row["args"]}
                unused.discard(key)
            if "children" in item:
                item["children"] = {
                    branch: expand(children, depth + 1)
                    for branch, children in item["children"].items()
                }
            out.append(item)
        return out

    # A prefab supplies its own properties and scripts. Placement, identity
    # and instance-only data remain local to the scene.
    merged = {**instance, **prefab}
    for key in (
        "id",
        "_resourceType",
        "_index",
        "x",
        "y",
        "direction",
        "coordinateType",
        "isPinned",
        "symbol",
    ):
        if key in instance:
            merged[key] = instance[key]
    if overrides:
        for name, script in prefab.items():
            if name.lower().endswith("script"):
                merged[name] = expand(script)
    for key in sorted(unused):
        project.warn(f"{label}: {kind} {instance['id']} overrides missing prefab event {key!r}")
    return merged


def read_json(path: Path) -> dict:
    try:
        if path.stat().st_size > 16 * 1024 * 1024:
            raise CompileError(f"{path.name} exceeds the 16 MiB resource limit")
        result = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError) as err:
        raise CompileError(f"cannot read {path.name}: {err}") from err
    if not isinstance(result, dict):
        raise CompileError(f"{path.name} must contain a JSON object")
    return result


def safe_path(root: Path, path: Path) -> Path:
    if not path.resolve().is_relative_to(root):
        raise CompileError(f"resource path leaves the project directory: {path.name}")
    return path


def order(item: dict):
    return number(item.get("_index", 0), "resource _index", 1_000_000, -1)


@dataclass
class Project:
    path: Path
    name: str
    version: str
    settings: dict
    scenes: list[dict]
    assets: dict[str, dict[str, dict]]
    plugins: Plugins
    warnings: list[str] = field(default_factory=list)
    variables: dict[str, int] = field(default_factory=dict)
    arrays: dict[str, dict] = field(default_factory=dict)
    images: dict = field(default_factory=dict)
    tracks: dict[str, str] = field(default_factory=dict)
    clips: dict[tuple[str, int], str] = field(default_factory=dict)
    routines: list[tuple[int, str]] = field(default_factory=list)
    inputs: list[tuple[list[int], str]] = field(default_factory=list)
    input_events: bool = False
    timers: dict[int, list[str]] = field(default_factory=dict)
    pause_events: bool = False
    history: bool = False
    fades: bool = False
    mutable_colors: bool = False
    updates: bool = False
    hitboxes: bool = False
    actor_masks: bool = False
    travel: bool = False
    parallax: bool = False
    camera_controls: bool = False
    script_words: int = 0
    animation_slots: int = 0
    sprite_slots: int = 0
    sprite_visibility: bool = False
    sprite_split: bool = False
    run_animation: bool = False
    state_modes: set[str] = field(default_factory=set)
    state_callbacks: dict[tuple[str, str], list[str]] = field(default_factory=dict)
    contacts: bool = False
    shots: bool = False
    shot_slots: bool = False
    modes: set[str] = field(default_factory=set)
    engine_fields: dict = field(default_factory=dict)
    ladders: bool = False
    slopes: bool = False
    shooter_walls: bool = False
    reset_variables: bool = False
    script_math: bool = False
    random: bool = False
    rate_limits: bool = False
    saves: bool = False
    save_handlers: list[str] = field(default_factory=list)
    save_layout: dict = field(default_factory=dict)
    palette_rooms: set[int] = field(default_factory=set)
    native: Engine | None = None

    @property
    def screen_triggers(self):
        return (
            "SHMUP" in self.modes
            and self.engine_fields.get("SHOOTER_TRIGGER_ACTIVATION") == "ON_SCREEN_ENTER"
        )

    def warn(self, message):
        if message not in self.warnings:
            self.warnings.append(message)

    def asset(self, kind, key) -> dict:
        if not isinstance(key, str) or key not in self.assets[kind]:
            raise CompileError(f"missing {kind} resource {key!r}")
        return self.assets[kind][key]

    def scene_index(self, key) -> int:
        for i, scene in enumerate(self.scenes):
            if scene["id"] == key:
                return i
        raise CompileError(f"missing scene {key!r}")

    def asset_path(self, kind, key):
        item = self.asset(kind, key)
        filename = item.get("filename")
        if not isinstance(filename, str) or not filename:
            raise CompileError(f"{kind} {key!r} needs a filename")
        name = Path(filename.replace("\\", "/"))
        if name.is_absolute() or ".." in name.parts or ":" in filename:
            raise CompileError(f"invalid project asset path {filename!r}")
        root = self.path.parent
        folder = root / "assets"
        if item.get("plugin"):
            # Plugin directories have been normalized and checked during discovery.
            folder = root / "plugins" / item["plugin"]
        return safe_path(root, folder / ASSET_DIRS[kind] / name)

    def image(self, kind, key):
        from PIL import Image

        if (kind, key) in self.images:
            return self.images[kind, key]
        path = self.asset_path(kind, key)
        filename = path.name
        if path.suffix.lower() != ".png":
            raise CompileError(f"{kind} {key!r} needs a PNG filename")
        try:
            with Image.open(path, formats=["PNG"]) as source:
                w, h = source.size
                if source.is_animated or w % 8 or h % 8 or max(w, h) > 2040 or w * h > 1_048_320:
                    raise CompileError(
                        f"{filename}: expected a still, 8-pixel-aligned GB Studio PNG within the map size limits"
                    )
                image = source.convert("RGBA")
        except (OSError, Image.DecompressionBombError) as err:
            raise CompileError(f"cannot load {kind} PNG {filename!r}: {err}") from err
        self.images[kind, key] = image
        return image


def load(path: Path, *, runtime=None, native=False, engine: Path | None = None) -> Project:
    from .plugins import Plugins

    if path.is_dir():
        matches = sorted(path.glob("*.gbsproj"))
        if len(matches) != 1:
            raise CompileError("expected exactly one .gbsproj in the given directory")
        path = matches[0]
    if path.suffix.lower() != ".gbsproj":
        raise CompileError("expected a GB Studio .gbsproj or its directory")
    path = path.resolve()
    data = read_json(path)
    version = str(data.get("_version") or ("3" if "scenes" in data else "4"))
    if version.split(".")[0] not in ("3", "4"):
        raise CompileError(
            f"unsupported GB Studio version {version!r}. Open and save the project with GB Studio 4"
        )
    settings = data.get("settings", {})
    if not isinstance(settings, dict):
        raise CompileError("invalid project settings")
    resources = {kind: objects(data.get(key, []), key) for kind, key in COLLECTIONS.items()}
    fields = objects(data.get("engineFieldValues", []), "engine field values")
    if not resources["sprite"] and "sprites" in data:
        resources["sprite"] = objects(data["sprites"], "sprites")
    root = path.parent
    if "scenes" not in data:
        children = defaultdict(list)
        folders = {}
        for folder in ("project", *(f"assets/{name}" for name in ASSET_DIRS.values())):
            for resource in sorted((root / folder).rglob("*.gbsres")):
                obj = read_json(safe_path(root, resource))
                kind = obj.get("_resourceType")
                if kind == "settings":
                    settings.update(obj)
                elif kind == "engineFieldValues":
                    fields.extend(objects(obj.get("engineFieldValues", []), "engine field values"))
                elif kind == "variables":
                    for part in ("variable", "constant"):
                        field_name = COLLECTIONS[part]
                        resources[part].extend(objects(obj.get(field_name, []), field_name))
                elif kind in ("actor", "trigger"):
                    parent = next(
                        (p.parent for p in resource.parents if p.name == kind + "s"), None
                    )
                    children[parent, kind].append(obj)
                elif kind in resources:
                    resources[kind].append(obj)
                    if kind == "scene":
                        folders[resource.parent] = obj
        for (parent, kind), items in children.items():
            if parent not in folders:
                raise CompileError(f"orphaned {kind} resource {items[0].get('id')!r}")
            folders[parent][kind + "s"] = sorted(items, key=order)
    native = native or engine is not None
    plugins = Plugins(root, resources, runtime=runtime, native=native)
    scenes = sorted(resources["scene"], key=order)
    if not 1 <= len(scenes) <= 255:
        raise CompileError("expected 1..255 GB Studio scenes")
    assets = {}
    for kind, items in resources.items():
        by_id = {}
        for item in items:
            key = item.get("id")
            if kind == "variable":
                key = variable_id(key)
            if not isinstance(key, str) or not key or key in by_id:
                raise CompileError(f"missing or duplicate {kind} id {key!r}")
            by_id[key] = item
        assets[kind] = by_id
    project = Project(
        path, str(data.get("name", path.stem)), version, settings, scenes, assets, plugins
    )
    project.warnings.extend(plugins.warnings)
    for entry in fields:
        key = entry.get("id")
        if not isinstance(key, str) or not key:
            raise CompileError("missing engine field id")
        if entry.get("value") is not None:
            project.engine_fields[key] = entry["value"]
    if native:
        from .native import prepare

        project.native = prepare(project, engine)
    for i, scene in enumerate(scenes):
        label = f"scene {i} ({scene.get('name') or scene['id']})"
        scene["label"] = label
        mode = scene.get("type", "TOPDOWN")
        adapter = plugins.scenes.get(mode)
        if adapter:
            mode = adapter["base"]
        scene["adapterInit"] = adapter["init"] if adapter else []
        scene["adapterUpdate"] = adapter["update"] if adapter else []
        if project.native and scene.get("type", "TOPDOWN") in project.native.controllers:
            mode = "LOGO" if mode == "LOGO" else "NATIVE"
        elif mode not in MODES:
            project.warn(f"{label}: {scene.get('type')} uses top-down movement")
            mode = "TOPDOWN"
        scene["mode"] = mode
        project.modes.add(mode)
        if scene.get("parallax") is not None:
            project.parallax |= bool(objects(scene["parallax"], "parallax"))
        for kind in ("actor", "trigger"):
            members = objects(scene.get(kind + "s", []), label + " " + kind + "s")
            ids = set()
            for index, obj in enumerate(members):
                key = obj.get("id")
                if not isinstance(key, str) or not key or key in ids:
                    raise CompileError(f"{label}: missing or duplicate {kind} id {key!r}")
                ids.add(key)
                if obj.get("prefabId"):
                    members[index] = apply_prefab(project, kind, obj, label)
            scene[kind + "s"] = members
    return project
