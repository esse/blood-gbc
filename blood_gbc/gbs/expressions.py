"""Parse GB Studio expression strings into ordinary ScriptValue nodes."""

from __future__ import annotations

import math
import re

from .. import CompileError
from ..art import byte_literal
from ..driver import PACKAGE
from .project import number, objects
from .source import function, indent

TOKEN = re.compile(
    r"\$[a-zA-Z0-9_-]+\$|@(?:engine::)?[a-zA-Z0-9_-]+@"
    r"|0[xX][a-fA-F0-9]+|0[bB][01]+|\d+|[a-zA-Z][a-zA-Z0-9]*"
    r"|<<|>>|==|!=|>=|<=|&&|\|\||[-+*/^%&|~!(),<>\[\]]"
)
BINARY = {
    "||": (3, "or"),
    "&&": (4, "and"),
    "|": (5, "bor"),
    "^": (6, "bxor"),
    "&": (7, "band"),
    "==": (8, "eq"),
    "!=": (8, "ne"),
    "<": (9, "lt"),
    ">": (9, "gt"),
    "<=": (9, "lte"),
    ">=": (9, "gte"),
    "<<": (10, "shl"),
    ">>": (10, "shr"),
    "+": (11, "add"),
    "-": (11, "sub"),
    "*": (12, "mul"),
    "/": (12, "div"),
    "%": (12, "mod"),
}
PREFIX = {"-": "neg", "~": "bNOT", "!": "not"}
UNARY = ("abs", "isqrt", "neg", "rnd", "bNOT", "not")
PAIRS = ("min", "max", "atan2", "div", "mod", "shr", "shl")


class Parser:
    """Precedence climbing, with bounded input and recursion even for invalid projects."""

    def __init__(self, source):
        if not isinstance(source, str) or len(source) > 4096:
            raise CompileError("expected an expression string of up to 4096 characters")
        self.source = "".join(source.split()) or "0"
        self.offset = 0
        self.advance()

    def advance(self):
        if self.offset == len(self.source):
            self.token = ""
            return
        match = TOKEN.match(self.source, self.offset)
        if not match:
            raise CompileError(f"invalid expression token at character {self.offset + 1}")
        self.token = match[0]
        self.offset = match.end()

    def take(self, expected=None):
        token = self.token
        if not token or (expected and token != expected):
            raise CompileError(f"expected {expected or 'a value'} in expression, got {token!r}")
        self.advance()
        return token

    def expression(self, depth=0, minimum=0):
        if depth > 32:
            raise CompileError("expression nesting exceeds 32 levels")
        token = self.take()
        if token in PREFIX:
            value = {"type": PREFIX[token], "value": self.expression(depth + 1, 14)}
        elif token == "(":
            value = self.expression(depth + 1)
            self.take(")")
        elif token.startswith("$"):
            value = {"type": "variable", "value": token[1:-1]}
            if self.token == "[":
                self.take()
                value["index"] = self.expression(depth + 1)
                self.take("]")
        elif token.startswith("@"):
            value = {"type": "constant", "value": token[1:-1]}
        elif token.lower() in ("true", "false"):
            value = {"type": token.lower()}
        elif token[0].isdigit():
            if len(token) > 18:
                raise CompileError("integer literal too large in expression")
            n = int(token, 0 if token.lower().startswith(("0x", "0b")) else 10)
            if n > 65535:
                raise CompileError("integer literal exceeds 16 bits in expression")
            value = {"type": "number", "value": n if n < 32768 else n - 65536}
        elif token in ("min", "max", "atan2", "neg", "abs", "isqrt", "rnd", "len"):
            self.take("(")
            a = self.expression(depth + 1)
            if token in PAIRS:
                self.take(",")
                value = {"type": token, "valueA": a, "valueB": self.expression(depth + 1)}
            elif token == "len":
                if a["type"] != "variable" or "index" in a:
                    raise CompileError("len expects an array variable in expression")
                value = {"type": "len", "value": a["value"]}
            else:
                value = {"type": token, "value": a}
            self.take(")")
        else:
            raise CompileError(f"unexpected expression token {token!r}")
        while self.token in BINARY:
            priority, op = BINARY[self.token]
            if priority < minimum:
                break
            self.take()
            right = self.expression(depth + 1, priority + 1)
            value = {"type": op, "valueA": value, "valueB": right}
        return value


def parse(source):
    parser = Parser(source)
    result = parser.expression()
    if parser.token:
        raise CompileError(f"unexpected trailing expression token {parser.token!r}")
    return result


def helpers():
    # GBVM clamps the vector to one visible screen of tiles. Build the first
    # quadrant from the definition of a turn, then reflect it on the cartridge.
    table = bytes(
        round(math.atan2(y, x) * 256 / math.tau) if x else 64 for x in range(20) for y in range(18)
    )
    source = (PACKAGE / "template/script_math.blood").read_text()
    return source.replace("ANGLE_TABLE", byte_literal(table))


def data_table(events, args):
    data = args.get("data", {})
    if not isinstance(data, dict) or not isinstance(data.get("variables", []), list):
        raise CompileError("expected a data table with a list of variables")
    columns = data.get("variables", [])
    rows = objects(data.get("rows", []), "data table rows")
    if not columns or not rows:
        return []
    if len(columns) * len(rows) > 4096:
        raise CompileError("data table exceeds 4096 words")
    payload = bytearray()
    for row in rows:
        values = row.get("values", [])
        if not isinstance(values, list):
            raise CompileError("expected a list of data table values")
        for i in range(len(columns)):
            value = values[i] if i < len(values) else None
            if isinstance(value, dict):
                if value.get("type") == "constant":
                    value = events.constant(value.get("value"))
                elif value.get("type") == "number":
                    value = value.get("value")
            n = number(0 if value is None else value, "data table value", 65535, -32768)
            payload.extend((n & 65535).to_bytes(2, "little"))
    # Determine the row before writing any columns. The index variable may
    # itself be one of the outputs. Invalid indices leave every output alone.
    name = f"data_{events.count}"
    raw = byte_literal(payload)
    events.functions.append(
        function(
            name,
            "offset: u16",
            [
                f"let lo = gbc.Console.lookup(offset, {raw})",
                f"let hi = gbc.Console.lookup(offset + 1, {raw})",
                "(lo.to_u16() | (hi.to_u16() << 8)).to_i16()",
            ],
            "i16",
        )
    )
    index = events.variable(args.get("indexVariable"))
    lines = [f"let row = {index}.to_u16() * {2 * len(columns)}"]
    lines.extend(f"{events.variable(col)} = {name}(row + {i * 2})" for i, col in enumerate(columns))
    return [f"if {index}.to_u16() < {len(rows)} {{", *indent(lines), "}"]


def random_value(events, args):
    events.project.random = True
    low = number(args.get("minValue", 0), "random minimum", 32767, -32768)
    if "range" in args:
        length = number(args["range"], "random range", 32768, 1)
    else:
        high = number(args.get("maxValue", 0), "random maximum", 32767, -32768)
        length = min(32767, max(0, high - low)) + 1
    events.project.script_math = True
    return f"({low}i16 + game.expr_rnd({length}u16.to_i16()))"


def rate_limit(events, args, children, depth):
    events.project.rate_limits = True
    units = args.get("units", "time")
    if units not in ("time", "frames"):
        raise CompileError(f"unknown rate limit units {units!r}")
    value = args.get(units, 0.5 if units == "time" else 30)
    if isinstance(value, dict):
        if value.get("type") == "constant":
            value = events.constant(value.get("value"))
        elif value.get("type") == "number":
            value = value.get("value")
    if units == "time":
        if type(value) not in (int, float) or not 0 <= value <= 32767 / 60:
            raise CompileError("rate limit duration must be in 0..32767 frames")
        value = math.ceil(value * 60)
    frames = number(value, "rate limit duration", 32767)
    timer = events.variable(args.get("variable"))
    body = events.block(children.get("true", []), depth + 1)
    return [
        f"if gbc.Console.frames() + g.frame_offset - {timer}.to_u16() < 32768 {{",
        f"    {timer} = (gbc.Console.frames() + g.frame_offset + {frames}).to_i16()",
        *indent(body),
        "}",
    ]
