"""Resolve named sprite states and link only poses reachable in this room."""

from __future__ import annotations

from .. import CompileError
from . import states
from .engines import enabled
from .project import number, objects

COMMANDS = {
    "EVENT_ACTOR_SET_STATE",
    "EVENT_ACTOR_SET_FRAME",
    "EVENT_ACTOR_SET_ANIMATE",
    "EVENT_ACTOR_SET_ANIMATION_SPEED",
}

# The first matching locomotion override wins. Leaving it restores the
# state most recently requested by the actor's script.
OVERRIDES = {
    "ADVENTURE": [
        ("BLANK", "g.motion_state == 3"),
        ("KNOCKBACK", "g.motion_state == 2"),
        ("DASH", "g.dashing"),
        ("PUSH", "g.pushing"),
        ("RUN", "g.running && walking"),
    ],
    "PLATFORM": [
        ("BLANK", "g.motion_state == 7"),
        ("KNOCKBACK", "g.motion_state == 6"),
        ("DASH", "g.dashing"),
        ("LADDERS", "g.climbing"),
        ("FLOAT", "g.jump_type == 4"),
        ("WALL_SLIDE", "!g.grounded && g.wall != 0 && g.vy > 0"),
        ("JUMP", "!g.grounded && g.vy < 0"),
        ("FALL", "!g.grounded && g.vy >= 0"),
        ("RUN", "g.running && g.grounded && walking"),
    ],
}


def fields(project):
    n = project.animation_slots
    if n:
        empty = (
            "Animation { state: 0, shown: 0, pose: 255, frame: 0, delay: 0, "
            "speed: 0, playing: false, looping: false }"
        )
        yield ("animations", f"[Animation; {n}]", f"[{empty}; {n}]")
    if project.run_animation:
        yield ("running", "bool", "false")


def state_index(states, key, name):
    if not name:
        return 0
    for field in ("name", "id"):
        for i, state in enumerate(states):
            if state.get(field) == name:
                return i
    raise CompileError(f"sprite {key!r} has no state {name!r}")


def slot(index):
    return 0 if index is None else index + 1


def player_pose(mode, state):
    kind = state.get("animationType")
    if mode == "PLATFORM" and kind == "platform_player":
        return (
            "if g.climbing { 6u8 } else if !g.grounded { (g.facing & 1) + 2 } "
            "else if walking { (g.facing & 1) + 4 } else { g.facing & 1 }"
        )
    if mode == "NATIVE" and kind == "cursor":
        return "if (g.native_data[29] & 2) != 0 { 1u8 } else { 0u8 }"
    if mode == "POINTNCLICK" and kind == "cursor":
        return "if hover(mut g, g.x, g.y) { 1u8 } else { 0u8 }"
    return "if walking { g.facing + 4 } else { g.facing }"


class Animations:
    def __init__(self, project, scene):
        self.project = project
        self.scene = scene
        settings = project.settings
        mode = scene["mode"]
        defaults = settings.get("defaultPlayerSprites", {})
        self.player = {
            "spriteSheetId": scene.get("playerSpriteSheetId")
            or defaults.get(scene.get("type", "TOPDOWN"))
            or defaults.get(mode)
            or settings.get("playerSpriteSheetId"),
            "paletteId": settings.get("playerPaletteId"),
            "animSpeed": settings.get("startAnimSpeed"),
            "animate": True,
        }
        self.used = {}
        self.overrides = []
        for i, actor in enumerate(scene["actors"]):
            if actor.get("animate") and actor.get("loopAnim") is False:
                self.select(i, "")
        for action, guard in OVERRIDES.get(mode, ()):
            key = f"{mode}_{action}_ANIM"
            name = project.engine_fields.get(key)
            if not name:
                continue
            if action == "WALL_SLIDE" and not (
                enabled(project, "FEAT_PLATFORM_WALL_JUMP", 0)
                and enabled(project, "plat_wall_slide", 0)
            ):
                continue
            if action not in ("FALL", "WALL_SLIDE") and not enabled(
                project,
                f"FEAT_{mode}_{action}",
                int(
                    action in ("KNOCKBACK", "BLANK")
                    or (mode == "PLATFORM" and action in ("JUMP", "RUN", "LADDERS"))
                ),
            ):
                continue
            try:
                state = self.select(None, name)
            except CompileError as exc:
                project.warn(f"{scene['label']}: {key}: {exc}")
                continue
            if action in ("BLANK", "KNOCKBACK"):
                states.activate(project, mode)
            self.overrides.append((guard, state))
            project.run_animation |= action == "RUN"

    def item(self, index):
        return self.player if index is None else self.scene["actors"][index]

    def states(self, index):
        key = self.item(index).get("spriteSheetId")
        if not key:
            return []
        return objects(self.project.asset("sprite", key).get("states", []), "sprite states")

    def select(self, index, name):
        key = self.item(index).get("spriteSheetId")
        state = state_index(self.states(index), key, name)
        if state > 255:
            raise CompileError("animation state index exceeds 255")
        self.used.setdefault(index, {0}).add(state)
        self.project.animation_slots = max(self.project.animation_slots, slot(index) + 1)
        return state

    def event(self, index, cmd, args, expr):
        ref = f"g.animations[{slot(index)}]"
        state = self.select(
            index, args.get("spriteStateId") if cmd == "EVENT_ACTOR_SET_STATE" else ""
        )
        if cmd == "EVENT_ACTOR_SET_STATE":
            loop = str(bool(args.get("loopAnim", True))).lower()
            body = [f"{ref}.state = {state}", f"{ref}.looping = {loop}", f"{ref}.frame = 0"]
        elif cmd == "EVENT_ACTOR_SET_FRAME":
            body = [f"{ref}.frame = ({expr(args.get('frame', 0))}).to_u8()", f"{ref}.pose = 255"]
        elif cmd == "EVENT_ACTOR_SET_ANIMATION_SPEED":
            speed = number(args.get("speed", 3), "animation speed")
            body = [f"{ref}.speed = {speed}"]
        else:
            body = [f"{ref}.playing = {str(bool(args.get('animate', True))).lower()}"]
        return [*body, f"{ref}.delay = 0"]

    def setup(self):
        for index in self.used:
            item = self.item(index)
            speed = item.get("animSpeed")
            speed = 7 if speed is None else number(speed, "animation speed")
            frame = number(item.get("frame", 0), "sprite frame")
            playing = str(bool(item.get("animate"))).lower()
            loop = str(bool(item.get("loopAnim", True))).lower()
            yield (
                f"g.animations[{slot(index)}] = game.Animation {{ state: 0, shown: 0, pose: 255, "
                f"frame: {frame}, delay: 0, speed: {speed}, playing: {playing}, looping: {loop} }}"
            )
