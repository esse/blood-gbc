"""Palette tables and five-step scene transitions, including manual fades."""

from ..art import byte_literal
from .project import number
from .source import function


def speed(value):
    return number(value, "fade speed", 6)


def style(project):
    return number(project.engine_fields.get("fade_style", 0), "fade style", 1)


def fields(project):
    if project.fades:
        yield ("faded", "bool", "false")
        yield ("fade_black", "u8", style(project))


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
    body = [f"gbc.Console.palette_step({byte_literal(palette)}, level, black)"]
    room.functions.append(function("palette", "level: u8, black: u8", body))
    room.functions.append(FADE)
    room.bodies["setup"].extend(
        [
            f"g.faded = {str(entering).lower()}",
            f"palette({5 if entering else 0}, g.fade_black)",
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
        palette(level, g.fade_black)
        if i < 5 {
            for j in 1..interval.to_u64() { gbc.Console.present() }
        }
        i += 1
    }
}"""
