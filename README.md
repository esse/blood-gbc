<img src="assets/icon.svg" width="64" height="64" alt="">

# Blood for Game Boy Color

`blood-gbc` compiles [Blood 0.0.26](https://github.com/anomalyco/blood/releases/tag/v0.0.26) programs into **native Game Boy Color cartridges**. Write game logic in Blood, draw tiles and sprites, read the joypad, play four-channel tracker music, mix sound effects and save to battery-backed RAM. The build produces a playable `.gbc`, self-contained RGBDS assembly, a linker map and debugger symbols.

This is an out-of-tree backend. Blood handles parsing, type checking and specialization. The backend lowers its checked LLVM IR to SM83 instructions and [RGBDS](https://rgbds.gbdev.io/) assembles and links the ROM. Start with a Blood package or [import a GB Studio project](docs/gb-studio.md) into editable Blood source.

## Play the samples

<img src="docs/sky-relay/title.png" width="280" height="252" alt="Sky Relay. An air mail plane climbs over a mountain city."> <img src="docs/sky-relay/jump.png" width="280" height="252" alt="Jumping over cargo on the high gantry."> <img src="docs/sky-relay/pulse.png" width="280" height="252" alt="Lighting a radio beacon above the city at sunset.">

[Sky Relay](samples/sky-relay/README.md) is a complete six-scene GB Studio project. Take a letter from the dispatcher, jump over the cargo, tune the radio chart, light three beacons and deliver the mail. The [local plugin](samples/sky-relay/plugins/Relay) supplies a script event, sprite art, a radio sound and the editable *Aerogram* tracker score. Press **Start** at the title screen.

<img src="docs/wisp-lake.png" width="280" height="252" alt="Wisp Lake. A moth, lily pads and three lanterns surround a shrine."> <img src="docs/orbit-desk.png" width="280" height="252" alt="Orbit Desk. Three bodies orbit a bright sun."> <img src="docs/kite-harbor.png" width="280" height="252" alt="Kite Harbor. A path through a seaside village leads to a ferry.">

[Wisp Lake](examples/glow/main.blood) is a three-stage sliding puzzle. Tap the D-pad to glide until the next lily pad or bank. Fly over the three gold lanterns, then enter the shrine at the top. **B** resets the lake. **A** advances or replays. **Start** on the final clear screen ends the game.

From the repository root, with Python 3.11.4+ (3.12 recommended), Make, Bison and a C++20 compiler installed, run

```sh
make setup
make -j3 examples
.venv/bin/pyboy build/sky-relay.gbc
```

On Ubuntu 24.04 the build prerequisites are `python3-venv build-essential bison clang`. Setup uses `uv` if available, otherwise `venv` and pip. It downloads and verifies the pinned Blood and RGBDS 1.0.5 archives, builds the RGBDS tools under `.tools/` and installs the Python CLI and test dependencies under `.venv/`. The bootstrap has Blood downloads for Linux arm64, Linux x86-64 and Apple Silicon macOS. Linux arm64 is the tested host.

| Command | Cartridge | What to look for |
| --- | --- | --- |
| `make sky-relay` | `build/sky-relay.gbc` | [Six controllers](docs/scene-engines.md), [plugin events](docs/plugins.md), projectiles, parallax and [music with effects](docs/music.md) |
| `make crosswind` | `build/crosswind.gbc` | [A flight drill](samples/crosswind/README.md) with a JavaScript wind profile, patched C airbrake, 64 Hz tracker and a mid-flight save. Requires SDCC. |
| `make hello` | `build/hello.gbc` | [Two lines of text](examples/hello/main.blood) using a custom color palette |
| `make glow` | `build/glow.gbc` | Animated sprites, tiles in both VRAM banks, sound, collision and input |
| `make counter` | `build/counter.gbc` | [MBC5 save example](examples/counter/main.blood). The number increments each time the emulator saves and reopens the cartridge. |
| `make orbits` | `build/orbits.gbc` | [Orbit Desk](examples/orbits/main.blood) uses a heap vector, recursion and floating-point math. **A** pauses, **B** reverses, **Left/Right** change speed and **Start** exits. |
| `make harbor` | `build/harbor.gbc` | [Kite Harbor](samples/harbor/project.gbsproj) imports two GB Studio scenes. Walk right, talk to the keeper with **A**, press **A** again and head east to the ferry. |

## Start a game

```sh
source .venv/bin/activate
blood-gbc doctor
blood-gbc new my-game
blood-gbc build my-game --title "MY GAME"
pyboy build/my-game.gbc
```

The new directory contains a standalone package, the console service and a working example. Edit `my-game/main.blood` and rebuild. This minimal game waits for **A** and leaves a message on screen.

```blood
namespace game

pub fn main() {
    provide { gbc.Console } {
        gbc.Console.text(3, 7, 0, b"PRESS A")
        loop {
            gbc.Console.present()
            if gbc.Console.buttons() & gbc.A != 0 { break }
        }
        gbc.Console.text(3, 7, 0, b"HELLO! ")
    }
}
```

A single source file in `namespace game` also works. The CLI supplies the SDK in a temporary package. Pass a directory for projects with sibling modules. Use a qualified entry when building a workspace.

```sh
blood-gbc build my-game/main.blood -o build/single.gbc
blood-gbc build . --entry glow.main -o build/lake.gbc
blood-gbc build examples/counter --mbc5 --title COUNTER -o build/saves.gbc
```

To [import a PNG background](docs/console.md#importing-a-png-background), run `blood-gbc art my-game/pond.png --namespace game.pond` and call `game.pond.load()` before the first `present()`. Images use up to eight palettes of four colors each. The same command accepts hand-drawn [tile sets](examples/glow/art.tiles).

The default target is 32 KiB ROM-only. `--mbc5` enables automatic function banking and 32 KiB of battery-backed RAM. Both produce **CGB-only** cartridges. Keep the four files with the same basename together for debugging. Use `BLOOD`, `RGBASM`, `RGBLINK` and `RGBFIX` to override individual tool paths.

## Import a GB Studio project

Keep the project file next to its assets. Build it directly or generate a new directory of Blood files to edit.

```sh
blood-gbc build samples/harbor/project.gbsproj --mbc5 --strict -o build/harbor.gbc
blood-gbc import-gbs samples/harbor my-harbor --strict
blood-gbc build my-harbor --mbc5 -o build/my-harbor.gbc
pyboy build/my-harbor.gbc
```

The [import guide](docs/gb-studio.md) covers GB Studio 3 embedded projects and GB Studio 4 split resources. The [scene controllers](docs/scene-engines.md) support Top Down, Adventure, Platformer, Point and Click, Shoot ’Em Up and Logo. Review `import.json` for the selected engines, assets and warnings. Use `--strict` to stop on warnings.

Imported projects can use [three battery save slots](docs/gb-studio.md#battery-saves) and [math expressions and data tables](docs/gb-studio.md#expressions-and-data). Use `--mbc5` for a game with save events. Try **Select** in flight and again at the title in [Crosswind](samples/crosswind/README.md) to save and resume.

The importer reads [plugin asset packs and event modules](docs/plugins.md). It can translate common JavaScript helpers statically. Pass [`--javascript`](docs/plugins.md#run-javascript-during-import) to execute trusted event modules in QuickJS at import time, including asynchronous imports. For trusted [native engine plugins and patches](docs/native.md), run `make setup-native` and pass `--native`. Supply a local patch baseline with `--engine DIR`. The SDCC bridge can [pack native controllers into multiple MBC5 banks](docs/native.md#controller-banks). It supports scene hooks, actor state, engine fields and native event calls. Arbitrary GBVM bytecode still needs a port.

## Add music and sound

This example adds Sky Relay’s original score and a radio effect to the Blood package created above.

```sh
blood-gbc music samples/sky-relay/plugins/Relay/music/aerogram.uge --namespace game.song -o my-game/song.blood --strict
blood-gbc sound samples/sky-relay/plugins/Relay/sounds/radio.wav --namespace game.radio -o my-game/radio.blood --strict
```

Inside the console block, call `game.song.play(1)` once to loop the score and `game.radio.play(1)` to play the effect at medium priority. Call `gbc.Console.music_stop()` to stop just the score, or `gbc.Console.silence()` to stop both. The [audio guide](docs/music.md) covers timer-driven UGE tracks, instrument subpatterns, four-channel MOD effects and loops, WAV, VGM, VGZ and FX HAMMER.

## Scope

Use a parameterless `pub fn main()`. Integer and Boolean logic, arrays, slices, structs, generics, direct calls, conditionals, loops and pattern matching work when they lower to supported IR. The cartridge also runs these operations on the SM83.

* [Heap allocation](tests/programs/heap.blood) for `Vec`, `Box`, [owned strings](tests/programs/strings.blood) and [recursive enums](tests/programs/owned.blood). Drops reclaim storage.
* [Direct and mutual recursion](tests/programs/recursion.blood) with guarded stacks and addressable locals. Static frames, live allocations and recursive frames share 7 KiB of WRAM.
* [Software floating point](tests/programs/floats.blood) for `f16`, `f32` and `f64` with arithmetic, comparisons, conversions, square root and [fused multiply-add](tests/programs/precision.blood). Blood's [single-precision trigonometry](tests/programs/angles.blood) also runs on the cartridge. For smooth animation, precompute expensive values during loading as Orbit Desk does.

Indirect calls, arbitrary host services, operating-system I/O and the task runtime are unsupported. Some standard library operations still depend on those services. The [runtime guide](docs/runtime.md) explains memory budgets, numerical behavior and failure modes.

* [Console guide](docs/console.md) covers the screen, input, sound, art format and saves.
* [Backend notes](docs/backend.md) describe the IR contract, memory layout, banking, traps and debugging.
* [SDK source](blood_gbc/sdk/console.blood) lists the exact Blood signatures.

## Test real cartridges

```sh
make test
make test-all
BLOOD_GBC_EXHAUSTIVE=1 BLOOD_GBC_ALL_HALVES=1 BLOOD_GBC_SOAK=1 \
  BLOOD_GBC_SAMPLES=8192 BLOOD_GBC_FLOAT_SAMPLES=8192 make test-all
```

`make test` builds ROMs and runs headless [PyBoy](https://github.com/Baekalfen/PyBoy) tests. It includes [mGBA](https://mgba.io/) and [Gambatte](https://github.com/libretro/gambatte-libretro) checks when their libretro cores are available. `make test-all` requires all three emulators, checks Python formatting and verifies that the generated art matches its source. On Ubuntu install `libretro-mgba` and `libretro-gambatte`, or point `MGBA_CORE` and `GAMBATTE_CORE` at their shared libraries. No display server or external boot ROM is required.

On Ubuntu 24.04 with the shared library dependencies available, the cores can also be extracted locally without system installation.

```sh
(
  cd .tools
  apt-get download libretro-mgba libretro-gambatte
  dpkg-deb -x libretro-mgba_*.deb mgba
  dpkg-deb -x libretro-gambatte_*.deb gambatte
)
make test-all
```

The suite feeds operands to running cartridges, compares results with Python, NumPy and the host math library, checks allocator reuse and visible trap screens, and captures audio samples. It exercises nested calls across four switchable banks and exchanges a 32 KiB battery image between PyBoy and each libretro core. All three emulators solve Wisp Lake, run Orbit Desk, take the ferry in Kite Harbor, complete the six-scene Sky Relay route and resume a saved Crosswind flight after a cold boot. Tests check tracker pitch, stereo routing, sound priority, wave restoration and bank changes during playback. Video tests compare every pixel at fixed input checkpoints on the native RGB555 grid. Physical cartridge behavior remains unverified.

For independent comparisons with your own local GB Studio checkout, see the [JavaScript event checks](docs/plugins.md#compare-with-gb-studio-event-modules), [native controller routes](docs/native.md#compatibility-checks) and [hUGEDriver trace comparison](docs/music.md#verify-the-conversion). These optional checks run code from the directories you supply. Use a trusted checkout.
