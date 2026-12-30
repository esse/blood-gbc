"""Bind reusable GB Studio scripts to the actors and variables of each caller."""

from __future__ import annotations

from dataclasses import dataclass, field

from .. import CompileError
from .project import number


def parameters(script, kind):
    definitions = script.get(kind, {})
    if not isinstance(definitions, dict):
        raise CompileError(f"expected a map of script {kind}")
    seen = set()
    for entry in definitions.values():
        if entry is None:
            continue
        if not isinstance(entry, dict):
            raise CompileError(f"invalid script parameter in {kind}")
        name = entry.get("id")
        if not isinstance(name, str) or not name or name in seen:
            raise CompileError(f"missing or duplicate script parameter {name!r}")
        seen.add(name)
        yield name, entry


@dataclass
class Call:
    key: str
    actors: dict[str, int | None] = field(default_factory=dict)
    variables: dict[str, tuple[str, int | None]] = field(default_factory=dict)
    setup: list[str] = field(default_factory=list)

    def capture(self, project, value):
        # A handler installed by this call (input or music) can outlive it.
        # Store evaluated arguments in the World, never in a borrowed frame.
        if project.script_words >= 512:
            raise CompileError("too many script arguments for WRAM (maximum 512)")
        ref = f"g.arguments[{project.script_words}]"
        project.script_words += 1
        self.setup.append(f"{ref} = {value}")
        return ref

    def bind(self, events, script, args):
        def supplied(kind, name):
            key = f"${kind}[{name}]$"
            if key not in args or args[key] in ("", None):
                raise CompileError(f"script {self.key!r} is missing argument {key}")
            return args[key]

        # Resolve all operands in the caller's scope, before shadowing V0 etc.
        for name, _ in parameters(script, "actors"):
            self.actors[name] = events.actor_index(supplied("actor", name))
        for name, spec in parameters(script, "variables"):
            raw = supplied("variable", name)
            mode = spec.get("passByReference", True)
            if mode == "array":
                if isinstance(raw, dict) and "index" in raw:
                    raise CompileError(f"script parameter {name} requires a whole array")
                ref, length = events.array(raw)
                minimum = number(spec.get("length", 1), f"length of {name}", 512, 1)
                if length < minimum:
                    raise CompileError(
                        f"script parameter {name} requires at least {minimum} elements"
                    )
                self.variables[name] = (ref, length)
                continue
            if type(mode) is not bool:
                raise CompileError(f"invalid passByReference mode for {name}")
            is_variable = isinstance(raw, str) or (
                isinstance(raw, dict) and raw.get("type") == "variable"
            )
            if mode and is_variable:
                # A computed element index must keep referring to the original
                # element even if the script modifies the index variable.
                index = raw.get("index") if isinstance(raw, dict) else None
                if isinstance(index, dict) and index.get("type") not in ("number", "constant"):
                    base, _ = events.array(raw)
                    saved = self.capture(events.project, events.expr(index))
                    ref = f"{base}[{saved}.to_u64()]"
                else:
                    ref = events.variable(raw)
            else:
                value = events.variable(raw) if is_variable else events.expr(raw)
                ref = self.capture(events.project, value)
            self.variables[name] = (ref, None)


def invoke(events, key, args, depth):
    script = events.project.asset("script", key)
    call = Call(key)
    call.bind(events, script, args)
    events.custom.append(call)
    try:
        body = events.block(script.get("script", []), depth + 1)
    finally:
        events.custom.pop()
    if not body:
        return []
    # An End event returns from this script only. A scene switch unwinds
    # every caller, using the same flag as a normal scene event.
    name = events.add_function(body)
    return [*call.setup, f"{name}(mut g)", "if g.next { return }"]
