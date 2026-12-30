# Import a GB Studio project

`blood-gbc` reads a saved GB Studio project, generates a standalone Blood game and compiles it with the same backend as a hand-written game. The original project stays untouched. Imported events become Blood functions. The default import reads project data without running JavaScript or native code. Use [`--javascript`](plugins.md) and [`--native`](native.md) explicitly for projects that need them.

<img src="kite-harbor.png" width="320" height="288" alt="The player and the keeper in Kite Harbor."> <img src="kite-harbor-dialogue.png" width="320" height="288" alt="The keeper gives the player a ticket and points east along the pier.">

## Try the included projects

[Sky Relay](../samples/sky-relay/README.md) takes you through all six [scene controllers](scene-engines.md). It uses a [plugin pack](plugins.md) with an event, sprite graphics, an editable [tracker score and radio effect](music.md). The project includes the original GB Studio resources. Build it or make an editable copy with the following commands.

```sh
make setup
make sky-relay
.venv/bin/pyboy build/sky-relay.gbc
.venv/bin/blood-gbc import-gbs samples/sky-relay my-relay --strict
.venv/bin/blood-gbc build my-relay --mbc5 --title "SKY RELAY" -o build/my-relay.gbc
```

<img src="sky-relay/terminal.png" width="240" height="216" alt="The airmail dispatcher."> <img src="sky-relay/hover.png" width="240" height="216" alt="The radio chart with the pointer over a station."> <img src="sky-relay/delivered.png" width="240" height="216" alt="The letter arrives at the summit.">

[Kite Harbor](../samples/harbor/project.gbsproj) is a smaller top-down example. It demonstrates the two paths through the importer.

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

Keep the `.gbsproj` file and the `assets`, `project` and `plugins` folders together. The importer accepts either a file or a directory with exactly one `.gbsproj`. Use the file path for direct builds. Version 3 projects can contain scenes and assets in the project JSON. Version 4 can split resources into `.gbsres` files under `project/` and the asset directories. The importer reads PNG and audio assets locally. Save changes in the editor first so each split resource has its metadata.

```sh
blood-gbc import-gbs path/to/game.gbsproj converted-game
blood-gbc build converted-game --mbc5
```

Choose a fresh output directory. Review warnings and `import.json` before using the conversion. The report lists each scene's ID, generated file, dimensions, controller, tile counts, camera bounds, parallax layers, actor and trigger counts, projectile counts and warnings. The `custom_collision_boxes` field identifies scenes that require [per-actor collision rectangles](scene-engines.md#collision-boxes). The report also lists plugins, referenced music, sound effects and the storage used for script arguments. The `variables`, `arrays` and `constants` entries map project IDs to scalar slots, array fields and lengths, and constant values. If you rerun the import, use another directory and merge any changes you want to keep. There is no write-back to GB Studio.

* `package.blood` declares the new game's entry point. `console.blood` contains the cartridge SDK.
* `main.blood` defines the world state, controls, movement, camera, window UI and scene dispatch.
* When used, `controllers.blood`, `camera.blood`, `animations.blood`, `travel.blood` and `projectiles.blood` provide the corresponding game logic. Audio modules contain encoded register streams with a `play` function.
* `room0.blood`, `room1.blood` and subsequent files contain scene setup, art, collision maps, actors, triggers and event functions. Large maps are split into bands so each drawing routine can read its own ROM bank.
* `--strict` makes every reported warning fatal. The default emits a warning for skipped commands and recognized approximations. Missing assets, bad dimensions, invalid resource paths and malformed map data fail in either mode. A strict import can still exceed cartridge budgets when compiled.

## Supported behavior

| Area | Conversion |
| --- | --- |
| World | [Top-down, adventure, platformer, point and click, shoot 'em up and logo](scene-engines.md). Each scene has its own controller, collision map, camera bounds and optional parallax. |
| Backgrounds | Opaque PNGs with manual palettes or automatic RGB555 packing. Compressed tile colors and collisions, flips, priority, saved tileset layers and visible layer composition are supported. |
| Actors | Player and NPC animation states, frames, walking poses, mirroring, pinned actors, visibility, position and facing. [Scripted movement, push, interaction, updates, projectiles, contact and hit scripts](scene-engines.md#actors-and-projectiles) use scene-local actors. |
| Audio | [UGE and four-channel MOD](music.md), stop, channel mask, music routines 0–3, beep, tone, crash, WAV, Game Boy VGM/VGZ and FX HAMMER effects. |
| Plugins | [Asset packs, supported JavaScript event helpers, event adapters and scene mappings](plugins.md), plus opt-in [C, SM83 and engine patches](native.md). |
| Events | Scene and actor start scripts, trigger enter/leave, groups, loops, comments, stop, scene switches, waits, input scripts, four repeating timers, camera controls, engine fields, movement callbacks and the supported parts of reusable scripts and prefabs. |
| Dialogue | Text pages wrap to 18 columns and three rows. Use **A**, **B** or any key as configured. Numeric placeholders such as `$00$` and `$L0$` display signed decimal values. **Up/Down** move a menu cursor, **A** chooses and **B** cancels when enabled. |
| Choices | `EVENT_CHOICE` returns 1 for the first option and 0 for the second. `EVENT_MENU` accepts 2–8 plain text options. It returns a one-based index, or 0 on cancellation. |
| State | Scalars and array elements share a budget of 512 signed 16-bit words, including owner-local variables. Values survive scene transitions in WRAM. Scripts can use named integer constants, set, increment, decrement, flag operations, basic arithmetic, comparisons, conditions, switches, input waits and input tests. |
| Arrays | Set a whole array, read or write an indexed element, get its length, iterate, shuffle, or test membership. A whole-array assignment zeroes omitted elements. Indexes start at zero. An invalid constant index fails the import. An invalid computed index stops the cartridge with bounds trap `03`. |

## Expressions and data

[GB Studio math expressions](https://www.gbstudio.dev/docs/scripting/math-expressions/) work in Evaluate Math Expression, If Math Expression and script values such as `{"type":"expression","value":"min($0$ + 3, 99)"}`. The importer parses them into checked operations. This works without JavaScript.

* Use `$0$`, `$L0$`, `$V0$` or a variable ID, with an optional subscript such as `$5$[$0$ + 1]`. Use `@id@` for an integer constant or `@engine::PLATFORM_JUMP_STATE@` for an engine constant. The stock movement constants and numeric `consts` from engine manifests are available.
* Signed 16-bit arithmetic wraps. Comparisons and boolean operators yield 0 or 1. Shifts use the low four bits of the count and shift in zero bits. Division truncates toward zero. A zero divisor yields zero in an expression and leaves an ordinary variable update unchanged. The optional clamp on variable math limits results to 0–255.
* Functions include `min`, `max`, `neg`, `abs`, `len`, `isqrt`, `atan2` and `rnd`. Integer square root treats the input as unsigned. Angles start at up and turn clockwise in 256 units, with the input clamped to 19 tiles horizontally and 17 vertically. For positive `n`, `rnd(n)` returns a value in 0 through `n-1`. Seed RNG mixes the presentation count and hardware divider. The [game random generator](console.md#frame-loop-and-input) has its own sequence.
* Data Table reads a zero-based row from ROM into its destination variables. Tables hold at most 4,096 words. Missing cells read as zero and an invalid row leaves all destinations unchanged. Array Shuffle uses an in-place Fisher–Yates shuffle.
* Rate Limit stores the next allowed frame in its variable. Use a separate variable per independent limit. Durations can be constant frame counts or seconds at 60 frames per second, up to 32,767 frames. Like GBVM, the comparison wraps at 16 bits.

## Scripts and timing

The [event translator](../blood_gbc/gbs/events.py) turns scripts into ordinary Blood functions. [Reusable scripts](https://www.gbstudio.dev/docs/scripting/custom-scripts/) can take actors, scalar values, scalar references and array references. A reference can point to an array element. Its index is captured at the call. A value argument gets its own storage. `END` returns from the current script. Nested calls are supported, and the importer diagnoses recursive custom-event expansion. [Native Blood recursion](runtime.md) remains available in the generated project. Actor and trigger [prefabs](../blood_gbc/gbs/scripts.py) inherit their saved scripts with per-instance argument overrides applied by event ID, including nested branches.

The [loop events](../tests/test_event_loops.py) run on the cartridge. **For** initializes its counter once, checks the current bound before each iteration and evaluates the step after the body. It accepts all six integer comparisons and `+=`, `-=`, `*=`, `/=` and `%=`. A zero divisor ends the loop. **While** reevaluates its structured condition on each pass. **Loop** repeats until the script exits, for example on a button test followed by a scene switch. A skipped command inside a loop can remove its exit, so the importer warns and omits the enclosing loop.

Without a wait, Loop refreshes the screen each iteration. For and While refresh after 64 consecutive iterations without a redraw. These refreshes keep animation and the audio clock running. The controller and other handlers resume when the script returns. Use an actor update, timer or input script for background work.

A single loop runs script calls synchronously. A long dialogue, wait, camera pan or scripted walk can delay the next controller update. Audio interrupts continue independently while the display is active. Input scripts fire on a button press. The override option masks held buttons from ordinary movement. Removing a binding restores the default controls.

`EVENT_SET_TIMER_SCRIPT` selects slot 1–4 and a child script. Seconds convert at 60 frames per second. Intervals round to the nearest 16 frames, from 1 to 255 such intervals. All four advance on the same 16-presentation clock. If a script holds the loop, repeated expirations coalesce. A timer cannot interrupt itself. Restart resets an active countdown, and disable clears it until another script installs it. Pausing scene updates suspends controller, input and actor updates while timers and audio continue. Scene entry resets these timers, input bindings and movement callbacks.

### Returning from another room

To open a menu or side room, use `EVENT_SCENE_PUSH_STATE` followed by a normal scene switch. `EVENT_SCENE_POP_STATE` returns to the most recently saved room. `EVENT_SCENE_POP_ALL_STATE` returns to the oldest and discards all the saved entries. `EVENT_SCENE_RESET_STATE` clears the stack in place. The stack holds [eight entries](https://github.com/chrismaltby/gbvm/blob/90e590ab103c626e6de871b7c5700bce5d57c732/include/data_manager.h#L26). An extra push is ignored. A pop on an empty stack ends the current script without changing rooms.

The [saved state](../blood_gbc/gbs/history.py) restores the scene, facing and player position, including partial tiles. Continuous controllers also preserve the viewport so a scrolling shooter resumes at the same point. A return goes through normal room setup and start scripts. Variables survive and room-local actors, projectiles, velocities and handlers reset. The stack is held in WRAM and disappears on power-off.

## Battery saves

Use `--mbc5` for a project with [save events](https://www.gbstudio.dev/docs/scripting/script-glossary/save-data/). The importer creates `checkpoints.blood` and adds the record size, schema identifier and save-event count to `import.json`. [Crosswind](../samples/crosswind/README.md) has a working example.

* **Save Data** captures the state before running its **On Save** events. **Load Data** restores that checkpoint, runs **On Load** and continues after the save event, including enclosing conditional and plugin branches. It does not rerun the scene and actor startup scripts.
* **If Data Saved** checks for a valid compatible record. **Peek Data** reads a scalar or a constant-indexed array element without changing scenes. With an empty or incompatible slot, Peek returns zero and Load leaves the game running. **Clear Data** invalidates both copies of the slot.
* Saved fields include variables, arrays, player and actor state, camera, inputs, timers, projectiles, movement state, scene history, random generator state and rate-limit deadlines when used. The importer generates typed field transfers. It stores a continuation ID in place of a CPU or VM stack. Inside a loop or reusable script, loading resumes the rest of the saved body. It cannot reconstruct earlier loop iterations or return through a suspended caller.
* The generated native bridge data and `script_memory` survive. Use On Load to recreate private C state and restart music. The audio hardware, current tracker tick and arbitrary C globals are outside the checkpoint.
* Slots 0–2 each occupy an 8 KiB SRAM bank. The fourth bank remains free. Each save alternates between two 4 KiB copies with a 16-bit sequence, layout identifier and CRC-16. The cartridge marks the new record valid last and can fall back to the older copy after an interrupted write. Changing the world layout, variable order, scene identities or handler assignments can invalidate a save. These records are specific to Blood and cannot load a GBVM save file.

## Porting differences

Native scene movement uses the [rules and limits below](scene-engines.md). Fonts, transitions, dialogue layout, animation and input timing can differ from GB Studio. The built-in ASCII font displays lowercase with uppercase glyphs. Non-ASCII dialogue characters become `?`. Parallel VM threads, native code outside the [supported interface](native.md), raw GBVM and unsupported plugin helpers need manual porting. Check `import.json`, then play through each route. A clean strict import establishes that no importer diagnostics were emitted. It cannot certify identical behavior to another engine.

## Cartridge limits

* A scene must cover the 20×18 viewport. Each dimension is at most 255 tiles and the map can contain up to 16,380 cells. Use still, 8-pixel-aligned PNGs. For automatic color, each tile uses at most four RGB555 colors and the scene uses at most eight background palettes.
* A scene has room for 384 distinct background tile patterns after mirror deduplication. The first 256 use VRAM bank 1. The next 128 share the top of bank 0 with sprite art. The font occupies bank 0 IDs 32–126. At least 32 sprite patterns remain available.
* The dialogue window uses the project's UI palette in a free background slot when one is available. If all eight slots are occupied, it shares the palette with the largest brightness difference between shades 0 and 3. Check that the artwork provides enough contrast for text.
* A frame fits 40 hardware sprite parts. Offscreen actors share those slots. The player draws first, followed by actors in project order. If a whole sprite cannot fit, that sprite is omitted for the frame. Hardware also limits each scanline to ten parts. The report's `sprite_parts` sums each actor's largest pose, including offscreen actors.
* Use `--mbc5` for larger games. A function and its private ROM data must fit together in 16 KiB. If a long event sequence fills a bank, split the generated function. Projects that use save events require MBC5.
* During play, the first eight diagnostic bytes at `$C100` hold the scene index, player X, player Y, facing, window mode (0 closed, 1 dialogue, 2 menu), the low byte of variable slot 0, and the camera X and Y in tiles. [Additional diagnostic bytes](scene-engines.md#emulator-inspection) describe continuous motion. The emulator tests exercise [Kite Harbor](../tests/test_import.py) and the [whole Sky Relay route](../tests/test_sky_relay.py).

For the input conventions, see GB Studio's [backgrounds](https://www.gbstudio.dev/docs/assets/backgrounds/), [sprites](https://www.gbstudio.dev/docs/assets/sprites/), [actors](https://www.gbstudio.dev/docs/project-editor/actors/) and [resource definitions](https://github.com/chrismaltby/gb-studio/tree/f80ab72b5813650bde7451ef7c6c04d0414d7da5/src/shared/lib/resources).
