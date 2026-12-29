"""Small SM83 emission primitives. All multi-byte values are little endian."""

from __future__ import annotations

from dataclasses import dataclass

from . import CompileError


@dataclass(frozen=True)
class Value:
    size: int
    # Integers are immediates. A string is either WRAM storage or a relocation.
    place: int | str
    address: bool = False

    def part(self, start: int, size: int) -> Value:
        if start + size > self.size or start < 0:
            raise CompileError("field exceeds its storage")
        if isinstance(self.place, int):
            return Value(size, (self.place >> (8 * start)) & ((1 << (size * 8)) - 1))
        if self.address:
            if start:
                raise CompileError("cannot slice a relocation at a nonzero offset")
            return Value(size, self.place, True)
        return Value(size, self.place + (f" + {start}" if start else ""))

    def byte(self, index: int = 0) -> str:
        if index >= self.size:
            return "0"
        if isinstance(self.place, int):
            return str((self.place >> (8 * index)) & 255)
        if self.address:
            return (f"LOW({self.place})", f"HIGH({self.place})")[index] if index < 2 else "0"
        return f"[{self.place} + {index}]" if index else f"[{self.place}]"


class Asm:
    def __init__(self) -> None:
        self.lines = []
        self.serial = 0
        self.helpers = set()

    def emit(self, *lines: str) -> None:
        self.lines.extend(f"    {line}" for line in lines)

    def label(self, name: str) -> None:
        self.lines.append(f"{name}:")

    def fresh(self) -> str:
        self.serial += 1
        return f".L{self.serial}"

    def load(self, src: Value, index: int = 0) -> None:
        self.emit(f"ld a, {src.byte(index)}")

    def save(self, dest: Value, index: int = 0) -> None:
        self.emit(f"ld {dest.byte(index)}, a")

    def pair(self, pair: str, src: Value) -> None:
        if isinstance(src.place, int):
            self.emit(f"ld {pair}, {src.place & 65535}")
        elif src.address:
            self.emit(f"ld {pair}, {src.place}")
        else:
            self.load(src)
            self.emit(f"ld {pair[1]}, a")
            self.load(src, 1)
            self.emit(f"ld {pair[0]}, a")

    def copy(self, dest: Value, src: Value) -> None:
        if dest.size != src.size:
            raise CompileError(f"mismatched copy ({src.size} to {dest.size} bytes)")
        if not dest.size or dest == src:
            return
        if dest.size >= 4 and isinstance(src.place, str) and not src.address:
            self.emit(
                f"ld de, {src.place}", f"ld hl, {dest.place}", f"ld bc, {src.size}", "call Copy"
            )
            return
        if dest.size >= 4 and src.place == 0:
            self.emit(f"ld hl, {dest.place}", f"ld bc, {dest.size}", "call Clear")
            return
        for i in range(dest.size):
            self.load(src, i)
            self.save(dest, i)


def data_lines(data: bytes) -> list[str]:
    return [
        "    db " + ", ".join(f"${b:02x}" for b in data[start : start + 16])
        for start in range(0, len(data), 16)
    ]
