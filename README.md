<img src="assets/icon.svg" width="64" height="64" alt="">

# Blood for Game Boy Color

`blood-gbc` compiles [Blood 0.0.26](https://github.com/anomalyco/blood/releases/tag/v0.0.26) programs into **native Game Boy Color cartridges**. Write game logic in Blood, draw tiles and sprites, read the joypad, play sound effects and save to battery-backed RAM. The build produces a playable `.gbc`, self-contained RGBDS assembly, a linker map and debugger symbols.

This is an out-of-tree backend. Blood handles parsing, type checking and specialization. The backend lowers its checked LLVM IR to SM83 instructions and [RGBDS](https://rgbds.gbdev.io/) assembles and links the ROM. No WebAssembly interpreter runs on the console. The workflow is code-first and does not import GB Studio projects.

## Play the sample

<img src="docs/wisp-lake.png" width="320" height="288" alt="Wisp Lake in PyBoy. A moth, lily pads and three lanterns surround a shrine.">

[Wisp Lake](examples/glow/main.blood) is a three-stage sliding puzzle. Tap the D-pad to glide until the next lily pad or bank. Fly over the three gold lanterns, then enter the shrine at the top. **B** resets the lake. **A** advances or replays. **Start** on the final clear screen ends the game.

From the repository root, with Python 3.11.4+ (3.12 recommended), Make, Bison and a C++20 compiler installed, run

```sh
make setup
make -j3 examples
.venv/bin/pyboy build/glow.gbc
```

On Ubuntu 24.04 the build prerequisites are `python3-venv build-essential bison clang`. Setup uses `uv` if available, otherwise `venv` and pip. It downloads and verifies the pinned Blood and RGBDS 1.0.5 archives, builds the RGBDS tools under `.tools/` and installs the Python CLI and test dependencies under `.venv/`. The bootstrap has Blood downloads for Linux arm64, Linux x86-64 and Apple Silicon macOS. Linux arm64 is the tested host.

| Command | Cartridge | What to look for |
| --- | --- | --- |
| `make hello` | `build/hello.gbc` | [Two lines of text](examples/hello/main.blood) using a custom color palette |
| `make glow` | `build/glow.gbc` | Animated sprites, tiles in both VRAM banks, sound, collision and input |
| `make counter` | `build/counter.gbc` | [MBC5 save example](examples/counter/main.blood). The number increments each time the emulator saves and reopens the cartridge. |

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

## Scope

The backend supports integer and Boolean game logic, fixed-size data, slices, structs, direct function calls, conditionals, loops and pattern matching that lower to supported IR. Generics are specialized by Blood. Use a parameterless `pub fn main()`. Keep game state bounded. The backend rejects recursive calls, indirect calls, runtime floating-point operations and dependencies on the host allocator, operating system or task runtime. Some standard library operations require those services.

* [Console guide](docs/console.md) covers the screen, input, sound, art format and saves.
* [Backend notes](docs/backend.md) describe the IR contract, memory layout, banking, traps and debugging.
* [SDK source](blood_gbc/sdk/console.blood) lists the exact Blood signatures.

## Test real cartridges

```sh
make test
make test-all
BLOOD_GBC_SAMPLES=4096 make test-all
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

The suite feeds operands to running cartridges, compares arithmetic with a Python reference, checks visible trap screens, captures audio samples, cold-boots a save three times and exercises nested calls across four distinct switchable ROM banks. The save tests also exchange a 32 KiB battery image between PyBoy and each libretro core. All three emulators solve the three lakes using button input. A separate video test compares every pixel across six input checkpoints on the native RGB555 grid. These are emulator checks. Physical cartridge behavior remains unverified.
