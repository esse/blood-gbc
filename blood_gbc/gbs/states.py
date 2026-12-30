"""Generate movement state transitions and GB Studio's per-scene callbacks."""

from .. import CompileError
from ..driver import PACKAGE
from .source import function

# Values stored by the GB Studio state events and engine-field reads.
STATES = {
    "PLATFORM": (
        "fall",
        "ground",
        "jump",
        "dash",
        "ladder",
        "wall",
        "knockback",
        "blank",
        "run",
        "float",
    ),
    "ADVENTURE": ("ground", "dash", "knockback", "blank", "run", "push"),
}
COMMANDS = {
    "EVENT_" + command.format(prefix): mode
    for mode, prefix in (("ADVENTURE", "ADVENTURE"), ("PLATFORM", "PLATFORMER"))
    for command in ("{}_STATE_SET", "SET_{}_CALLBACK_SCRIPT", "REMOVE_{}_CALLBACK_SCRIPT")
}


def constants():
    """IDs in the stock engine's consts table, shared with script expressions."""
    result = {}
    for mode, names in STATES.items():
        phase = 0
        for i, name in enumerate(names):
            prefix = f"{mode}_{name.upper()}"
            result[prefix + "_STATE"] = i
            result[prefix + "_INIT"] = phase
            result[prefix + "_END"] = phase + 1
            phase += 2
            if name == "blank":
                result[mode + "_DASH_READY"] = phase
                phase += 1
    for i, name in enumerate(("NONE", "LEFT", "RIGHT", "BOTH")):
        result["PLATFORM_CAMERA_LOCK_SCREEN_" + name] = i
    return result


def activate(project, mode):
    project.state_modes.add(mode)
    project.run_animation = True


def command(events, cmd, args, children, depth):
    from .engines import enabled

    mode = COMMANDS[cmd]
    if events.scene["mode"] != mode:
        events.warn(f"ignored {cmd} outside {mode} scenes")
        return []
    project = events.project
    activate(project, mode)
    states = STATES[mode]
    if cmd.endswith("_STATE_SET"):
        name = args.get("state", states[0])
        if name not in states:
            raise CompileError(f"unknown {mode} state {name!r}")
        if name not in ("ground", "fall"):
            switch = {"wall": "WALL_JUMP", "ladder": "LADDERS"}.get(name, name.upper())
            key = f"FEAT_{mode}_{switch}"
            default = name in ("knockback", "blank", "ladder", "jump") or (
                mode == "PLATFORM" and name == "run"
            )
            if not enabled(project, key, int(default)):
                events.warn(f"ignored {name} state because {key} is disabled")
                return []
        return [f"g.wanted_state = {states.index(name)}"]
    key = args.get("event", states[0] + "Start")
    if key != "dashReady" and key not in {
        name + phase for name in states for phase in ("Start", "End")
    }:
        raise CompileError(f"unknown {mode} callback {key!r}")
    callbacks = project.state_callbacks
    bucket = callbacks.setdefault((mode, key), [])
    slot = list(callbacks).index((mode, key))
    target = 0
    if cmd.startswith("EVENT_SET_"):
        bucket.append(events.handler(children, depth, "script"))
        target = len(bucket)
        if target > 255:
            raise CompileError(f"too many scripts for {mode} {key}")
    return [f"g.transition_{slot} = {target}"]


def fields(project):
    if project.state_modes:
        yield ("motion_state", "u8", 0)
        yield ("wanted_state", "u8", 255)
        yield ("recoil", "u8", 0)
        for i in range(len(project.state_callbacks)):
            yield (f"transition_{i}", "u8", 0)


def reset(project):
    if not project.state_modes:
        return ""
    return "\n                ".join(
        [
            "g.motion_state = if g.engine == PLATFORM { 1u8 } else { 0u8 }",
            "g.wanted_state = 255",
            "g.recoil = 0",
            *(f"g.transition_{i} = 0" for i in range(len(project.state_callbacks))),
        ]
    )


def controller(mode, dashes, pushing):
    # The controller computes the new state from actual collision and movement
    # results. State commands take effect on the next step, including commands
    # issued from an exit or entry callback.
    name = mode.lower()
    prefix = "PLAT" if mode == "PLATFORM" else "ADV"
    source = (PACKAGE / "template" / f"{name}_states.blood").read_text()
    begin = ""
    if mode in dashes:
        idx = STATES[mode].index("dash")
        begin = f"""if request == {idx} {{
            let started = begin_dash(mut g, {prefix}_DASH_TICKS, {prefix}_DASH_DELAY, {prefix}_DASH_MASK, {prefix}_DASH_LENGTH)
            if !started {{ g.dash_left = 0 }}
        }} else {{ g.dash_left = 0 }}"""
    return (
        source.replace("// BEGIN_DASH", begin)
        .replace("// PUSH_STATE", "if g.pushing { return 5 }" if pushing else "")
        .replace(
            "// REQUEST_PUSH", "if request == 5 { g.push_timer = PUSH_DELAY }" if pushing else ""
        )
        .rstrip()
    )


def callbacks(project, dashes):
    """Run exit before entry. A scene switch stops dispatch immediately."""
    lines = []
    for mode in sorted(project.state_modes):
        body = [f"if g.motion_state == 255 {{ g.motion_state = {mode.lower()}_state(mut g) }}"]
        for phase in ("End", "Start", "Ready"):
            for slot, ((owner, key), targets) in enumerate(project.state_callbacks.items()):
                if mode != owner or not key.endswith(phase) or not targets:
                    continue
                if phase == "Ready":
                    if mode not in dashes:
                        continue
                    test = "cooling && g.dash_delay == 0"
                else:
                    value = STATES[mode].index(key.removesuffix(phase))
                    field = "before" if phase == "End" else "g.motion_state"
                    test = f"before != g.motion_state && {field} == {value}"
                body.extend([f"if {test} {{", f"    let target = g.transition_{slot}"])
                for i, target in enumerate(targets, 1):
                    body.extend(
                        [
                            f"    if target == {i} {{",
                            f"        {target}(mut g)",
                            "        if g.next { return }",
                            "    }",
                        ]
                    )
                body.append("}")
        lines.extend([f"if g.engine == {mode} {{", *["    " + line for line in body], "}"])
    return function("state_changes", "mut g: World, before: u8, cooling: bool", lines)
