"""Resolve GB Studio engine sources and generate cartridge entry points."""

from __future__ import annotations

import json
import re
from pathlib import Path

from .. import CompileError
from ..native.compiler import HERE, check_path, generate, read_tree
from ..native.patches import Tree
from .native_fields import Fields
from .project import number, objects, read_json, safe_path

BASE = """#include "blood_engine.h"

void blood_init(void) {}
void blood_update(void) {}
"""
NAME = re.compile(r"[A-Za-z_]\w*", re.ASCII)
HEADERS = (
    "gbdk/platform.h",
    "sincos.h",
    "events.h",
    "macro.h",
    "rand.h",
    "scroll.h",
    "gb/gb.h",
    "gb/cgb.h",
    "asm/types.h",
    "compat.h",
    "gbs_types.h",
    "input.h",
    "game_time.h",
    "actor.h",
    "camera.h",
    "math.h",
    "collision.h",
    "trigger.h",
    "data_manager.h",
    "vm.h",
    "data/states_defines.h",
    "data/game_globals.h",
    "data/engine_defines.h",
)
ACTOR_WORDS = 14
ACTOR_BASE = 32


def identifier(value, label):
    if not isinstance(value, str) or not NAME.fullmatch(value) or len(value) > 80:
        raise CompileError(f"invalid native {label}: {value!r}")
    return value


def alternate(engine, meta, names, version, base_version):
    """The first matching rule wins, as in the editor's engine plugin loader."""
    for rule in objects(meta.get("engineAltRules", []), "engineAltRules"):
        when = rule.get("when")
        if not isinstance(when, dict):
            raise CompileError("expected an engineAltRules condition")
        if set(when).difference(("engineVersion", "gbsVersion", "additionalPlugins")):
            raise CompileError("unknown engineAltRules condition")
        if when.get("engineVersion", base_version) != base_version:
            continue
        required = when.get("additionalPlugins", [])
        if not isinstance(required, list) or not all(isinstance(p, str) for p in required):
            raise CompileError("invalid engineAltRules plugin names")
        if not names.issuperset(p.replace("\\", "/") for p in required):
            continue
        if spec := when.get("gbsVersion"):
            from semantic_version import NpmSpec, Version

            try:
                if not NpmSpec(spec).match(Version.coerce(version.split("-")[0])):
                    continue
            except (TypeError, ValueError) as err:
                raise CompileError(f"invalid engineAltRules version {spec!r}") from err
        if not (use := rule.get("use")):
            return engine
        if not isinstance(use, str):
            raise CompileError("invalid engineAltRules path")
        check_path(use)
        root = engine.parent / "engineAlt"
        if root.is_symlink() or not (root / use).resolve().is_relative_to(root.resolve()):
            raise CompileError("engineAlt path leaves the plugin")
        return root / use
    return engine


def manifest(path):
    spec = path / "engine.json"
    if spec.is_symlink():
        raise CompileError("native engine manifest cannot be a symlink")
    return read_json(spec) if spec.is_file() else {}


def select_files(project, manifests):
    """Resolve shared files before overlays. A patch can target a file from a later plugin."""
    used = {scene.get("type", "TOPDOWN") for scene in project.scenes}
    states, groups, extras = {}, {}, set()
    for spec in manifests:
        project.plugins.add_constants(spec)
        for state in objects(spec.get("sceneTypes", []), "engine sceneTypes"):
            key = identifier(state.get("key"), "scene type")
            states[key] = state
        options = spec.get("bloodGbc", {})
        if not isinstance(options, dict) or not isinstance(options.get("sources", []), list):
            raise CompileError("invalid engine.json bloodGbc.sources")
        for filename in options.get("sources", []):
            check_path(filename)
            extras.add(filename)
    required = extras | {"src/blood.c"}
    unused = set()
    for key, state in states.items():
        items = state.get("files", [])
        if not isinstance(items, list) or not all(isinstance(n, str) for n in items):
            raise CompileError(f"invalid engine files for {key}")
        files = {path.replace("\\", "/") for path in items}
        for path in files:
            check_path(path)
        groups[key] = {n for n in files if n.endswith((".c", ".s"))}
        (required if key in used else unused).update(files)
    # An active controller may also be found by its conventional filename.
    for key in used:
        for ext in (".c", ".s"):
            required.add(f"src/states/{key.lower()}{ext}")
    return used, states, groups, extras, unused - required


def prepare(project, engine: Path | None):
    root = project.path.parent
    base = engine or safe_path(root, root / "assets/engine")
    have_base = bool(engine) or base.exists()
    sources = read_tree(base) if have_base else {}
    if any(n.endswith(".patch") for n in sources):
        raise CompileError("the base engine must contain sources, not pending patches")
    sources.setdefault("src/blood.c", BASE)
    metadata = manifest(base) if have_base else {}
    base_version = metadata.get("version")
    layers, specs, selected = [], [], []
    names = set(project.plugins.inventory)
    for name, folder, meta in sorted(
        project.plugins.engines, key=lambda x: (x[2].get("order", 0), x[0].casefold(), x[0])
    ):
        path = alternate(folder, meta, names, project.version, base_version)
        layers.append((name, path))
        specs.append(manifest(path))
        selected.append(
            {
                "plugin": name,
                "order": meta.get("order", 0),
                "directory": path.relative_to(folder.parent).as_posix(),
            }
        )
    used, states, groups, extras, unused = select_files(project, (metadata, *specs))
    tree = Tree({n: text for n, text in sources.items() if n not in unused})
    active = []
    for (name, path), record in zip(layers, selected, strict=True):
        if any(p.relative_to(path).as_posix() not in unused for p in path.rglob("*.asm")):
            raise CompileError(f"plugin {name}: native assembly requires ASxxxx .s files")
        files = read_tree(path)
        omitted = sorted(n for n in files if n.removesuffix(".patch") in unused)
        if omitted:
            record["unused"] = omitted
            for n in omitted:
                del files[n]
        active.append((name, files))
    tree.merge(active)
    for warning in tree.warnings:
        project.warn(warning)
    # A full ejected GBVM tree supplies patch baselines and state sources. Its
    # startup code, interrupt handlers and interpreter cannot own the Blood ROM.
    for filename in sorted(extras):
        if filename not in tree.files:
            raise CompileError(f"missing engine source {filename}")
    for path in tree.files:
        if path.startswith("src/states/") and path.endswith((".c", ".s")):
            stem = Path(path).stem
            if NAME.fullmatch(stem):
                groups.setdefault(stem.upper(), set()).add(path)
    controllers = {}
    claimed = set().union(*groups.values())
    chosen = set(tree.owners).difference(claimed) | extras
    if have_base and tree.files["src/blood.c"] != BASE:
        chosen.add("src/blood.c")
    for key in sorted(used):
        files = groups.get(key, set()) or {f"src/states/{key.lower()}.c"}
        present = {name for name in files if name in tree.files}
        if present:
            prefix = identifier(states.get(key, {}).get("bloodPrefix", key.lower()), "scene prefix")
            controllers[key] = prefix
            chosen.update(present)
        elif key in states and key not in project.plugins.scenes:
            raise CompileError(f"missing native scene source for {key}")
    units = {n for n in chosen if n.startswith("src/") and n.endswith((".c", ".s"))}
    if not units:
        if tree.owners:
            project.warn("no active native source units for the selected scenes")
        return None
    headers = {"include/" + h for h in HEADERS}
    headers.update("include/states/" + key.lower() + ".h" for key in controllers)
    output = {
        n: t
        for n, t in tree.files.items()
        if n in units or (n.endswith((".h", ".inc")) and (n not in headers or n in tree.owners))
    }
    for header in sorted(headers):
        output.setdefault(header, '#include "blood_engine.h"\n')
    for reserved in (
        "src/blood_dispatch.c",
        "src/blood_engine.c",
        "include/blood_engine.h",
        "include/blood_config.h",
    ):
        if reserved in output:
            raise CompileError(f"reserved native engine file {reserved}")
    # A source used by several scene types must be callable in each bank.
    # Only the units private to one controller can be overlaid.
    banks = []
    if len(controllers) > 1:
        for key in controllers:
            shared = set().union(*(groups.get(k, set()) for k in controllers if k != key))
            private = sorted(groups.get(key, set()).intersection(units) - shared - extras)
            if private:
                scenes = [
                    i
                    for i, scene in enumerate(project.scenes)
                    if scene.get("type", "TOPDOWN") == key
                ]
                banks.append({"sources": private, "scenes": scenes})
    return Engine(project, tree, selected, output, controllers, (metadata, *specs), banks)


class Engine:
    def __init__(self, project, tree, selected, sources, controllers, manifests, banks):
        self.banks = banks
        self.fields = Fields(project, sources, controllers, manifests)
        self.tree, self.selected, self.sources = tree, selected, sources
        self.controllers = controllers
        self.events = {}
        self.maps = {}
        self.handlers = []
        self.hooks = "src/blood.c" in sources
        self.actor_count = max(len(s.get("actors", [])) for s in project.scenes)
        self.words = ACTOR_BASE + (1 + self.actor_count) * ACTOR_WORDS
        if self.actor_count > 63:
            raise CompileError("native engines support up to 63 actors per scene")
        # Numeric globals retain their editor slots. Locals and named variables
        # are allocated after this prefix and can be passed by reference.
        ids = [
            int(k)
            for k, v in project.assets["variable"].items()
            if k.isdecimal() and v.get("type") != "array"
        ]
        for text in sources.values():
            ids.extend(int(k) for k in re.findall(r"\bscript_memory\s*\[\s*(\d+)\s*\]", text))
        last = max(ids, default=0)
        if last >= 512:
            raise CompileError("native script_memory index exceeds the 512-word variable budget")
        project.variables.update({str(i): i for i in range(last + 1)})

    def event(self, events, args):
        name = identifier(args.get("function"), "function name")
        values = args.get("values", [])
        if not isinstance(values, list) or len(values) > 8:
            raise CompileError("native calls take up to eight arguments")
        if name not in self.events:
            if len(self.events) >= 252:
                raise CompileError("too many native event functions")
            self.events[name] = 2 + len(self.events)
        lines = [f"g.native_data[15] = {len(values)}"]
        for i, value in enumerate(values):
            if isinstance(value, dict) and value.get("type") == "reference":
                variable = events.variable(value.get("value"))
                match = re.fullmatch(r"g\.vars\[(\d+)\]", variable)
                if not match:
                    raise CompileError("native references require scalar game variables")
                expr = match[1]
            else:
                expr = events.expr(value)
            lines.append(f"g.native_data[{16 + i}] = {expr}")
        return [
            *lines,
            f"game.invoke_native(mut g, {self.events[name]}, gbc.Console.buttons(), 0)",
            "if g.next { return }",
        ]

    def room(self, room):
        from . import boxes
        from .actors import speed

        scene = room.scene
        self.maps[room.index] = (room.bg.width, room.bg.collisions)
        cursor = scene["mode"] == "NATIVE" and scene.get("type") == "POINTNCLICK"
        if len(scene["triggers"]) > 255:
            raise CompileError("native engines support up to 255 triggers per scene")
        setup = room.bodies["setup"]
        setup.append(f"g.native_actors = {len(scene['actors'])}")
        setup.append(f"g.native_data[29] = {int(cursor)}")
        for i, actor in enumerate([None, *scene["actors"]]):
            base = ACTOR_BASE + ACTOR_WORDS * i
            pace = (
                room.project.settings.get("startMoveSpeed", 1)
                if actor is None
                else actor.get("moveSpeed", 1)
            )
            script = int(bool(actor and actor.get("script")))
            group = actor.get("collisionGroup", "") if actor else ""
            mask = {"1": 2, "2": 4, "3": 8}.get(group, 0)
            sprite = (
                actor.get("spriteSheetId")
                if actor
                else room.events.animations.player["spriteSheetId"]
            )
            fallback = boxes.FULL if actor and cursor else boxes.FEET
            x, y, w, h = boxes.sprite(room.project, sprite, fallback)
            if cursor and not actor:
                x, y, w, h = 0, 0, 1, 1
            if actor and actor.get("isSolid"):
                mask |= 128
            if actor and actor.get("isPlatform"):
                mask |= 64
            for offset, value in (
                (3, speed(pace) * 2),
                (6, x * 32),
                (7, (x + w) * 32 - 1),
                (8, y * 32),
                (9, (y + h) * 32 - 1),
                (10, mask),
                (11, script),
                (12, i),
                (13, 0),
            ):
                setup.append(f"g.native_data[{base + offset}] = {value}")
        room.bodies["start"] += ["game.invoke_native(mut g, 0, 0, 0)", "if g.next { return }"]

    def actions(self, room, plans, triggers):
        from .source import function, indent

        body = []
        # Negative IDs denote actor interactions. Positive IDs denote triggers.
        for index, (_, talk) in enumerate(plans, 1):
            if talk:
                body.extend([f"if token == -{index} {{", *indent(talk), "    return", "}"])
        for index, (_, enter, _) in enumerate(triggers, 1):
            if enter:
                body.extend([f"if token == {index} {{", *indent(enter), "    return", "}"])
        if body:
            room.functions.append(
                function("native_action", "mut g: game.World, token: i16", body, public=True)
            )
            self.handlers.append(
                f"if g.scene == {room.index} {{ game.room{room.index}.native_action(mut g, token) }}"
            )

    def module(self, project):
        from ..driver import PACKAGE
        from .engines import CONTROLLERS

        source = (PACKAGE / "template/native_bridge.blood").read_text()
        before = after = grid = actors_in = actors_out = ""
        if self.actor_count:
            actors_in = """for i in 0..g.native_actors.to_u64() {
        let slot = 46u64 + i * 14
        if entry == 0 || (g.native_data[slot].to_u16() >> 5).to_i16() != g.actor_x[i] {
            g.native_data[slot] = g.actor_x[i] << 5
        }
        if entry == 0 || (g.native_data[slot + 1].to_u16() >> 5).to_i16() != g.actor_y[i] {
            g.native_data[slot + 1] = g.actor_y[i] << 5
        }
        g.native_data[slot + 2] = script_direction(g.actor_dir[i])
        g.native_data[slot + 4] = if g.visible[i] { 0i16 } else { 1i16 }
        g.native_data[slot + 13] = if g.visible[i] { 0i16 } else { 64i16 }
        g.native_data[slot + 5] = if g.solid[i + 1] { 1i16 } else { 0i16 }
    }"""
            actors_out = """for i in 0..g.native_actors.to_u64() {
        let slot = 46u64 + i * 14
        g.actor_x[i] = (g.native_data[slot].to_u16() >> 5).to_i16()
        g.actor_y[i] = (g.native_data[slot + 1].to_u16() >> 5).to_i16()
        g.actor_dir[i] = native_direction(g.native_data[slot + 2])
        g.visible[i] = g.native_data[slot + 4] == 0 && (g.native_data[slot + 13] & 64) == 0
        g.solid[i + 1] = g.native_data[slot + 5] != 0
    }"""
        if project.modes.intersection(CONTROLLERS):
            before = """if g.engine >= ADVENTURE {
        px = g.fx
        py = g.fy
        g.native_data[8] = g.vx << 1
        g.native_data[9] = g.vy << 1
    }"""
            after = """if g.engine >= ADVENTURE {
        g.fx = x
        g.fy = y
        g.vx = g.native_data[8] >> 1
        g.vy = g.native_data[9] >> 1
        if g.native_data[10] != 0 { move_x(mut g, engine_delta(g.native_data[10] >> 1)) }
        if g.native_data[11] != 0 { move_y(mut g, engine_delta(g.native_data[11] >> 1)) }
        g.x = (g.fx >> 7).to_u8()
        g.y = (g.fy >> 7).to_u8()
        return
    }"""
        if project.travel:
            before += "\n    g.native_data[35] = g.player_speed.to_i16() << 1"
            after = (
                "g.player_speed = engine_limit(g.native_data[35] >> 1, 128).to_u8()\n    " + after
            )
        if project.camera_controls:
            grid = "g.grid_px = (x >> 4).to_u16()\n        g.grid_py = (y >> 4).to_u16()"
        return (
            source.replace("// NATIVE_BEFORE", before)
            .replace("// NATIVE_AFTER", after)
            .replace("// NATIVE_ACTORS_IN", actors_in)
            .replace("// NATIVE_ACTORS_OUT", actors_out)
            .replace("// NATIVE_GRID", grid)
            .replace("// NATIVE_ACTIONS", "\n        ".join(self.handlers))
            .replace("// NATIVE_SCENES", str(len(project.scenes)))
        )

    def dispatch(self, project):
        decls, calls = [], []
        for entry, hook in enumerate(("init", "update")):
            calls.append(f"    case {entry}:")
            if self.hooks:
                decls.append(f"void blood_{hook}(void);")
                calls.append(f"        blood_{hook}();")
            if self.controllers:
                calls.append("        switch (blood_scene) {")
                for i, scene in enumerate(project.scenes):
                    if name := self.controllers.get(scene.get("type", "TOPDOWN")):
                        decls.append(f"void {name}_{hook}(void);")
                        calls.append(f"        case {i}: {name}_{hook}(); break;")
                calls.append("        }")
            calls.append("        break;")
        for name, entry in self.events.items():
            prototype = event_prototype(self.sources, name)
            decls.append(prototype)
            arg = "&blood_context" if "SCRIPT_CTX" in prototype else ""
            calls.append(f"    case {entry}: {name}({arg}); break;")
        return "\n".join(
            [
                '#include "blood_engine.h"',
                *self.fields.declarations(),
                *dict.fromkeys(decls),
                "void blood_dispatch(void) {",
                *self.fields.dispatch(),
                "    blood_prepare();",
                "    switch (blood_entry) {",
                *calls,
                "    }",
                "    blood_complete();",
                "}",
                "",
            ]
        )

    def materialize(self, project, stage):
        native = stage / "native"
        native.mkdir()
        sources = dict(self.sources)
        sources["src/blood_dispatch.c"] = self.dispatch(project)
        sources["include/blood_engine.h"] = (HERE / "engine.h").read_text()
        sources["src/blood_engine.c"] = (
            (HERE / "engine.c").read_text() + self.collision_source() + trigger_source(project)
        )
        sources["include/blood_config.h"] = self.config(project)
        for name, text in sources.items():
            target = native / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
        spec = {"state_words": self.words, "variable_words": len(project.variables)}
        if self.banks:
            spec.update(selector_word=4, controllers=self.banks, events=self.events)
        (native / "interface.json").write_text(json.dumps(spec, indent=2) + "\n")
        report = generate(stage)
        for warning in report["warnings"]:
            project.warn(f"native engine: {warning}")
        return {
            **report,
            "controllers": self.controllers,
            "fields": {k: v for k, (_, v) in self.fields.fields.items()},
            "events": self.events,
            "plugins": self.selected,
            "patches": self.tree.patches,
            "owners": self.tree.owners,
        }

    def config(self, project):
        defines = [
            "#ifndef BLOOD_CONFIG_H",
            "#define BLOOD_CONFIG_H",
            *self.fields.defines,
            f"#define MAX_ACTORS {self.actor_count + 1}",
            f"#define MAX_TRIGGERS {max(1, max(len(scene['triggers']) for scene in project.scenes))}",
        ]
        for key, index in project.variables.items():
            symbol = project.assets["variable"].get(key, {}).get("symbol")
            if symbol and NAME.fullmatch(symbol):
                defines.append(f"#define {symbol.upper()} {index}")
        return "\n".join([*defines, "#endif", ""])

    def collision_source(self):
        tables, cases = [], []
        # Repeated rows (especially all-air and all-floor) share a single copy.
        # ROM remains randomly addressable from C without a WRAM decompressor.
        arrays = {}

        def array(values):
            raw = bytes(values)
            if raw not in arrays:
                name = f"engine_map_{len(arrays)}"
                arrays[raw] = name
                rows = [", ".join(map(str, raw[i : i + 24])) for i in range(0, len(raw), 24)]
                tables.append(
                    f"static const uint8_t {name}[] = {{\n    " + ",\n    ".join(rows) + "\n};"
                )
            return arrays[raw]

        for scene, (width, cells) in self.maps.items():
            if not any(cells):
                continue
            unique = {}
            rows = []
            for start in range(0, len(cells), width):
                row = bytes(cells[start : start + width])
                rows.append(unique.setdefault(row, len(unique)))
            if len(unique) * width + len(rows) < len(cells):
                data = array(b"".join(unique))
                y = f"{array(rows)}[y]"
            else:
                data = array(cells)
                y = "y"
            cases.append(f"    case {scene}: return {data}[(uint16_t){y} * {width} + x];")
        if not cases:
            return "\nuint8_t blood_tile(uint8_t x, uint8_t y) { (void)x; (void)y; return 0; }\n"
        return "\n".join(
            [
                "",
                *tables,
                "uint8_t blood_tile(uint8_t x, uint8_t y) {",
                "    switch (blood_scene) {",
                *cases,
                "    }",
                "    return 0;",
                "}",
                "",
            ]
        )


def event_prototype(sources, name):
    """Determine the calling convention from the actual C definition."""
    pattern = re.compile(
        r"\bvoid\s+"
        + re.escape(name)
        + r"\s*\(\s*(void|SCRIPT_CTX\s*\*\s*\w*)?\s*\)\s*((?:(?:OLDCALL|BANKED|NONBANKED|VM_CALL|VM_CALL_NONBANKED)\s*)*)\{"
    )
    for filename, text in sources.items():
        if not filename.endswith(".c"):
            continue
        clean = re.sub(r"/\*.*?\*/|//[^\n]*", "", text, flags=re.DOTALL)
        if match := pattern.search(clean):
            params = "SCRIPT_CTX *" if (match[1] or "").startswith("SCRIPT_CTX") else "void"
            conv = " OLDCALL" if ("OLDCALL" in match[2] or "VM_CALL" in match[2]) else ""
            return f"void {name}({params}){conv};"
    raise CompileError(f"missing or incompatible native event function {name}")


def trigger_source(project):
    tables, cases = [], []
    for i, scene in enumerate(project.scenes):
        if not scene["triggers"]:
            continue
        name = f"engine_triggers_{i}"
        tables.append(f"static const trigger_t {name}[] = {{")
        for j, t in enumerate(scene["triggers"]):
            args = [
                number(t.get(key, default), key)
                for key, default in (("x", 0), ("y", 0), ("width", 1), ("height", 1))
            ]
            row = ", ".join(map(str, args))
            tables.append(
                f"    {{ {row}, {{ {int(bool(t.get('script')))}, (void *){0x8000 + j} }} }},"
            )
        tables.append("};")
        cases.append(
            f"    case {i}: triggers = {name}; triggers_len = {len(scene['triggers'])}; break;"
        )
    if cases:
        cases = ["    switch (blood_scene) {", *cases, "    }"]
    return "\n".join(
        [
            "",
            *tables,
            "void blood_set_triggers(void) {",
            "    triggers = NULL; triggers_len = 0;",
            *cases,
            "}",
            "",
        ]
    )
