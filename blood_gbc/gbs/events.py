"""Translate a bounded set of GB Studio events to checked Blood statements."""

from __future__ import annotations

import math
import re
import textwrap

from .. import CompileError
from . import (
    actors,
    animations,
    boxes,
    camera,
    checkpoints,
    expressions,
    fades,
    history,
    scripts,
    shots,
    states,
    timers,
)
from .engines import SWITCHES, enabled, scroll_speed
from .event_js import Builtin, PluginError
from .project import direction, number, objects, variable_id
from .source import function, indent

COMPARE = {"eq": "==", "ne": "!=", "lt": "<", "gt": ">", "lte": "<=", "gte": ">="}
ARITHMETIC = {"add": "+", "sub": "-", "mul": "*", "band": "&", "bor": "|", "bxor": "^"}
UPDATES = {"add": "+", "sub": "-", "mul": "*", "div": "/", "mod": "%"}
LOOP_UPDATES = {op + "=": op for op in UPDATES.values()}
FIELD = "\x80" * 6  # A signed 16-bit decimal value needs at most six columns.
BUTTONS = ("right", "left", "up", "down", "a", "b", "select", "start")


def wrap(line: str):
    """Word-wrap at 18 columns without ever splitting a numeric field."""
    for part in textwrap.wrap(line, width=18, break_long_words=False, break_on_hyphens=False) or [
        ""
    ]:
        row = ""
        for token in re.findall(FIELD + "|.", part):
            if len(row) + len(token) > 18:
                yield row
                row = ""
            row += token
        yield row


def literal(text):
    # Keep dialogue editable without interpolating control bytes or Blood syntax.
    return (
        'b"'
        + "".join(c if c.isalnum() or c in " .,?!'|+-" else f"\\x{ord(c):02x}" for c in text)
        + '"'
    )


def scalar(value):
    if isinstance(value, dict) and value.get("type") == "number":
        return value.get("value")
    return value


class Unsupported(Exception):
    """Report one unrepresentable command without executing any of its children."""


def parse_expression(source):
    # Handle a malformed expression like any other unsupported ScriptValue.
    # The enclosing event must be skipped as a unit, including its branches.
    try:
        return expressions.parse(source)
    except CompileError as exc:
        raise Unsupported(str(exc)) from exc


def update(lhs, op, rhs, *, loop=False):
    if op in ("/", "%"):
        # Widen before signed division so -32768 / -1 wraps to -32768.
        assign = f"{lhs} = ({lhs}.to_i32() {op} ({rhs}).to_i32()).to_i16()"
        if loop:
            return [f"if {rhs} == 0 {{ break }}", assign]
        return [f"if {rhs} != 0 {{ {assign} }}"]
    return [f"{lhs} = {lhs} {op} {rhs}"]


def button_indexes(args, default=("a", "b")):
    keys = args.get("input", list(default))
    if isinstance(keys, str):
        keys = [keys]
    if not isinstance(keys, list) or not keys or any(key not in BUTTONS for key in keys):
        raise Unsupported(f"unknown button list {keys!r}")
    return sorted({BUTTONS.index(key) for key in keys})


def buttons(args):
    return " | ".join(f"gbc.{BUTTONS[i].upper()}" for i in button_indexes(args))


def sound_effect(project, args):
    kind = args.get("type") or "beep"
    priority = args.get("priority", "medium")
    levels = ("low", "medium", "high")
    if priority not in levels:
        raise Unsupported(f"unknown sound priority {priority!r}")
    if kind not in ("beep", "crash", "tone"):
        if not isinstance(kind, str) or kind not in project.assets["sound"]:
            raise CompileError(f"missing external sound asset {kind!r}")
        slot = number(args.get("effect") or 0, "FX HAMMER effect", 59)
        clips = project.clips
        name = clips.setdefault((kind, slot), f"sound{len(clips)}")
        return [f"game.{name}.play({levels.index(priority)})"]
    seconds = args.get("duration", 0.5)
    if type(seconds) not in (int, float) or not 0 <= seconds <= 4.25:
        raise Unsupported("sound duration must be in 0..4.25 seconds")
    frames = round(seconds * 60)
    if not frames:
        return []
    if kind == "tone":
        hz = number(args.get("frequency", 200), "effect frequency", 20000)
        default = max(0, round(2048 - 131072 / hz)) if hz else 0
        value = number(args.get("period", default), "effect period", 2047)
        channel = 1
    else:
        channel = 4
        value = (
            0x13
            if kind == "crash"
            else 0x28 | (8 - number(args.get("pitch", 4), "beep pitch", 8, 1))
        )
    result = [f"gbc.Console.effect({channel}, {value}, {frames}, {levels.index(priority)})"]
    if args.get("wait", True):
        result.append(f"game.pause(mut g, {frames})")
    return result


class Events:
    def __init__(self, project, scene, ui):
        self.project = project
        self.scene = scene
        self.ui = ui
        self.animations = animations.Animations(project, scene)
        self.functions = []
        self.custom = []
        self.shots = {}
        self.loaded_slots = set()
        self.fired_slots = set()
        self.masked_actors = set()
        self.dynamic_boxes = False
        self.compiled_scripts = {}
        self.compiling = set()
        self.distance_checks = False
        self.movers = set()
        self.walkers = set()
        self.owner = ""
        self.context = {}
        self.fades = False
        self.palette_edits = {}
        self.camera_controls = False
        self.count = 0
        self.skipped = 0
        self.pages = 0

    def warn(self, text):
        self.project.warn(f"{self.scene['label']}, {self.owner}: {text}")

    def reference(self, key):
        if isinstance(key, dict) and key.get("type") == "variable":
            key = key.get("value")
        key = variable_id(key)
        if not isinstance(key, str) or not key or key == "LAST_VARIABLE":
            raise Unsupported(f"unknown variable {key!r}")
        if self.custom and key in self.custom[-1].variables:
            return self.custom[-1].variables[key]
        if re.fullmatch("V[0-9]+", key):
            raise Unsupported(f"unbound script variable {key!r}")
        resource = key
        if re.fullmatch("L[0-9]+", key):
            owner = self.custom[-1].key if self.custom else self.owner
            resource = owner + "__" + key
            key = owner + ":" + key
        spec = self.project.assets["variable"].get(resource, {})
        if spec.get("type") == "array":
            length = number(spec.get("length"), f"array {key!r} length", 512, 1)
            arrays = self.project.arrays
            info = arrays.setdefault(key, {"field": f"array_{len(arrays)}", "length": length})
            return f"g.{info['field']}", length
        index = self.project.variables.setdefault(key, len(self.project.variables))
        if index >= 512:
            raise CompileError("too many event variables for WRAM (maximum 512)")
        return f"g.vars[{index}]", None

    def array(self, key):
        name, length = self.reference(key)
        if length is None:
            raise Unsupported(f"no array definition for {key!r}")
        return name, length

    def constant(self, key):
        if isinstance(key, str) and key.startswith("engine::"):
            constants = self.project.plugins.constants
            name = key.removeprefix("engine::")
            if name not in constants:
                raise Unsupported(f"unknown engine constant {name!r}")
            raw = constants[name]
        else:
            raw = self.project.asset("constant", key).get("value")
        value = number(raw, "constant", 65535, -32768)
        return value if value < 32768 else value - 65536

    def variable(self, key, depth=0):
        subscript = key.get("index") if isinstance(key, dict) else None
        key, length = self.reference(key)
        if length is not None:
            index = scalar(subscript) if subscript is not None else 0
            if isinstance(index, dict) and index.get("type") == "constant":
                index = self.constant(index.get("value"))
            if isinstance(index, dict):
                # Each array has a separate checked Blood object. A bad dynamic
                # index must never access the next variable in the world.
                index = f"({self.expr(index, depth + 1)}).to_u64()"
            else:
                index = number(index, "array index", length - 1)
            return f"{key}[{index}]"
        if subscript is not None:
            raise Unsupported(f"indexed variable {key!r} has no array definition")
        return key

    def expr(self, value, depth=0):
        """Generate an i16 expression, restricting operators to a fixed vocabulary."""
        if depth > 16:
            raise Unsupported("expression nesting exceeds 16 levels")
        value = scalar(value)
        if isinstance(value, bool):
            return "1i16" if value else "0i16"
        if isinstance(value, dict):
            kind = value.get("type")
            if kind == "variable":
                return self.variable(value, depth)
            if kind == "expression":
                return self.expr(parse_expression(value.get("value")), depth + 1)
            if kind == "direction":
                name = value.get("value")
                if name not in actors.DIRECTIONS:
                    raise Unsupported(f"unknown script direction {name!r}")
                return f"{actors.DIRECTIONS.index(name)}i16"
            if kind == "property":
                index = self.actor_index(value.get("target"))
                prop = actors.property_value(self, index, value.get("property"))
                if prop is None:
                    raise Unsupported(f"unknown actor property {value.get('property')!r}")
                return prop
            if kind == "constant":
                return f"{self.constant(value.get('value'))}i16"
            if kind == "len":
                return f"{self.array(value.get('value'))[1]}i16"
            if kind in ("bAND", "bOR", "bXOR"):
                kind = kind.lower()
            if kind in ("true", "false"):
                return "1i16" if kind == "true" else "0i16"
            if kind in COMPARE or kind in ARITHMETIC or kind in ("and", "or", *expressions.PAIRS):
                a = self.expr(value.get("valueA"), depth + 1)
                b = self.expr(value.get("valueB"), depth + 1)
                if kind in ARITHMETIC:
                    return f"({a} {ARITHMETIC[kind]} {b})"
                if kind in expressions.PAIRS:
                    self.project.script_math = True
                    return f"game.expr_{kind}({a}, {b})"
                if kind in COMPARE:
                    test = f"{a} {COMPARE[kind]} {b}"
                else:
                    op = "&&" if kind == "and" else "||"
                    test = f"{a} != 0 {op} {b} != 0"
                return f"(if {test} {{ 1i16 }} else {{ 0i16 }})"
            if kind in expressions.UNARY:
                a = self.expr(value.get("value", value.get("valueA")), depth + 1)
                if kind == "not":
                    return f"(if {a} == 0 {{ 1i16 }} else {{ 0i16 }})"
                if kind == "neg":
                    return f"(0i16 - {a})"
                if kind == "bNOT":
                    return f"({a} ^ -1i16)"
                if kind == "rnd":
                    self.project.random = True
                self.project.script_math = True
                return f"game.expr_{kind}({a})"
            raise Unsupported(f"script expression {kind!r}")
        return f"{number(value, 'event value', 32767, -32768)}i16"

    def condition(self, command, args):
        if command == "EVENT_IF":
            return f"{self.expr(args.get('condition'))} != 0"
        if command == "EVENT_IF_EXPRESSION":
            return f"{self.expr(parse_expression(args.get('expression', '0')))} != 0"
        if command == "EVENT_IF_SAVED_DATA":
            return f"game.saved_record({checkpoints.slot(self.project, args)}) != 0"
        if command == "EVENT_IF_INPUT":
            return f"gbc.Console.buttons() & ({buttons(args)}) != 0"
        if command == "EVENT_IF_VALUE_IN_ARRAY":
            name, _ = self.array(args.get("array"))
            return f"game.contains({name}, {self.expr(args.get('value', 0))})"
        if command == "EVENT_IF_COLOR_SUPPORTED":
            return "true"
        if command == "EVENT_IF_DEVICE_SGB":
            return "false"  # This is a CGB-only cartridge.
        if command == "EVENT_IF_DEVICE_GBA":
            return "gbc.Console.on_gba() != 0"
        if command == "EVENT_IF_CURRENT_SCENE_IS":
            return f"g.scene == {self.project.scene_index(args.get('sceneId'))}"
        if command == "EVENT_IF_FLAGS_COMPARE":
            flag = number(args.get("flag", 0), "flag", 15)
            return f"{self.variable(args.get('variable'))}.to_u16() & {1 << flag} != 0"
        if command in ("EVENT_IF_ACTOR_DIRECTION", "EVENT_IF_ACTOR_AT_POSITION"):
            i = self.actor_index(args.get("actorId"))
            if command == "EVENT_IF_ACTOR_DIRECTION":
                value = args.get("direction", "down")
                if isinstance(value, str):
                    return f"{actors.facing(i)} == {direction(value)}"
                return f"game.script_direction({actors.facing(i)}) == {self.expr(value)}"
            tests = []
            for axis in ("x", "y"):
                ref = actors.coordinate(self, i, axis, args.get("units", "tiles"))
                tests.append(f"{ref} == {self.expr(args.get(axis, 0))}")
            return " && ".join(tests)
        if command == "EVENT_IF_ACTOR_RELATIVE_TO_ACTOR":
            a = self.actor_index(args.get("actorId", "player"))
            b = self.actor_index(args.get("otherActorId"))
            relation = args.get("operation", "up")
            if relation not in actors.DIRECTIONS:
                raise Unsupported(f"relative actor direction {relation!r}")
            axis = int(relation in ("up", "down"))
            op = "<" if relation in ("left", "up") else ">"
            lhs, rhs = (actors.position(self.scene, index)[axis] for index in (a, b))
            return f"{lhs} {op} {rhs}"
        if command == "EVENT_IF_ACTOR_DISTANCE_FROM_ACTOR":
            op = args.get("operator", "<=")
            if op not in COMPARE.values():
                raise Unsupported(f"distance comparison {op!r}")
            a = self.actor_index(args.get("actorId", "player"))
            b = self.actor_index(args.get("otherActorId"))
            terms = []
            for axis in ("x", "y"):
                lhs, rhs = (actors.coordinate(self, index, axis, "tiles") for index in (a, b))
                terms.append(f"square({lhs} - {rhs})")
            if not self.distance_checks:
                self.distance_checks = True
                # A room may be 255 tiles wide. Compare widened squares
                # directly so neither subtraction nor the sum can wrap.
                self.functions.append("fn square(d: i16) -> i32 { d.to_i32() * d.to_i32() }")
            radius = self.expr(args.get("distance", 0))
            return f"{terms[0]} + {terms[1]} {op} square({radius})"
        if command in ("EVENT_IF_TRUE", "EVENT_IF_FALSE"):
            test = "!=" if command == "EVENT_IF_TRUE" else "=="
            return f"{self.variable(args.get('variable'))} {test} 0"
        op = args.get("operator", "==")
        if op not in COMPARE.values():
            raise Unsupported(f"comparison operator {op!r}")
        if command == "EVENT_IF_VALUE":
            return (
                f"{self.variable(args.get('variable'))} {op} {self.expr(args.get('comparator', 0))}"
            )
        if command in ("EVENT_IF_COMPARE", "EVENT_IF_VALUE_COMPARE"):
            return f"{self.variable(args.get('vectorX'))} {op} {self.variable(args.get('vectorY'))}"
        raise Unsupported(command)

    def dialogue(self, args):
        source = args.get("text", "")
        pages = [source] if isinstance(source, str) else source
        if not isinstance(pages, list) or not all(isinstance(s, str) for s in pages):
            raise CompileError("expected plain text or an array of dialogue pages")
        if args.get("avatarId"):
            self.warn("EVENT_TEXT avatar omitted")
        if args.get("closeWhen", "key") != "key":
            self.warn("EVENT_TEXT uses button advance")
        close = args.get("closeButton", "a")
        if close not in ("a", "b", "any"):
            self.warn("EVENT_TEXT uses A to advance")
        button = {"b": "gbc.B", "any": "255"}.get(close, "gbc.A")
        lines = []
        for page in pages:
            if re.search(r"[^\x20-\x7e\n\r\t]", page):
                self.warn("EVENT_TEXT contains non-ASCII characters, replaced by '?'")
            page = re.sub(r"[^\x20-\x7e\n\r\t]", "?", page)
            token = re.compile(r"\$([LTV]?[0-9]+)\$")
            if re.search(r"![A-Z][^!]*!|\$[A-Za-z0-9]+\$", token.sub("", page)):
                self.warn("EVENT_TEXT contains unsupported formatting or variable codes")
                page = re.sub(r"![A-Z][^!]*!", "", page)
            values = iter([self.variable(key) for key in token.findall(page)])
            page = token.sub(FIELD, page)
            wrapped = []
            for line in page.replace("\r", "").split("\n"):
                wrapped.extend(wrap(line))
            for i in range(0, len(wrapped), 3):
                rows = (wrapped[i : i + 3] + ["", "", ""])[:3]
                border = "+------------------+"
                text = border + "".join(f"|{row:<18}|" for row in rows) + border
                fields = [(m.start(), next(values)) for m in re.finditer(FIELD, text)]
                data = literal(text.replace(FIELD, " " * len(FIELD)))
                if fields:
                    name = f"page_{self.pages}"
                    self.pages += 1
                    lines.append(f"let {name}: [u8; 100] = {data}")
                    # The formatter closes up unused spaces to the right of a
                    # number. Render right to left to preserve other offsets.
                    for offset, value in reversed(fields):
                        lines.append(f"game.field(mut {name}, {offset}, {value})")
                    data = name
                lines.extend(
                    [
                        f"gbc.Console.window(13, {self.ui}, {data})",
                        f"game.wait_text({button})",
                    ]
                )
        return lines

    def menu(self, cmd, args):
        dest = self.variable(args.get("variable"))
        if cmd == "EVENT_CHOICE":
            choices = [args.get("trueText") or "Yes", args.get("falseText") or "No"]
            cancel_last = cancel_b = True
        else:
            count = number(args.get("items", 2), "menu item count", 8, 2)
            choices = [args.get(f"option{i}") or f"Item {i}" for i in range(1, count + 1)]
            cancel_last = bool(args.get("cancelOnLastOption"))
            cancel_b = bool(args.get("cancelOnB", True))
            if args.get("layout", "dialogue") != "dialogue":
                self.warn("EVENT_MENU uses a single column of choices")
        border = "+------------------+"
        rows = [border]
        for choice in choices:
            if not isinstance(choice, str):
                raise Unsupported("expected a text label")
            if len(choice) > 16 or re.search(r"[^\x20-\x7e]|\$[\w]+\$|![A-Z][^!]*!", choice):
                self.warn(f"{cmd} labels use up to 16 plain ASCII characters")
            label = re.sub(r"[^\x20-\x7e]", "?", choice)[:16]
            rows.append(f"|  {label:<16}|")
        page = "".join([*rows, border])
        name = f"page_{self.pages}"
        self.pages += 1
        flags = f"{str(cancel_b).lower()}, {str(cancel_last).lower()}"
        return [
            f"let {name}: [u8; {len(page)}] = {literal(page)}",
            f"{dest} = game.choose(mut {name}, {len(choices)}, {self.ui}, {flags})",
        ]

    def actor_index(self, key):
        if self.custom:
            if key in (None, "$self$"):
                return None
            if key in self.custom[-1].actors:
                return self.custom[-1].actors[key]
        if key in (None, "$self$"):
            key = self.owner
            if any(key == trigger["id"] for trigger in self.scene["triggers"]):
                return None
        if key in ("player", "$player$") or key == self.scene["id"]:
            return None
        for index, actor in enumerate(self.scene["actors"]):
            if key == actor["id"]:
                return index
        raise Unsupported(f"actor {key!r} is not in this scene")

    def handler(self, children, depth, key="true"):
        body = self.block(children.get(key, []), depth + 1)
        name = self.add_function(body, public=True)
        return f"game.room{self.project.scene_index(self.scene['id'])}.{name}"

    def engine_field(self, cmd, args):
        key = args.get("engineFieldKey")
        mode = self.scene["mode"]
        read = cmd == "EVENT_ENGINE_FIELD_STORE"
        value = args.get("value")
        if self.project.native and key in self.project.native.fields.fields:
            return self.project.native.fields.event(self, key, read, value)
        if key == "fade_style":
            self.project.fades = True
            if read:
                return [f"{self.variable(value)} = g.fade_black.to_i16()"]
            value = fades.style(self.project) if value is None else value
            return [f"g.fade_black = if {self.expr(value)} != 0 {{ 1u8 }} else {{ 0u8 }}"]
        if mode in states.STATES and read:
            name = "plat" if mode == "PLATFORM" else "adv"
            if key in (name + "_state", name + "_next_state"):
                states.activate(self.project, mode)
                value_expr = "g.motion_state"
                if key.endswith("_next_state"):
                    value_expr = (
                        "if g.wanted_state == 255 { g.motion_state } else { g.wanted_state }"
                    )
                return [f"{self.variable(value)} = ({value_expr}).to_i16()"]
        if mode == "SHMUP" and key == "shooter_scroll_speed":
            if read:
                return [f"{self.variable(value)} = g.scroll_speed.to_i16()"]
            expr = self.expr(scroll_speed(self.project) if value is None else value)
            return [f"g.scroll_speed = game.speed_limit({expr})"]
        if switch := SWITCHES.get(mode, {}).get(key):
            if read:
                return [f"{self.variable(value)} = if g.{switch} {{ 1i16 }} else {{ 0i16 }}"]
            setting = enabled(self.project, key) if value is None else value
            return [f"g.{switch} = ({self.expr(setting)}) != 0"]
        if mode == "PLATFORM":
            if key == "plat_grounded" and read:
                return [f"{self.variable(value)} = if g.grounded {{ 1i16 }} else {{ 0i16 }}"]
            if key == "plat_wall_col" and read:
                return [f"{self.variable(value)} = g.wall"]
            if key == "plat_jump_type" and read:
                return [f"{self.variable(value)} = g.jump_type.to_i16()"]
            counters = {"plat_extra_jumps_counter": "extra", "plat_wall_jump_counter": "wall_jumps"}
            if field := counters.get(key):
                if read:
                    return [f"{self.variable(value)} = g.{field}.to_i16()"]
                return [f"g.{field} = ({self.expr(value or 0)}).to_u8()"]
        if mode in ("PLATFORM", "ADVENTURE"):
            prefix = "plat" if mode == "PLATFORM" else "adv"
            for axis in ("x", "y"):
                if key == f"{prefix}_vel_{axis}":
                    if read:
                        return [f"{self.variable(value)} = g.v{axis} << 8"]
                    return [f"g.v{axis} = ({self.expr(value or 0)}) >> 8"]
        raise Unsupported(f"engine field {key!r} in {mode}")

    def input_script(self, cmd, args, children, depth):
        indexes = button_indexes(args, ("b",))
        self.project.input_events = True
        target = 0
        if cmd == "EVENT_SET_INPUT_SCRIPT":
            callback = self.handler(children, depth)
            self.project.inputs.append((indexes, callback))
            target = len(self.project.inputs)
            if target > 255:
                raise CompileError("too many button scripts (maximum 255)")
        mask = sum(1 << i for i in indexes)
        body = [f"g.button_script[{i}] = {target}" for i in indexes]
        if target and args.get("override", True):
            body.append(f"g.override_keys |= {mask}")
        else:
            body.append(f"g.override_keys &= {255 ^ mask}")
        return body

    def loop(self, cmd, args, children, depth):
        prefix, step = [], []
        if cmd == "EVENT_LOOP_FOR":
            comparison = args.get("comparison", "<=")
            operation = args.get("operation", "+=")
            if (
                comparison not in COMPARE.values()
                or not isinstance(operation, str)
                or operation not in LOOP_UPDATES
            ):
                raise Unsupported("invalid loop comparison or step")
            var = self.variable(args.get("variable"))
            prefix.append(f"{var} = {self.expr(args.get('from', 0))}")
            condition = f"{var} {comparison} {self.expr(args.get('to', 10))}"
            step = update(var, LOOP_UPDATES[operation], self.expr(args.get("value", 1)), loop=True)
        elif cmd == "EVENT_LOOP_WHILE":
            condition = self.condition("EVENT_IF", args)
        else:
            condition = "!g.next"

        # Leave a path for input and animation even in a loop without waits.
        # Short arithmetic loops can finish within the current frame.
        clock, budget = f"tick_{self.count}", f"budget_{self.count}"
        skipped = self.skipped
        body = self.block(children.get("true", []), depth + 1)
        if self.skipped != skipped:
            raise Unsupported("incomplete loop body could lose its exit")
        if body[-1:] != ["return"]:
            body.extend(step)
            if cmd == "EVENT_LOOP":
                body.insert(0, f"let {clock} = g.tick")
                body.append(f"if g.tick == {clock} {{ game.idle(mut g) }}")
            else:
                prefix.extend([f"let {budget} = 0u8", f"let {clock} = g.tick"])
                body.extend(
                    [
                        f"{budget} += 1",
                        f"if {budget} == 64 {{",
                        f"    if g.tick == {clock} {{ game.idle(mut g) }}",
                        f"    {clock} = g.tick",
                        f"    {budget} = 0",
                        "}",
                    ]
                )
        return [*prefix, f"while {condition} {{", *indent(body), "}"]

    def command(self, cmd, args, children, depth, continuations):
        if cmd in checkpoints.COMMANDS:
            return checkpoints.command(self, cmd, args, children, depth, continuations)
        if cmd == "EVENT_NATIVE_CALL":
            if not self.project.native:
                raise Unsupported("native event requires --native and an engine source")
            return self.project.native.event(self, args)
        if cmd == "EVENT_COMMENT":
            return []
        if cmd in ("EVENT_END", "EVENT_STOP"):
            return ["return"]
        if cmd == "EVENT_GROUP":
            return self.block(children.get("true", []), depth + 1, continuations)
        if cmd in ("EVENT_LOOP", "EVENT_LOOP_FOR", "EVENT_LOOP_WHILE"):
            return self.loop(cmd, args, children, depth)
        if cmd == "EVENT_TEXT":
            return self.dialogue(args)
        if cmd in ("EVENT_MENU", "EVENT_CHOICE"):
            return self.menu(cmd, args)
        if cmd == "EVENT_AWAIT_INPUT":
            return [f"game.await_input({buttons(args)})"]
        if cmd in timers.COMMANDS:
            return timers.command(self, cmd, args, children, depth)
        if cmd in ("EVENT_SCENE_UPDATE_PAUSE", "EVENT_SCENE_UPDATE_RESUME"):
            self.project.pause_events = True
            return [f"g.paused = {str(cmd.endswith('PAUSE')).lower()}"]
        if cmd in camera.COMMANDS:
            return camera.command(self, cmd, args)
        if cmd in states.COMMANDS:
            return states.command(self, cmd, args, children, depth)
        if cmd == "EVENT_PLAYER_BOUNCE":
            if self.scene["mode"] != "PLATFORM":
                return []
            amounts = {"low": 32, "medium": 64, "high": 96}
            name = args.get("height", "medium")
            if name not in amounts:
                raise Unsupported(f"unknown bounce height {name!r}")
            return [
                f"g.vy = -{amounts[name]}",
                "g.grounded = false",
                "g.climbing = false",
                "g.jump_hold = 0",
                "g.buffer = 0",
                "g.coyote = 0",
            ]
        if cmd in shots.COMMANDS:
            return shots.command(self, cmd, args)
        if cmd == "EVENT_SOUND_PLAY_EFFECT":
            return sound_effect(self.project, args)
        if cmd in ("EVENT_SET_INPUT_SCRIPT", "EVENT_REMOVE_INPUT_SCRIPT"):
            return self.input_script(cmd, args, children, depth)
        if cmd in ("EVENT_ENGINE_FIELD_SET", "EVENT_ENGINE_FIELD_STORE"):
            return self.engine_field(cmd, args)
        if cmd == "EVENT_MUSIC_PLAY":
            key = args.get("musicId")
            self.project.asset("music", key)
            tracks = self.project.tracks
            module = tracks.setdefault(key, f"track{len(tracks)}")
            return [f"game.{module}.play({int(bool(args.get('loop')))})"]
        if cmd == "EVENT_MUSIC_STOP":
            return ["gbc.Console.music_stop()"]
        if cmd == "EVENT_MUTE_CHANNEL":
            active = args.get("channels", [])
            if not isinstance(active, list):
                raise CompileError("expected an array of active music channels")
            mask = sum({1 << number(i, "music channel", 3) for i in active})
            return [f"gbc.Console.music_channels({mask})"]
        if cmd == "EVENT_SET_MUSIC_ROUTINE":
            slot = number(args.get("routine", 0), "music routine", 3)
            target = self.handler(children, depth)
            handlers = self.project.routines
            if len(handlers) >= 255:
                raise CompileError("too many music routines (maximum 255)")
            handlers.append((slot, target))
            return [f"g.routines[{slot}] = {len(handlers)}"]
        if cmd == "EVENT_RESET_VARIABLES":
            self.project.reset_variables = True
            return ["game.reset_variables(mut g)"]
        if cmd == "EVENT_VARIABLE_MATH_EVALUATE":
            target = self.variable(args.get("variable"))
            return [f"{target} = {self.expr(parse_expression(args.get('expression', '0')))}"]
        if cmd == "EVENT_DATA_TABLE":
            return expressions.data_table(self, args)
        if cmd == "EVENT_RATE_LIMIT":
            return expressions.rate_limit(self, args, children, depth)
        if cmd == "EVENT_RNG_SEED":
            self.project.random = True
            return [
                "gbc.Console.seed(gbc.Console.frames() ^ (gbc.Console.divider().to_u16() << 8))"
            ]
        if cmd == "EVENT_ARRAY_SHUFFLE":
            self.project.random = True
            name, length = self.array(args.get("array"))
            if length < 2:
                return []
            index = f"shuffle_{self.count}"
            return [
                f"for {index} in 1..{length} {{",
                f"    let j = (gbc.Console.random_word() % ({index}.to_u16() + 1)).to_u64()",
                f"    let old = {name}[{index}]",
                f"    {name}[{index}] = {name}[j]",
                f"    {name}[j] = old",
                "}",
            ]
        if cmd == "EVENT_ARRAY_SET":
            name, length = self.array(args.get("array"))
            values = args.get("values", [])
            if not isinstance(values, list):
                raise CompileError("expected an array of script values")
            lines = [
                f"{name}[{i}] = {self.expr(item if item is not None else 0)}"
                for i, item in enumerate(values[:length])
            ]
            if len(values) < length:
                lines.append(f"for i in {len(values)}..{length} {{ {name}[i] = 0 }}")
            return lines
        if cmd == "EVENT_ARRAY_FOR_EACH":
            name, length = self.array(args.get("array"))
            var = self.variable(args.get("variable"))
            index = f"item_{self.count}"
            body = self.block(children.get("true", []), depth + 1)
            return [
                f"for {index} in 0..{length} {{",
                f"    {var} = {name}[{index}]",
                *["    " + line for line in body],
                "}",
            ]
        if cmd in fades.PALETTES:
            return fades.change(self, cmd, args)
        if cmd in ("EVENT_FADE_IN", "EVENT_FADE_OUT"):
            return fades.transition(self, cmd == "EVENT_FADE_OUT", args.get("speed", 2))
        if cmd == "EVENT_IDLE":
            return ["game.idle(mut g)"]
        if cmd in history.COMMANDS:
            prefix = fades.depart(self, args, pop=True) if cmd.startswith("EVENT_SCENE_POP") else []
            return prefix + history.command(self.project, cmd)
        if cmd == "EVENT_SWITCH_SCENE":
            index = self.project.scene_index(args.get("sceneId"))
            result = [
                f"g.scene = {index}",
                f"g.x = ({self.expr(args.get('x', 0))}).to_u8()",
                f"g.y = ({self.expr(args.get('y', 0))}).to_u8()",
            ]
            if args.get("direction"):
                result.append(f"g.facing = {direction(args['direction'])}")
            return fades.depart(self, args) + result + ["g.next = true", "return"]
        if cmd == "EVENT_WAIT":
            frames = args.get("units") == "frames"
            count = scalar(args.get("frames", 1) if frames else args.get("time", 0.5))
            if (
                type(count) not in (float, int)
                or not math.isfinite(count)
                or not 0 <= count <= (65535 if frames else 1092)
            ):
                raise Unsupported("EVENT_WAIT requires a constant duration")
            return [f"game.pause(mut g, {round(count * (1 if frames else 60))})"]
        if cmd.startswith("EVENT_IF"):
            test = self.condition(cmd, args)
            yes = self.block(children.get("true", []), depth + 1, continuations)
            no = (
                []
                if args.get("__disableElse")
                else self.block(children.get("false", []), depth + 1, continuations)
            )
            lines = [f"if {test} {{", *["    " + line for line in yes]]
            if no:
                lines += ["} else {", *["    " + line for line in no]]
            return [*lines, "}"]
        if cmd == "EVENT_SWITCH":
            var = self.variable(args.get("variable"))
            count = number(args.get("choices", 2), "switch cases", 16, 1)
            lines = []
            for i in range(count):
                value = self.expr(args.get(f"value{i}", i + 1))
                lines.append(("} else " if i else "") + f"if {var} == {value} {{")
                branch = self.block(children.get(f"true{i}", []), depth + 1, continuations)
                lines.extend("    " + line for line in branch)
            if not args.get("__disableElse") and children.get("false"):
                lines.append("} else {")
                lines.extend(
                    "    " + line
                    for line in self.block(children["false"], depth + 1, continuations)
                )
            return [*lines, "}"]
        if cmd in ("EVENT_SET_FLAGS", "EVENT_ADD_FLAGS", "EVENT_CLEAR_FLAGS"):
            var = self.variable(args.get("variable"))
            mask = sum(1 << i for i in range(16) if args.get(f"flag{i + 1}"))
            if cmd == "EVENT_SET_FLAGS":
                return [f"{var} = {mask}u16.to_i16()"]
            op = "|" if cmd == "EVENT_ADD_FLAGS" else "&"
            if op == "&":
                mask ^= 65535
            return [f"{var} = ({var}.to_u16() {op} {mask}u16).to_i16()"]
        if cmd == "EVENT_VARIABLE_MATH":
            lhs = self.variable(args.get("vectorX"))
            other, op = args.get("other"), args.get("operation", "set")
            lines = []
            if other == "var":
                rhs = self.variable(args.get("vectorY"))
            elif other in ("true", "false"):
                rhs = self.expr(other == "true")
            elif other == "rnd" or "range" in args:
                rhs = expressions.random_value(self, args)
            else:
                rhs = self.expr(args.get("value", 0))
            if op == "set":
                return [f"{lhs} = {rhs}"]
            if op not in UPDATES:
                raise Unsupported(f"unknown operator {op!r}")
            if op in ("div", "mod"):
                # The zero check and the operation must share a single random draw.
                lines.append(f"let divisor_{self.count} = {rhs}")
                rhs = f"divisor_{self.count}"
            lines.extend(update(lhs, UPDATES[op], rhs))
            if args.get("clamp"):
                self.project.script_math = True
                lines.append(f"{lhs} = game.expr_clamp({lhs})")
            return lines
        if cmd in (
            "EVENT_SET_TRUE",
            "EVENT_SET_FALSE",
            "EVENT_SET_VALUE",
            "EVENT_INC_VALUE",
            "EVENT_DEC_VALUE",
        ):
            variable = self.variable(args.get("variable"))
            if cmd == "EVENT_SET_VALUE":
                return [f"{variable} = {self.expr(args.get('value', 0))}"]
            change = {
                "EVENT_SET_TRUE": "= 1",
                "EVENT_SET_FALSE": "= 0",
                "EVENT_INC_VALUE": "+= 1",
                "EVENT_DEC_VALUE": "-= 1",
            }
            return [f"{variable} {change[cmd]}"]
        if cmd in ("EVENT_HIDE_SPRITES", "EVENT_SHOW_SPRITES"):
            self.project.sprite_visibility = True
            return ["g.sprites_hidden = " + ("true" if cmd == "EVENT_HIDE_SPRITES" else "false")]
        if cmd in animations.COMMANDS:
            index = (
                None if cmd == "EVENT_PLAYER_SET_SPRITE" else self.actor_index(args.get("actorId"))
            )
            body = self.animations.event(index, cmd, args, self.expr)
            if cmd in ("EVENT_ACTOR_SET_SPRITE", "EVENT_PLAYER_SET_SPRITE"):
                body += boxes.replace_sheet(self, index, args["spriteSheetId"])
            return body
        if cmd == "EVENT_ACTOR_INVOKE":
            target = self.actor_index(args.get("actorId"))
            if target is None:
                raise Unsupported("invoke requires an NPC interaction script")
            return self.script(self.scene["actors"][target])
        if cmd in actors.COMMANDS:
            return actors.event(self, cmd, args)
        if cmd == "EVENT_CALL_CUSTOM_EVENT":
            key = args.get("customEventId")
            if any(call.key == key for call in self.custom):
                raise Unsupported(f"recursive custom script {key!r}")
            return scripts.invoke(self, key, args, depth)
        raise Unsupported(cmd)

    def block(self, events, depth=0, continuations=None):
        if depth > 24:
            raise CompileError("event nesting exceeds 24 levels")
        body = []
        marks = []
        for event in objects(events, "script"):
            cmd = event.get("command")
            args, children = event.get("args", {}), event.get("children", {})
            if (
                not isinstance(cmd, str)
                or not isinstance(args, dict)
                or not isinstance(children, dict)
            ):
                raise CompileError("invalid event command, args or children")
            if args.get("__comment") or event.get("__comment"):
                continue
            self.count += 1
            if self.count > 16384:
                raise CompileError("expanded event count exceeds 16,384 in one scene")
            resumes = []
            try:
                plugin = self.project.plugins.events.get(cmd)
                if plugin is not None and not isinstance(event, Builtin):
                    body.extend(
                        self.block(plugin.expand(args, children, self.context), depth + 1, resumes)
                    )
                else:
                    body.extend(self.command(cmd, args, children, depth, resumes))
                if resumes:
                    marks.append((len(body), resumes))
            except (Unsupported, PluginError) as exc:
                self.skipped += 1
                self.warn(f"skipped {cmd} ({exc})" if str(exc) != cmd else f"skipped {cmd}")
            if body and body[-1] == "return":
                break
        checkpoints.finish(self, marks, body, continuations)
        return body

    def script(self, obj, key="script"):
        if not obj.get(key, []):
            return []
        token = (id(obj), key)
        if token in self.compiled_scripts:
            return self.compiled_scripts[token]
        if token in self.compiling:
            raise Unsupported(f"recursive actor invocation {obj['id']!r}")
        if len(self.compiling) >= 24:
            raise CompileError("actor invocation nesting exceeds 24 levels")
        # Compilation can be requested by another actor or a reusable
        # script. Resolve all self, locals and helper metadata on the callee.
        caller = self.owner, self.context, self.custom
        self.compiling.add(token)
        self.owner, self.custom = obj["id"], []
        try:
            result = self.compile_script(obj, key)
            self.compiled_scripts[token] = result
            return result
        finally:
            self.compiling.remove(token)
            self.owner, self.context, self.custom = caller

    def compile_script(self, obj, key):
        # Expose only serializable identity, position and dimensions. Plugin
        # expressions cannot traverse the resource graph or its script lists.
        def metadata(item):
            keys = ("id", "name", "type", "x", "y", "width", "height", "direction", "spriteSheetId")
            return {k: item[k] for k in keys if type(item.get(k)) in (str, int, float, bool)}

        kind = (
            "scene"
            if obj is self.scene
            else "actor"
            if any(obj is a for a in self.scene["actors"])
            else "trigger"
        )
        self.context = {
            "entityType": kind,
            "nativeEnabled": bool(self.project.native),
            "entity": metadata(obj),
            "scene": metadata(self.scene),
            "sceneIndex": self.project.scene_index(self.scene["id"]),
        }
        body = self.block(obj.get(key, []))
        if not body:
            return []
        name = self.add_function(body)
        return [f"{name}(mut g)", "if g.next { return }"]

    def add_function(self, body, public=False):
        name = f"event_{len(self.functions)}"
        self.functions.append(function(name, "mut g: game.World", body, public=public))
        return name
