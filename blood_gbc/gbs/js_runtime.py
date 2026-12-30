"""Opt-in QuickJS execution for GB Studio event plugins."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from .. import CompileError
from .event_js import UNDEFINED, Expansion, PluginError, structure_loops
from .js_modules import bundle


class JavaScript:
    """One bounded worker per import, with a persistent realm for each module."""

    def __init__(self):
        self.folders = {}
        self.counter = 0

    def __enter__(self):
        if not importlib.util.find_spec("quickjs"):
            raise CompileError("install blood-gbc[javascript] to use --javascript")
        self.tmp = tempfile.TemporaryDirectory(prefix="blood-quickjs-")
        self.executor = ThreadPoolExecutor(max_workers=1)
        worker = Path(__file__).with_name("_js_worker.py")
        try:
            self.process = subprocess.Popen(
                [sys.executable, "-I", "-B", worker],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env={k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ},
                cwd=self.tmp.name,
            )
        except OSError:
            self.tmp.cleanup()
            self.executor.shutdown()
            raise
        return self

    def __exit__(self, *_):
        self.process.kill()
        self.process.wait()
        self.executor.shutdown()
        self.process.stdin.close()
        self.process.stdout.close()
        self.tmp.cleanup()

    def exchange(self, line):
        self.process.stdin.write(line)
        self.process.stdin.flush()
        return self.process.stdout.readline(4 * 1024 * 1024 + 1)

    def request(self, action, key, **params):
        try:
            payload = json.dumps(
                {"action": action, "id": key, **params}, allow_nan=False, separators=(",", ":")
            )
            if len(payload) > 16 * 1024 * 1024:
                raise PluginError("oversized JavaScript input")
            future = self.executor.submit(self.exchange, payload.encode() + b"\n")
            response = future.result(timeout=5)
            if not response.endswith(b"\n"):
                self.process.kill()
                raise PluginError("JavaScript worker stopped or exceeded its output limit")
            reply = json.loads(response)
            if "error" in reply:
                raise PluginError(reply["error"])
            return reply["result"]
        except TimeoutError as exc:
            self.process.kill()
            raise PluginError("JavaScript worker timed out") from exc
        except (ValueError, KeyError, TypeError, RecursionError, BrokenPipeError) as exc:
            raise PluginError(f"JavaScript communication failed: {exc}") from exc

    def read_event(self, path):
        if path.parent not in self.folders:
            folder = len(self.folders)
            self.request("files", folder, files=bundle(path.parent))
            self.folders[path.parent] = folder
        self.counter += 1
        event_id = self.request(
            "load", self.counter, folder=self.folders[path.parent], entry=path.name
        )
        return RuntimeEvent(event_id, self, self.counter)


@dataclass
class RuntimeEvent:
    id: str
    runtime: JavaScript
    key: int

    def expand(self, args, branches, context=None):
        calls = self.runtime.request(
            "compile", self.key, args=args, children=branches, context=context or {}
        )
        try:
            return Trace(context).expand(calls)
        except (
            ValueError,
            KeyError,
            TypeError,
            ArithmeticError,
            RecursionError,
            IndexError,
        ) as exc:
            raise PluginError("invalid JavaScript helper argument") from exc


class Trace(Expansion):
    """Replay typed helper arguments through the same lowering used by static plugins."""

    def __init__(self, context):
        super().__init__({}, context)
        self.refs = {}
        self.scripts = {}
        self.stack = []

    def expand(self, calls):
        self.trace(calls, 0)
        if self.stack:
            raise PluginError("unbalanced plugin stack")
        return structure_loops(self.events)

    def decode(self, arg, depth):
        tag = arg[0]
        if tag == "value":
            return arg[1]
        if tag == "undefined":
            return UNDEFINED
        if tag == "ref":
            return self.refs[arg[1]]
        if tag == "branch":
            saved = self.actor, self.events, self.stack
            self.events, self.stack = [], []
            try:
                self.trace(arg[1], depth + 1)
                if self.stack:
                    raise PluginError("unbalanced stack in plugin branch")
                return self.events
            finally:
                self.actor, self.events, self.stack = saved
        raise PluginError("unknown JavaScript helper argument")

    def trace(self, calls, depth):
        if depth > 24 or not isinstance(calls, list):
            raise PluginError("invalid or deeply nested JavaScript helper calls")
        for key, name, args in calls:
            self.remaining -= 1
            if self.remaining < 0:
                raise PluginError("JavaScript helper call limit exceeded")
            values = [self.decode(arg, depth) for arg in args]
            if name in ("_addComment", "_addNL"):
                continue
            if name == "_compileSubScript" and values[0] == "state":
                self.scripts[f"blood_sub_{key}"] = self.path(values[1])
            elif name == "_stackPushConst":
                self.stack.append(values[0])
            elif name in ("_stackPushVar", "_stackPushVariable", "_stackPushReference"):
                kind = "reference" if name == "_stackPushReference" else "variable"
                self.stack.append({"type": kind, "value": values[0]})
            elif name == "_stackPop":
                count = values[0]
                if type(count) is not int or count < 0 or count > len(self.stack):
                    raise PluginError("invalid plugin stack pop")
                if count:
                    del self.stack[-count:]
            elif name == "_callNative":
                self.native(values[0])
            elif name == "_setConstMemInt8" and values[0] in ("plat_next_state", "adv_next_state"):
                mode, state, transition = self.state(values[1], values[0])
                if transition != "STATE":
                    raise PluginError("expected an engine state")
                self.emit(mode + "_STATE_SET", state=state)
            else:
                self.refs[key] = self.call(name, values)

    @staticmethod
    def state(symbol, function):
        match = re.fullmatch(r"(PLATFORM|ADVENTURE)_([A-Z]+)_(INIT|END|READY|STATE)", symbol)
        if not match or not function.startswith(match[1][:3].lower()):
            raise PluginError("unknown or mismatched state symbol")
        mode = "PLATFORMER" if match[1] == "PLATFORM" else "ADVENTURE"
        return mode, match[2].lower(), match[3]

    def native(self, function):
        if function in (
            "plat_callback_attach",
            "adv_callback_attach",
            "plat_callback_detach",
            "adv_callback_detach",
        ):
            attach = function.endswith("_attach")
            label = self.stack[-3 if attach else -1]
            mode, state, phase = self.state(label, function)
            event = state + {"INIT": "Start", "END": "End", "READY": "Ready"}[phase]
            if attach:
                bank, pointer = self.stack[-2:]
                key = pointer.removeprefix("_")
                if bank != "___bank_" + key or key not in self.scripts:
                    raise PluginError("unknown plugin callback script")
                self.emit(
                    "SET_" + mode + "_CALLBACK_SCRIPT", {"script": self.scripts[key]}, event=event
                )
            else:
                self.emit("REMOVE_" + mode + "_CALLBACK_SCRIPT", event=event)
        else:
            if not self.context.get("nativeEnabled"):
                raise PluginError(
                    f"unsupported native call {function!r}. Enable --native with engine sources"
                )
            self.emit("NATIVE_CALL", function=function, values=list(self.stack))
