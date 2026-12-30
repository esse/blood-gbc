"""Lay out SDCC controller segments that execute at the same SM83 addresses."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .. import CompileError
from .image import MAX_BANKS, ROM


@dataclass
class Layout:
    """Common code is mirrored, writable data is linked once for every bank."""

    selector: int
    files: dict[str, str] = field(default_factory=dict)
    routes: dict[int, str] = field(default_factory=dict)
    names: list[str] = field(default_factory=list)
    common: int = 0
    lengths: list[int] = field(default_factory=list)
    banks: dict[str, int] = field(default_factory=dict)

    @classmethod
    def read(cls, groups, selector, files, fields):
        if not isinstance(groups, list) or len(groups) > 128:
            raise CompileError("expected up to 128 native controller groups")
        if type(selector) is not int or not 0 <= selector < fields:
            raise CompileError("native selector_word must be an index in the state slice")
        layout = cls(selector)
        for index, group in enumerate(groups, 1):
            area = f"CTRL{index}"
            if not isinstance(group, dict):
                raise CompileError("expected a native controller group")
            sources, scenes = group.get("sources"), group.get("scenes")
            if (
                not isinstance(sources, list)
                or not sources
                or not isinstance(scenes, list)
                or not scenes
            ):
                raise CompileError("each native controller group needs sources and scenes")
            for path in sources:
                if not isinstance(path, str) or path not in files or path in layout.files:
                    raise CompileError(f"unknown or duplicate native controller source {path!r}")
                layout.files[path] = area
            for scene in scenes:
                if type(scene) is not int or not 0 <= scene < 256 or scene in layout.routes:
                    raise CompileError(f"invalid or duplicate native scene index {scene!r}")
                layout.routes[scene] = area
            layout.names.append(area)
        return layout

    def probe(self):
        # The probe map supplies exact area sizes, including SDCC's linked
        # library routines. Its overlapping IHX bytes are never loaded.
        return [f"-Wl-b_{area}={hex((i << 16) + ROM)}" for i, area in enumerate(self.names, 1)]

    def place(self, symbols):
        try:
            self.common = symbols["s__INITIALIZER"] + symbols["l__INITIALIZER"] - ROM
            sizes = {area: symbols["l__" + area] for area in self.names}
        except KeyError as err:
            raise CompileError(f"missing native linker area {err.args[0]}") from err
        if not 0 < self.common <= ROM:
            raise CompileError("shared native code exceeds one 16 KiB bank")
        locations = {}
        # First-fit decreasing keeps small combinations in one bank and
        # gives each large controller the rest of a whole bank if necessary.
        for area in sorted(self.names, key=lambda a: -sizes[a]):
            size = sizes[area]
            if size > ROM - self.common:
                source = next(name for name, value in self.files.items() if value == area)
                raise CompileError(
                    f"native controller {source} uses {size} bytes with {self.common} shared, "
                    "exceeding one 16 KiB bank"
                )
            bank = next(
                (i for i, used in enumerate(self.lengths) if size + used <= ROM),
                len(self.lengths),
            )
            if bank == len(self.lengths):
                if bank >= MAX_BANKS:
                    raise CompileError(f"native engine needs more than {MAX_BANKS} banks")
                self.lengths.append(self.common)
            self.banks[area] = bank
            # ASlink uses the high word for logical bank numbers. The IHX
            # writer flattens those numbers into contiguous 16 KiB chunks.
            locations[area] = ((bank + 1) << 16) + ROM + self.lengths[bank]
            self.lengths[bank] += size
        return [f"-Wl-b_{area}={hex(locations[area])}" for area in self.names]

    def selectors(self):
        lookup = bytearray(max(self.routes) + 1)
        for scene, area in self.routes.items():
            lookup[scene] = self.banks[area]
        return bytes(lookup)

    def event_banks(self, entries, symbols):
        if not isinstance(entries, dict):
            raise CompileError("expected native event names and entry numbers")
        table = bytearray(256)
        seen = set()
        for name, entry in entries.items():
            if (
                not isinstance(name, str)
                or name not in symbols
                or type(entry) is not int
                or not 0 <= entry < 256
                or entry in seen
            ):
                raise CompileError(f"invalid native event entry {name!r}")
            seen.add(entry)
            bank = symbols[name] >> 16
            if bank > len(self.lengths):
                raise CompileError(f"invalid native function bank for {name!r}")
            table[entry] = bank
        return bytes(table).rstrip(b"\0")

    def check_references(self, path, text, symbols):
        # A plain SM83 CALL can target shared code or the currently mapped
        # bank. Do not silently link a direct call to a different overlay.
        own = self.banks[self.files[path]]
        for name in re.findall(r"^S _(\w+) Ref", text, re.MULTILINE):
            target = symbols.get(name, 0) >> 16
            if target and target != own + 1:
                raise CompileError(
                    f"{path} references {name} in a different native bank, "
                    "move the shared function or constant to a common source file"
                )
