"""Generate scene return points for GB Studio's push, pop and reset events."""

COMMANDS = {
    "EVENT_SCENE_PUSH_STATE",
    "EVENT_SCENE_POP_STATE",
    "EVENT_SCENE_POP_ALL_STATE",
    "EVENT_SCENE_RESET_STATE",
}

LIMIT = 8


def command(project, cmd):
    project.history = True
    if cmd == "EVENT_SCENE_PUSH_STATE":
        return ["game.push_scene(mut g)"]
    if cmd == "EVENT_SCENE_RESET_STATE":
        return ["g.history_size = 0"]
    first = str(cmd == "EVENT_SCENE_POP_ALL_STATE").lower()
    return [f"game.pop_scene(mut g, {first})", "return"]


def fields(project):
    if project.history:
        empty = "ReturnPoint { scene: 0, facing: 0, x: 0, y: 0, cx: 0, cy: 0 }"
        yield ("history", f"[ReturnPoint; {LIMIT}]", f"[{empty}; {LIMIT}]")
        yield ("history_size", "u8", 0)
        yield ("returning", "bool", "false")


def helpers(project, moving):
    if not project.history:
        return ""
    # Grid offsets have pixel precision. Continuous controllers can be in
    # the middle of a subpixel step when a button or trigger opens a menu.
    capture = ""
    if moving:
        capture = """
    if g.engine >= ADVENTURE {
        x = g.fx
        y = g.fy
        cx = g.view_x
        cy = g.view_y
    }"""
    return f"""

@derive(Copy)
pub struct ReturnPoint {{
    scene: u8,
    facing: u8,
    x: i16,
    y: i16,
    cx: u16,
    cy: u16,
}}

@overflow(wrap)
pub fn push_scene(mut g: World) {{
    if g.history_size >= {LIMIT} {{ return }}
    let x = (g.x.to_i16() << 7) + (g.offset_x.to_i16() << 4)
    let y = (g.y.to_i16() << 7) + (g.offset_y.to_i16() << 4)
    let cx = g.camera_x.to_u16() << 3
    let cy = g.camera_y.to_u16() << 3{capture}
    g.history[g.history_size.to_u64()] = ReturnPoint {{
        scene: g.scene, facing: g.facing, x: x, y: y, cx: cx, cy: cy,
    }}
    g.history_size += 1
}}

@overflow(wrap)
pub fn pop_scene(mut g: World, first: bool) {{
    if g.history_size == 0 {{ return }}
    g.history_size = if first {{ 0u8 }} else {{ g.history_size - 1 }}
    let point = g.history[g.history_size.to_u64()]
    g.scene = point.scene
    g.x = (point.x >> 7).to_u8()
    g.y = (point.y >> 7).to_u8()
    g.facing = point.facing
    g.returning = true
    g.next = true
}}"""


GRID = """if g.returning {
        let point = g.history[g.history_size.to_u64()]
        g.offset_x = (point.x >> 4).to_u8() & 7
        g.offset_y = (point.y >> 4).to_u8() & 7
        g.returning = false
    }"""

# Keep the shooter inside the actual scrolling viewport from which it left.
# Respect the freshly loaded map bounds when a camera script changed them.
MOTION = """if g.returning {
        let point = g.history[g.history_size.to_u64()]
        g.fx = point.x
        g.fy = point.y
        g.x = (g.fx >> 7).to_u8()
        g.y = (g.fy >> 7).to_u8()
        cx = scroll_limit(point.cx.to_i16(), g.bound_left, g.bound_right).to_u16()
        cy = scroll_limit(point.cy.to_i16(), g.bound_top, g.bound_bottom).to_u16()
        g.returning = false
    }"""
