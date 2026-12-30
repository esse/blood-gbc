# How the backend works

## Blood to cartridge

1. [The driver](../blood_gbc/driver.py) invokes the official [Blood 0.0.26](https://github.com/anomalyco/blood/releases/tag/v0.0.26) compiler. Every export receives a temporary workspace database to isolate it from other builds and editor checks. A standalone file is copied into a temporary package with the console SDK.
2. Blood emits checked, specialized LLVM IR using `wasm32-unknown-unknown` for its little-endian 32-bit data layout. No WebAssembly code is generated or executed. [The IR loader](../blood_gbc/ir.py) verifies and links the LLVM shards with llvmlite, identifies the application function called by the host wrapper and traverses reachable functions. Scalar replacement, constant propagation, instruction combining, control-flow simplification and switch lowering run before instruction selection.
3. [The allocator](../blood_gbc/storage.py) partitions the call graph into strongly connected components. Independent callees can share WRAM. A call within a recursive component spills the caller to a guarded stack. Temporaries used only in one basic block can share slots after their final read. A phi node gets permanent storage. The [emitter](../blood_gbc/codegen.py) snapshots any incoming values that a parallel phi assignment would overwrite, including loop-carried swaps.
4. [Integer lowering](../blood_gbc/integer.py) emits native byte operations and carry chains for wider values. It includes signed and unsigned comparisons, shifts, rotates, bit counts, saturation and overflow checks. It emits multi-precision multiplication and restoring division helpers only for the widths and signedness used. Checked arithmetic preserves Blood's trap paths. `@overflow(wrap)` follows the frontend's wrapping semantics.
5. The generated assembly incorporates [startup and hardware services](../blood_gbc/runtime.asm), the font, reachable functions, data and optional [MBC5 support](../blood_gbc/mbc5.asm). Heap, string, recursive stack, floating-point, FMA, scene, audio and scanline routines are included on demand. RGBASM assembles it, RGBLINK lays out the sections and RGBFIX writes the header. The driver validates the entry jump, boot logo, CGB flag, controller and size fields, header checksum and global checksum before publishing outputs.

### Inspect an export

Run these commands from the repository root after `make setup`. Use a new directory for the raw export because Blood owns its contents.

```sh
mkdir -p build
.tools/blood-0.0.26/blood build hello.main --target wasm32-unknown-unknown --emit ir -o "$PWD/build/hello-ir"
.venv/bin/blood-gbc build --from-ir build/hello-ir --title "HELLO BLOOD" -o build/from-ir.gbc
make hello
cmp build/hello.gbc build/from-ir.gbc
```

`--from-ir` consumes a trusted Blood export with a single executable entry. It reads the `.ll` shards and ignores any bootstrap script. Select the entry at export time. Arbitrary LLVM modules, hand-written pointer arithmetic outside allocated objects and other frontend versions are outside this contract.

## Calling convention and limits

A function has a return slot, its arguments and its local storage. Arguments are copied to the callee before the call and the result is copied back after return. Hardware registers are caller-clobbered. Values are little-endian. The backend preserves LLVM's layout and alignment of aggregate members. Pointers occupy four bytes in that layout with a zero-extended 16-bit SM83 address. Console slice calls pass an address and a 32-bit length. The runtime validates that both fit in 16 bits before copying.

A console call packs arguments into `wArgs` in declaration order. The service routines that return a byte use A. [The ABI table](../blood_gbc/codegen.py) checks the imported symbol's type against the SDK before binding. To add a service, update the SDK, the table, the resident routine and the cartridge tests together.

* Boolean and signed or unsigned 8-, 16-, 32- and 64-bit values are supported. Prefer bytes for frame-critical math. Wide division and multiplication take many CPU cycles on an 8-bit CPU.
* Fixed arrays, structs, tuples, option values, slices and generic specializations work when their reachable operations lower to the supported IR. Automatic promotion of [read-only byte arrays](../blood_gbc/constants.py) requires a complete entry-block initializer and non-escaping uses by read-only console calls. Other arrays may consume WRAM.
* The maximum static call depth is 96 components for ROM-only and 32 for MBC5. Recursive programs check the CPU stack at each function entry. The heap and recursive frames also check one another's bounds. See [runtime behavior](runtime.md) for sizing and examples.
* Variable-size LLVM stack allocations, indirect calls and dependencies on the host OS or task runtime are unsupported. Use a heap vector for variable-size storage.
* The SDK uses a single display loop. Optional audio and scanline handlers run directly in assembly. They never call Blood. The runtime has no task scheduler, garbage collector or OS. This backend is pinned to the current Blood export conventions.

| Address range | Use |
| --- | --- |
| `$0000–$3FFF` | Fixed ROM area, reset entry at `$0100`, startup at `$0150` |
| `$4000–$7FFF` | Upper half of a 32 KiB ROM or the selected MBC5 bank |
| `$8000–$9FFF` | Tile data and background map, with attributes in VRAM bank 1 |
| `$A000–$BFFF` | 8 KiB window onto the four optional save banks |
| `$C000–$C09F` | Shadow object attribute memory for 40 sprites |
| `$C0A0–$C0BF` | Status, trap, presentation counter, scrolling, call buffer, window and bank state |
| `$C0C0–$C0D7` | Heap and stack bounds, allocator arguments and reserved space |
| `$C0D8–$C0EF` | Optional effect lifetime, priority, borrowed voices and register shadow |
| `$C0F0–$C0F9` | Optional music flags, delay, cues, stream address, bank and channel masks |
| `$C0FA–$C0FF` | Optional timer-driven clip cursor, delay, bank and stereo routing |
| `$C100–$C1FF` | Diagnostic page, read and written via the SDK |
| `$C200–$C2E7` | Integer, floating-point and string scratch |
| `$C2E8–$C2F7` | Optional tracker wave RAM shadow for file effects |
| `$C2F8–$C2F9` | Optional UGE timer divider and tick phase |
| `$C300–$DEFF` | 7,168 bytes shared by the optional [native engine](native.md), static frames, recursive argument transfer, the heap and recursive spills and locals |
| `$DF00–$DFFF` | CPU stack, initially `SP = $E000` |
| `$FF80` onward | DMA routine copied into high RAM at boot |
| `$FF90–$FF9E` | Optional staged and active scanline scroll positions |

## Display and audio interrupts

The cart starts with interrupts masked. Each feature links its vector and data only when reachable. `present()` publishes shadow OAM and scroll settings during VBlank. It protects DMA and the register updates from interruption.

* By default, [tracker music](../blood_gbc/music.asm) and [timed effects](../blood_gbc/effects.asm) use VBlank at `$0040`. A busy Blood frame can skip a presentation without skipping the interrupt. Turning the LCD off suspends VBlank.
* [Parallax](../blood_gbc/parallax.asm) uses [STAT and LYC](https://gbdev.io/pandocs/STAT.html) at `$0048`. Each split is scheduled one scanline early. The handler waits for HBlank, writes [SCX and SCY](https://gbdev.io/pandocs/Scrolling.html), then restores the top band during VBlank. A frame without a new presentation repeats the last complete table.
* [Sound files](../blood_gbc/clips.asm) and [timer-based UGE tracks](../blood_gbc/audio_timer.asm) share a 256 Hz interrupt on the [hardware timer](https://gbdev.io/pandocs/Timer_and_Divider_Registers.html) at `$0050`. The timer reload accounts for CPU speed. STAT can interrupt a wave packet, while other bank-switching interrupts stay masked. Both audio handlers preserve registers and restore the interrupted ROM bank.
* The [GB Studio script timers](../blood_gbc/gbs/timers.py) use the game’s presentation count. Callback scripts run during an ordinary game update.

See [audio conversion](music.md) for packet validation, loop behavior and channel sharing, and [the raster tests](../tests/test_parallax.py) for pixel comparisons during simultaneous music and WAV playback.

## ROM banking

ROM-only programs use one flat 32 KiB image. With `--mbc5`, RGBLINK packs an independent ROMX section for each function and its non-escaping data. **A function and its private data must fit together in 16 KiB.** Shared literals, the runtime and arithmetic helpers must fit in fixed bank 0. Split large functions or large art loads across functions if the linker runs out of space.

[Native controllers](native.md#controller-banks) use separate ROMX sections fixed at `$4000`. They share initialized data and the private native stack. The scene and native event tables resolve full bank numbers at link time.

`BankCall` in the fixed bank saves the current mapping on the hardware stack, selects both parts of the nine-bit bank number, invokes the target and restores the old mapping before the caller resumes. The cartridge uses [MBC5 + RAM + battery](https://gbdev.io/pandocs/MBC5.html) and four 8 KiB RAM banks. Each save access enables RAM, selects a bank and disables RAM afterwards. RGBFIX pads the ROM to a supported power-of-two size. The bank-switching tests use a 128 KiB ROM with four functions in distinct ROMX banks. A second test pins the innermost callee to bank 511 of an 8 MiB image to exercise the high bank bit on both call and return.

## Debugging

Use the generated `.sym` in a compatible emulator debugger. `.map` shows section addresses, bytes used and unused space in each bank. `.asm` contains named function labels and the exact code sent to RGBDS. For a failed build, inspect the first Blood diagnostic or the offending function, basic block and instruction reported by the backend.

| Address | Meaning |
| --- | --- |
| `$C0A0` | 0 during initialization, 1 while running, 2 after return, `$FF` on a trap |
| `$C0A1` | Trap code |
| `$C0A2–$C0A3` | Little-endian count of presentations, modulo 65,536. Includes the final presentation on return. |
| `$C0C0–$C0C1` | First byte above the heap when heap allocation or recursion is enabled |
| `$C0C2–$C0C3` | First occupied byte of the downward-growing recursive stack, initially `$DF00` |
| `$C100–$C1FF` | User diagnostic bytes |

A trap restores the font and displays `TRAP nn` in hexadecimal on a red screen. The CPU then stops.

| Code | Cause |
| --- | --- |
| `01` | Integer overflow |
| `02` | Division by zero |
| `03` | Bounds check |
| `04` | Failed assertion |
| `05` | Shift count out of bounds |
| `06` | Invalid console argument |
| `07` | Allocation failed or a length exceeds the cartridge address space |
| `08` | CPU or recursive local stack exhausted |
| `09` | Heap release of an invalid or already freed block |
| `0A` | Native stack guard changed during an engine call |
| `FE` | Other frontend trap |
| `FF` | Reached an LLVM unreachable instruction |

## Verification

Run `make test-all` to require PyBoy, mGBA and Gambatte. For the extended arithmetic run use

```sh
BLOOD_GBC_EXHAUSTIVE=1 BLOOD_GBC_SAMPLES=8192 BLOOD_GBC_FLOAT_SAMPLES=8192 make test-all
```

The exhaustive byte test runs all 65,279 pairs where the shared program can compute both signed and unsigned division. It omits the 256 zero divisors and the signed minimum divided by −1. Separate trap tests cover these cases. Larger widths use deterministic edge cases plus the requested number of seeded random samples. The test supplies operands through the diagnostic page. Only the cartridge computes the returned results.

[Floating-point tests](../tests/test_floats.py) compare result bits against NumPy and `libm`, accepting any NaN encoding for an expected NaN. [Dynamic memory tests](../tests/test_dynamic.py) verify that drops and recursive returns restore both WRAM bounds. The [raw allocator fixture](../tests/fixtures/allocator/allocator.ll) exercises the runtime ABI directly, including invalid frees.

To sweep all 65,536 half-precision encodings through arithmetic, comparisons and conversions, run `BLOOD_GBC_ALL_HALVES=1 .venv/bin/python -m pytest -q tests/test_floats.py -k half_precision`. The two operands use complementary bit patterns. This covers every encoding in each position, with one pairing per encoding.

For a longer memory and display test, run

```sh
BLOOD_GBC_SOAK=1 .venv/bin/python -m pytest -q tests/test_dynamic.py tests/test_orbits.py -k 'allocator or orbits_runs'
```

The allocator trace runs 4,096 allocation and free decisions per emulator. It compares addresses to a first-fit model, writes a distinct byte pattern into each allocation and checks all live payloads and their guards after each decision. Some payloads cross the two WRAM regions at `$D000`. The Orbit Desk test advances PyBoy through a full 65,536-frame counter cycle and compares the frame count, image, orbit position and memory bounds at 16 checkpoints. It then tests the controls and confirms that exiting releases the vector.
