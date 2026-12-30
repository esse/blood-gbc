"""Emit an editable Blood program. No source event names or code are evaluated."""

from __future__ import annotations

from .. import CompileError
from ..art import byte_literal
from ..driver import PACKAGE
from . import (
    actors,
    animations,
    boxes,
    camera,
    checkpoints,
    engines,
    expressions,
    fades,
    history,
    shots,
    states,
    timers,
)
from .events import Events
from .graphics import Graphics
from .project import direction, number
from .source import function, indent

# name, parameter list, return type
DISPATCH = [
    ("setup", "mut g: World", ""),
    ("start", "mut g: World", ""),
    ("scene_draw", "mut g: World, cx: u16, cy: u16, x: u8, y: u8, walking: bool", ""),
    ("paint", "x: u8, y: u8, w: u8, h: u8", ""),
    ("collision", "x: u8, y: u8", "u8"),
    ("occupied", "mut g: World, x: u8, y: u8", "bool"),
    ("interact", "mut g: World, x: u8, y: u8", ""),
    ("triggers", "mut g: World, old_x: u8, old_y: u8", ""),
    ("scroll_events", "mut g: World, old_x: u16, old_y: u16", ""),
    ("scene_update", "mut g: World", ""),
]


def dispatch(count):
    lines = []
    for name, params, result in DISPATCH:
        args = ", ".join(item.split(":")[0] for item in params.split(", "))
        selector = "g.scene"
        if not params.startswith("mut g"):
            selector = "scene"
            params = "scene: u8, " + params
        body = []
        for i in range(count):
            call = f"game.room{i}.{name}({args})"
            if i + 1 == count:
                body.append(call)
            elif result:
                body.append(f"if {selector} == {i} {{ return {call} }}")
            else:
                body.append(f"if {selector} == {i} {{ {call}; return }}")
        lines.append(function(name, params, body, result))
    return "\n\n".join(lines)


def main_module(project, rooms):
    settings = project.settings
    start = project.scene_index(settings.get("startSceneId") or project.scenes[0]["id"])
    x, y = number(settings.get("startX", 9), "startX"), number(settings.get("startY", 9), "startY")
    facing = direction(settings.get("startDirection", "down"))
    speed = settings.get("startMoveSpeed", 1)
    if "TOPDOWN" not in project.modes or project.travel:
        speed = 1  # The controller or scripted travel supplies fixed-point speed.
    elif speed not in (1, 2, 4, 8):
        project.warn("Player speed rounded to a whole-pixel step of 1, 2, 4 or 8")
        speed = min((1, 2, 4, 8), key=lambda s: abs(s - float(speed)))
    count = max(1, max(len(scene["actors"]) for scene in project.scenes))
    variables = max(1, len(project.variables))
    if (
        len(project.variables)
        + project.script_words
        + sum(a["length"] for a in project.arrays.values())
        > 512
    ):
        raise CompileError(
            "event variables, arguments and array elements exceed the 512-word WRAM budget"
        )
    fields = [
        ("scene", "u8", start),
        ("x", "u8", x),
        ("y", "u8", y),
        ("facing", "u8", facing),
        ("next", "bool", "true"),
        ("tick", "u8", 0),
        ("player_visible", "bool", "true"),
        ("width", "u8", 20),
        ("height", "u8", 18),
        ("camera_x", "u8", 0),
        ("camera_y", "u8", 0),
        ("actor_x", f"[i16; {count}]", f"[0; {count}]"),
        ("actor_y", f"[i16; {count}]", f"[0; {count}]"),
        ("actor_dir", f"[u8; {count}]", f"[0; {count}]"),
        ("visible", f"[bool; {count}]", f"[false; {count}]"),
        ("vars", f"[i16; {variables}]", f"[0; {variables}]"),
    ]
    if project.native:
        n = project.native.words
        fields.extend([("native_data", f"[i16; {n}]", f"[0; {n}]"), ("native_actors", "u8", 0)])
    fields.extend(engines.fields(project))
    fields.extend(states.fields(project))
    fields.extend(timers.fields(project))
    fields.extend(history.fields(project))
    fields.extend(fades.fields(project))
    fields.extend(camera.fields(project, project.modes.intersection(engines.CONTROLLERS)))
    fields.extend(animations.fields(project))
    fields.extend(actors.fields(project, count))
    fields.extend(boxes.fields(project, count))
    fields.extend((f"bound_{edge}", "u8", 0) for edge in camera.EDGES)
    if project.parallax:
        fields.extend((f"layer_{key}", "u8", 0) for key in ("x0", "x1", "x2", "y"))
    if n := project.script_words:
        fields.append(("arguments", f"[i16; {n}]", f"[0; {n}]"))
    fields.extend(shots.fields(project, count))
    for array in project.arrays.values():
        length = array["length"]
        fields.append((array["field"], f"[i16; {length}]", f"[0; {length}]"))
    music = ""
    handlers = history.helpers(project, project.modes.intersection(engines.CONTROLLERS))
    if project.script_math:
        handlers += "\n\n" + expressions.helpers()
    if project.reset_variables:
        # Keep script arguments and entity-local variables alive.
        resets = [f"g.vars[{i}] = 0" for key, i in project.variables.items() if ":" not in key]
        for key, item in project.arrays.items():
            if ":" not in key:
                resets.append(f"for i in 0..{item['length']} {{ g.{item['field']}[i] = 0 }}")
        handlers += "\n\n" + function("reset_variables", "mut g: World", resets, public=True)
    reset_input = ""
    inputs = ""
    if project.input_events:
        fields.extend([("button_script", "[u8; 8]", "[0; 8]"), ("override_keys", "u8", 0)])
        reset_input = (
            "g.override_keys = 0\n                for i in 0..8 { g.button_script[i] = 0 }"
        )
        body = []
        for i, (indexes, target) in enumerate(project.inputs, start=1):
            test = " || ".join(
                f"(pressed & {1 << key} != 0 && g.button_script[{key}] == {i})" for key in indexes
            )
            body.extend([f"if {test} {{", f"    {target}(mut g)", "    if g.next { return }", "}"])
        handlers += "\n\n" + function("input_update", "mut g: World, pressed: u8", body)
        inputs = """let allowed = g.override_keys ^ 255
                if pressed != 0 { input_update(mut g, pressed) }
                if g.next { continue }
                keys &= allowed
                pressed &= allowed"""
    if project.routines:
        fields.append(("routines", "[u8; 4]", "[0; 4]"))
        body = ["let pending = gbc.Console.music_cues()"]
        for i, (slot, target) in enumerate(project.routines, start=1):
            body.extend(
                [
                    f"if pending & {1 << slot} != 0 && g.routines[{slot}] == {i} {{",
                    f"    {target}(mut g)",
                    "    if g.next { return }",
                    "}",
                ]
            )
        handlers += "\n\n" + function("music_update", "mut g: World", body)
        music = "music_update(mut g)\n                if g.next { continue }"
    checkpoint_source = None
    if project.rate_limits:
        fields.append(("frame_offset", "u16", 0))
    if project.saves:
        fields.append(("resume_record", "u16", 0))
        checkpoint_source = checkpoints.module(project, fields, rooms)
    declaration = "\n".join(
        [
            f"const STEP: u8 = {int(speed)}",
            f"const INTERACT: u8 = {engines.button(project, 'INPUT_TOPDOWN_INTERACT')}",
            "",
            "pub struct World {",
            *[f"    {field}: {kind}," for field, kind, _ in fields],
            "}",
        ]
    )
    initial = "\n".join(
        [
            "let g = World {",
            *[f"            {key}: {value}," for key, _, value in fields],
            "        }",
        ]
    )
    source = (PACKAGE / "template/overworld.blood").read_text()
    source = engines.configure(source, project)
    source = timers.configure(source, project)
    if project.saves:
        source = source.replace(
            "place(mut g)\n                start(mut g)",
            """if g.resume_record != 0 {
                    resume_game(mut g)
                } else {
                    place(mut g)
                    start(mut g)
                }""",
        )
    return (
        source.replace("// WORLD_DECLARATION", declaration)
        .replace("// WORLD_INITIALIZER", initial)
        .replace("// MUSIC_UPDATE", music)
        .replace(
            "// HIDE_SPRITES",
            "if g.sprites_hidden { gbc.Console.clear_sprites() }"
            if project.sprite_visibility
            else "",
        )
        .replace("// RESET_INPUT", reset_input)
        .replace("// RESET_STATES", states.reset(project))
        .replace("// RESET_CAMERA", camera.reset(project))
        .replace("// RESET_SHOTS", shots.reset(project))
        .replace("// INPUT_SCRIPTS", inputs)
        .replace("// SCENE_UPDATE", "if !g.next { scene_update(mut g) }" if project.updates else "")
        .replace("// SCENE_DISPATCH", dispatch(len(project.scenes)) + handlers),
        checkpoint_source,
    )


def intersects(trigger, width, height, x, y, *, point=False, screen=False):
    x0 = number(trigger.get("x", 0), "trigger x", width - 1)
    y0 = number(trigger.get("y", 0), "trigger y", height - 1)
    x1 = x0 + number(trigger.get("width", 1), "trigger width", width - x0, 1)
    y1 = y0 + number(trigger.get("height", 1), "trigger height", height - y0, 1)
    if screen:
        return f"({x} + 160 > {8 * x0} && {x} < {8 * x1} && {y} + 144 > {8 * y0} && {y} < {8 * y1})"
    right = x if point else f"{x} + 1"
    return f"({right} >= {x0} && {x} < {x1} && {y} >= {y0} && {y} < {y1})"


class Room:
    def __init__(self, project, index):
        self.project = project
        self.index = index
        self.scene = project.scenes[index]
        self.graphics = Graphics(project, self.scene)
        self.bg = self.graphics.bg
        self.bounds = camera.bounds(self.scene, self.bg.width, self.bg.height)
        self.layers = camera.layers(self.scene)
        self.events = Events(project, self.scene, self.graphics.ui)
        self.functions = []
        self.bodies = {name: [] for name, _, _ in DISPATCH}
        self.slots = 0
        self.drawers = {}
        self.hover = []
        self.collisions = shots.Collisions(self)
        self.boxed = False

    def warn(self, message):
        self.project.warn(f"{self.scene['label']}: {message}")

    def maps(self):
        # Split wide maps into horizontal bands. Each byte literal lives in the
        # switched bank of its leaf routine. The camera may span two bands.
        w, h = self.bg.width, self.bg.height
        rows = max(1, 2048 // w)
        paint, collision = self.bodies["paint"], self.bodies["collision"]
        extra = ", shift: u8" if self.layers else ""
        args = ", shift" if self.layers else ""
        dest = "y + shift" if self.layers else "y"
        if self.layers:
            paint = []
        for band, y in enumerate(range(0, h, rows)):
            end = min(y + rows, h)
            pairs = self.bg.pairs[2 * y * w : 2 * end * w]
            offset = f"(y - {y}).to_u16() * {w} + x.to_u16()"
            self.functions.append(
                function(
                    f"band_{band}",
                    "x: u8, y: u8, w: u8, h: u8" + extra,
                    [
                        f"let offset = {offset}",
                        f"gbc.Console.blit(x, {dest}, w, h, {w}, offset, {byte_literal(pairs)})",
                    ],
                )
            )
            if y == 0 and end == h:
                paint.append(f"band_0(x, y, w, h{args})")
            else:
                paint.extend(
                    [
                        f"if y < {end} && y + h > {y} {{",
                        f"    let first = if y > {y} {{ y }} else {{ {y}u8 }}",
                        f"    let last = if y + h < {end} {{ y + h }} else {{ {end}u8 }}",
                        f"    band_{band}(x, first, w, last - first{args})",
                        "}",
                    ]
                )
            cells = self.bg.collisions[y * w : end * w]
            if any(cells):
                self.functions.append(
                    function(
                        f"walls_{band}",
                        "x: u8, y: u8",
                        [
                            f"let offset = {offset}",
                            f"gbc.Console.lookup(offset, {byte_literal(cells)})",
                        ],
                        "u8",
                    )
                )
                collision.append(f"if y >= {y} && y < {end} {{ return walls_{band}(x, y) }}")
        collision.append("0")
        if self.layers:
            self.functions.append(
                function("paint_layer", "x: u8, y: u8, w: u8, h: u8" + extra, paint)
            )
            self.functions.extend(camera.renderer(self.layers, w, h))
            self.bodies["setup"].append("g.layer_y = 255")
            self.bodies["scene_draw"].append("layers(mut g, cx, cy)")
        elif self.project.parallax:
            self.bodies["setup"].append("gbc.Console.parallax(0, 0, 0, 0, 0)")

    def sprite(self, item, frames, name, player=False, dynamic=False):
        poses = tuple(frames if player else frames[:4])
        maximum = max(len(raw) // 4 for group in poses for raw in group)
        if not maximum:
            return None
        if maximum > 40:
            raise CompileError("a sprite frame exceeds the 40-part hardware limit")
        self.slots += maximum
        animate = player or bool(item.get("animate", False))
        speed = number(item.get("animSpeed") or 8, "animation speed", 255, 0)
        fixed = number(item.get("frame", 0), "sprite frame")
        loop = item.get("loopAnim", True)
        key = (poses, animate, speed, fixed, loop, dynamic)
        if key in self.drawers:
            return self.drawers[key]
        self.drawers[key] = name
        # The cursor counts only parts drawn on this frame. Off-camera actors
        # consume no OAM. Drop an entire sprite if the remaining slots run out.
        seen = {}
        choices = {}
        for direction_index, group in enumerate(poses):
            choices.setdefault(group, []).append(direction_index)
        body = []
        for group, indexes in choices.items():
            body.append("if " + " || ".join(f"pose == {i}" for i in indexes) + " {")
            if len(group) > 255:
                raise CompileError("an animation exceeds 255 frames")
            animated = len(group) > 1 and (animate or dynamic)
            if dynamic:
                variable = "frame" if animated else "_"
                body.append(
                    f"    let {variable} = game.animation_frame(mut anim, pose, state, {len(group)})"
                )
            elif animated:
                if loop:
                    body.append(f"    let frame = (tick / {max(1, speed)}) % {len(group)}")
                else:
                    body.append(f"    let frame = tick / {max(1, speed)}")
                    body.append(f"    if frame >= {len(group)} {{ frame = {len(group) - 1} }}")
            for index, parts in enumerate(group):
                if not parts or (not animated and index != fixed % len(group)):
                    continue
                if parts not in seen:
                    leaf = f"{name}_frame_{len(seen)}"
                    seen[parts] = leaf
                    self.functions.append(
                        function(
                            leaf,
                            "first: u8, x: u8, y: u8",
                            [f"gbc.Console.metasprite(first, x, y, {byte_literal(parts)})"],
                        )
                    )
                count = len(parts) // 4
                test = f"first <= {40 - count}"
                if animated:
                    test = f"frame == {index} && {test}"
                body.extend(
                    [
                        f"    if {test} {{",
                        f"        {seen[parts]}(first, x, y)",
                        f"        return first + {count}",
                        "    }",
                    ]
                )
            body.append("}")
        body.append("first")
        clock = "mut anim: game.Animation, state: u8" if dynamic else "tick: u8"
        self.functions.append(
            function(name, "first: u8, x: u8, y: u8, pose: u8, " + clock, body, "u8")
        )
        return name

    def draw_actor(self, name, i, pinned, dynamic):
        # Share camera culling and coordinate translation between actors
        # using the same poses. Large scenes stay within a single ROM bank.
        wrapper = name + ("_pinned" if pinned else "_world")
        if wrapper not in self.drawers:
            self.drawers[wrapper] = wrapper
            xy = "(ax - cx).to_u8(), (ay - cy).to_u8() - 8"
            draw = (
                f"{name}(mut g, first, {xy})"
                if dynamic
                else f"{name}(first, {xy}, g.actor_dir[i], g.tick)"
            )
            body = [
                "if !g.visible[i] { return first }",
                "let ax = g.actor_x[i].to_u16()",
                "let ay = g.actor_y[i].to_u16()",
                "if ax + 24 <= cx || ax >= cx + 168 || ay + 16 <= cy || ay >= cy + 160 { return first }",
                draw,
            ]
            self.functions.append(
                function(
                    wrapper, "mut g: game.World, i: u64, first: u8, cx: u16, cy: u16", body, "u8"
                )
            )
        camera = "0, 0" if pinned else "cx, cy"
        self.bodies["scene_draw"].append(f"first = {wrapper}(mut g, {i}, first, {camera})")

    def animated(self, index):
        """One state is visible at a time, so budget the largest pose across states."""
        plans = self.events.animations
        item = plans.item(index)
        player = index is None
        name = "player" if player else f"actor_{index}"
        ref = f"g.animations[{animations.slot(index)}]"
        body = [f"let state = {ref}.state"]
        x = "x"
        if index in plans.split:
            x = "render_x.to_u8()"
            body.extend(
                [
                    "let render_x = x.to_i16()",
                    f"if g.split_target == {animations.slot(index)} && g.split_x != 0 {{",
                    "    if render_x > 231 { render_x -= 256 }",
                    "    render_x += g.split_x",
                    "    if render_x <= -24 || render_x >= 168 { return first }",
                    "}",
                ]
            )
        if player:
            for guard, state in reversed(plans.overrides):
                body.append(f"if {guard} {{ state = {state} }}")
        base = maximum = self.slots
        for sheet, key, state, pose_id, definition in plans.variants(index):
            frames = self.graphics.frames(
                key, item.get("paletteId"), player=player, state_number=pose_id
            )
            self.slots = base
            walker = index in self.events.walkers
            prefix = f"{name}_sheet_{sheet}" if sheet else name
            draw = self.sprite(
                item, frames, f"{prefix}_state_{state}", player or walker, dynamic=True
            )
            maximum = max(maximum, self.slots)
            if draw:
                pose = (
                    animations.player_pose(self.scene["mode"], definition)
                    if player
                    else f"g.actor_dir[{index}]"
                )
                if walker:
                    pose = f"if g.walker == {index + 1} {{ {pose} + 4 }} else {{ {pose} }}"
                condition = f"state == {state}"
                if index in plans.sheets:
                    condition += f" && g.sprite_sheets[{animations.slot(index)}] == {sheet}"
                body.extend(
                    [
                        f"if {condition} {{",
                        f"    let pose = {pose}",
                        f"    return {draw}(first, {x}, y, pose, mut {ref}, state)",
                        "}",
                    ]
                )
        self.slots = maximum
        suffix = ", walking: bool" if player else ""
        self.functions.append(
            function(
                name, "mut g: game.World, first: u8, x: u8, y: u8" + suffix, [*body, "first"], "u8"
            )
        )
        return name

    def draw_sprites(self):
        # Scripts, including the children of input and collision events, must
        # be expanded before selecting the reachable sprite states.
        plans = self.events.animations
        setup = self.bodies["setup"]
        setup.extend(plans.setup())
        if self.events.movers:
            if not self.boxed:
                setup.append(f"g.actor_count = {len(self.scene['actors'])}")
            for i, obj in enumerate(self.scene["actors"]):
                if i in self.events.movers:
                    setup.append(f"g.speeds[{i + 1}] = {actors.speed(obj.get('moveSpeed', 1))}")
        draw = self.bodies["scene_draw"]
        draw.append("let first = 0u8")
        if self.scene["mode"] != "LOGO":
            visible = camera.visible(self.scene, self.events.camera_controls)
            if None in plans.used:
                self.animated(None)
                draw.append(f"if {visible} {{ first = player(mut g, first, x, y, walking) }}")
            else:
                item = plans.player
                frames = self.graphics.frames(item["spriteSheetId"], item["paletteId"], player=True)
                name = self.sprite(item, frames, "player", True)
                if name:
                    pose = animations.player_pose(
                        self.scene["mode"], (plans.states(None) or [{}])[0]
                    )
                    draw.extend(
                        [
                            f"if {visible} {{",
                            f"    let pose = {pose}",
                            f"    first = {name}(first, x, y, pose, g.tick)",
                            "}",
                        ]
                    )
        for i, obj in enumerate(self.scene["actors"]):
            if i in plans.used:
                name = self.animated(i)
            else:
                parts = self.graphics.frames(obj.get("spriteSheetId"), obj.get("paletteId"))
                name = self.sprite(obj, parts, f"actor_{i}")
            if name:
                self.draw_actor(name, i, obj.get("isPinned"), i in plans.used)

    def actors(self):
        plans = []
        setup = self.bodies["setup"]
        if self.project.modes != {"TOPDOWN"}:
            setup.append(f"g.engine = {engines.MODES.index(self.scene['mode'])}")
        setup += [f"g.width = {self.bg.width}", f"g.height = {self.bg.height}"]
        for edge, limit in zip(camera.EDGES, self.bounds, strict=True):
            setup.append(f"g.bound_{edge} = {limit}")
        if len(self.scene["actors"]) > 255:
            raise CompileError("a room cannot have more than 255 actors")
        if self.scene["mode"] in engines.CONTROLLERS:
            blockers = any(boxes.blocking(obj) for obj in self.scene["actors"])
            setup.append(f"g.has_actors = {str(blockers).lower()}")
        setup.append("g.solid[0] = true")
        for i, obj in enumerate(self.scene["actors"]):
            px, py = actors.initial(obj, "x"), actors.initial(obj, "y")
            if obj.get("persistent"):
                self.warn(f"actor {i} is reset on scene entry")
            x, y, facing = f"g.actor_x[{i}]", f"g.actor_y[{i}]", f"g.actor_dir[{i}]"
            visible = f"g.visible[{i}]"
            setup.extend(
                [
                    f"{x} = {px}",
                    f"{y} = {py}",
                    f"{facing} = {direction(obj.get('direction', 'down'))}",
                    f"{visible} = true",
                    f"g.solid[{i + 1}] = {str(not obj.get('isPinned')).lower()}",
                    f"g.updating[{i}] = true",
                ]
            )
            self.bodies["start"] += self.events.script(obj, "startScript")
            update = self.events.script(obj, "updateScript")
            talk = None
            if obj.get("isPinned"):
                if obj.get("script") or obj.get("collisionGroup"):
                    self.warn(f"pinned actor {i} has no collision or talk target")
            elif not self.collisions.actor(obj, i):
                talk = self.events.script(obj)
            plans.append((update, talk))
        return plans

    def actor_checks(self, plans):
        for i, (update, talk) in enumerate(plans):
            visible = f"g.visible[{i}]"
            if update:
                self.bodies["scene_update"].extend(
                    [f"if {visible} && g.updating[{i}] {{", *indent(update), "}"]
                )
            if talk is None:
                self.collisions.contact(i)
                continue
            x, y = actors.position(self.scene, i)
            px, py = "(x.to_i16() << 3)", "(y.to_i16() << 3)"
            if self.boxed:
                overlap = f"{visible} && game.body_contact(g.boxes[0], {px}, {py}, g.boxes[{i + 1}], {x}, {y})"
            else:
                overlap = (
                    f"{visible} && {py} + 8 > {y} && {py} < {y} + 8"
                    f" && {px} + 16 > {x} && {px} < {x} + 16"
                )
            self.bodies["occupied"].append(
                f"if g.solid[0] && g.solid[{i + 1}] && {overlap} {{ return true }}"
            )
            if talk:
                if self.scene["mode"] == "POINTNCLICK":
                    cx, cy = actors.position(self.scene, None)
                    if self.boxed:
                        hit = boxes.intersects(i, x, y, cx, cy, (0, 0, 1, 1))
                        overlap = f"{visible} && {hit}"
                    else:
                        overlap = (
                            f"{visible} && {cy} >= {y} - 8 && {cy} < {y} + 8"
                            f" && {cx} >= {x} && {cx} < {x} + 16"
                        )
                    self.hover.append(f"if {overlap} {{ return true }}")
                self.bodies["interact"].extend(
                    [f"if {overlap} {{", *indent(talk), "    return", "}"]
                )
        self.bodies["occupied"].append("false")

    def render(self):
        self.maps()
        if native := self.project.native:
            native.room(self)
        self.bodies["start"] += self.events.script(self.scene, "adapterInit")
        self.bodies["start"] += self.events.script(self.scene)
        self.collisions.prepare()
        plans = self.actors()
        adapter = self.events.script(self.scene, "adapterUpdate")
        triggers = [
            (
                trigger,
                self.events.script(trigger),
                self.events.script(trigger, "leaveScript")
                if self.scene["mode"] != "POINTNCLICK"
                else [],
            )
            for trigger in self.scene["triggers"]
        ]
        if native:
            native.actions(self, plans, triggers)
        boxes.prepare(self)
        self.actor_checks(plans)
        self.bodies["scene_update"] += adapter
        for trigger, enter, leave in triggers:
            screen = self.scene["mode"] == "SHMUP" and self.project.screen_triggers
            x, y = ("g.view_x", "g.view_y") if screen else ("g.x", "g.y")
            new = intersects(trigger, self.bg.width, self.bg.height, x, y, screen=screen)
            old = intersects(
                trigger, self.bg.width, self.bg.height, "old_x", "old_y", screen=screen
            )
            if self.scene["mode"] == "POINTNCLICK":
                click = intersects(trigger, self.bg.width, self.bg.height, "x", "y", point=True)
                if enter:
                    self.hover.append(f"if {click} {{ return true }}")
                    self.bodies["interact"].extend(
                        [f"if {click} {{", *indent(enter), "    return", "}"]
                    )
                if trigger.get("leaveScript"):
                    self.warn("point-and-click triggers run their click script only")
                continue
            for script, a, b in ((enter, new, old), (leave, old, new)):
                if script:
                    target = "scroll_events" if screen else "triggers"
                    self.bodies[target].extend([f"if {a} && !{b} {{", *indent(script), "}"])
        if self.scene["mode"] == "POINTNCLICK":
            self.functions.append(
                function("hover", "mut g: game.World, x: u8, y: u8", [*self.hover, "false"], "bool")
            )
        if self.bodies["scroll_events"]:
            self.bodies["start"].append("scroll_events(mut g, 4096, 4096)")
        self.draw_sprites()
        self.collisions.emit()
        for i in sorted(self.events.masked_actors):
            self.bodies["setup"].append(f"g.actor_mask[{i}] = 0")
        self.project.updates |= bool(self.bodies["scene_update"])
        self.bodies["setup"].append("load_art()")
        tinted = fades.prepare(self)
        self.functions.append(
            "\n".join(
                [
                    "fn load_art() needs { gbc.Console } {",
                    *self.graphics.upload(colors=not tinted),
                    "}",
                ]
            )
        )
        for name, params, result in DISPATCH:
            self.functions.append(
                function(
                    name, params.replace("World", "game.World"), self.bodies[name], result, True
                )
            )
        return (
            "\n\n".join(
                [f"namespace game.room{self.index}", *self.functions, *self.events.functions]
            )
            + "\n"
        )
