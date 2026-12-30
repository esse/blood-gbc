# Native engine code

The optional SM83 toolchain compiles C and ASxxxx assembly for the cartridge.
Run it only on trusted projects. A C preprocessor can read host files, and native
code can access all cartridge memory and hardware. Blood's type checks and heap
guards do not constrain native instructions. The compiler runs SDCC and sdasgb
directly in temporary directories without running project build scripts.

## Setup

Run `make setup` followed by `make setup-native`. The latter checks for SDCC
with the SM83 port and sdasgb. On Debian or Ubuntu it can download the distribution's
`sdcc` and `sdcc-libraries` packages and unpack them under `.tools/sdcc` without
root. Elsewhere install the tools and libraries yourself. Set `SDCC` and `SDASGB`
to override executable lookup. SDCC 4.2.0 is covered by the emulator tests.

## Call C from a Blood package

Run `blood-gbc new pilot` and create `pilot/native/src/pilot.c`.

```c
#include "blood.h"

static int16_t speed = 3;

void blood_dispatch(void) {
    if (blood_entry == 1) {
        blood_state[0] += speed;
        ++script_memory[0];
    }
}
```

Replace the body of `main` in the generated Blood package with the following.

```blood
provide { gbc.Console } {
    let state: [i16; 1] = [0; 1]
    let vars: [i16; 1] = [0; 1]
    game.engine_code.invoke(1, mut state, mut vars)
    gbc.Console.write(0, state[0].to_u8())
    gbc.Console.write(1, vars[0].to_u8())
}
```

```sh
blood-gbc native pilot
blood-gbc native pilot --check
blood-gbc build pilot --mbc5 -o build/pilot.gbc
```

The example writes 3 and 1 at `$C100` and `$C101`. Run the first command again
after editing C, headers or assembly. It only replaces the generated
`engine_code.blood`. The embedded image can then be built on a host without SDCC.
The check compares it against a fresh compile using the installed compiler.

## ABI and limits

* Place up to 128 translation units in `native/src` with extensions `.c` or `.s`.
  Include headers from `native/include`. The compiler supplies [blood.h](../blood_gbc/native/blood.h).
  Each active controller and the shared functions must fit in a 16 KiB ROM
  bank starting at `$4000`. The build removes numeric bank pragmas, maps
  ASxxxx `_CODE_n` areas to their assigned segment and defines `BANKED` and
  `NONBANKED` as empty. Use ordinary SM83 calls within the selected bank.
* Implement `void blood_dispatch(void)`. The entry byte, pointers and lengths are
  transient. Use `blood_state_len` and `blood_variable_count` to check word indexes.
  Declare minimum lengths in `native/interface.json`, for example
  `{"state_words": 8, "variable_words": 4}`. Both default to one.
  Undersized slices trap with code `06` before reaching C. Do not retain pointers
  to borrowed Blood storage after a call.
* The bridge reserves `$C300–$C30F`. Static and initialized C data start at `$C310`.
  Boot clears these bytes, then copies the SDCC initializer from ROM exactly once.
  A private downward stack reserves at least 384 bytes, including interrupt
  and bank-switch overhead. A changed guard traps with code `0A` on return.
  This detects some overruns. It cannot recover from arbitrary stack corruption.
  Blood frames, the heap and recursive locals share the remaining WRAM.
* Use one linked engine image per game. Keep interrupt state, bank registers, WRAM
  bank 1 and the stack intact. The bridge restores the caller's ROM mapping.
  There is no C startup, C heap, background thread or host callback.

## Controller banks

The importer assigns private controller sources to scenes. One SDCC link
determines the shared code size and each controller’s footprint. A second
link places the largest controllers first and fills the remaining space with
smaller controllers. An engine that fits in one bank still works on a flat
cartridge. For multiple banks, pass `--mbc5`.

The [generated directory](../blood_gbc/native/image.py) stores the common
prefix once. RGBDS repeats that prefix in each engine bank. The dispatcher
selects a bank from the scene ID or the owner of a native event before
calling C, then restores the caller's mapping. The initializers and writable
globals have a single set of addresses across all banks. An engine can use
up to 64 banks. The `bank_bytes` report lists actual sizes including repeated
code. The `scene_banks` and `event_banks` indexes are local to this list.
RGBLINK assigns physical cartridge bank numbers at build time.

For hand-written engines, the following `native/interface.json` places two
controllers into separate segments. The low byte of `blood_state[4]` selects
the scene. All other source units, including `blood_dispatch`, stay shared.

```json
{
  "state_words": 5,
  "variable_words": 1,
  "selector_word": 4,
  "controllers": [
    {"sources": ["src/flight.c"], "scenes": [0, 2]},
    {"sources": ["src/dock.c"], "scenes": [1]}
  ],
  "events": {"refuel": 2}
}
```

Here, entry 2 selects the bank defining `refuel` even if it belongs to a
different scene. Make sure a custom dispatcher calls the corresponding
function for the chosen scene or event. A private controller cannot directly
call another bank's private code. Move shared functions and read-only tables
into a common source file. Do not retain pointers to private ROM data across
calls. The build checks direct references between controller object files.
It cannot validate calls through function pointers or a custom dispatcher.

## Import a GB Studio engine plugin

```sh
blood-gbc import-gbs game.gbsproj port --native --javascript --strict
blood-gbc build port --mbc5 -o build/game.gbc
blood-gbc native port --check
```

`--native` enables C compilation. `--javascript` separately enables the
[JavaScript worker](plugins.md#run-javascript-during-import). Either flag can
be used alone. For a direct build, pass the same flags to
`blood-gbc build game.gbsproj --mbc5`.

The importer uses `assets/engine` as a base tree if present. To supply a different
[local engine](https://www.gbstudio.dev/docs/extending-gbstudio/engine-eject/),
use `--engine path/to/engine`. This implies `--native`. The directory should
contain `src/`, optional `include/` and an optional `engine.json`. Base files
remain untouched. The generated package contains the merged sources under
`native/`, the embedded image, and a report in `import.json` with the selected
controllers, plugin order, file ownership, patch targets, C symbols and memory
usage. Edit the merged sources in the port and run `blood-gbc native port`
to rebuild just the image. Reimport to apply edits to original plugin files.

### Files and patches

1. The importer orders plugins by numeric `order` in `plugin.json`, breaking ties
   by name. It selects the first matching `engineAltRules` variant under
   `engineAlt/`. Conditions support npm version ranges against the saved
   project version, the base manifest's `engineVersion` and `additionalPlugins`.
2. The importer skips [files used only by inactive scene types](https://github.com/chrismaltby/gb-studio/blob/f80ab72b5813650bde7451ef7c6c04d0414d7da5/src/lib/compiler/ejectBuild.ts#L116-L140)
   and their patches. It uses the manifest's `sceneTypes[].files` lists and
   keeps files shared with active scenes or named in `bloodGbc.sources`.
   Check `native.plugins[].unused` in the import report for omitted plugin files.
   The remaining files overlay the base. Replacing another plugin's file
   produces a warning. A strict import rejects warnings.
3. After the overlays, the importer applies each single-file unified diff in
   plugin order. A file named `engine/src/states/topdown.c.patch` targets
   `src/states/topdown.c`. Diff headers cannot redirect a patch. An intact,
   unique hunk may move when a previous patch added lines. A missing target,
   ambiguous context or malformed patch aborts the import.
4. Plugin source files, selected scene sources and optional extra base files
   listed in the engine manifest's `bloodGbc.sources` array are compiled together.
   A full engine tree supplies sources and patch targets. Blood supplies boot,
   input, graphics, scripts and interrupts. The build excludes the GBVM main loop,
   VM interpreter and unused state sources. [Compatibility headers](../blood_gbc/native/engine.h)
   supply the supported GBVM interfaces.

For a small project without an ejected engine, the built-in base provides
`src/blood.c` with two empty hooks. This entire example patch can live at
`plugins/bonus/engine/src/blood.c.patch`.

```diff
@@ -3,2 +3,2 @@
-void blood_init(void) {}
-void blood_update(void) {}
+void blood_init(void) { script_memory[0] = 5; }
+void blood_update(void) { if (INPUT_A_PRESSED) ++script_memory[0]; }
```

The init hook runs once per scene entry before the scene script. The update
hook runs once per input update before the active controller. These follow the
[editor's overlay and patch order](https://github.com/chrismaltby/gb-studio/blob/f80ab72b5813650bde7451ef7c6c04d0414d7da5/src/lib/compiler/enginePlugins.ts).

### Scene controllers

A plugin can provide `engine/src/states/glider.c` and declare the scene type
in `engine/engine.json`.

```json
{
  "sceneTypes": [{"key":"GLIDER","files":["src/states/glider.c"]}],
  "fields": [{"key":"thrust","cType":"WORD","defaultValue":32}]
}
```

```c
#include "blood_engine.h"

WORD thrust;

void glider_init(void) BANKED {
    PLAYER.dir = DIR_RIGHT;
}

void glider_update(void) BANKED {
    if (INPUT_RIGHT) blood_dx = thrust;
    if (INPUT_LEFT) blood_dx = -thrust;
    if (INPUT_A_PRESSED) blood_interact();
}
```

Use the lowercase scene key as the function prefix, or set `bloodPrefix` on
the scene definition. A native controller takes priority over an adapter's
movement mapping. Adapter scripts still run. The same mechanism supports
overrides for built-in scene types.

* Actor zero is `PLAYER`. The interface exposes positions, directions, visibility,
  solidity, collision bounds, input edges, game time, tile masks, camera state,
  scene requests and actor/trigger script handles. Positions use **32 subpixels
  per pixel**. Direct assignments to `PLAYER.pos` place the player. To request
  a collision-checked step in a continuous scene, set `blood_dx` or `blood_dy`.
  Each axis is limited to one tile per update. Screen and scene bounds still apply.
* The generated headers bind numeric engine fields to matching C globals.
  `EVENT_ENGINE_FIELD_SET` and `EVENT_ENGINE_FIELD_STORE` access these variables.
  Define fields accept integers or C identifier values. Review the generated
  `native/include/blood_config.h` for the chosen switches.
* Numeric variable IDs declared by the project keep their `script_memory` slots.
  Non-array globals with a symbol also get a macro in the config header.
  Review the final slot mapping in `import.json` before using computed indexes.
* One bank holds the selected C code, constants, collision rows and trigger tables.
  Up to 63 actors and 255 triggers are addressable per room, subject to WRAM
  and sprite limits. Choose the active state sources carefully for a large
  ejected engine. A bank overflow fails at compile time. Unused rows are
  shared where possible.

### Native event functions

Call `helpers.nativeCall("bonus", [3])` in either JavaScript mode to invoke
`void bonus(void)`. Read the arguments with `blood_argc` and `blood_arg(0)`.
The QuickJS worker also accepts the GB Studio stack sequence below.

```js
export const id = "EVENT_BONUS";
export function compile(input, h) {
  h._stackPushReference(input.variable);
  h._stackPushConst(3);
  h._callNative("grant_bonus");
  h._stackPop(2);
}
```

```c
#include "vm.h"

void grant_bonus(SCRIPT_CTX *THIS) OLDCALL BANKED {
    WORD amount = *(WORD *)VM_REF_TO_PTR(FN_ARG0);
    UWORD slot = *(UWORD *)VM_REF_TO_PTR(FN_ARG1);
    if (slot < blood_variable_count) script_memory[slot] += amount;
}
```

The last pushed word is `FN_ARG0`. Use `_stackPushVariable` or `_stackPushVar`
for a scalar value and `_stackPushReference` for a scalar variable slot.
Up to eight words are available. The importer checks function identifiers,
recognizes `void` and `SCRIPT_CTX *` C entry points and preserves the
`OLDCALL` or `VM_CALL` convention. A missing function fails the import.

### Compatibility checks

To check a local copy of [GBVM](https://github.com/chrismaltby/gbvm/tree/90e590ab103c626e6de871b7c5700bce5d57c732/src/states)
with SDCC and all three emulators installed, run the following command.

```sh
.venv/bin/python tests/check_gbvm.py /path/to/gbvm/src/states
.venv/bin/python tests/check_gbvm.py /path/to/gbvm/src/states --combined
```

The first command builds a separate cartridge for each controller.
The second command puts all six on one cartridge and drives the route
through scene changes back to the title. Original test rooms exercise
logo input, wall collisions, cursor clicks, autoscroll, adventure movement
and platform jumps. It does not certify every
feature flag or combination. Native extensions requiring additional GBDK
libraries, custom interrupt handlers, arbitrary VM bytecode, parallel scripts,
exact GBVM object layouts or unimplemented engine APIs need adaptation.
The bridge dispatches actor and trigger scripts synchronously in Blood.
