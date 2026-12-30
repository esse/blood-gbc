"""Discover GB Studio plugins and adapt their resources to cartridge events."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from .. import CompileError
from . import states
from .event_js import PluginError, read_event
from .project import ASSET_DIRS, MODES, objects, read_json, safe_path


def plugin_name(value):
    if not isinstance(value, str):
        raise CompileError("invalid plugin asset directory")
    name = value.replace("\\", "/")
    if any(
        part in ("", ".", "..") or not re.fullmatch(r"[\w. @()+-]+", part)
        for part in name.split("/")
    ):
        raise CompileError("invalid plugin asset directory")
    return name


def mapping(value, label):
    if not isinstance(value, dict):
        raise CompileError(f"expected an object for {label}")
    return value


@dataclass
class Template:
    script: list
    defaults: dict

    def expand(self, args, children, context=None):
        values = {**self.defaults, **args}
        remaining = 16384

        def fill(value, depth=0):
            nonlocal remaining
            remaining -= 1
            if remaining < 0 or depth > 64:
                raise PluginError("event template is too large or deeply nested")
            if isinstance(value, list):
                out = []
                for item in value:
                    if isinstance(item, dict) and list(item) == ["$children"]:
                        branch = children.get(str(item["$children"]), [])
                        remaining -= len(branch)
                        if remaining < 0:
                            raise PluginError("too many event template children")
                        out.extend(objects(branch, "plugin children"))
                    else:
                        out.append(fill(item, depth + 1))
                return out
            if isinstance(value, dict):
                if list(value) in (["$entity"], ["$scene"]):
                    key, prop = next(iter(value.items()))
                    metadata = (context or {}).get(key[1:], {})
                    if not isinstance(prop, str) or prop not in metadata:
                        raise PluginError(f"unknown plugin field {key}.{prop}")
                    return metadata[prop]
                if list(value) == ["$arg"]:
                    name = str(value["$arg"])
                    if name not in values:
                        raise PluginError(f"missing plugin argument {name!r}")
                    # Never interpret a second level of substitutions inside user data.
                    return values[name]
                return {k: fill(v, depth + 1) for k, v in value.items()}
            return value

        return fill(self.script)


class Plugins:
    def __init__(self, root: Path, resources, *, runtime=None, native=False):
        self.runtime = runtime
        self.native = native
        self.engines = []
        self.constants = states.constants()
        self.constant_layers = []
        base = root / "assets/engine/engine.json"
        if not native and base.is_file():
            self.add_constants(read_json(safe_path(root, base)))
        self.inventory = {}
        self.events = {}
        self.scenes = {}
        self.warnings = []
        directory = safe_path(root, root / "plugins")
        files = defaultdict(list)
        for path in sorted(directory.rglob("*")):
            if not path.is_file():
                continue
            safe_path(root, path)
            rel = path.relative_to(directory)
            parts = rel.parts
            if len(parts) < 2 or any(p.startswith(".") or p == "node_modules" for p in parts):
                continue
            if path.name in ("plugin.json", "blood-gbc.json"):
                files[rel.parent].append(path)
            elif (
                len(parts) > 2
                and path.parent.name == "events"
                and path.name.startswith("event")
                and path.suffix in (".js", ".cjs", ".mjs")
            ):
                files[rel.parent.parent].append(path)
            elif "engine" in parts[1:-1]:
                start = parts.index("engine", 1)
                files[Path(*parts[:start])].append(path)
            elif path.suffix == ".gbsres":
                self.resource(rel, read_json(path), resources)

        for name, paths in files.items():
            label = plugin_name(name.as_posix())
            self.load(label, directory / name, paths)
        for _, _, _, spec in sorted(self.constant_layers):
            self.add_constants(spec)
        for kind in ASSET_DIRS:
            for item in resources[kind]:
                if item.get("plugin"):
                    name = plugin_name(item["plugin"])
                    item["plugin"] = name
                    record = self.record(name)
                    record["assets"].setdefault(kind, []).append(item.get("id"))

    def add_constants(self, spec):
        values = spec.get("consts", {})
        if not isinstance(values, dict):
            raise CompileError("expected an object for engine consts")
        self.constants.update(values)

    def record(self, name):
        return self.inventory.setdefault(name, {"assets": {}, "events": {}, "sceneTypes": {}})

    def resource(self, rel, item, resources):
        kind = item.get("_resourceType")
        if kind in ASSET_DIRS:
            parts = rel.parts
            folder = ASSET_DIRS[kind]
            if folder not in parts[1:-1]:
                raise CompileError(f"expected {folder}/ in plugin resource {rel}")
            parent = parts.index(folder, 1)
            name = plugin_name("/".join(parts[:parent]))
            item["plugin"] = name
            # The editor takes the path of a sidecar over any stale filename field.
            filename = Path(*parts[parent + 1 :]).with_suffix("")
            if filename.suffix.lower() in (".png", ".uge", ".mod", ".wav", ".sav", ".vgm", ".vgz"):
                item["filename"] = filename.as_posix()
            for existing in resources[kind]:
                if (
                    existing.get("id") == item.get("id")
                    and existing.get("plugin")
                    and plugin_name(existing["plugin"]) == name
                    and existing.get("filename") == item.get("filename")
                ):
                    # An embedded project can carry this same asset entry.
                    return
        elif kind not in ("palette", "script", "actorPrefab", "triggerPrefab"):
            return
        resources[kind].append(item)

    def load(self, name, directory, paths):
        record = self.record(name)
        meta = {}
        manifest = directory / "plugin.json"
        if manifest in paths:
            meta = read_json(manifest)
            for key in ("id", "name", "version", "type"):
                if isinstance(meta.get(key), str):
                    record[key] = meta[key]
        adapter = directory / "blood-gbc.json"
        if adapter in paths:
            self.adapter(name, read_json(adapter))
        engine = directory / "engine"
        if any(p.is_relative_to(engine) for p in paths):
            declared = set()
            spec = engine / "engine.json"
            if spec in paths:
                info = read_json(spec)
                definitions = objects(info.get("sceneTypes", []), "plugin sceneTypes")
                declared = {item["key"] for item in definitions}
                if not self.native and info.get("consts"):
                    order = meta.get("order", 0)
                    if type(order) not in (int, float):
                        raise CompileError(f"plugin {name}: invalid engine load order")
                    self.constant_layers.append((order, name.casefold(), name, info))
            missing = declared.difference(record["sceneTypes"])
            native = any(
                p.is_relative_to(engine)
                and p.suffix.lower() in (".c", ".s", ".asm", ".patch", ".h")
                for p in paths
            )
            if self.native:
                if type(meta.get("order", 0)) not in (int, float):
                    raise CompileError(f"plugin {name}: invalid engine load order")
                self.engines.append((name, engine, meta))
            elif missing or (native and not record["sceneTypes"] and not record["events"]):
                suffix = " for " + ", ".join(sorted(missing)) if missing else ""
                self.warnings.append(
                    f"plugin {name}: native engine code is not compiled. Add a blood-gbc.json adapter{suffix}"
                )
            record["engine"] = sorted(declared)
        for path in paths:
            if path.parent != directory / "events":
                continue
            try:
                event = self.runtime.read_event(path) if self.runtime else read_event(path)
            except PluginError as err:
                self.warnings.append(f"plugin {name}/{path.name}: {err}")
                continue
            if record["events"].get(event.id) == "template":
                continue
            self.register(name, event.id, event, "quickjs" if self.runtime else "javascript")

    def register(self, name, key, handler, kind):
        if not isinstance(key, str) or not key or len(key) > 160:
            raise CompileError(f"plugin {name}: invalid event id")
        if key in self.events:
            raise CompileError(f"duplicate plugin event {key!r} in {name}")
        self.events[key] = handler
        self.record(name)["events"][key] = kind

    def adapter(self, name, spec):
        if spec.get("format", 1) != 1 or spec.keys() - {"format", "sceneTypes", "events"}:
            raise CompileError(f"plugin {name}: unsupported blood-gbc.json format or key")
        events = mapping(spec.get("events", {}), "plugin events")
        for key, event in events.items():
            if isinstance(event, list):
                event = {"script": event}
            mapping(event, "plugin event")
            script = objects(event.get("script"), "plugin event script")
            defaults = mapping(event.get("defaults", {}), "plugin defaults")
            self.register(name, key, Template(script, defaults), "template")
        scenes = mapping(spec.get("sceneTypes", {}), "plugin sceneTypes")
        for key, scene in scenes.items():
            if not key or key in self.scenes or key in MODES:
                raise CompileError(f"invalid or duplicate plugin scene type {key!r} in {name}")
            if isinstance(scene, str):
                scene = {"base": scene}
            mapping(scene, "scene adapter")
            base = scene.get("base")
            if base not in MODES or scene.keys() - {"base", "init", "update"}:
                raise CompileError(f"plugin {name}: invalid scene adapter for {key!r}")
            self.scenes[key] = {
                "base": base,
                "init": objects(scene.get("init", []), "plugin init"),
                "update": objects(scene.get("update", []), "plugin update"),
            }
            self.record(name)["sceneTypes"][key] = base
