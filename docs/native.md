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
  All functions share one selected 16 KiB ROM bank starting at `$4000`.
  The build removes numeric bank pragmas, maps ASxxxx `_CODE_n` areas to `_CODE`,
  and defines `BANKED` and `NONBANKED` as empty. Use ordinary SM83 calls within the bank.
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
* Use a single image per game. Keep interrupt state, bank registers, WRAM
  bank 1 and the stack intact. The bridge restores the caller's ROM mapping.
  There is no C startup, C heap, background thread or host callback.
