"""Generate scene-local projectile art, hit scripts and collision group handling."""

from __future__ import annotations

import math
from dataclasses import dataclass

from .. import CompileError
from ..art import byte_literal
from ..driver import PACKAGE
from .engines import CONTROLLERS, dash_modes, wall_group
from .project import direction, number
from .source import function, indent

GROUPS = ("1", "2", "3")
TARGETS = (*GROUPS, "player")
LIMIT = 4


@dataclass(frozen=True)
class Model:
    sprite: str
    state: str
    animation: int
    loop: bool
    destroy: bool
    group: str
    mask: frozenset


def module():
    sine = bytes(64 + round(64 * math.sin(i * math.tau / 256)) for i in range(256))
    angles = bytes(round(math.atan(i / 64) * 256 / math.tau) for i in range(65))
    return (
        (PACKAGE / "template/projectiles.blood")
        .read_text()
        .replace("SINE_DATA", byte_literal(sine))
        .replace("ATAN_DATA", byte_literal(angles))
    )


def fields(project, count):
    if project.contacts:
        yield ("contact", f"[bool; {count}]", f"[false; {count}]")
    if project.shots:
        empty = "Shot { x: 0, y: 0, vx: 0, vy: 0, kind: 0, dir: 0, age: 0, ticks: 0, touch: 0 }"
        yield ("shots", f"[Shot; {LIMIT}]", f"[{empty}; {LIMIT}]")


def position(scene, index):
    if index is None:
        if scene["mode"] in CONTROLLERS:
            return "(g.fx >> 4)", "(g.fy >> 4)"
        return "(g.x.to_i16() << 3)", "(g.y.to_i16() << 3)"
    return f"(g.actor_x[{index}].to_i16() << 3)", f"(g.actor_y[{index}].to_i16() << 3)"


def facing(index):
    return "g.facing" if index is None else f"g.actor_dir[{index}]"


def launch(events, args):
    source = events.actor_index(args.get("actorId"))
    x, y = position(events.scene, source)
    ox = number(args.get("x", 0), "projectile X offset", 256, -256)
    oy = number(args.get("y", 0), "projectile Y offset", 256, -256)
    kind = args.get("directionType", "direction")
    if kind == "direction":
        angle = (64, 192, 0, 128)[direction(args.get("direction", "right"))]
    elif kind == "actor":
        other = events.actor_index(args["otherActorId"]) if "otherActorId" in args else source
        angle = f"game.heading({facing(other)})"
    elif kind == "target":
        target = events.actor_index(args.get("targetActorId"))
        if source == target:
            angle = f"game.heading({facing(source)})"
        else:
            tx, ty = position(events.scene, target)
            angle = f"game.aim_shot({tx} - {x}, {ty} - {y})"
    elif kind == "angle":
        angle = number(args.get("angle", 0), "projectile angle", 256) % 256
    elif kind == "anglevar":
        angle = events.variable(args.get("angleVariable")) + ".to_u8()"
    else:
        raise CompileError(f"unknown projectile direction {kind!r}")
    key = args.get("spriteSheetId")
    events.project.asset("sprite", key)
    state = args.get("spriteStateId") or ""
    if not isinstance(state, str):
        raise CompileError("expected a projectile sprite state ID")
    group = str(args.get("collisionGroup", "3"))
    mask = args.get("collisionMask", ["1"])
    if group not in GROUPS or not isinstance(mask, list) or any(t not in TARGETS for t in mask):
        raise CompileError("invalid projectile collision group or mask")
    offset = number(args.get("initialOffset", 0), "projectile initial offset", 256)
    speed, lifetime = args.get("speed", 2), args.get("lifeTime", 1)
    if type(speed) not in (int, float) or not 0 <= speed <= 8:
        raise CompileError("projectile speed must be within 0..8 pixels per tick")
    if type(lifetime) not in (int, float) or not 0 <= lifetime <= 4:
        raise CompileError("projectile lifetime must be within 0..4 seconds")
    profile = Model(
        key,
        state,
        number(args.get("animSpeed", 15), "projectile animation speed"),
        bool(args.get("loopAnim", True)),
        bool(args.get("destroyOnHit", True)),
        group,
        frozenset(mask),
    )
    index = events.shots.setdefault(profile, len(events.shots) + 1)
    if index > 255:
        raise CompileError("too many projectile types in one scene")
    events.project.shots = True
    return [
        f"game.launch(mut g, {index}, {max(1, round(60 * lifetime))}, {x} + ({ox}i16), {y} - ({oy}i16), {angle}, {round(speed * 16)}, {offset})"
    ]


def overlap(x, y, target, scene, width, height):
    tx, ty = position(scene, target)
    active = "g.player_visible" if target is None else f"g.visible[{target}]"
    return (
        f"{active} && {x} > {tx} - {width} && {x} < {tx} + {width} && "
        f"{y} > {ty} - {height} && {y} < {ty} + {height}"
    )


class Collisions:
    def __init__(self, room):
        self.room = room
        self.targets = []
        self.player = {}

    def scripts(self, obj, prefix):
        return {key: self.room.events.script(obj, f"{prefix}{key}Script") for key in GROUPS}

    def prepare(self):
        room = self.room
        self.player = self.scripts(room.scene, "playerHit")
        if room.scene["mode"] != "SHMUP" or not (group := wall_group(room.project)):
            return
        if hit := self.player[group]:
            room.bodies["setup"].append("g.wall_delay = 0")
            room.bodies["scene_update"].extend(
                [
                    "if g.wall_delay != 0 { g.wall_delay -= 1 }",
                    "if g.hit_wall && g.wall_delay == 0 {",
                    "    g.wall_delay = 20",
                    *indent(hit),
                    "}",
                ]
            )

    def actor(self, actor, index):
        room = self.room
        group = actor.get("collisionGroup")
        if group in (None, "", "none"):
            if any(actor.get(f"hit{i}Script") for i in GROUPS):
                room.warn(f"actor {index} needs a collision group for its hit scripts")
            return False
        if group not in TARGETS or index >= 254:
            raise CompileError(f"invalid collision group or index for actor {index}")
        scripts = self.scripts(actor, "hit")
        self.targets.append((group, index, scripts))
        if room.scene["mode"] != "LOGO":
            code = room.events.script(actor) + self.player.get(group, [])
            if code:
                room.project.contacts = True
                room.bodies["setup"].append(f"g.contact[{index}] = false")
                px, py = position(room.scene, None)
                test = overlap(px, py, index, room.scene, 16, 8)
                if room.scene["mode"] in dash_modes(room.project):
                    test = "g.dash_mask & 4 != 0 && " + test
                room.bodies["scene_update"].extend(
                    [
                        f"if g.player_visible && {test} {{",
                        f"    if !g.contact[{index}] {{",
                        f"        g.contact[{index}] = true",
                        *indent(indent(code)),
                        "    }",
                        "} else {",
                        f"    g.contact[{index}] = false",
                        "}",
                    ]
                )
        return True

    def hits(self, profile):
        scene = self.room.scene
        body = ["let x = g.shots[i].x >> 4", "let y = g.shots[i].y >> 4"]
        targets = self.targets.copy()
        if scene["mode"] != "LOGO":
            targets.append(("player", None, self.player))
        for group, index, scripts in targets:
            if group not in profile.mask:
                continue
            code = scripts[profile.group]
            token = index + 1 if index is not None else 255
            body.append(f"if {overlap('x', 'y', index, scene, 12, 8)} {{")
            if profile.destroy:
                body.append("    g.shots[i].kind = 0")
            else:
                body.extend(
                    [
                        f"    if g.shots[i].touch == {token} {{ return }}",
                        f"    g.shots[i].touch = {token}",
                    ]
                )
            body.extend([*indent(code), "    return", "}"])
        if len(body) == 2:
            return []
        return [*body, "g.shots[i].touch = 0"]

    def emit(self):
        room = self.room
        if not room.events.shots:
            return
        draw = [
            "let kind = shot.kind",
            "let x = (shot.x >> 4) - cx.to_i16()",
            "let y = (shot.y >> 4) - cy.to_i16() - 8",
            "if x < -24 || x >= 168 || y < -24 || y >= 152 { return first }",
        ]
        hits_by_kind = []
        slots = room.slots
        maximum = 0
        for model, kind in room.events.shots.items():
            frames = room.graphics.frames(model.sprite, state_id=model.state)
            params = {"animate": True, "animSpeed": model.animation, "loopAnim": model.loop}
            room.slots = slots
            fn = room.sprite(params, frames, f"shot_{kind}")
            maximum = max(maximum, room.slots - slots)
            if fn:
                draw.append(
                    f"if kind == {kind} {{ return {fn}(first, x.to_u8(), y.to_u8(), shot.dir, shot.age) }}"
                )
            hits = self.hits(model)
            if hits:
                name = f"hit_{kind}"
                room.functions.append(function(name, "mut g: game.World, i: u64", hits))
                hits_by_kind.append((kind, name))
        room.slots = slots + maximum * LIMIT
        # A constant slot number keeps empty slots down to a single check.
        # Passing one live Shot by reference avoids repeated u64 indexing.
        for i in range(LIMIT):
            step = f"game.advance_shot(mut g.shots[{i}], g.width, g.height)"
            update = [f"if g.shots[{i}].kind != 0 {{"]
            if hits_by_kind:
                update.append(f"    let kind = {step}")
                for kind, name in hits_by_kind:
                    update.append(f"    if kind == {kind} {{ {name}(mut g, {i}) }}")
                update.append("    if g.next { return }")
            else:
                update.append(f"    let _ = {step}")
            room.bodies["scene_update"].extend([*update, "}"])
            room.bodies["scene_draw"].append(
                f"if g.shots[{i}].kind != 0 {{ first = draw_shot(mut g.shots[{i}], first, cx, cy) }}"
            )
        room.functions.append(
            function(
                "draw_shot",
                "mut shot: game.Shot, first: u8, cx: u16, cy: u16",
                [*draw, "first"],
                "u8",
            )
        )
