"""Generate the four GB Studio script timers without taking the audio timer IRQ."""

import math

from .. import CompileError
from .project import number
from .source import function

COMMANDS = {"EVENT_SET_TIMER_SCRIPT", "EVENT_TIMER_RESTART", "EVENT_TIMER_DISABLE"}


def interval(args):
    units = args.get("units", "time")
    if units == "frames":
        frames = number(args.get("frames", 30), "timer interval", 65535)
    elif units == "time":
        seconds = args.get("duration", 0.5)
        if type(seconds) not in (int, float) or not 0 <= seconds <= 1092:
            raise CompileError("timer interval must be in 0..1092 seconds")
        frames = math.ceil(seconds * 60)
    else:
        raise CompileError(f"unknown timer units {units!r}")
    # GB Studio rounds to the closest 16-frame interval, halfway up.
    return min(255, max(1, (frames + 8) // 16))


def command(events, cmd, args, children, depth):
    slot = number(args.get("timer", 1), "timer slot", 4, 1)
    handlers = events.project.timers.setdefault(slot, [])
    lines = [f"g.timer_due &= {255 ^ (1 << (slot - 1))}"]
    if cmd == "EVENT_SET_TIMER_SCRIPT":
        ticks = interval(args)
        handlers.append(events.handler(children, depth, "script"))
        if len(handlers) > 255:
            raise CompileError(f"too many scripts for timer {slot}")
        lines.extend([f"g.period_{slot} = {ticks}", f"g.timer_{slot} = {len(handlers)}"])
    elif cmd == "EVENT_TIMER_DISABLE":
        lines.append(f"g.period_{slot} = 0")
    lines.append(f"g.remaining_{slot} = g.period_{slot}")
    return lines


def fields(project):
    if project.pause_events:
        yield ("paused", "bool", "false")
    if project.timers:
        yield ("timer_due", "u8", 0)
    for slot in sorted(project.timers):
        for prefix in ("period", "remaining", "timer"):
            yield (f"{prefix}_{slot}", "u8", 0)


def configure(source, project):
    reset, tick, dispatch = [], [], []
    if project.pause_events:
        reset.append("g.paused = false")
    if project.timers:
        reset.append("g.timer_due = 0")
    for slot, handlers in sorted(project.timers.items()):
        bit = 1 << (slot - 1)
        left = f"g.remaining_{slot}"
        reset.extend([f"{left} = 0", f"g.period_{slot} = 0"])
        tick.extend(
            [
                f"if {left} != 0 {{",
                f"    {left} -= 1",
                f"    if {left} == 0 {{",
                f"        {left} = g.period_{slot}",
                f"        g.timer_due |= {bit}",
                "    }",
                "}",
            ]
        )
        if handlers:
            dispatch.extend(
                [f"if g.timer_due & {bit} != 0 {{", f"    let callback = g.timer_{slot}"]
            )
            for index, target in enumerate(handlers, 1):
                dispatch.append(f"    if callback == {index} {{ {target}(mut g) }}")
            # A callback may present many frames. Discard its own overlapping
            # expirations and coalesce the other slots until control returns.
            dispatch.extend([f"    g.timer_due &= {255 ^ bit}", "    if g.next { return }", "}"])
    clock = run = ""
    if tick:
        clock = "if g.tick & 15 == 0 { timer_clock(mut g) }"
        source += "\n" + function("timer_clock", "mut g: World", tick) + "\n"
    if dispatch:
        run = "if g.timer_due != 0 { timer_scripts(mut g) }\n                if g.next { continue }"
        source += "\n" + function("timer_scripts", "mut g: World", dispatch) + "\n"
    return (
        source.replace("// RESET_TIMERS", "\n                ".join(reset))
        .replace("// TIMER_TICK", clock)
        .replace("// TIMER_SCRIPTS", run)
    )
