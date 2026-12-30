"""Generate scene-local projectile art, hit scripts and collision group handling."""

from __future__ import annotations

import math
from dataclasses import dataclass

from .. import CompileError
from ..art import byte_literal
from ..driver import PACKAGE
from . import boxes
from .actors import facing, position
from .animations import slot
from .engines import dash_modes, wall_group
from .project import direction, number
from .source import function, indent

GROUPS = ("1", "2", "3")
TARGETS = (*GROUPS, "player")
LIMIT = 5
COMMANDS = {"EVENT_LAUNCH_PROJECTILE", "EVENT_LAUNCH_PROJECTILE_SLOT", "EVENT_LOAD_PROJECTILE_SLOT"}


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
        .replace("SHOT_LIMIT", str(LIMIT))
        .replace("SINE_DATA", byte_literal(sine))
        .replace("ATAN_DATA", byte_literal(angles))
    )


def fields(project, count):
    if project.contacts:
        yield ("contact", f"[bool; {count}]", f"[false; {count}]")
    if project.shots:
        empty = "Shot { x: 0, y: 0, vx: 0, vy: 0, kind: 0, dir: 0, age: 0, ticks: 0, touch: 0 }"
        yield ("shots", f"[Shot; {LIMIT}]", f"[{empty}; {LIMIT}]")

    if project.shot_slots:
        empty = "Projectile { kind: 0, life: 0, speed: 0, offset: 0 }"
        yield ("loadout", f"[Projectile; {LIMIT}]", f"[{empty}; {LIMIT}]")


def reset(project):
    if not project.shots:
        return ""
    clear = "g.shots[i].kind = 0"
    if project.shot_slots:
        clear += "; g.loadout[i].kind = 0"
    return f"for i in 0..{LIMIT} {{ {clear} }}"


def origin(events, args):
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
    return f"{x} + ({ox}i16), {y} - ({oy}i16), {angle}"


def definition(events, args):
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
    return index, max(1, round(60 * lifetime)), round(speed * 16), offset


def command(events, cmd, args):
    events.project.shots = True
    if cmd == "EVENT_LAUNCH_PROJECTILE":
        source = origin(events, args)
        kind, life, speed, offset = definition(events, args)
        return [f"game.launch(mut g, {kind}, {life}, {source}, {speed}, {offset})"]

    events.project.shot_slots = True
    index = number(args.get("slot", 0), "projectile slot", LIMIT - 1)
    if cmd == "EVENT_LOAD_PROJECTILE_SLOT":
        kind, life, speed, offset = definition(events, args)
        events.loaded_slots.add(index)
        return [
            f"g.loadout[{index}] = game.Projectile {{ kind: {kind}, life: {life}, speed: {speed}, offset: {offset} }}"
        ]

    source = origin(events, args)
    events.fired_slots.add(index)
    # Copy the selected parameters once. Replacing a definition later does
    # not change the sprite, lifetime, speed or hit scripts of a live shot.
    ammo = f"ammo_{events.count}"
    return [
        f"let {ammo} = g.loadout[{index}]",
        f"if {ammo}.kind != 0 {{",
        f"    game.launch(mut g, {ammo}.kind, {ammo}.life, {source}, {ammo}.speed, {ammo}.offset)",
        "}",
    ]


def overlap(x, y, target, scene, shape):
    tx, ty = position(scene, target)
    left, top, width, height = shape
    active = "g.player_visible" if target is None else f"g.visible[{target}]"
    return (
        f"{active} && g.solid[{slot(target)}] && "
        f"{x} > {tx} - ({left + width}i16) && {x} < {tx} + ({16 - left}i16) && "
        f"{y} > {ty} - ({top + height}i16) && {y} < {ty} + ({8 - top}i16)"
    )


class Collisions:
    def __init__(self, room):
        self.room = room
        self.targets = []
        self.contacts = {}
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
                self.contacts[index] = code
        return True

    def contact(self, index):
        if index not in self.contacts:
            return
        room = self.room
        room.project.contacts = True
        room.bodies["setup"].append(f"g.contact[{index}] = false")
        px, py = position(room.scene, None)
        if room.boxed:
            tx, ty = position(room.scene, index)
            test = (
                f"g.visible[{index}] && g.solid[{index + 1}] && "
                f"game.body_contact(g.boxes[0], {px}, {py}, g.boxes[{index + 1}], {tx}, {ty})"
            )
        else:
            test = overlap(px, py, index, room.scene, boxes.FEET)
        if room.scene["mode"] in dash_modes(room.project):
            test = "g.dash_mask & 4 != 0 && " + test
        room.bodies["scene_update"].extend(
            [
                f"if g.player_visible && g.solid[0] && {test} {{",
                f"    if !g.contact[{index}] {{",
                f"        g.contact[{index}] = true",
                *indent(indent(self.contacts[index])),
                "    }",
                "} else {",
                f"    g.contact[{index}] = false",
                "}",
            ]
        )

    def hits(self, profile):
        scene = self.room.scene
        body = ["let x = g.shots[i].x >> 4", "let y = g.shots[i].y >> 4"]
        shape = boxes.sprite(self.room.project, profile.sprite, boxes.SHOT)
        targets = self.targets.copy()
        if scene["mode"] != "LOGO":
            targets.append(("player", None, self.player))
        for group, index, scripts in targets:
            if group not in profile.mask:
                continue
            code = scripts[profile.group]
            token = index + 1 if index is not None else 255
            if self.room.boxed:
                tx, ty = position(scene, index)
                active = "g.player_visible" if index is None else f"g.visible[{index}]"
                test = boxes.intersects(index, tx, ty, "x", "y", shape)
                hit = f"{active} && g.solid[{slot(index)}] && {test}"
            else:
                hit = overlap("x", "y", index, scene, shape)
            body.append(f"if {hit} {{")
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
        for i in sorted(room.events.fired_slots - room.events.loaded_slots):
            room.warn(f"projectile slot {i} has no load event in this scene")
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
