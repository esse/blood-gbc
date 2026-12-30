"""Small headless libretro frontend for independent mGBA and Gambatte checks."""

from __future__ import annotations

import ctypes as c
import os
import struct
from pathlib import Path

import numpy as np


class Game(c.Structure):
    _fields_ = [
        ("path", c.c_char_p),
        ("data", c.c_void_p),
        ("size", c.c_size_t),
        ("meta", c.c_char_p),
    ]


class Descriptor(c.Structure):
    _fields_ = [
        ("flags", c.c_uint64),
        ("ptr", c.c_void_p),
        ("offset", c.c_size_t),
        ("start", c.c_size_t),
        ("select", c.c_size_t),
        ("disconnect", c.c_size_t),
        ("length", c.c_size_t),
        ("space", c.c_char_p),
    ]


class MemoryMap(c.Structure):
    _fields_ = [("descriptors", c.POINTER(Descriptor)), ("count", c.c_uint)]


def find_core(name: str) -> Path | None:
    if path := os.environ.get(f"{name.upper()}_CORE"):
        return Path(path)
    for root in (Path(__file__).resolve().parents[1] / f".tools/{name}/usr/lib", Path("/usr/lib")):
        for pattern in (f"*/libretro/{name}_libretro.so", f"libretro/{name}_libretro.so"):
            if path := next(root.glob(pattern), None):
                return path
    return None


class Libretro:
    """One libretro core instance per process. Memory views expire on close."""

    def __init__(self, path: Path, rom: Path, *, capture_audio=False):
        self.core = c.CDLL(str(path.resolve()))
        self.core.retro_get_memory_data.restype = c.c_void_p
        self.core.retro_get_memory_size.restype = c.c_size_t
        self.buttons = set()
        self.regions = {}
        self.callbacks = []
        self.pixel_format = 0
        self.video = None
        self.audio = bytearray() if capture_audio else None

        def register(name, fn, result, *args):
            callback = c.CFUNCTYPE(result, *args)(fn)
            self.callbacks.append(callback)
            getattr(self.core, f"retro_set_{name}")(callback)

        register("environment", self.environment, c.c_bool, c.c_uint, c.c_void_p)
        register("video_refresh", self.capture, None, c.c_void_p, c.c_uint, c.c_uint, c.c_size_t)
        register("audio_sample", self.sample, None, c.c_int16, c.c_int16)
        register("audio_sample_batch", self.batch, c.c_size_t, c.c_void_p, c.c_size_t)
        register("input_poll", lambda: None, None)
        register(
            "input_state",
            lambda p, d, i, key: int(key in self.buttons),
            c.c_int16,
            *([c.c_uint] * 4),
        )
        self.core.retro_init()
        self.core.retro_load_game.restype = c.c_bool
        self.data = c.create_string_buffer(rom.read_bytes())
        game = Game(
            os.fsencode(rom.resolve()), c.cast(self.data, c.c_void_p), len(self.data) - 1, None
        )
        if not self.core.retro_load_game(c.byref(game)):
            self.core.retro_deinit()
            raise RuntimeError(f"{path.name} refused {rom}")

    def environment(self, command, ptr):
        if command == 3:  # GET_CAN_DUPE (a null buffer repeats the previous frame)
            c.c_bool.from_address(ptr).value = True
            return True
        if command == 15:  # GET_VARIABLE
            var = (c.c_char_p * 2).from_address(ptr)
            if var[0] == b"gambatte_gbc_color_correction":
                var[1] = b"disabled"
                return True
        if command == 10:  # SET_PIXEL_FORMAT
            self.pixel_format = c.c_int.from_address(ptr).value
            return self.pixel_format in (0, 1, 2)
        if command == 0x10000 | 36:  # SET_MEMORY_MAPS
            mapping = MemoryMap.from_address(ptr)
            for i in range(mapping.count):
                d = mapping.descriptors[i]
                if d.ptr and d.start in (0xC000, 0xD000, 0xFE00):
                    self.regions[d.start] = (c.c_uint8 * d.length).from_address(d.ptr + d.offset)
            return True
        return False

    def _wram_parts(self, address: int, size: int):
        # Both cores expose fixed WRAM and the active bank separately. An
        # allocation may cross $D000 even though a host memory view cannot.
        if not 0xC000 <= address <= address + size <= 0xE000:
            raise ValueError("outside cartridge work RAM")
        while size:
            offset = address & 0xFFF
            length = min(size, 4096 - offset)
            yield self.regions[address - offset], offset, length
            address += length
            size -= length

    def read_wram(self, address: int, size: int) -> bytes:
        return b"".join(
            bytes(bank[start : start + n]) for bank, start, n in self._wram_parts(address, size)
        )

    def write_wram(self, address: int, data: bytes):
        for bank, start, n in self._wram_parts(address, len(data)):
            bank[start : start + n] = data[:n]
            data = data[n:]

    @property
    def save_ram(self):
        # RETRO_MEMORY_SAVE_RAM. This view expires when the game unloads.
        ptr = self.core.retro_get_memory_data(0)
        size = self.core.retro_get_memory_size(0)
        if not ptr or not size:
            raise RuntimeError("no cartridge save RAM")
        return (c.c_uint8 * size).from_address(ptr)

    def sample(self, left, right):
        if self.audio is not None:
            self.audio.extend(struct.pack("=hh", left, right))

    def batch(self, data, count):
        if self.audio is not None and data:
            self.audio.extend(c.string_at(data, count * 4))
        return count

    def capture(self, pixels, width, height, pitch):
        if pixels:
            self.video = (c.string_at(pixels, pitch * height), width, height, pitch)

    @property
    def rgb(self):
        raw, width, height, pitch = self.video
        dtype = np.uint32 if self.pixel_format == 1 else np.uint16
        frame = np.frombuffer(raw, dtype).reshape(height, pitch // np.dtype(dtype).itemsize)[
            :, :width
        ]
        # Compare on the native RGB555 grid regardless of libretro pixel format.
        shifts = {0: (10, 5, 0), 1: (19, 11, 3), 2: (11, 6, 0)}[self.pixel_format]
        return np.stack([((frame >> shift) & 31) << 3 for shift in shifts], axis=-1).astype(
            np.uint8
        )

    def advance(self, frames, *buttons):
        keys = {"b": 0, "select": 2, "start": 3, "up": 4, "down": 5, "left": 6, "right": 7, "a": 8}
        self.buttons = {keys[name] for name in buttons}
        for _ in range(frames):
            self.core.retro_run()

    def submit(self, mode: int, data: bytes, limit=400) -> bytes:
        """Same cartridge mailbox as the PyBoy tests, backed by the core's WRAM."""
        ram = self.regions[0xC000]
        assert ram[0x1FF] == 2
        ram[0x100 : 0x100 + len(data)] = data
        ram[0x1FE], ram[0x1FF] = mode, 1
        for _ in range(limit):
            self.advance(1)
            assert ram[0xA1] == 0
            if ram[0x1FF] == 2:
                return bytes(ram[0x100:0x200])
        raise AssertionError(f"libretro timeout in mode {mode} with {data!r}")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.regions.clear()
        self.core.retro_unload_game()
        self.core.retro_deinit()


if __name__ == "__main__":
    for name in ("mgba", "gambatte"):
        core = find_core(name)
        if not core or not core.is_file():
            raise SystemExit(f"install libretro-{name} or set {name.upper()}_CORE")
        print(f"{name}: {core}")
