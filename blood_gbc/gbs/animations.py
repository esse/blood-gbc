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
    "EVENT_ACTOR_SET_SPRITE",
    "EVENT_PLAYER_SET_SPRITE",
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
    if n := project.sprite_slots:
        yield ("sprite_sheets", f"[u8; {n}]", f"[0; {n}]")
    if project.sprite_visibility:
        yield ("sprites_hidden", "bool", "false")
    if project.sprite_split:
        yield ("split_target", "u8", 0)
        yield ("split_x", "i16", 0)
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
        self.sheets = {}
        self.split = set()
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
                state_index(self.states(None), self.player["spriteSheetId"], name)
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
        return self.sheet_states(self.item(index).get("spriteSheetId"))

    def sheet_states(self, key):
        if not key:
            return []
        return objects(self.project.asset("sprite", key).get("states", []), "sprite states")

    def select(self, index, name):
        # A state can belong to a sheet referenced later in a different
        # script. Give it a local ID and resolve its frames after expansion.
        names = self.used.setdefault(index, [""])
        name = name or ""
        if not isinstance(name, str):
            raise CompileError("expected an animation state name or ID")
        if name not in names:
            if len(names) >= 256:
                raise CompileError("animation state index exceeds 255")
            names.append(name)
        self.project.animation_slots = max(self.project.animation_slots, slot(index) + 1)
        return names.index(name)

    def layout(self):
        return [
            {
                "slot": slot(index),
                "states": self.used[index],
                "sheets": self.sheets.get(index, [self.item(index).get("spriteSheetId")]),
            }
            for index in sorted(self.used, key=slot)
        ]

    def variants(self, index):
        """Resolve scene-local state IDs separately for each reachable sheet."""
        base = self.item(index).get("spriteSheetId")
        keys = self.sheets.get(index, [base])
        states = [self.sheet_states(key) or [{}] for key in keys]
        for state, name in enumerate(self.used[index]):
            canonical = ""
            if name:
                match = next(
                    (s for group in states for s in group if name in (s.get("name"), s.get("id"))),
                    None,
                )
                if match is None:
                    raise CompileError(f"sprite {base!r} has no state {name!r}")
                canonical = match.get("name") or name
            for sheet, (key, group) in enumerate(zip(keys, states, strict=True)):
                # The default pose fills missing named states on this sheet.
                pose = next(
                    (
                        i
                        for i, s in enumerate(group)
                        if name and (name == s.get("id") or canonical == s.get("name"))
                    ),
                    0,
                )
                yield sheet, key, state, pose, group[pose]

    def event(self, index, cmd, args, expr):
        ref = f"g.animations[{slot(index)}]"
        state = self.select(
            index, args.get("spriteStateId") if cmd == "EVENT_ACTOR_SET_STATE" else ""
        )
        if cmd in ("EVENT_ACTOR_SET_SPRITE", "EVENT_PLAYER_SET_SPRITE"):
            key = args.get("spriteSheetId")
            self.project.asset("sprite", key)
            sheets = self.sheets.setdefault(index, [self.item(index).get("spriteSheetId")])
            if key not in sheets:
                if len(sheets) >= 256:
                    raise CompileError("an actor can use up to 256 sprite sheets")
                sheets.append(key)
            self.project.sprite_slots = max(self.project.sprite_slots, slot(index) + 1)
            return [
                f"g.sprite_sheets[{slot(index)}] = {sheets.index(key)}",
                f"{ref}.state = 0",
                f"{ref}.pose = 255",
                f"{ref}.frame = 0",
                f"{ref}.delay = 0",
            ]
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
            if index in self.sheets:
                yield f"g.sprite_sheets[{slot(index)}] = 0"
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
