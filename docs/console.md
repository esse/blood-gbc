# The console service

Use [`gbc.Console`](../blood_gbc/sdk/console.blood) inside a `provide { gbc.Console } { ... }` block. A helper can declare `needs { gbc.Console }` so that callers supply the service. [Wisp Lake](../examples/glow/main.blood) uses this pattern for rendering, input and gameplay.

The runtime starts with the display off, clears both VRAM banks, installs a font and sets eight background and eight object palettes. Call `present()` when the first scene is ready. It enables the LCD, transfers the sprite table by DMA and applies scrolling. Subsequent calls wait for the next vertical blank. A returning `main` gets one final presentation, then the CPU halts with the last frame visible.

## Frame loop and input

`buttons()` returns the **held** keys as a bit mask. To react once per press, keep the previous mask. The loop below moves a marker one tile per press. It belongs inside the service block.

```blood
let x = 9u8
let previous = gbc.Console.buttons()
loop {
    gbc.Console.cell(x, 8, '*', 0)
    gbc.Console.present()
    let now = gbc.Console.buttons()
    let pressed = now & (now ^ previous)
    previous = now
    if pressed & gbc.START != 0 { break }
    gbc.Console.cell(x, 8, ' ', 0)
    if pressed & gbc.LEFT != 0 && x > 0 { x -= 1 }
    if pressed & gbc.RIGHT != 0 && x < 19 { x += 1 }
}
```

| Symbol | Bit mask | Symbol | Bit mask |
| --- | ---: | --- | ---: |
| `gbc.RIGHT` | 1 | `gbc.A` | 16 |
| `gbc.LEFT` | 2 | `gbc.B` | 32 |
| `gbc.UP` | 4 | `gbc.SELECT` | 64 |
| `gbc.DOWN` | 8 | `gbc.START` | 128 |

Keep the hot loop small. The CPU starts at normal speed. Call `double_speed()` with the screen off to switch once using the CGB [KEY1 register](https://gbdev.io/pandocs/CGB_Registers.html). This increases the CPU budget per display frame. An update that takes longer than one refresh can still drop a frame. Tile, map and palette writes take effect when the display controller permits access. They are **not** queued for `present()`. Use `screen_off()` before a large redraw and `present()` afterwards to avoid showing partial work.

`frames()` counts presentations modulo 65,536. `divider()` reads the hardware divider and `on_gba()` reports the Advance boot flag on Color cartridges.

`seed(value)` sets the state for `random_word()`, a 16-bit xorshift generator for gameplay. The default seed is 1 and zero selects that default. The sequence repeats after 65,535 draws. Reuse a seed to replay a game. Save `random_state()` and pass it to `seed` to resume the sequence. For a varying seed after the title screen, combine `frames()` with `divider()`.

## Background and sprites

The screen is 160×144 pixels, or 20×18 visible 8×8 tiles, over a 32×32 tile map. The origin is at the top left. The following methods use unsigned bytes except for RGB555 colors (`u16`) and data slices (`[u8]`).

| Method | Behavior |
| --- | --- |
| `bg_color(index, color)`, `obj_color(index, color)` | Set a palette entry. The index is `palette * 4 + shade` in 0–31. Pack the five-bit RGB components as `r \| (g << 5) \| (b << 10)`. Shade 0 of an object is transparent. |
| `tiles(first, data)`, `tiles_alt(first, data)` | Copy 16 bytes per tile into VRAM bank 0 or 1 starting at tile ID `first`. The last ID must fit in 0–255. Each row has a low and high bitplane byte, leftmost pixel in bit 7. |
| `cell(x, y, tile, attr)` | Write one tile ID and its attribute byte. Both coordinates are in 0–31. |
| `text(x, y, attr, data)` | Write consecutive tile IDs with a common attribute. The whole row must fit. Use byte literals such as `b"SCORE"`. Font IDs 32–126 occupy bank 0 and lowercase maps to uppercase glyphs. |
| `map(x, y, columns, pairs)` | Write a rectangle of interleaved tile ID and attribute bytes in row order. Every row must be complete and fit inside the map. |
| `blit(x, y, columns, rows, stride, offset, pairs)` | Copy a rectangle from a larger source. Stride and offset count tile pairs. Both dimensions are 1–32, stride must cover the width, and destination coordinates wrap modulo 32. |
| `lookup(index, data)` | Read a byte at a 16-bit index from a slice. Useful for ROM-resident collision maps. |
| `window(top, attr, data)` | Put a full-width text window on the second map at tile row `top`. Supply exactly `20 * (18 - top)` tile IDs or an empty slice to hide it. Overlapping sprites are hidden while the window is open. |
| `scroll(x, y)` | Set the viewport's pixel offset for the next presentation. Each axis wraps at 256 pixels. |
| `palette_step(colors, step, black)` | Load 128 bytes of little-endian RGB555 data, 32 background colors followed by 32 object colors. Step 0 restores the palette. Steps 1–5 fade to white (`black = 0`) or black (`black = 1`). Waits for the next VBlank while the LCD is on. |
| `parallax(first_y, top_x, second_y, middle_x, top_y)` | Stage up to two horizontal splits at increasing multiples of eight pixels in 8–136. The upper bands share `top_y` and use their respective X offsets. The final band uses `scroll`. Set `second_y` to zero for two bands, or both split lines to zero for normal scrolling. |
| `sprite(id, x, y, tile, attr)` | Set one 8×8 sprite in the shadow table. IDs are 0–39. Coordinates are top-left pixels. The runtime applies the hardware offsets of 8 and 16. |
| `hide(id)` | Hide one sprite on the next presentation. |
| `metasprite(first, x, y, parts)` | Write consecutive sprites beginning at `first`. Each four-byte part is a relative X offset, relative Y offset, tile ID and attribute. Offsets use wrapping bytes. The last sprite must fit in slot 39. |
| `clear_sprites()` | Hide every sprite in shadow OAM. Build the next frame with `sprite` or `metasprite` before calling `present`. |

The low three attribute bits choose a palette. Bit 3 selects VRAM bank 1. Bits 5 and 6 mirror the tile horizontally and vertically. Bit 7 requests priority for a background tile or puts a sprite behind nonzero background pixels. Leave bit 4 clear. Hardware selects at most ten sprites per scanline. See [Pan Docs on tile attributes](https://gbdev.io/pandocs/Tile_Maps.html) and [object attributes](https://gbdev.io/pandocs/OAM.html).

## Importing a PNG background

From an activated environment, use the following command on a still, opaque PNG. The output is a Blood module next to the image. Existing hand-written Blood files are protected.

```sh
blood-gbc art my-game/pond.png --namespace game.pond
```

Call `game.pond.load()` inside the console service block with the display off, then `gbc.Console.present()`. The loader sets the background palettes, uploads the tiles and draws the map at (0, 0). `game.pond.WIDTH` and `game.pond.HEIGHT` give the size in tiles. Set `-o` for another output filename or use `--check` to check generated data without rewriting it.

* Dimensions must be multiples of 8 up to 256×256. A 160×144 scene fills the visible area. Use `scroll` for a larger map.
* The importer takes the high five bits of each RGB component. Each 8×8 tile must fit one four-color palette. The entire image must fit eight palettes. A bounded search assigns palettes and reports an error if it cannot find a packing. Reuse a few common four-color groups for predictable results.
* Up to 384 distinct patterns fit after deduplicating identical and mirrored shade patterns. The first 256 use bank 1, the rest use bank 0 IDs 128–255. Bank 0 IDs 0–127 remain available for the font and sprites. Palette slots can change even when a font tile is preserved.

## Drawing art from text

Edit [art.tiles](../examples/glow/art.tiles) and run `make art` to regenerate the adjacent `art.blood`. For another project, run

```sh
blood-gbc art my-game/art.tiles --namespace game.art
```

Each block is separated by a blank line. A palette is a `bg` or `obj` line with palette number and four RRGGBB colors. A tile block starts with `tiles` or `tiles_alt` and an uppercase name. The next 8 or 16 rows form a square. Digits 0–3 are shade indexes, and a dot means 0. A 16×16 stamp produces four consecutive tiles in reading order. IDs start at zero separately for each bank.

```text
bg 1 101030 283058 78e0d0 fff0c0

tiles_alt STAR
...3....
...3....
..232...
33232333
..232...
...3....
...3....
........
```

Inside the service block, call `game.art.load()`, then `gbc.Console.cell(9, 8, game.art.STAR, 9)` for palette 1 in bank 1. Using bank 1 for backgrounds leaves the built-in font available. Tile ID 0 in bank 0 is the initial background everywhere, so keep it blank or fill the whole map.

## Sound, saves and debugging

The [audio guide](music.md) includes a complete Blood program. The generated track and clip modules own their checked byte literals. Load a track once, then let interrupts advance it across game updates.

* `music_play(stream, looping)` starts a track. The generated `play(1)` loops and `play(0)` plays once. `music_stop()` leaves the active effect running. `music_active()` returns a byte flag.
* `music_channels(mask)` selects pulse 1, pulse 2, wave and noise with bits 0–3. `music_cues()` reads and clears a four-bit mask of tracker routine signals.
* `effect(channel, value, frames, priority)` borrows pulse 1 with an 11-bit period or noise 4 with an NR43 byte, for 1–255 display frames. `sound_play(clip, priority)` starts a converted sound file. Priority is 0–2. An equal or higher priority effect takes over. The tracker continues and its latest register state is restored on release.

For direct sound register control, two short cues are also available.

* `pulse(period, length, volume)` starts a square-wave cue on channel 2. `period` is an 11-bit hardware value in 0–2047. Higher values produce higher pitches.
* `noise(polynomial, length, volume)` starts channel 4 using the supplied NR43 byte. Both channels use a falling envelope. Length is 1–64 ticks at 256 Hz, volume is 0–15. `silence()` turns the sound hardware off.

### Saves and diagnostics

* With `--mbc5`, `save_write(offset, value)` and `save_read(offset)` access 32 KiB of SRAM. The offset is a `u16` in 0–32767. Save RAM may contain arbitrary data on first boot. The [counter](../examples/counter/main.blood) validates a marker, version and a complementary byte. An emulator must flush its save file for data to survive closing the process.
* `save_read_words(offset, mut values)` and `save_write_words(offset, mut values)` transfer a WRAM slice of signed 16-bit integers in little-endian order. The offset is measured in bytes. The entire transfer must fit in one 8 KiB SRAM bank. An invalid range traps with `06` before copying.
* `save_crc16(offset, bytes)` computes CRC-16/CCITT-FALSE over one SRAM range using polynomial `0x1021`, initial value `0xFFFF` and no final XOR. It uses the same bank limit. A zero-length range returns `0xFFFF`.
* `write(index, value)` and `read(index)` access the 256-byte diagnostic page at `$C100`. The page is cleared on startup and has no effect on a battery save. The [test harness](../tests/conftest.py) uses it to exchange inputs and results with PyBoy.

A faulty parameter such as sprite 40 or a tile payload with an incomplete row produces a red `TRAP 06` screen. The [debugging table](backend.md#debugging) lists the other codes.
