"""Choose scene controllers and convert GB Studio engine fields to fixed-point values."""

from __future__ import annotations

from .. import CompileError
from ..driver import PACKAGE
from . import camera, history, states
from .project import MODES as BUILTINS
from .project import number

MODES = (*BUILTINS, "NATIVE")

CONTROLLERS = {
    "ADVENTURE": "adventure",
    "PLATFORM": "platform",
    "POINTNCLICK": "cursor",
    "SHMUP": "shooter",
    "NATIVE": "native_step",
}
BUTTONS = ("RIGHT", "LEFT", "UP", "DOWN", "A", "B", "SELECT", "START")
MOTION_FIELDS = [
    ("fx", "i16", 0),
    ("fy", "i16", 0),
    ("vx", "i16", 0),
    ("vy", "i16", 0),
    ("view_x", "u16", 0),
    ("view_y", "u16", 0),
    ("moving", "bool", "false"),
    ("has_actors", "bool", "false"),
    ("grounded", "bool", "false"),
    ("climbing", "bool", "false"),
    ("drop", "u8", 0),
    ("coyote", "u8", 0),
    ("buffer", "u8", 0),
    ("extra", "u8", 0),
    ("phase", "u8", 0),
    ("dashing", "bool", "false"),
    ("dash_mask", "u8", 255),
]


PLATFORM_FIELDS = [
    ("jump_type", "u8", 0),
    ("ramp_row", "u8", 0),
    ("jump_hold", "u8", 0),
    ("reduction", "i16", 0),
    ("wall", "i16", 0),
    ("last_wall", "i16", 0),
    ("wall_time", "u8", 0),
    ("wall_jumps", "u8", 0),
    ("kick_time", "u8", 0),
]

DASH_FIELDS = [
    ("dash_left", "u8", 0),
    ("dash_delay", "u8", 0),
    ("dash_tap", "u8", 0),
    ("dash_window", "u8", 0),
    ("dash_dir", "u8", 0),
]

# These switches are mutable. A game can unlock an ability with an event.
SWITCHES = {
    "PLATFORM": {
        "plat_float_active": "allow_float",
        "plat_drop_through_active": "allow_drop",
        "plat_dash_active": "allow_plat_dash",
    },
    "ADVENTURE": {"adv_dash_active": "allow_adv_dash"},
}


def enabled(project, name, default=1):
    value = project.engine_fields.get(name, default)
    return value if isinstance(value, bool) else bool(number(value, name, 1))


def dash_modes(project):
    return {
        mode
        for mode in ("PLATFORM", "ADVENTURE")
        if mode in project.modes and enabled(project, f"FEAT_{mode}_DASH", 0)
    }


def pushes(project):
    return "ADVENTURE" in project.modes and enabled(project, "FEAT_ADVENTURE_PUSH", 0)


def fields(project):
    if project.modes == {"TOPDOWN"}:
        return []
    result = [("engine", "u8", 0)]
    if project.modes.intersection(CONTROLLERS):
        result.extend(MOTION_FIELDS)
    if "PLATFORM" in project.modes:
        result.extend(PLATFORM_FIELDS)
    if dash_modes(project):
        result.extend(DASH_FIELDS)
    if pushes(project):
        result += [("push_timer", "u8", 0), ("pushing", "bool", "false")]
    for mode, switches in SWITCHES.items():
        if mode in project.modes:
            for name, field in switches.items():
                result.append((field, "bool", str(enabled(project, name)).lower()))
    if "SHMUP" in project.modes:
        result.append(("scroll_speed", "u8", scroll_speed(project)))
        if wall_group(project):
            result += [("hit_wall", "bool", "false"), ("wall_delay", "u8", 0)]
    return result


def scroll_speed(project):
    return number(
        project.engine_fields.get("shooter_scroll_speed", 32), "shooter_scroll_speed", 128
    )


def wall_group(project):
    if "SHMUP" not in project.modes:
        return None
    choices = {
        "COLLISION_GROUP_NONE": None,
        **{f"COLLISION_GROUP_{i}": str(i) for i in range(1, 4)},
    }
    value = option(project, "SHOOTER_WALL_COLLISION_GROUP", "COLLISION_GROUP_NONE", choices)
    return choices[value]


def option(project, name, default, values):
    value = project.engine_fields.get(name, default)
    if value not in values:
        raise CompileError(f"unsupported engine setting {name} = {value!r}")
    return value


def button(project, name, default="A"):
    keys = ["INPUT_" + key for key in BUTTONS]
    return 1 << keys.index(option(project, name, "INPUT_" + default, keys))


def dash_settings(project, mode, define):
    prefix = "adv" if mode == "ADVENTURE" else "plat"

    def setting(key, default, high=255, low=0):
        name = f"{prefix}_dash_{key}"
        return number(project.engine_fields.get(name, default), name, high, low)

    chords = {
        "DASH_INPUT_DOUBLE_TAP": 0,
        "DASH_INPUT_A": 16,
        "DASH_INPUT_B": 32,
        "DASH_INPUT_INTERACT": button(project, f"INPUT_{mode}_INTERACT"),
    }
    if mode == "PLATFORM":
        chords["DASH_INPUT_DOWN_JUMP"] = 8 | button(project, "INPUT_PLATFORM_JUMP")
        define("DASH_FROM", setting("from", 3, 7))
        define("DASH_JUMP_FROM", setting("jump_from", 1, 3))
        define("DASH_GRAVITY", enabled(project, "FEAT_PLATFORM_DASH_USE_GRAVITY", 0))
    key = option(project, f"INPUT_{mode}_DASH", "DASH_INPUT_DOUBLE_TAP", chords)
    frames = setting("frames", 15, 60, 1)
    step = setting("dist", 2048, 5120) // frames
    label = prefix.upper() + "_DASH_"
    define(label + "KEY", chords[key])
    define(label + "TICKS", frames)
    define(label + "DELAY", setting("ready_frames", 10, 128))
    define(label + "MASK", setting("mask", 255))
    define(label + "STEP", step, "i16")
    define(label + "LENGTH", step * frames, "i16")


def constants(project):
    get = project.engine_fields.get
    lines = [f"const {name}: u8 = {i}" for i, name in enumerate(MODES)]

    def define(name, value, kind="u8"):
        if isinstance(value, bool):
            value, kind = str(value).lower(), "bool"
        lines.append(f"const {name}: {kind} = {value}")

    def flag(name, default=1):
        return enabled(project, name, default)

    def fixed(name, key, default):
        # The platform and adventure engine store speeds as 1/4096 px/tick.
        value = number(get(key, default), key, 32768)
        define(name, max(int(value != 0), (value + 128) >> 8), "i16")

    if "ADVENTURE" in project.state_modes:
        fixed("ADV_RECOIL_X", "adv_knockback_vel_x", 6144)
        fixed("ADV_RECOIL_Y", "adv_knockback_vel_y", 6144)
        define(
            "ADV_RECOIL_TIME",
            number(get("adv_knockback_frames", 10), "adv_knockback_frames", 60, 1),
        )
    if "PLATFORM" in project.state_modes:
        fixed("PLAT_RECOIL_X", "plat_knockback_vel_x", 8192)
        fixed("PLAT_RECOIL_Y", "plat_knockback_vel_y", 16384)
        fixed("BLANK_GRAVITY", "plat_blank_grav", 0)
        define(
            "PLAT_RECOIL_TIME",
            number(get("plat_knockback_frames", 30), "plat_knockback_frames", 60, 1),
        )
    if "ADVENTURE" in project.modes:
        for entry in (
            ("ADV_SPEED", "adv_walk_vel", 4096),
            ("ADV_ACCEL", "adv_walk_acc", 1024),
            ("ADV_DRAG", "adv_dec", 1024),
            ("ADV_RUN_SPEED", "adv_run_vel", 6144),
            ("ADV_RUN_ACCEL", "adv_run_acc", 512),
        ):
            fixed(*entry)
        define("ADV_RUN", flag("FEAT_ADVENTURE_RUN", 0))
        define("ADV_RUN_KEY", button(project, "INPUT_ADVENTURE_RUN", "B"))
        define("ADV_INTERACT", button(project, "INPUT_ADVENTURE_INTERACT"))
        define("ADV_FOUR_WAY", get("INPUT_ADVENTURE_MOVE_TYPE") == "MOVE_TYPE_4_WAY")
        define(
            "ADV_HORIZONTAL", get("INPUT_ADVENTURE_DIRECTION_TYPE") == "DIRECTION_TYPE_HORIZONTAL"
        )
    if "PLATFORM" in project.modes:
        for entry in (
            ("WALK_SPEED", "plat_walk_vel", 6400),
            ("WALK_ACCEL", "plat_walk_acc", 152),
            ("RUN_SPEED", "plat_run_vel", 10496),
            ("RUN_ACCEL", "plat_run_acc", 228),
            ("WALK_DRAG", "plat_dec", 208),
            ("AIR_DRAG", "plat_air_dec", 208),
            ("GRAVITY", "plat_grav", 1792),
            ("HOLD_GRAVITY", "plat_hold_grav", 512),
            ("JUMP_SPEED", "plat_jump_vel", 16384),
            ("MAX_FALL", "plat_max_fall_vel", 20000),
            ("CLIMB_SPEED", "plat_climb_vel", 4000),
            ("JUMP_REDUCTION", "plat_jump_reduction", 0),
            ("JUMP_BOOST", "plat_jump_hold_vel", 0),
            ("WALL_KICK", "plat_wall_kick", 600),
            ("SLIDE_SPEED", "plat_wall_slide_vel", 1792),
            ("FLOAT_SPEED", "plat_float_vel", 912),
        ):
            fixed(*entry)
        define("PLAT_INTERACT", button(project, "INPUT_PLATFORM_INTERACT"))
        define("PLAT_RUN", flag("FEAT_PLATFORM_RUN"))
        define("PLAT_RUN_KEY", button(project, "INPUT_PLATFORM_RUN", "B"))
        define("JUMP", flag("FEAT_PLATFORM_JUMP"))
        define("JUMP_KEY", button(project, "INPUT_PLATFORM_JUMP"))
        define("DROP_THROUGH", flag("FEAT_PLATFORM_DROP_THROUGH"))
        drop_keys = (
            "DROP_THRU_INPUT_DOWN_HOLD",
            "DROP_THRU_INPUT_DOWN_TAP",
            "DROP_THRU_INPUT_DOWN_JUMP_HOLD",
            "DROP_THRU_INPUT_DOWN_JUMP_TAP",
        )
        drop_key = option(project, "INPUT_PLATFORM_DROP_THROUGH", drop_keys[3], drop_keys)
        define("DROP_INPUT", drop_keys.index(drop_key))
        define("AIR_CONTROL", flag("plat_air_control"))
        define(
            "HOLD_FRAMES", number(get("plat_jump_hold_frames", 1), "plat_jump_hold_frames", 100, 1)
        )
        define("WALL_JUMP", flag("FEAT_PLATFORM_WALL_JUMP", 0))
        define("WALL_JUMPS", number(get("plat_wall_jump_max", 1), "plat_wall_jump_max"))
        define("WALL_SLIDE", flag("plat_wall_slide", 0))
        define("FLOAT", flag("FEAT_PLATFORM_FLOAT", 0))
        float_key = option(
            project,
            "INPUT_PLATFORM_FLOAT",
            "FLOAT_INPUT_HOLD_JUMP",
            ("FLOAT_INPUT_HOLD_JUMP", "FLOAT_INPUT_HOLD_UP"),
        )
        define(
            "FLOAT_KEY",
            4 if float_key == "FLOAT_INPUT_HOLD_UP" else button(project, "INPUT_PLATFORM_JUMP"),
        )
        define("LADDER_JUMP", flag("FEAT_PLATFORM_LADDERS_JUMP", 0))
        define("LADDER_DROP", flag("FEAT_PLATFORM_LADDERS_DROP"))
        define("LADDER_WALK", flag("FEAT_PLATFORM_LADDERS_WALK_OFF"))
        define("LADDERS", flag("FEAT_PLATFORM_LADDERS") and project.ladders)
        define("SLOPES", flag("FEAT_PLATFORM_SLOPES") and project.slopes)
        define(
            "COYOTE",
            number(get("plat_coyote_frames", 2), "coyote frames", 254)
            if flag("FEAT_PLATFORM_COYOTE_TIME")
            else 0,
        )
        define("BUFFER", number(get("plat_jump_buffer_frames", 2), "jump buffer", 254))
        define(
            "EXTRA_JUMPS",
            number(get("plat_extra_jumps", 1), "extra jumps")
            if flag("FEAT_PLATFORM_DOUBLE_JUMP", 0)
            else 0,
        )
    if "SHMUP" in project.modes:
        movement = option(
            project,
            "SHOOTER_MOVEMENT_TYPE",
            "MOVEMENT_TYPE_FREE",
            ("MOVEMENT_TYPE_FREE", "MOVEMENT_TYPE_LOCK_PERPENDICULAR"),
        )
        define("SHOOTER_LOCK", movement == "MOVEMENT_TYPE_LOCK_PERPENDICULAR")
        define("SHOOTER_TILES", project.shooter_walls)
        option(
            project,
            "SHOOTER_TRIGGER_ACTIVATION",
            "ON_PLAYER_COLLISION",
            ("ON_PLAYER_COLLISION", "ON_SCREEN_ENTER"),
        )
    if project.modes.intersection(("SHMUP", "POINTNCLICK")):
        speed = float(project.settings.get("startMoveSpeed", 1))
        if not 0 <= speed <= 8:
            raise CompileError("startMoveSpeed must be within 0..8")
        define("PLAYER_SPEED", round(16 * speed), "i16")
    modes = dash_modes(project)
    define("DASHES", bool(modes))
    for mode in sorted(modes):
        dash_settings(project, mode, define)
    if pushes(project):
        define("PUSH_DELAY", number(get("adv_push_delay_frames", 5), "adv_push_delay_frames", 60))
    return "\n".join(lines)


def platform_geometry(project, source):
    """Keep the original constant offsets when no custom surface probes are needed."""
    custom = project.hitboxes and (project.slopes or project.ladders)
    ladder = """if g.fx + g.middle_x < 0 || g.fy + g.middle_y < 0 || x >= g.width || y >= g.height {
        g.climbing = false
        return false
    }"""
    ramp = """if center < 0 || center >= g.width.to_i16() << 7 { return false }
    if g.boxed && (g.boxes[0].left == g.boxes[0].right || g.boxes[0].top == g.boxes[0].bottom) { return false }"""
    floor = """let landing = floor - g.foot_y
    if landing < 0 || landing > (g.height.to_i16() - 1) << 7 { return false }"""
    return (
        source.replace("MIDDLE_X", "g.middle_x" if custom else "128")
        .replace("MIDDLE_Y", "g.middle_y" if custom else "64")
        .replace("FOOT_Y", "g.foot_y" if custom else "128")
        .replace("// SAFE_LADDER", ladder if custom else "")
        .replace("// SAFE_RAMP", ramp if custom else "")
        .replace("// SAFE_FLOOR", floor if custom else "")
    )


def motion_geometry(project, source):
    """Specialize the two common player sizes without scanning actors per pixel."""
    fragments = {
        "STEP_X": "if g.motion_box == SWEPT_BOX { return move_box(mut g, false, speed) }",
        "STEP_Y": "if g.motion_box == SWEPT_BOX { return move_box(mut g, true, speed) }",
        "UPPER_ROW": "(g.motion_box == TALL_BOX && top != 0 && side_wall(mut g, col.to_u8(), top - 1, right)) ||",
        "CEILING": """if !down && g.motion_box == TALL_BOX {
        let head = next >> 7
        if head != g.fy >> 7 && (head == 0 || row_wall(mut g, (head - 1).to_u8(), false)) {
            g.fy = (head + 1) << 7
            return true
        }
        let stopped = next != g.fy + speed
        g.fy = next
        return stopped
    }""",
    }
    for key, code in fragments.items():
        source = source.replace("// BOX_" + key, code if project.hitboxes else "")
    return source


def controller_module(project):
    parts = ["namespace game", constants(project)]
    if project.modes.intersection(CONTROLLERS):
        templates = PACKAGE / "template"
        if not project.camera_controls:
            parts.append(camera.viewport(project))
        calls = []
        dashes = dash_modes(project)
        if dashes:
            dash_source = (templates / "dash.blood").read_text().rstrip()
            landing = "if g.boxed { return clear_box(mut g, x, y) }" if project.hitboxes else ""
            parts.append(dash_source.replace("// BOX_LANDING", landing))
        before, dispatch = "", ""
        if project.state_modes:
            cooling = "g.dash_delay != 0" if dashes else "false"
            before = f"let before = g.motion_state\n    let cooling = {cooling}"
            dispatch = "state_changes(mut g, before, cooling)\n    if g.next { return }"
            parts.append(states.callbacks(project, dashes))
        push = (templates / "push.blood").read_text().strip() if pushes(project) else ""
        if "ADVENTURE" in project.state_modes:
            push = push.replace("if keys & 15", "if g.motion_state == 255 && keys & 15")
        for mode, name in CONTROLLERS.items():
            if mode in project.modes:
                entry = name
                if mode in project.state_modes:
                    parts.append(states.controller(mode, dashes, pushes(project)))
                    entry = f"control_{name}"
                calls.append(f"if g.engine == {mode} {{ {entry}(mut g, keys, pressed) }}")
                if mode == "NATIVE":
                    continue
                source = (templates / (name + ".blood")).read_text().rstrip()
                if project.travel and mode in ("SHMUP", "POINTNCLICK"):
                    source = source.replace(
                        "let speed = PLAYER_SPEED", "let speed = g.player_speed.to_i16()"
                    )
                if mode in ("ADVENTURE", "PLATFORM"):
                    source, _, dash = source.partition("// DASH_ROUTINE")
                    source = source.replace(
                        "// RUN_ANIMATION", "g.running = running" if project.run_animation else ""
                    )
                    if mode in dashes:
                        source = source.replace(
                            "// DASH", f"if {name}_dash(mut g, keys, pressed) {{ return }}"
                        )
                        source += dash
                    else:
                        source = source.replace("// DASH", "").rstrip()
                if name == "platform":
                    source = platform_geometry(project, source)
                if name == "shooter":
                    source = source.replace(
                        "// RESET_WALL", "g.hit_wall = false" if wall_group(project) else ""
                    )
                    source = source.replace(
                        "// OLD_VIEW",
                        "let old_x = g.view_x\n    let old_y = g.view_y"
                        if project.screen_triggers
                        else "",
                    )
                    source = source.replace(
                        "// SCROLL_EVENTS",
                        "if x.to_u16() != old_x || y.to_u16() != old_y { scroll_events(mut g, old_x, old_y) }"
                        if project.screen_triggers
                        else "",
                    )
                parts.append(source)
        parts.append(
            motion_geometry(project, (templates / "motion.blood").read_text())
            .replace(
                "// RESET_PLATFORM", "reset_platform(mut g)" if "PLATFORM" in project.modes else ""
            )
            .replace(
                "// RAMP_EDGE",
                "if joins_ramp(mut g, x, y, right) { return false }" if project.slopes else "",
            )
            .replace("// RESET_DASH", "reset_dash(mut g)" if dashes else "")
            .replace("// RESET_RUN", "g.running = false" if project.run_animation else "")
            .replace(
                "// RESET_PUSH", "g.pushing = false; g.push_timer = 0" if pushes(project) else ""
            )
            .replace("// ADVENTURE_PUSH", push)
            .replace("// WALL_CONTACT", "g.hit_wall = true" if wall_group(project) else "")
            .replace("// CAPTURE_STATE", before)
            .replace("// DISPATCH_STATE", dispatch)
            .replace("// RESTORE_VIEW", history.MOTION if project.history else "")
            .replace("// MODE_STEP", "\n    ".join(calls))
            .rstrip()
        )
    source = "\n\n".join(parts) + "\n"
    if "NATIVE" in project.modes:
        source = source.replace(
            "    if DASHES && g.dashing { return }",
            """    if g.engine == NATIVE && (g.native_data[29] & 1) != 0 { return }
    if DASHES && g.dashing { return }""",
        )
        if not project.camera_controls:
            source = source.replace(
                "// FOLLOW_PLAYER",
                """if g.engine == NATIVE {
            let nx = scroll_limit(g.native_data[30], g.bound_left, g.bound_right)
            let ny = scroll_limit(g.native_data[31], g.bound_top, g.bound_bottom)
            move_camera(mut g, nx.to_u16(), ny.to_u16(), false)
        } else {
            // FOLLOW_PLAYER
        }""",
            )
    return camera.movement(project, source)


def configure(source, project):
    grid_file = "grid_camera.blood" if project.camera_controls else "grid.blood"
    source = source.replace(
        "// GRID_FUNCTIONS", (PACKAGE / "template" / grid_file).read_text().rstrip()
    )
    moving = project.modes.intersection(CONTROLLERS)
    special = project.modes != {"TOPDOWN"}
    step = []
    walk = "walk(mut g, x, y)"
    if "TOPDOWN" in project.modes:
        code = "controls(mut g, keys, pressed)"
        step.append("if g.engine == TOPDOWN { " + code + " }" if special else code)
        grid = number(project.engine_fields.get("topdown_grid", 8), "topdown_grid", 16, 8)
        if grid == 16:
            # Probe both tiles before committing. A trigger in the first
            # tile may transfer control to a new scene or move the player.
            walk = """let next_x = x + (x - g.x)
        let next_y = y + (y - g.y)
        if next_x >= g.width - 1 || next_y >= g.height { return }
        if blocked(mut g, next_x, next_y) { return }
        walk(mut g, x, y)
        if g.next || g.x != x || g.y != y { return }
        walk(mut g, next_x, next_y)"""
        elif grid != 8:
            raise CompileError("topdown_grid must be 8 or 16")
    if moving:
        step.append("if g.engine >= ADVENTURE { motion(mut g, keys, pressed) }")
    if project.native and (project.native.hooks or "LOGO" in project.native.controllers):
        update = "native_step(mut g, keys, pressed)"
        if not project.native.hooks:
            update = "if g.engine == LOGO { " + update + " }"
        elif "NATIVE" in project.modes:
            update = "if g.engine != NATIVE { " + update + " }"
        step[:0] = [update, "if g.next { continue }"]
    if project.pause_events and step:
        step = ["if !g.paused {", *["    " + item for item in step], "}"]
    place, idle, debug = [], [], []
    if special:
        debug.append("gbc.Console.write(16, g.engine)")
    if moving:
        idle.append("if g.engine >= ADVENTURE { draw_motion(mut g); return }")
        place.append("if g.engine >= ADVENTURE { start_motion(mut g); return }")
        if project.modes.intersection(("TOPDOWN", "LOGO")):
            place += ["g.grounded = false", "g.climbing = false"]
        # show() gets the on-screen position including intermediate grid steps.
        # y wraps at the top edge, so undo the sprite offset before widening it.
        debug += ["let px = cx + x.to_u16()", "let py = cy + (y + 8).to_u16()"]
        if project.camera_controls:
            debug += [
                "if g.engine >= ADVENTURE {",
                "    px = (g.fx >> 4).to_u16()",
                "    py = (g.fy >> 4).to_u16()",
                "} else {",
                "    px = g.grid_px",
                "    py = g.grid_py",
                "}",
            ]
        elif any(scene.get("scrollBounds") for scene in project.scenes):
            debug += [
                "if g.engine >= ADVENTURE {",
                "    px = (g.fx >> 4).to_u16()",
                "    py = (g.fy >> 4).to_u16()",
                "} else {",
                "    if g.x < g.camera_x || g.x >= g.camera_x + 20 { px = (g.x.to_u16() << 3) + g.offset_x.to_u16() }",
                "    if g.y < g.camera_y || g.y >= g.camera_y + 18 { py = (g.y.to_u16() << 3) + g.offset_y.to_u16() }",
                "}",
            ]
        for i, value in enumerate(("px", "py", "cx", "cy")):
            debug.append(f"gbc.Console.write({8 + i * 2}, {value}.to_u8())")
            debug.append(f"gbc.Console.write({9 + i * 2}, ({value} >> 8).to_u8())")
        debug += [
            "gbc.Console.write(17, if g.grounded { 1 } else { 0 })",
            "gbc.Console.write(18, if g.climbing { 1 } else { 0 })",
        ]
    elif project.camera_controls:
        for i, value in enumerate(("g.grid_px", "g.grid_py", "cx", "cy")):
            debug.append(f"gbc.Console.write({8 + i * 2}, ({value}).to_u8())")
            debug.append(f"gbc.Console.write({9 + i * 2}, (({value}) >> 8).to_u8())")
    if project.history:
        place.append(history.GRID)
    if "LOGO" in project.modes:
        place.append("if g.engine == LOGO { g.x = 0; g.y = 0 }")
    bound = "if g.x > g.width - 2 { g.x = g.width - 2 }"
    if "POINTNCLICK" in project.modes:
        bound = (
            "if g.engine == POINTNCLICK { if g.x >= g.width { g.x = g.width - 1 } } else " + bound
        )
    # Scripted movement, projectiles and crowded rooms can require a second
    # display frame at normal speed even in an otherwise tile-based game.
    fast = (
        project.native
        or moving
        or project.camera_controls
        or project.parallax
        or project.travel
        or project.shots
        or project.hitboxes
        or any(len(scene["actors"]) > 3 for scene in project.scenes)
    )
    step_speed = """let phase = 0u8
    while phase < 8 {
        phase += STEP"""
    if project.travel:
        step_speed = """if g.player_speed == 0 { return }
    let distance = 0u8
    while distance < 128 {
        distance += g.player_speed
        if distance > 128 { distance = 128 }
        let phase = distance >> 4"""
    reset_boxes = ""
    if project.hitboxes:
        reset_boxes = "g.boxed = false"
        if moving:
            reset_boxes += "\n                g.motion_box = 0"
        if project.slopes or project.ladders:
            reset_boxes += "\n                g.middle_x = 128; g.middle_y = 64; g.foot_y = 128"
    return (
        source.replace("// STEP_SPEED", step_speed)
        .replace("// MODE_CONTROLS", "\n                ".join(step))
        .replace("// GRID_WALK", walk)
        .replace("// RESET_BOXES", reset_boxes)
        .replace(
            "// BOX_GRID",
            "if g.boxed { return box_blocked(mut g, x, y) }" if project.hitboxes else "",
        )
        .replace("// MODE_BOOT", "gbc.Console.double_speed()" if fast else "")
        .replace("// MODE_BOUND", bound)
        .replace("// MODE_IDLE", "\n    ".join(idle))
        .replace("// MODE_PLACE", "\n    ".join(place))
        .replace("// MODE_DEBUG", "\n    ".join(debug))
    )
