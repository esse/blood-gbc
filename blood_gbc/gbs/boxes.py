"""Generate per-room collision shapes and a shared swept movement test."""

from __future__ import annotations

from ..driver import PACKAGE
from .animations import slot
from .engines import CONTROLLERS, dash_modes, wall_group
from .project import number

FEET = (0, 0, 16, 8)
FULL = (0, -8, 16, 16)
SHOT = (4, 0, 8, 8)


def sprite(project, key, fallback):
    data = project.asset("sprite", key) if key else {}
    if not any("bounds" + field in data for field in ("X", "Y", "Width", "Height")):
        return fallback
    return (
        number(data.get("boundsX", 0), "sprite bounds X", 96, -96),
        number(data.get("boundsY", 0), "sprite bounds Y", 96, -96),
        number(data.get("boundsWidth", 16), "sprite bounds width", 128) or 16,
        number(data.get("boundsHeight", 16), "sprite bounds height", 128) or 16,
    )


def change(events, index, args):
    values = [
        events.expr(args.get(key, default))
        for key, default in zip(("x", "y", "width", "height"), FULL, strict=True)
    ]
    events.dynamic_boxes = True
    return [f"game.set_box(mut g, {slot(index)}, {', '.join(values)})"]


def replace_sheet(events, index, key):
    """A sheet change also restores the new sprite's saved collision bounds."""
    fallback = FULL if index is not None and events.scene["mode"] == "POINTNCLICK" else FEET
    bounds = sprite(events.project, key, fallback)
    return change(events, index, dict(zip(("x", "y", "width", "height"), bounds, strict=True)))


def blocking(obj):
    """Collision groups run contact scripts instead of blocking the player."""
    return not obj.get("isPinned") and obj.get("collisionGroup") in (None, "", "none")


def prepare(room):
    """Expand all scripts first. A setter in a trigger can affect any actor."""
    scene, events, project = room.scene, room.events, room.project
    actor_default = FULL if scene["mode"] == "POINTNCLICK" else FEET
    player = FEET
    if scene["mode"] not in ("POINTNCLICK", "LOGO"):
        player = sprite(project, events.animations.player["spriteSheetId"], FEET)
    boxes = [
        actor_default
        if obj.get("isPinned")
        else sprite(project, obj.get("spriteSheetId"), actor_default)
        for obj in scene["actors"]
    ]
    active = events.dynamic_boxes or player != FEET or any(b != actor_default for b in boxes)
    room.boxed = bool(active)
    if not active:
        return
    project.hitboxes = True
    setup = room.bodies["setup"]
    setup.extend(["g.boxed = true", f"g.actor_count = {len(boxes)}"])
    for i, (x, y, w, h) in enumerate([player, *boxes]):
        setup.append(f"game.set_box(mut g, {i}, {x}, {y}, {w}, {h})")
    for i, obj in enumerate(scene["actors"]):
        setup.append(f"g.blocking[{i}] = {str(blocking(obj)).lower()}")


def fields(project, count):
    if project.hitboxes:
        empty = "Hitbox { left: 0, top: 0, right: 16, bottom: 8 }"
        yield ("boxed", "bool", "false")
        if project.modes.intersection(CONTROLLERS):
            yield ("motion_box", "u8", 0)
        if project.slopes or project.ladders:
            yield ("middle_x", "i16", 128)
            yield ("middle_y", "i16", 64)
            yield ("foot_y", "i16", 128)
        yield ("boxes", f"[Hitbox; {count + 1}]", f"[{empty}; {count + 1}]")
        yield ("blocking", f"[bool; {count}]", f"[false; {count}]")


def intersects(index, tx, ty, x, y, shape):
    """Check a sprite rectangle or cursor hotspot against a live actor box."""
    left, top, width, height = shape
    return (
        f"game.touches(g.boxes[{slot(index)}], {tx}, {ty}, "
        f"{x} + ({left}i16), {y} + ({top}i16), {width}, {height})"
    )


def module(project):
    source = (PACKAGE / "template/boxes.blood").read_text()
    # The static fast path is still used by rooms without custom bounds.
    hero = "continue"
    if project.travel:
        hero = """if !g.player_visible { continue }
                tx = hero_x(mut g)
                ty = hero_y(mut g)"""
    drop = "if !scripted && g.engine == PLATFORM && mask == 1 && g.drop != 0 && tile & 15 == 1 { continue }"
    ramp = "if !scripted && !vertical && joins_ramp(mut g, cx, cy, forward) { continue }"

    continuous = project.modes.intersection(CONTROLLERS)
    choose = """if actor == 0 {
        // With no blocking NPCs the two common shapes need only tile probes.
        g.motion_box = SWEPT_BOX
        if !g.has_actors && x == 0 && w == 16 {
            if y == 0 && h == 8 { g.motion_box = 0 }
            if y == -8 && h == 16 { g.motion_box = TALL_BOX }
        }
    }"""
    anchors = """if actor == 0 {
        let b = g.boxes[0]
        g.middle_x = (b.left + b.right) << 3
        g.middle_y = (b.top + b.bottom) << 3
        g.foot_y = b.bottom << 4
    }"""
    source = (
        source.replace("// HERO_OBSTACLE", hero)
        .replace("// PLATFORM_ANCHORS", anchors if project.slopes or project.ladders else "")
        .replace("// MOTION_BOX", choose if continuous else "")
        .replace("// DROP_THROUGH", drop if "PLATFORM" in project.modes else "")
        .replace("// RAMP_EDGE", ramp if project.slopes else "")
        .replace(
            "// WALL_CONTACT", "if !scripted { g.hit_wall = true }" if wall_group(project) else ""
        )
    )
    source, _, motion = source.partition("// CONTINUOUS_BOXES")
    if continuous:
        source += motion.replace(
            "// BOX_MASK",
            "g.dash_mask" if dash_modes(project) else "20u8",
        )
    return source.rstrip() + "\n"
