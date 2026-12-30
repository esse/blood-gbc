"""Camera travel bounds and display-layer selection for imported rooms."""

import math

from .. import CompileError
from ..driver import PACKAGE
from .project import number
from .source import function

EDGES = ("left", "right", "top", "bottom")


def bounds(scene, width, height):
    rect = scene.get("scrollBounds")
    if rect is None:
        return 0, width - 20, 0, height - 18
    if not isinstance(rect, dict):
        raise CompileError("expected a scrollBounds rectangle in tiles")
    x = number(rect.get("x"), "scrollBounds.x", width - 20)
    y = number(rect.get("y"), "scrollBounds.y", height - 18)
    w = number(rect.get("width"), "scrollBounds.width", width - x, 20)
    h = number(rect.get("height"), "scrollBounds.height", height - y, 18)
    return x, x + w - 20, y, y + h - 18


def visible(scene, scripted):
    if not scene.get("scrollBounds") and not scripted:
        return "g.player_visible"
    # Screen coordinates wrap to a byte. Cull in world space before a
    # character far outside a locked camera can wrap back into the picture.
    x, y = "(g.x.to_u16() << 3)", "(g.y.to_u16() << 3)"
    if scripted and scene["mode"] == "TOPDOWN":
        x, y = "g.grid_px", "g.grid_py"
    return f"g.player_visible && {x} + 24 > cx && {x} < cx + 168 && {y} + 16 > cy && {y} < cy + 160"


def layers(scene):
    """Return each band's first tile, visible height and horizontal shift."""
    items = scene.get("parallax") or []
    if len(items) > 3:
        raise CompileError("parallax supports up to three layers")
    bands, row = [], 0
    for i, item in enumerate(items):
        speed = number(item.get("speed"), "parallax speed", 128)
        if speed > 8 and speed not in (127, 128):
            raise CompileError("parallax speed must be 0..8 or fixed (127 or 128)")
        height = 18 - row
        if i < len(items) - 1:
            height = number(item.get("height"), "parallax height", height - 1, 1)
        bands.append((row, height, speed))
        row += height
    return bands


def renderer(bands, width, height):
    # The upper layers are anchored to the screen. Relocate them every eight
    # vertical tiles into the free space in front of the bottom layer on the
    # wrapping 32-row map. At most 7 unused + 18 visible + 1 partial rows fit.
    yield function(
        "stream_layer",
        "x: u8, last: u8, y: u8, previous: u8, h: u8, shift: u8, force: bool, extra: bool",
        [
            "if !force && x == last && y == previous { return }",
            f"let w = if x < {width - 20} {{ 21u8 }} else {{ 20u8 }}",
            "if force || x > last + 1 || last > x + 1 || y > previous + 1 || previous > y + 1 {",
            "    paint_layer(x, y, w, h, shift)",
            "    return",
            "}",
            "if x < last { paint_layer(x, y, 1, h, shift) }",
            "if x > last && w == 21 { paint_layer(x + 20, y, 1, h, shift) }",
            "if y < previous { paint_layer(x, y, w, 1, shift) }",
            "if y > previous && extra { paint_layer(x, y + h - 1, w, 1, shift) }",
        ],
    )
    body = ["let y = (cy >> 3).to_u8()"]
    if len(bands) > 1:
        body.extend(["let page = y & 248", "let changed = page != (g.layer_y & 248)"])
    for i, (row, size, speed) in enumerate(bands):
        pos = "0u16" if speed >= 127 else f"cx >> {speed}" if speed else "cx"
        body.extend([f"let px{i} = {pos}", f"let x{i} = (px{i} >> 3).to_u8()"])
        if i < len(bands) - 1:
            values = f"{row}, {row}, {size}, page, changed, false"
        else:
            body.extend(
                [
                    f"let extra = y < {height - 18}",
                    f"let rows = if extra {{ {size + 1}u8 }} else {{ {size}u8 }}",
                ]
            )
            values = f"y + {row}, g.layer_y + {row}, rows, 0, g.layer_y == 255, extra"
        body.extend([f"stream_layer(x{i}, g.layer_x{i}, {values})", f"g.layer_x{i} = x{i}"])
    body.append("g.layer_y = y")
    if bands[-1][2]:
        body.append(f"gbc.Console.scroll(px{len(bands) - 1}.to_u8(), cy.to_u8())")
    if len(bands) > 1:
        first = bands[1][0] * 8
        second = f"{bands[2][0] * 8}, px1.to_u8()" if len(bands) == 3 else "0, 0"
        body.append(f"gbc.Console.parallax({first}, px0.to_u8(), {second}, cy.to_u8() & 192)")
    else:
        body.append("gbc.Console.parallax(0, 0, 0, 0, 0)")
    yield function("layers", "mut g: game.World, cx: u16, cy: u16", body)


COMMANDS = {
    "EVENT_CAMERA_MOVE_TO",
    "EVENT_CAMERA_SET_POSITION",
    "EVENT_CAMERA_LOCK",
    "EVENT_CAMERA_SET_LOCK",
    "EVENT_CAMERA_SET_BOUNDS",
    "EVENT_CAMERA_PROPERTY_SET",
    "EVENT_CAMERA_SHAKE",
}


def command(events, cmd, args):
    from . import actors

    events.project.camera_controls = True
    events.camera_controls = True
    units = args.get("units", "tiles")

    def coordinate(key, default=0):
        if units not in ("tiles", "pixels"):
            raise CompileError(f"unknown camera units {units!r}")
        expr = events.expr(args.get(key, default))
        return f"game.camera_unit({expr}, {str(units == 'tiles').lower()})"

    def mask(key, options, default):
        values = args.get(key, default)
        if isinstance(values, str):
            values = [values]
        if not isinstance(values, list) or not all(v in options for v in values):
            raise CompileError(f"unknown camera {key} {values!r}")
        return sum(1 << i for i, v in enumerate(options) if v in values)

    if cmd == "EVENT_CAMERA_SHAKE":
        directions = {"horizontal": 1, "vertical": 2, "diagonal": 3}
        direction = args.get("shakeDirection", "horizontal")
        if direction not in directions:
            raise CompileError(f"unknown camera shake direction {direction!r}")
        if units == "frames":
            duration = number(args.get("frames", 30), "camera shake duration", 65535)
        else:
            seconds = args.get("time", 0.5)
            if type(seconds) not in (int, float) or not 0 <= seconds <= 1092:
                raise CompileError("camera shake duration must be in 0..1092 seconds")
            duration = math.ceil(seconds * 60)
        amount = events.expr(args.get("magnitude", 5))
        return (
            [f"game.shake(mut g, {duration}, {directions[direction]}, {amount})"]
            if duration
            else []
        )
    if cmd == "EVENT_CAMERA_SET_BOUNDS":
        width, height = (160, 144) if units == "pixels" else (20, 18)
        dims = [
            coordinate("x"),
            coordinate("y"),
            coordinate("width", width),
            coordinate("height", height),
        ]
        return [f"game.camera_bounds(mut g, {', '.join(dims)})"]
    if cmd == "EVENT_CAMERA_PROPERTY_SET":
        choices = {
            "camera_deadzone_x": "zone_x",
            "camera_deadzone_y": "zone_y",
            "camera_offset_x": "bias_x",
            "camera_offset_y": "bias_y",
        }
        prop = args.get("property", "camera_deadzone_x")
        if prop not in choices:
            raise CompileError(f"unknown camera property {prop!r}")
        value = events.expr(args.get("value", 0))
        limits = "0, 40" if "deadzone" in prop else "-128, 127"
        x, y = actors.position(events.scene, None)
        return [
            f"g.{choices[prop]} = game.in_range({value}, {limits})",
            f"game.focus(mut g, {x}, {y})",
        ]
    speed = (
        0
        if cmd in ("EVENT_CAMERA_SET_POSITION", "EVENT_CAMERA_SET_LOCK")
        else actors.speed(args.get("speed", 1))
    )
    if cmd in ("EVENT_CAMERA_LOCK", "EVENT_CAMERA_SET_LOCK"):
        axes = mask("axis", ("x", "y"), ["x", "y"])
        block = mask("preventScroll", ("right", "left", "down", "up"), [])
        x, y = actors.position(events.scene, None)
        return [f"game.lock_view(mut g, {x}, {y}, {speed}, {axes}, {block})"]
    return [f"game.pan(mut g, {coordinate('x')}, {coordinate('y')}, {speed})"]


def fields(project, moving):
    if project.camera_controls:
        if not moving:
            yield ("view_x", "u16", 0)
            yield ("view_y", "u16", 0)
        yield ("grid_px", "u16", 0)
        yield ("grid_py", "u16", 0)
        yield ("follow", "u8", 3)
        yield ("no_scroll", "u8", 0)
        for key in ("zone_x", "zone_y", "bias_x", "bias_y"):
            yield (key, "i16", 0)
        for edge in EDGES:
            yield (f"limit_{edge}", "i16", 0)


def reset(project):
    if not project.camera_controls:
        return ""
    return "\n                ".join(
        [
            "g.follow = 3",
            "g.no_scroll = 0",
            "g.zone_x = 0",
            "g.zone_y = 0",
            "g.bias_x = 0",
            "g.bias_y = 0",
            *(f"g.limit_{edge} = g.bound_{edge}.to_i16() << 3" for edge in EDGES),
        ]
    )


def viewport(project):
    source = (PACKAGE / "template/viewport.blood").read_text()
    # Non-adjacent camera moves must restore the whole ring. Otherwise
    # only an approaching row and/or column can have changed.
    test = "let redraw = full"
    if project.camera_controls or "NATIVE" in project.modes:
        test += " || x > g.camera_x + 1 || g.camera_x > x + 1 || y > g.camera_y + 1 || g.camera_y > y + 1"
    return source.replace("// VIEW_JUMP", test).rstrip()


def movement(project, source):
    """Use one camera policy for dashes, ordinary walking and actor travel."""
    if project.camera_controls:
        start = """if g.engine != SHMUP {
        follow_view(mut g, g.fx >> 4, g.fy >> 4, true)
        draw_motion(mut g)
        return
    }"""
        step = """if horizontal { x = in_range(x + step, g.limit_left, g.limit_right) }
    else { y = in_range(y + step, g.limit_top, g.limit_bottom) }"""
        follow = "follow_view(mut g, g.fx >> 4, g.fy >> 4, "
    else:
        start = ""
        step = """if horizontal { x = scroll_limit(x + step, g.bound_left, g.bound_right) }
    else { y = scroll_limit(y + step, g.bound_top, g.bound_bottom) }"""
        follow = "move_camera(mut g, aim(g.fx, g.bound_left, g.bound_right), aim(g.fy, g.bound_top, g.bound_bottom), "
    return (
        source.replace("// CAMERA_START", start)
        .replace("// FOLLOW_PLAYER", follow + "false)")
        .replace("// FOLLOW_TRAVEL", follow + "teleport)")
        .replace("// SCROLL_STEP", step)
    )
