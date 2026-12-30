"""Apply ordered GB Studio engine overlays to an in-memory source tree."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .. import CompileError
from .compiler import SUFFIXES, check_path

HUNK = re.compile(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?: .*)?")
NO_NEWLINE = r"\ No newline at end of file"


def locate(lines, old, target, floor):
    # A previous plugin may have inserted lines. Relocate a complete, unique
    # context in that case, never silently drop context or fuzz a deletion.
    if floor <= target <= len(lines) and lines[target : target + len(old)] == old:
        return target
    if not old:
        raise CompileError("patch insertion is outside its target")
    found = None
    for i in range(floor, len(lines) - len(old) + 1):
        if lines[i] == old[0] and lines[i : i + len(old)] == old:
            if found is not None:
                raise CompileError("ambiguous patch context")
            found = i
    if found is None:
        raise CompileError("patch context does not match the engine source")
    return found


def apply_patch(original: str, patch: str) -> str:
    """Apply one text-only unified diff. File headers never determine a path."""
    lines = original.splitlines(keepends=True)
    records = patch.splitlines(keepends=True)
    i = 0
    while i < len(records) and not records[i].startswith("@@"):
        if not records[i].startswith(("--- ", "+++ ", "diff ", "index ", "Index: ", "===")):
            raise CompileError("expected a single-file unified diff")
        i += 1
    if i == len(records):
        raise CompileError("native patch has no hunks")
    floor = shift = 0
    while i < len(records):
        match = HUNK.fullmatch(records[i].rstrip("\n"))
        if not match:
            raise CompileError("invalid native patch hunk")
        i += 1
        start, length, dest, added = (
            int(value) if value is not None else 1 for value in match.groups()
        )
        if (length and not start) or (added and not dest) or not (length or added):
            raise CompileError("invalid native patch range")
        old, new = [], []
        while i < len(records) and not records[i].startswith("@@"):
            op, text = records[i][0], records[i][1:]
            if op not in " +-":
                raise CompileError("invalid native patch line")
            i += 1
            if i < len(records) and records[i].rstrip("\n") == NO_NEWLINE:
                text = text.removesuffix("\n")
                i += 1
            if op != "+":
                old.append(text)
            if op != "-":
                new.append(text)
            if len(old) > length or len(new) > added:
                raise CompileError("native patch has extra lines or multiple targets")
        if len(old) != length or len(new) != added:
            raise CompileError("native patch hunk length mismatch")
        index = start - bool(length)
        pos = locate(lines, old, index + shift, floor)
        lines[pos : pos + length] = new
        floor = pos + added
        shift = pos - index + added - length
    return "".join(lines)


@dataclass
class Tree:
    files: dict[str, str]
    owners: dict[str, str] = field(default_factory=dict)
    patches: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def merge(self, layers: list[tuple[str, dict[str, str]]]):
        pending = []
        for plugin, sources in layers:
            for path, text in sorted(sources.items()):
                check_path(path)
                if path.endswith(".patch"):
                    pending.append((plugin, path[:-6], text))
                    continue
                if path in self.owners:
                    self.warnings.append(f"plugin {plugin}: {path} replaces {self.owners[path]}")
                self.files[path] = text
                self.owners[path] = plugin

        for plugin, path, text in pending:
            if path not in self.files:
                raise CompileError(
                    f"plugin {plugin}: missing patch target {path}. Supply the base tree with --engine"
                )
            if not path.endswith(tuple(SUFFIXES)):
                raise CompileError(f"plugin {plugin}: unsupported patch target {path}")
            try:
                self.files[path] = apply_patch(self.files[path], text)
            except CompileError as err:
                raise CompileError(f"plugin {plugin}: {path}.patch: {err}") from err
            self.owners[path] = plugin
            self.patches.append({"plugin": plugin, "target": path})
