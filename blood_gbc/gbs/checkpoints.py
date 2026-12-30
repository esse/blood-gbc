"""Generate typed, versioned checkpoints for imported game worlds."""

from __future__ import annotations

import json
import re
import zlib
from dataclasses import dataclass

from .. import CompileError
from ..driver import PACKAGE
from .project import number
from .source import function, indent

COMMANDS = {"EVENT_SAVE_DATA", "EVENT_LOAD_DATA", "EVENT_CLEAR_DATA", "EVENT_PEEK_DATA"}
# Only named value fields enter SRAM. Neither compiler padding nor pointers
# to a suspended function, bank or script stack are part of the save format.
STRUCTS = {
    "Animation": {"u8": "state shown pose frame delay speed", "bool": "playing looping"},
    "ReturnPoint": {"u8": "scene facing", "i16": "x y", "u16": "cx cy"},
    "Hitbox": {"i16": "left top right bottom"},
    "Projectile": {"u8": "kind life", "i16": "speed offset"},
    "Shot": {"i16": "x y vx vy", "u8": "kind dir age ticks touch"},
}


def slot(project, args):
    project.saves = True
    return number(args.get("saveSlot", 0), "save slot", 2)


@dataclass
class Continuation:
    name: str
    lines: list[str]


def command(events, cmd, args, children, depth, continuations):
    project = events.project
    index = slot(project, args)
    if cmd == "EVENT_CLEAR_DATA":
        return [f"game.clear_game({index})"]
    if cmd == "EVENT_LOAD_DATA":
        return [f"game.load_game(mut g, {index})", "if g.next { return }"]
    if cmd == "EVENT_PEEK_DATA":
        source = events.variable(args.get("variableSource"))
        match = re.fullmatch(r"g\.(vars|array_\d+)\[(\d+)\]", source)
        if not match:
            raise CompileError("Peek Data requires a stored variable or a fixed array element")
        offset = f"game.SAVE_{match[1].upper()} + {2 * int(match[2])}"
        dest = events.variable(args.get("variableDest"))
        return [f"{dest} = game.peek_game({index}, {offset})"]
    token = len(project.save_handlers)
    if token >= 255:
        raise CompileError("too many save events (maximum 255)")
    name = f"resume_{token}"
    room = project.scene_index(events.scene["id"])
    project.save_handlers.append(f"game.room{room}.{name}")
    on_load = events.block(children.get("load", []), depth + 1)
    continuations.append(Continuation(name, on_load))
    on_save = events.block(children.get("true", []), depth + 1, continuations)
    return [f"game.save_game(mut g, {index}, {token})", *on_save]


def finish(events, marks, body, parent):
    """Continue after the save site, including enclosing conditional/plugin tails."""
    for position, handlers in marks:
        for handler in handlers:
            if not handler.lines or handler.lines[-1] != "return":
                handler.lines.extend(body[position:])
            if parent is not None:
                parent.append(handler)
            else:
                events.functions.append(
                    function(handler.name, "mut g: game.World", handler.lines, public=True)
                )


def scalar(kind, target, at):
    if kind in ("i16", "u16"):
        store = target + (".to_u16()" if kind == "i16" else "")
        load = f"read_word({at})" + (".to_i16()" if kind == "i16" else "")
        return 2, f"write_word({at}, {store})", f"{target} = {load}"
    if kind in ("bool", "u8"):
        store = f"if {target} {{ 1u8 }} else {{ 0u8 }}" if kind == "bool" else target
        load = f"gbc.Console.save_read({at})" + (" != 0" if kind == "bool" else "")
        return 1, f"gbc.Console.save_write({at}, {store})", f"{target} = {load}"
    raise CompileError(f"unknown checkpoint field type {kind}")


def transfer(name, typ, offset):
    at = f"base + {offset}"
    if name == "frame_offset":
        # Absolute deadlines are relative to the game's presentation clock.
        return (
            2,
            [f"write_word({at}, gbc.Console.frames() + g.frame_offset)"],
            [f"g.frame_offset = read_word({at}) - gbc.Console.frames()"],
        )
    if not (array := re.fullmatch(r"\[(\w+); (\d+)\]", typ)):
        size, store, load = scalar(typ, f"g.{name}", at)
        return size, [store], [load]
    kind, length = array[1], int(array[2])
    if kind == "i16":
        args = f"{at}, mut g.{name}"
        return (
            length * 2,
            [f"gbc.Console.save_write_words({args})"],
            [f"gbc.Console.save_read_words({args})"],
        )
    fields = STRUCTS.get(kind, {kind: ""})
    stores, loads = [], []
    size = 0
    for field_type, names in fields.items():
        for field in names.split() or [""]:
            target = f"g.{name}[i]" + ("." + field if field else "")
            n, store, load = scalar(field_type, target, f"at + {size}")
            stores.append(store)
            loads.append(load)
            size += n
    loop = [f"for i in 0..{length} {{", f"    let at = {at} + i.to_u16() * {size}"]
    return length * size, [*loop, *indent(stores), "}"], [*loop, *indent(loads), "}"]


def module(project, fields, rooms):
    offset = 2  # resume ID and scene ID precede the stored fields
    if project.random:
        offset += 2
    offsets, functions = {}, []
    groups = []
    layout = []
    for name, kind, _ in fields:
        if name in ("next", "scene", "resume_record"):
            continue
        if name == "vars" or name.startswith("array_"):
            offsets[name] = offset
        n, store, load = transfer(name, kind, offset)
        layout.append((name, kind, offset, n))
        if not groups or len(groups[-1][0]) + len(store) > 16:
            groups.append(([], []))
        groups[-1][0].extend(store)
        groups[-1][1].extend(load)
        offset += n
    total = offset + 12
    if total > 4096:
        raise CompileError(f"save record needs {total} bytes, maximum 4096")
    # Keep the schema stable across art, dialogue and music edits. Protect
    # every stored reference whose meaning can change when lists are reordered.
    shape = [
        project.name,
        layout,
        list(project.variables.items()),
        list(project.arrays.items()),
        [
            (
                scene["id"],
                scene["mode"],
                room["width"],
                room["height"],
                [actor["id"] for actor in scene["actors"]],
            )
            for scene, room in zip(project.scenes, rooms, strict=True)
        ],
        project.save_handlers,
        project.inputs,
        project.routines,
        project.timers,
        list(project.state_callbacks.items()),
    ]
    if any(room["sprite_states"] for room in rooms):
        shape.append([room["sprite_states"] for room in rooms])
    signature = zlib.crc32(json.dumps(shape, separators=(",", ":")).encode())
    project.save_layout = {
        "slots": 3,
        "record_bytes": total,
        "schema": f"{signature:08x}",
        "handlers": len(project.save_handlers),
    }
    for key, value in offsets.items():
        functions.append(f"pub const SAVE_{key.upper()}: u16 = {value}")
    for mode, op in enumerate(("store", "restore")):
        calls = []
        params = "mut g: World, base: u16"
        for i, group in enumerate(groups):
            fn = f"{op}_part_{i}"
            functions.append(function(fn, params, group[mode]))
            calls.append(f"{fn}(mut g, base)")
        functions.append(function(f"{op}_world", params, calls))
    handlers = [
        f"if handler == {i} {{ {target}(mut g); return }}"
        for i, target in enumerate(project.save_handlers)
    ]
    palettes = [
        f"if g.scene == {room} {{ game.room{room}.palette(mut g, if g.faded {{ 5u8 }} else {{ 0u8 }}) }}"
        for room in sorted(project.palette_rooms)
    ]
    template = (PACKAGE / "template/checkpoints.blood").read_text()
    source = (
        template.replace("RECORD_BYTES", str(total))
        .replace("SCHEMA_LOW", str(signature & 65535))
        .replace("SCHEMA_HIGH", str(signature >> 16))
        .replace("RESUME_COUNT", str(max(1, len(project.save_handlers))))
        .replace("SCENE_COUNT", str(len(project.scenes)))
        .replace(
            "// SAVE_RANDOM",
            "write_word(base + 14, gbc.Console.random_state())" if project.random else "",
        )
        .replace(
            "// RESTORE_RANDOM", "gbc.Console.seed(read_word(record + 2))" if project.random else ""
        )
        .replace("// RESTORE_PALETTES", "\n    ".join(palettes))
        .replace("// RESTORE_HANDLERS", "\n    ".join(handlers))
    )
    return "\n\n".join([source, *functions]) + "\n"
