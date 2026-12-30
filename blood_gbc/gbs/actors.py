"""Translate actor events and the actor properties used in script values."""

from __future__ import annotations

import math

from .. import CompileError
from ..driver import PACKAGE
from . import boxes, camera
from .animations import slot
from .engines import CONTROLLERS, pushes
from .project import direction, number
from .source import indent

COMMANDS = {
    "EVENT_ACTOR_ACTIVATE",
    "EVENT_ACTOR_DEACTIVATE",
    "EVENT_ACTOR_HIDE",
    "EVENT_ACTOR_SHOW",
    "EVENT_ACTOR_EFFECTS",
    "EVENT_ACTOR_SET_DIRECTION",
    "EVENT_ACTOR_GET_DIRECTION",
    "EVENT_ACTOR_GET_POSITION",
    "EVENT_ACTOR_SET_POSITION",
    "EVENT_ACTOR_SET_POSITION_RELATIVE",
    "EVENT_ACTOR_MOVE_TO",
    "EVENT_ACTOR_MOVE_RELATIVE",
    "EVENT_ACTOR_SET_MOVEMENT_SPEED",
    "EVENT_ACTOR_PUSH",
    "EVENT_ACTOR_START_UPDATE",
    "EVENT_ACTOR_STOP_UPDATE",
    "EVENT_ACTOR_SET_COLLISION_BOX",
    "EVENT_ACTOR_COLLISIONS_DISABLE",
    "EVENT_ACTOR_COLLISIONS_ENABLE",
}
ORDERS = ("horizontal", "vertical", "diagonal")
# Script variables use GBVM's direction numbers. Native poses have their own
# order, shared by the directional sprite renderer and the joypad routines.
DIRECTIONS = ("down", "right", "up", "left")


def fields(project, count):
    yield ("solid", f"[bool; {count + 1}]", f"[true; {count + 1}]")
    yield ("updating", f"[bool; {count}]", f"[true; {count}]")
    yield ("offset_x", "u8", 0)
    yield ("offset_y", "u8", 0)
    if project.actor_masks:
        yield ("actor_mask", f"[u8; {count}]", f"[0; {count}]")
    if project.travel or project.hitboxes:
        yield ("actor_count", "u8", 0)
    if project.travel:
        yield ("walker", "u8", 0)
        yield ("speeds", f"[u8; {count + 1}]", f"[16; {count + 1}]")
        yield ("player_speed", "u8", speed(project.settings.get("startMoveSpeed", 1)))


def speed(value):
    if type(value) not in (int, float) or not 0 <= value <= 8:
        raise CompileError("actor move speed must be within 0..8 pixels per update")
    return round(value * 16)


def initial(item, axis):
    pixels = item.get("coordinateType") == "pixels"
    value = number(item.get(axis, 0), "actor " + axis, 2047 if pixels else 255)
    return value if pixels else value * 8


def position(scene, index):
    if index is None:
        if scene["mode"] in CONTROLLERS:
            return "(g.fx >> 4)", "(g.fy >> 4)"
        return tuple(f"((g.{k}.to_i16() << 3) + g.offset_{k}.to_i16())" for k in ("x", "y"))
    return f"g.actor_x[{index}]", f"g.actor_y[{index}]"


def facing(index):
    return "g.facing" if index is None else f"g.actor_dir[{index}]"


def property_value(events, index, field):
    if field == "direction":
        return f"game.script_direction({facing(index)})"
    if field == "frame":
        events.animations.select(index, "")
        return f"g.animations[{slot(index)}].frame.to_i16()"
    x, y = position(events.scene, index)
    return {"xpos": f"({x} >> 3)", "ypos": f"({y} >> 3)", "pxpos": x, "pypos": y}.get(field)


def coordinate(events, index, axis, units):
    if units not in ("tiles", "pixels"):
        raise CompileError(f"unknown actor coordinate units {units!r}")
    key = ("p" if units == "pixels" else "") + axis + "pos"
    return property_value(events, index, key)


def choices(args, key, allowed, default):
    value = args.get(key, default)
    if type(value) is bool:
        value = list(allowed) if value else []
    if not isinstance(value, list) or any(entry not in allowed for entry in value):
        raise CompileError(f"invalid {key}, expected a selection from {allowed}")
    return value


def visibility(events, index, cmd, *, refresh=True):
    # Hide and deactivate are independent on an NPC. Re-activating an
    # intentionally hidden actor should not make it appear, or vice versa.
    hide = cmd in ("EVENT_ACTOR_HIDE", "EVENT_ACTOR_DEACTIVATE")
    draw = ["game.idle(mut g)"] if refresh else []
    if index is None:
        return [f"g.player_visible = {str(not hide).lower()}", *draw]
    events.project.actor_masks = True
    events.masked_actors.add(index)
    flag = 2 if cmd.endswith("ACTIVATE") else 1
    change = f"|= {flag}" if hide else f"&= {255 ^ flag}"
    return [
        f"g.actor_mask[{index}] {change}",
        f"g.visible[{index}] = g.actor_mask[{index}] == 0",
        *draw,
    ]


def effect(events, index, args):
    kind = args.get("effect", "flicker")
    counter = f"effect_{events.count}"
    if kind == "flicker":
        if args.get("timeUnits") == "frames":
            frames = number(args.get("frames", 30), "flicker frames", 3600)
        else:
            seconds = args.get("time", 0.5)
            if type(seconds) not in (int, float) or not 0 <= seconds <= 60:
                raise CompileError("flicker duration must be in 0..60 seconds")
            frames = math.ceil(seconds * 60)
        if not frames:
            return []
        # A cycle always displays both halves, including a partial final cycle.
        return [
            f"for {counter} in 0..{(frames + 3) // 4} {{",
            *indent(visibility(events, index, "EVENT_ACTOR_HIDE")),
            "    game.idle(mut g)",
            *indent(visibility(events, index, "EVENT_ACTOR_SHOW")),
            "    game.idle(mut g)",
            "}",
        ]
    if kind not in ("splitIn", "splitOut"):
        raise CompileError(f"unknown actor effect {kind!r}")
    distance = number(args.get("distance", 20), "split distance", 80, 1)
    units = args.get("units", "pixels")
    if units not in ("tiles", "pixels"):
        raise CompileError("split distance requires tiles or pixels")
    travel = distance * (128 if units == "tiles" else 16)
    velocity = speed(args.get("speed", 2))
    if not velocity:
        raise CompileError("split effect requires a nonzero speed")
    steps = max(1, travel // velocity)
    events.project.sprite_split = True
    events.animations.split.add(index)
    events.animations.select(index, "")
    inward = kind == "splitIn"
    activate = visibility(events, index, "EVENT_ACTOR_ACTIVATE", refresh=False) if inward else []
    deactivate = (
        [] if inward else visibility(events, index, "EVENT_ACTOR_DEACTIVATE", refresh=False)
    )
    phase = f"{counter}.to_i16()"
    if inward:
        phase = f"({steps}i16 - {phase})"
    # Alternate the rendered position each frame. Keep the hitbox, camera
    # focus and script-visible world position fixed while the effect plays.
    return [
        *activate,
        f"g.split_target = {slot(index)}",
        f"for {counter} in 0..{steps} {{",
        f"    g.split_x = ({phase} * {travel // steps}) >> 4",
        "    game.idle(mut g)",
        "    g.split_x = -g.split_x",
        "    game.idle(mut g)",
        "}",
        "g.split_x = 0",
        *deactivate,
    ]


def event(events, cmd, args):
    index = events.actor_index(args.get("actorId"))
    actor = slot(index)
    if cmd == "EVENT_ACTOR_EFFECTS":
        return effect(events, index, args)
    if cmd == "EVENT_ACTOR_SET_COLLISION_BOX":
        return boxes.change(events, index, args)
    if cmd in (
        "EVENT_ACTOR_HIDE",
        "EVENT_ACTOR_SHOW",
        "EVENT_ACTOR_ACTIVATE",
        "EVENT_ACTOR_DEACTIVATE",
    ):
        return visibility(events, index, cmd)
    if cmd == "EVENT_ACTOR_SET_DIRECTION":
        value = args.get("direction", "down")
        if isinstance(value, str) or (isinstance(value, dict) and value.get("type") == "direction"):
            pose = direction(value)
        else:
            pose = f"game.native_direction({events.expr(value)})"
        return [f"{facing(index)} = {pose}", "game.idle(mut g)"]
    if cmd == "EVENT_ACTOR_GET_DIRECTION":
        var = events.variable(args.get("direction"))
        return [f"{var} = game.script_direction({facing(index)})"]
    units = args.get("units", "tiles")
    if cmd == "EVENT_ACTOR_GET_POSITION":
        return [
            f"{events.variable(args.get('vector' + k.upper()))} = {coordinate(events, index, k, units)}"
            for k in ("x", "y")
        ]
    if cmd in ("EVENT_ACTOR_COLLISIONS_ENABLE", "EVENT_ACTOR_COLLISIONS_DISABLE"):
        return [f"g.solid[{actor}] = {str(cmd.endswith('ENABLE')).lower()}"]
    if cmd in ("EVENT_ACTOR_START_UPDATE", "EVENT_ACTOR_STOP_UPDATE"):
        if index is None:
            raise CompileError("only NPCs have an actor update script")
        return [f"g.updating[{index}] = {str(cmd == 'EVENT_ACTOR_START_UPDATE').lower()}"]
    if cmd == "EVENT_ACTOR_SET_MOVEMENT_SPEED":
        velocity = speed(args.get("speed", 1))
        events.project.travel = True
        events.movers.add(index)
        target = "g.player_speed" if index is None else f"g.speeds[{actor}]"
        return [f"{target} = {velocity}"]
    if cmd == "EVENT_ACTOR_PUSH" and index is None:
        raise CompileError("push requires a non-player actor")
    if units not in ("pixels", "tiles"):
        raise CompileError(f"unknown actor coordinate units {units!r}")
    anchored = cmd in ("EVENT_ACTOR_SET_POSITION", "EVENT_ACTOR_SET_POSITION_RELATIVE")
    if cmd == "EVENT_ACTOR_SET_POSITION" and index is None and units == "tiles":
        # Ordinary player teleports need no scripted motion runtime.
        x, y = (events.expr(args.get(k, 0)) for k in ("x", "y"))
        return [
            f"let new_x_{events.count} = game.tile({x})",
            f"g.y = game.tile({y})",
            f"g.x = new_x_{events.count}",
            "game.place(mut g)",
        ]
    order = args.get("moveType", "horizontal")
    if order not in ORDERS:
        raise CompileError(f"unsupported move type {order!r}")
    mask = int(units == "pixels") | (2 if cmd.endswith("_RELATIVE") else 0)
    if not anchored:
        checks = choices(args, "collideWith", ("walls", "actors"), ["walls"])
        locked = choices(args, "lockDirection", ("x", "y"), [])
        mask |= (4 if "walls" in checks else 0) | (8 if "actors" in checks else 0)
        mask |= (16 if "x" in locked else 0) | (32 if "y" in locked else 0)
    if index is not None and events.scene["actors"][index].get("isPinned"):
        mask |= 64
    if cmd == "EVENT_ACTOR_PUSH":
        action = f"game.push_actor(mut g, {actor}, {100 if args.get('continue') else 2})"
    else:
        x, y = (events.expr(args.get(k, 0)) for k in ("x", "y"))
        path = 3 if anchored else ORDERS.index(order)
        action = f"game.travel(mut g, {actor}, {x}, {y}, {path}, {mask})"
    events.project.travel = True
    events.movers.add(index)
    if index is not None and not anchored:
        events.walkers.add(index)
        events.animations.select(index, "")
    return [action]


def module(project):
    continuous = bool(project.modes.intersection(CONTROLLERS))
    grid = bool(project.modes.intersection(("TOPDOWN", "LOGO")))
    source = (PACKAGE / "template/travel.blood").read_text()
    for axis in ("x", "y"):
        body = []
        if continuous:
            body.append(f"if g.engine >= ADVENTURE {{ return g.f{axis} >> 4 }}")
        body.append(f"(g.{axis}.to_i16() << 3) + g.offset_{axis}.to_i16()" if grid else "0")
        source = source.replace(f"// HERO_{axis.upper()}", "\n    ".join(body))
        clip = ""
        if project.hitboxes:
            side, vertical = ("y", "false") if axis == "x" else ("x", "true")
            clip = f"""if g.boxed {{
                let stop = box_step(mut g, actor, {vertical}, {axis} << 4, n{axis} << 4, {side} << 4, walls, others, true) >> 4
                if stop != n{axis} {{ n{axis} = stop; t{axis} = stop }}
            }}"""
        source = source.replace(f"// BOX_TRAVEL_{axis.upper()}", clip)
    source = source.replace("GRID_TEST ", "!g.boxed && " if project.hitboxes else "")
    reset = []
    if project.run_animation:
        reset.append("g.running = false")
    if pushes(project):
        reset += ["g.pushing = false", "g.push_timer = 0"]
    if continuous:
        reset += ["g.dashing = false", "g.vx = 0", "g.vy = 0"]
    grid_view = ""
    if grid:
        grid_view = (PACKAGE / "template/travel_grid.blood").read_text().strip()
        if project.camera_controls:
            grid_view = """g.offset_x = x.to_u8() & 7
    g.offset_y = y.to_u8() & 7
    follow_view(mut g, x, y, teleport)
    grid_view(mut g, x.to_u16(), y.to_u16(), !teleport)"""
    source = (
        source.replace("// CLEAR_MOVEMENT", "\n        ".join(reset))
        .replace("// END_MOVEMENT", "if actor == 0 { g.moving = false }" if continuous else "")
        .replace(
            "// CONTINUOUS_VIEW",
            (PACKAGE / "template/travel_motion.blood").read_text().strip() if continuous else "",
        )
        .replace("// GRID_VIEW", grid_view)
    )
    return camera.movement(project, source)
