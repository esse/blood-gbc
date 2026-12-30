"""Camera travel bounds and display-layer selection for imported rooms."""

from .. import CompileError
from .project import number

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
