"""Palette tables and five-step scene transitions, including manual fades."""

from .. import CompileError
from ..art import byte_literal
from .graphics import lookup, palette_values
from .project import number
from .source import function

PALETTES = {"EVENT_PALETTE_SET_BACKGROUND", "EVENT_PALETTE_SET_SPRITE", "EVENT_PALETTE_SET_UI"}


def change(events, cmd, args):
    obj = cmd == "EVENT_PALETTE_SET_SPRITE"
    ui = cmd == "EVENT_PALETTE_SET_UI"
    changes = []
    project = events.project
    for i in [events.ui] if ui else range(8):
        key = args.get("palette", "") if ui else args.get(f"palette{i}", "keep")
        if key == "keep":
            continue
        if not isinstance(key, str):
            raise CompileError("expected a palette ID, keep or restore")
        if not key:
            if ui:
                key = project.settings.get("defaultUIPaletteId") or "default-ui"
            else:
                defaults = "defaultSpritePaletteIds" if obj else "defaultBackgroundPaletteIds"
                key = lookup(
                    project.settings.get(defaults, []), i, "default-sprite" if obj else "dmg"
                )
        data = None
        if key != "restore":
            data = b"".join(v.to_bytes(2, "little") for v in palette_values(project, key, obj))
        changes.append(((64 if obj else 0) + i * 8, data))
    if not changes:
        return []
    events.fades = project.fades = project.mutable_colors = True
    name = events.palette_edits.setdefault(
        tuple(changes), f"set_colors_{len(events.palette_edits)}"
    )
    return [f"{name}(mut g)"]


def speed(value):
    return number(value, "fade speed", 6)


def style(project):
    return number(project.engine_fields.get("fade_style", 0), "fade style", 1)


def fields(project):
    if project.fades:
        yield ("faded", "bool", "false")
        yield ("fade_black", "u8", style(project))
    if project.mutable_colors:
        yield ("colors", "[u8; 128]", "[0; 128]")


def transition(events, outgoing, value):
    setting = speed(value)
    events.fades = events.project.fades = True
    interval = 1 << setting if setting else 0
    return [f"fade(mut g, {str(outgoing).lower()}, {interval})"]


def depart(events, args, *, pop=False):
    setting = args.get("fadeSpeed")
    if setting is None or not speed(setting):
        return []
    lines = transition(events, True, setting)
    if pop:
        return [f"if g.history_size != 0 {{ {lines[0]} }}"]
    return lines


def manual_entry(scene):
    for event in scene.get("script") or []:
        if event.get("__comment") or event.get("args", {}).get("__comment"):
            continue
        if event.get("command") in ("EVENT_FADE_IN", "EVENT_FADE_OUT"):
            return event["command"] == "EVENT_FADE_IN"
    return False


def prepare(room):
    auto = room.scene.get("autoFadeSpeed")
    manual = manual_entry(room.scene)
    entering = manual or (auto is not None and speed(auto) > 0)
    if entering and not manual:
        room.bodies["start"][:0] = transition(room.events, False, auto)
    if not room.events.fades:
        return False

    # Store every active color once, including sparse palette indices.
    # An immediate upload with the LCD off prevents a flash before fading in.
    palette = bytearray(128)
    for name, slots in room.graphics.palettes():
        for slot, colors in slots.items():
            pos = (64 if name == "obj" else 0) + slot * 8
            for color in colors:
                palette[pos : pos + 2] = color.to_bytes(2, "little")
                pos += 2
    data = byte_literal(palette)
    if room.events.palette_edits:
        # Keep a WRAM copy only for projects that change colors in events.
        # Restore reads the packed scene colors, including auto-color tiles.
        room.bodies["setup"].append(f"g.colors = {data}")
        data = "g.colors"
        for changes, name in room.events.palette_edits.items():
            body = []
            for pos, values in changes:
                if values is None:
                    values = palette[pos : pos + 8]
                body.extend(f"g.colors[{pos + i}] = {v}" for i, v in enumerate(values))
            body.append("if !g.faded { palette(mut g, 0) }")
            room.functions.append(function(name, "mut g: game.World", body))
    body = [f"gbc.Console.palette_step({data}, level, g.fade_black)"]
    room.project.palette_rooms.add(room.index)
    room.functions.append(function("palette", "mut g: game.World, level: u8", body, public=True))
    room.functions.append(FADE)
    room.bodies["setup"].extend(
        [
            f"g.faded = {str(entering).lower()}",
            f"palette(mut g, {5 if entering else 0})",
        ]
    )
    return True


FADE = """@overflow(wrap)
fn fade(mut g: game.World, out: bool, interval: u8) needs { gbc.Console } {
    if g.faded == out { return }
    g.faded = out
    let i = if interval == 0 { 5u8 } else { 1u8 }
    while i <= 5 {
        let level = if out { i } else { 5 - i }
        palette(mut g, level)
        if i < 5 {
            for j in 1..interval.to_u64() { gbc.Console.present() }
        }
        i += 1
    }
}"""
