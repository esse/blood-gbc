"""Camera travel bounds and display-layer selection for imported rooms."""

from .. import CompileError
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


def visible(scene):
    if not scene.get("scrollBounds"):
        return "g.player_visible"
    # Screen coordinates wrap to a byte. Cull in world space before a
    # character far outside a locked camera can wrap back into the picture.
    return (
        "g.player_visible && (g.x.to_u16() << 3) + 24 > cx && (g.x.to_u16() << 3) < cx + 168"
        " && (g.y.to_u16() << 3) + 16 > cy && (g.y.to_u16() << 3) < cy + 160"
    )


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
