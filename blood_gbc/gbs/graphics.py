"""Pack scene images and GB Studio metasprite frames into native CGB tile data."""

from __future__ import annotations

from dataclasses import dataclass

from .. import CompileError
from ..art import Patterns, palettes_for, rgb555, tile_upload
from .project import Project, number, objects, unpack

DEFAULTS = {
    "dmg": "E0F8CF 86C06C 306850 071821",
    "default-bg-1": "F8E8C8 D89048 A82820 301850",
    "default-bg-2": "E0F8A0 78C838 488818 081800",
    "default-bg-3": "F8D8A8 E0A878 785888 002030",
    "default-bg-4": "B8D0D0 D880D8 8000A0 380000",
    "default-bg-5": "F8F8B8 90C8C8 486878 082048",
    "default-bg-6": "F8D8B0 78C078 688840 583820",
    "default-ui": "F8F8B8 90C8C8 486878 082048",
    "default-sprite": "F8F0E0 D88078 B05010 000000",
}


def color555(r, g, b, _alpha):
    return r >> 3 | (g >> 3) << 5 | (b >> 3) << 10


def brightness(rgb):
    return 3 * (rgb & 31) + 6 * ((rgb >> 5) & 31) + (rgb >> 10)


def shade(_r, green, _b, _a):
    return 3 if green < 65 else 2 if green < 130 else 1 if green < 205 else 0


def sprite_shade(r, g, b, a):
    if (g > 249 and r < 180 and b < 20) or (b >= 200 and g < 20) or a < 200:
        return 0
    return 1 if g >= 205 else 2 if g >= 130 else 3


def crop(image, x, y, convert):
    if x < 0 or y < 0 or x + 8 > image.width or y + 8 > image.height:
        raise CompileError(f"8x8 tile at ({x}, {y}) is outside the PNG")
    pixels = image.load()
    return tuple(convert(*pixels[i, j]) for j in range(y, y + 8) for i in range(x, x + 8))


def lookup(seq, index, default):
    if not isinstance(seq, list):
        raise CompileError("expected an array of palette IDs")
    return (seq[index] if index < len(seq) else None) or default


def palette(project, scene, slot, obj=False):
    settings = project.settings
    default = "default-sprite" if obj else "dmg"
    field = "defaultSpritePaletteIds" if obj else "defaultBackgroundPaletteIds"
    fallback = lookup(settings.get(field, []), slot, default)
    key = lookup(scene.get("spritePaletteIds" if obj else "paletteIds", []), slot, fallback)
    if scene.get("colorModeOverride", "none") == "mono" or (
        scene.get("colorModeOverride", "none") in ("none", "inherit")
        and settings.get("colorMode") == "mono"
    ):
        key = "dmg"
    values = palette_values(project, key)
    if obj:
        # Transparent, light, middle, dark. GB Studio leaves one shade unused.
        values = [values[0], values[0], values[1], values[3]]
    return values


def palette_values(project, key):
    colors = project.assets["palette"].get(key, {}).get("colors")
    if colors is None:
        if key not in DEFAULTS:
            raise CompileError(f"missing palette {key!r}")
        colors = DEFAULTS[key].split()
    if (
        not isinstance(colors, list)
        or len(colors) != 4
        or not all(isinstance(s, str) for s in colors)
    ):
        raise CompileError(f"palette {key!r} must have four colors")
    return [rgb555(s.removeprefix("#")) for s in colors]


def window_palette(project, palettes):
    for slot in reversed(range(8)):
        if slot not in palettes:
            key = project.settings.get("defaultUIPaletteId") or "default-ui"
            palettes[slot] = palette_values(project, key)
            return slot
    # A full scene has to share colors with the window. The font uses shades
    # 0 and 3. Complete sparse automatic palettes without changing any tiles.
    for colors in palettes.values():
        if len(colors) < 4:
            ink = 0 if brightness(colors[0]) >= 155 else 0x7FFF
            colors.extend([ink] * (4 - len(colors)))

    def contrast(slot):
        shades = palettes[slot]
        return abs(brightness(shades[0]) - brightness(shades[3]))

    return max(reversed(range(8)), key=contrast)


def tilemap_tiles(project, scene, size):
    tilemap = scene["tilemap"]
    tiles = []
    attrs = []
    for snapshot in objects(tilemap.get("tilesets"), "tilesets"):
        key = snapshot.get("id")
        image = project.image("tileset", key)
        w, h = image.width // 8, image.height // 8
        if w != snapshot.get("width") or h != snapshot.get("height"):
            raise CompileError(f"tileset {key!r} dimensions changed since the scene was saved")
        for y in range(h):
            for x in range(w):
                tiles.append(crop(image, x * 8, y * 8, shade))
        attrs += unpack(project.asset("tileset", key).get("tileColors"), w * h, "tileset colors")
    cells = [0] * size
    for layer in objects(tilemap.get("layers"), "tilemap layers"):
        if not layer.get("visible", True):
            continue
        if layer.get("autotiles"):
            project.warn(f"{scene['label']}: using saved tile values for autotiles")
        for i, index in enumerate(unpack(layer.get("tiles"), size, "map layer", tilemap=True)):
            if index > len(tiles):
                raise CompileError(f"tilemap index {index} exceeds the tileset")
            if index:
                cells[i] = index
    colors = (
        unpack(tilemap.get("tileColors"), size, "tilemap colors")
        if tilemap.get("tileColors")
        else [attrs[i - 1] if i else 0 for i in cells]
    )
    return [tiles[i - 1] if i else (0,) * 64 for i in cells], colors


@dataclass
class Background:
    width: int
    height: int
    pairs: bytes
    bitmap: bytes
    palettes: dict[int, list[int]]
    collisions: bytes

    @classmethod
    def load(cls, project, scene):
        auto = False
        if scene.get("tilemap"):
            w, h = number(scene.get("width"), "width"), number(scene.get("height"), "height")
            tiles, attrs = tilemap_tiles(project, scene, w * h)
        else:
            key = scene.get("backgroundId")
            image = project.image("background", key)
            if image.getextrema()[3] != (255, 255):
                raise CompileError("background PNG must be opaque")
            w, h = image.width // 8, image.height // 8
            item = project.asset("background", key)
            auto = item.get("autoColor", False)
            attrs = unpack(scene.get("tileColors") or item.get("tileColors"), w * h, "tile colors")
            tiles = [
                crop(image, x * 8, y * 8, color555 if auto else shade)
                for y in range(h)
                for x in range(w)
            ]
        if (scene.get("width", w), scene.get("height", h)) != (w, h):
            raise CompileError(f"scene dimensions disagree with the {w}x{h} background")
        if w < 20 or h < 18 or w * h > 16380:
            raise CompileError("a scene must cover the 20x18 screen and fit 16,380 tiles")
        if auto:
            if any(len(set(t)) > 4 for t in tiles):
                raise CompileError(
                    "automatic background has a tile with more than four RGB555 colors"
                )
            # GB Studio index zero is the lightest color.
            groups = palettes_for(tiles)
            palettes = {
                i: sorted(group, key=brightness, reverse=True) for i, group in enumerate(groups)
            }
        else:
            palettes = {n: palette(project, scene, n) for n in sorted({v & 7 for v in attrs})}
        patterns = Patterns()
        pairs = bytearray()
        for tile, attr in zip(tiles, attrs, strict=True):
            if auto:
                p = next(i for i, group in palettes.items() if set(tile).issubset(group))
                tile = [palettes[p].index(v) for v in tile]
            else:
                p = attr & 7
            index, flags = patterns.add("".join(map(str, tile)))
            pairs.extend(
                (
                    index if index < 256 else index - 128,
                    p | (8 if index < 256 else 0) | (flags ^ (attr & 0xE0)),
                )
            )
        collisions = bytes(unpack(scene.get("collisions"), w * h, "collisions"))
        extra = {c & 0xF0 for c in collisions} - {0}
        if scene["mode"] == "SHMUP":
            project.shooter_walls |= any(c & 15 for c in collisions)
        if scene["mode"] == "PLATFORM":
            project.ladders |= 16 in extra
            project.slopes |= bool(extra.intersection(range(32, 113, 16)))
            extra.difference_update(range(16, 113, 16))
        if extra:
            project.warn(
                f"{scene['label']}: only the four directional collision bits affect movement"
            )
        return cls(w, h, bytes(pairs), bytes(patterns.bitmap), palettes, collisions)


class Graphics:
    """One VRAM allocation per scene. Keep the shared ASCII font in bank zero."""

    def __init__(self, project: Project, scene: dict):
        self.project = project
        self.scene = scene
        self.bg = Background.load(project, scene)
        self.sprites = Patterns()
        self.obj = set()
        self.ui = window_palette(project, self.bg.palettes)

    def upload(self):
        lines = []
        obj = {n: palette(self.project, self.scene, n, True) for n in sorted(self.obj)}
        for name, slots in (("bg", self.bg.palettes), ("obj", obj)):
            for p, colors in slots.items():
                for j, value in enumerate(colors):
                    lines.append(f"    gbc.Console.{name}_color({4 * p + j}, 0x{value:04x})")
        lines.extend(tile_upload("tiles_alt", 0, self.bg.bitmap[:4096]))
        lines.extend(tile_upload("tiles", 128, self.bg.bitmap[4096:]))
        lines.extend(tile_upload("tiles", 0, self.sprites.bitmap[:512]))
        lines.extend(tile_upload("tiles", self.extra_base, self.sprites.bitmap[512:]))
        return lines

    @property
    def extra_base(self):
        return 128 + max(0, len(self.bg.bitmap) // 16 - 256)

    def piece(self, rows, x, y, flags):
        if not any(rows):
            return b""
        index, mirror = self.sprites.add("".join(map(str, rows)))
        if index >= 32:
            index = self.extra_base + index - 32
        if index >= 256:
            raise CompileError("sprite patterns do not fit alongside the background and font")
        self.obj.add(flags & 7)
        return bytes((x % 256, y % 256, index, flags ^ mirror))

    def parts(self, image, sprite, frame, flip, forced):
        parts = bytearray()
        mode = (
            sprite.get("spriteMode")
            or self.scene.get("spriteMode")
            or self.project.settings.get("spriteMode", "8x16")
        )
        height = 8 if mode == "8x8" else 16
        origin_x = number(sprite.get("canvasOriginX", 0), "canvas origin", 255, -255)
        origin_y = number(sprite.get("canvasOriginY", 0), "canvas origin", 255, -255)
        for tile in reversed(objects(frame.get("tiles", []), "metasprite tiles")):
            sx = number(tile.get("sliceX", 0), "sprite slice X", 2040)
            sy = number(tile.get("sliceY", 0), "sprite slice Y", 2040)
            x = number(tile.get("x", 0), "tile x", 255, -255)
            if flip:
                x = (8 if sprite.get("canvasWidth", 16) > 8 else 0) - x
            x -= origin_x
            y = -number(tile.get("y", 0), "tile y", 255, -255) - origin_y + 16 - height
            flags = (
                forced
                if forced is not None
                else number(tile.get("paletteIndex", 0), "sprite palette", 7)
            )
            flags |= 32 if bool(tile.get("flipX")) != flip else 0
            flags |= 64 if tile.get("flipY") else 0
            flags |= 128 if tile.get("priority") else 0
            for row in range(0, height, 8):
                dy = height - 8 - row if flags & 64 else row
                data = crop(image, sx, sy + dy, sprite_shade)
                parts.extend(self.piece(data, x, y + row, flags))
        return bytes(parts)

    def frames(self, key, palette_id="", *, player=False, state_id=None):
        if not key:
            if player:
                self.project.warn(
                    f"{self.scene['label']}: no player sprite selected, using a built-in marker"
                )
                rows = (
                    "00033000",
                    "00311300",
                    "03122130",
                    "31111113",
                    "31211213",
                    "03111130",
                    "00333300",
                    "00000000",
                )
                part = self.piece(list(map(int, "".join(rows))), 4, 8, 0)
                return [(part,)] * 8
            return [(b"",)] * 8
        sprite = self.project.asset("sprite", key)
        image = self.project.image("sprite", key)
        forced = None
        if palette_id:
            ids = self.scene.get("spritePaletteIds", [])
            defaults = self.project.settings.get("defaultSpritePaletteIds", [])
            for i in range(8):
                if lookup(ids, i, lookup(defaults, i, "default-sprite")) == palette_id:
                    forced = i
                    break
            if forced is None:
                self.project.warn(
                    f"{self.scene['label']}: sprite palette {palette_id!r} is not in the scene palette list"
                )
        states = objects(sprite.get("states", []), "sprite states")
        if state_id:
            states = [state for state in states if state.get("id") == state_id]
            if not states:
                raise CompileError(f"sprite {key!r} has no state {state_id!r}")
        if not states:
            # Older projects may have only a 16x16, 48x16 or 96x16 sheet.
            if image.width not in (16, 48, 96) or image.height != 16:
                raise CompileError(f"sprite {key!r} needs metasprite frame metadata")
            result = []
            for direction in range(8):
                index = [2, 2, 1, 0][direction % 4] if image.width >= 48 else 0
                offsets = [index] if image.width < 96 or direction < 4 else [index, index + 3]
                frames = []
                for frame in offsets:
                    data = bytearray()
                    mirror = direction % 4 == 1 and image.width > 16
                    for y in (0, 8):
                        for x in (0, 8):
                            pixels = crop(image, frame * 16 + x, y, sprite_shade)
                            data.extend(
                                self.piece(
                                    pixels,
                                    8 - x if mirror else x,
                                    y,
                                    (forced or 0) | (32 if mirror else 0),
                                )
                            )
                    frames.append(bytes(data))
                result.append(tuple(frames))
            return result
        state = states[0]
        if len(states) > 1 and state_id is None:
            self.project.warn(
                f"{self.scene['label']}: using the first animation state of sprite {key!r}"
            )
        animations = objects(state.get("animations"), "sprite animations")
        kind = state.get("animationType", "fixed")
        if kind not in (
            "fixed",
            "fixed_movement",
            "multi",
            "multi_movement",
            "horizontal",
            "horizontal_movement",
            "platform_player",
            "cursor",
        ):
            self.project.warn(
                f"{self.scene['label']}: interpreting {kind} animations as directional frames"
            )
        result = []
        for d in range(8):
            facing = d % 4
            if kind.startswith("fixed"):
                facing = 0
            elif kind.startswith("horizontal"):
                facing %= 2
            flip = bool(state.get("flipLeft")) and facing == 1
            index = (0 if flip else facing) + (4 if d >= 4 and kind.endswith("_movement") else 0)
            if kind == "platform_player":
                flip = bool(state.get("flipLeft")) and d in (1, 3, 5)
                index = d - int(flip)
            elif kind == "cursor":
                flip = False
                index = int(d == 1)
            frames = (
                objects(animations[index].get("frames", []), "animation frames")
                if index < len(animations)
                else []
            )
            if not frames and kind == "cursor" and d:
                result.append(result[0])
                continue
            if not frames and d >= 4:
                result.append(result[d - 4])
                continue
            result.append(
                tuple(self.parts(image, sprite, f, flip, forced) for f in frames) or (b"",)
            )
        return result
