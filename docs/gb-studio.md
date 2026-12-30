# Import a GB Studio project

`blood-gbc` reads a saved GB Studio project, generates a standalone top-down game in Blood and compiles it with the same backend as a hand-written game. The original project stays untouched. Imported events become Blood functions. The build does not invoke GB Studio, GBVM, plugin scripts or project build commands.

<img src="kite-harbor.png" width="320" height="288" alt="The player and the keeper in Kite Harbor."> <img src="kite-harbor-dialogue.png" width="320" height="288" alt="The keeper gives the player a ticket and points east along the pier.">

## Try the included project

From the repository root after `make setup`, use one of the following workflows.

**Build a cartridge directly**

```sh
source .venv/bin/activate
blood-gbc build samples/harbor/project.gbsproj --mbc5 --strict --title "KITE HARBOR" -o build/harbor.gbc
pyboy build/harbor.gbc
```

**Create a Blood project to edit**

```sh
blood-gbc import-gbs samples/harbor my-harbor --strict
blood-gbc build my-harbor --mbc5 -o build/my-harbor.gbc
pyboy build/my-harbor.gbc
```

In [Kite Harbor](../samples/harbor/project.gbsproj), walk **Right** until the keeper blocks the path. Press **A** to talk, release it and press **A** again to take the ticket. Walk east along the pier to board the ferry. Close the arrival message, then walk **Down** to return. The round trip crosses a hardware tile-map seam and preserves the ticket variable.

## Bring your own project

Keep the `.gbsproj` file, `assets` and any `project` folder together. The importer accepts either a file or a directory with exactly one `.gbsproj`. Use the file path for direct builds. Version 3 projects can contain scenes and assets in the project JSON. Version 4 can split resources into `.gbsres` files under `project/` and the asset directories. The importer reads the PNG data locally.

```sh
blood-gbc import-gbs path/to/game.gbsproj converted-game
blood-gbc build converted-game --mbc5
```

Choose a fresh output directory. Review warnings and `import.json` before using the conversion. The report lists each scene's ID, generated file, dimensions, tile counts, actor and trigger counts, and warnings. The `variables`, `arrays` and `constants` entries map project IDs to scalar slots, array fields and lengths, and constant values. If you rerun the import, use another directory and merge any changes you want to keep. There is no write-back to GB Studio.

* `package.blood` declares the new game's entry point. `console.blood` contains the cartridge SDK.
* `main.blood` defines the world state, controls, movement, camera, window UI and scene dispatch.
* `room0.blood`, `room1.blood` and subsequent files contain scene setup, art, collision maps, actors, triggers and event functions. Large maps are split into bands so each drawing routine can read its own ROM bank.
* `--strict` makes every reported warning fatal. The default emits a warning for skipped commands and recognized approximations. Missing assets, bad dimensions, invalid resource paths and malformed map data fail in either mode. A strict import can still exceed cartridge budgets when compiled.

## Supported behavior

| Area | Conversion |
| --- | --- |
| World | Top-down D-pad movement on an 8-pixel grid. The player's feet cover two horizontal tiles. The camera follows the player and streams the approaching edge. Per-tile top, bottom, left and right collision bits block movement. |
| Backgrounds | Opaque PNGs with manual palettes or automatic RGB555 packing. Compressed tile colors and collisions, flips, priority, saved tileset layers and visible layer composition are supported. |
| Actors | Player and NPC frames, directional and walking poses, horizontal mirroring, pinned actors, frame animation, visibility, position and facing. The first animation state is used. **A** interacts with the actor in front of the player. |
| Music | [Tracker playback](music.md), stop, active channel selection and music routines 0–3. UGE and four-channel GB Studio MOD tracks are supported. |
| Events | Scene and actor start scripts, actor interactions, trigger enter/leave, groups, comments, stop, scene switches, constant waits, and non-recursive custom events without parameters. |
| Dialogue | Text pages wrap to 18 columns and three rows. Use **A**, **B** or any key as configured. Numeric placeholders such as `$00$` and `$L0$` display signed decimal values. **Up/Down** move a menu cursor, **A** chooses and **B** cancels when enabled. |
| Choices | `EVENT_CHOICE` returns 1 for the first option and 0 for the second. `EVENT_MENU` accepts 2–8 plain text options. It returns a one-based index, or 0 on cancellation. |
| State | Scalars and array elements share a budget of 512 signed 16-bit words, including owner-local variables. Values survive scene transitions in WRAM. Scripts can use named integer constants, set, increment, decrement, flag operations, basic arithmetic, comparisons, conditions, switches, input waits and input tests. |
| Arrays | Set a whole array, read or write an indexed element, get its length, iterate over its values or test membership. A whole-array assignment zeroes omitted elements. Indexes start at zero. An invalid constant index fails the import. An invalid computed index stops the cartridge with bounds trap `03`. |

The supported command paths are defined in [events.py](../blood_gbc/gbs/events.py). The generated game uses a single, synchronous main loop. Actor updates, hit scripts, parallel scripts, plugin commands, raw GBVM, arbitrary expressions and external sound effects require manual porting. Other scene types use the top-down controller and produce a warning. Pixel positions may snap to the grid. Fonts, transitions, dialogue layout, animation timing and input timing can differ from GB Studio. The built-in ASCII font displays lowercase with uppercase glyphs. Non-ASCII dialogue characters become `?`.

## Cartridge limits

* A scene must cover the 20×18 viewport. Each dimension is at most 255 tiles and the map can contain up to 16,380 cells. Use still, 8-pixel-aligned PNGs. For automatic color, each tile uses at most four RGB555 colors and the scene uses at most eight background palettes.
* A scene has room for 384 distinct background tile patterns after mirror deduplication. The first 256 use VRAM bank 1. The next 128 share the top of bank 0 with sprite art. The font occupies bank 0 IDs 32–126. At least 32 sprite patterns remain available.
* The dialogue window uses the project's UI palette in a free background slot when one is available. If all eight slots are occupied, it shares the palette with the largest brightness difference between shades 0 and 3. Check that the artwork provides enough contrast for text.
* A frame fits 40 hardware sprite parts. Offscreen actors share those slots. The player draws first, followed by actors in project order. If a whole sprite cannot fit, that sprite is omitted for the frame. Hardware also limits each scanline to ten parts. The report's `sprite_parts` sums each actor's largest pose, including offscreen actors.
* Use `--mbc5` for larger games. A function and its private ROM data must fit together in 16 KiB. If a long event sequence fills a bank, split the generated function. MBC5 supplies save RAM, but imported variables only persist across power cycles if you add [save calls](console.md).
* During play, the first eight diagnostic bytes at `$C100` hold the scene index, player X, player Y, facing, window mode (0 closed, 1 dialogue, 2 menu), the low byte of variable slot 0, and the camera X and Y in tiles. The [emulator tests](../tests/test_import.py) exercise the ferry trip, scrolling, menus and both project formats.

For the input conventions, see GB Studio's [backgrounds](https://www.gbstudio.dev/docs/assets/backgrounds/), [sprites](https://www.gbstudio.dev/docs/assets/sprites/), [actors](https://www.gbstudio.dev/docs/project-editor/actors/) and [resource definitions](https://github.com/chrismaltby/gb-studio/tree/f80ab72b5813650bde7451ef7c6c04d0414d7da5/src/shared/lib/resources).
