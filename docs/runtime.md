# Memory and numerical operations

The [Orbit Desk example](../examples/orbits/main.blood) exercises heap storage, recursive calls and floating-point arithmetic together. Build it with `make orbits` and open `build/orbits.gbc` in PyBoy. The first screen says `PLOTTING ...` while the cartridge computes a table of 33 coordinates. Animation uses the table and integer arithmetic. **A** pauses, **B** reverses, **Left/Right** change speed and **Start** returns from the program and drops the vector.

<img src="orbit-desk.png" width="320" height="288" alt="The sun and three moving bodies on Orbit Desk's star map.">

## Plan for 7 KiB of shared working memory

The backend reserves 7,168 bytes at `$C300–$DEFF`. It places fixed frames at the bottom, reusing slots for calls that cannot overlap. The largest argument or return transfer needed by a recursive call sits above those frames. When heap operations are reachable, the next address is rounded up to a 16-byte boundary.

```text
$C300   fixed frames | recursive transfer | padding
        DynamicBase  | allocated blocks grow upward
                     | free space
                     | saved frames and addressable locals grow downward
$DF00   CPU stack    | return addresses and runtime scratch
$E000   initial SP
```

Search the generated assembly for `DEF DynamicBase`. The initial dynamic budget is `$DF00 - DynamicBase`. In a running cartridge, subtract the little-endian word at `$C0C0` from the word at `$C0C2` to find the unused gap. This excludes reusable holes inside the heap. The words are initialized only for programs that include the heap or recursion. The MBC5 flag adds ROM and battery storage. It leaves this working-memory budget unchanged.

## Heap-backed values

Use normal Blood ownership and scope rules. For example, the following function keeps a vector and a separate clone alive at the same time.

```blood
fn sample(n: u8) -> u16 {
    let v = Vec.with_capacity<u16>(2)
    v.push(500)
    for i in 0..n.to_u64() { v.push(i.to_u16() + 1) }
    let copy = v.clone()
    v[0] = 9
    copy[0] + v[0]
}
```

[Allocation lowering](../blood_gbc/heap.py) recognizes the buffer and box operations emitted by Blood 0.0.26. The [allocator](../blood_gbc/heap.asm) checks the full request before narrowing it to a cartridge address. Blocks have a 16-byte header, a 16-byte-aligned payload and at least eight zero guard bytes. The total span rounds up to a multiple of 16. For example, a 33-byte payload takes 64 bytes. Vectors may reserve more capacity than their current length.

* Allocation searches free blocks in address order, splitting a larger hole if possible. Freeing coalesces adjacent holes and returns the free tail to the shared gap.
* A growing top block can extend in place. Otherwise the new block must fit while the old one is still live. Reserve predictable capacities outside the frame loop to avoid copying or fragmentation.
* The compiler emits the reachable ownership helpers for nested containers and recursive enums. [String routines](../blood_gbc/strings.asm) handle small inline strings, borrowed slices and owned buffers. Integer interpolation supports unsigned decimal formatting through `std.text.push_u64`. See [the string cartridge](../tests/programs/strings.blood) for examples.
* The allocator checks alignment up to 16 bytes. An oversized request or collision with a recursive frame stops with `TRAP 07`. An invalid release or a second release of a free block stops with `TRAP 09`. Programs do not recover from traps.

Use the [heap tests](../tests/programs/heap.blood) for vector growth, reserve, clone, boxes and recursion with live allocations. The [ownership tests](../tests/programs/owned.blood) include lists, trees and nested vectors. The [byte-buffer cartridge](../tests/programs/vecbuf.blood) edits a vector with resize, append, insert, remove, truncate and slice-copy operations. The [sorting cartridge](../tests/programs/sort.blood) uses Blood's specialized `Vec<u8>.sort()`. Directly resolved comparisons work even when Blood passes a redundant function descriptor. Actual indirect calls remain unsupported.

## Recursion

Direct and mutual calls use the same Blood syntax as other calls.

```blood
fn even(n: u8) -> bool { if n == 0 { true } else { odd(n - 1) } }
fn odd(n: u8) -> bool { if n == 0 { false } else { even(n - 1) } }
```

The backend groups mutually reachable functions into a single static slot range. A call within such a group saves the caller's slots to the [recursive stack](../blood_gbc/recursion.asm), stages the arguments, invokes the callee and stages the result before restoring the caller. Each invocation gets its own addressable local objects. A slice borrowed from an ancestor continues to reference that ancestor's data. The [recursive test program](../tests/programs/recursion.blood) checks this by mutating an outer array through a nested call.

Two limits apply. The secondary stack must fit between the heap and `$DF00`. The hardware stack must also have room for return addresses, MBC5 bank restoration and 64 bytes reserved for helper calls. Either runtime limit produces `TRAP 08` before the stack can overwrite live storage. The safe depth depends on the function, the amount already allocated and the banking mode. Use an explicit loop for unbounded iteration.

## Software floating point

The [SM83 routines](../blood_gbc/float.asm) unpack binary16, binary32 and binary64 into a normalized 64-bit significand, a signed exponent, a sign bit and a value class. Packing uses round-to-nearest with ties to even and supports subnormals, signed zeros, infinities and NaNs. Arithmetic can quiet a NaN and change its payload. The runtime exposes no floating-point exception flags or configurable rounding mode.

| Operation | Behavior |
| --- | --- |
| `+`, `-`, `*`, `/`, `%` | Software arithmetic. Remainder follows LLVM `frem`. Floating division by zero follows floating-point special-value rules. |
| Comparisons | Ordered and unordered comparisons cover signed zero and NaN. |
| Conversions | Floating-point width changes and signed or unsigned integer conversions through 64 bits. Blood's saturating casts clamp infinities and map NaN to zero. |
| Common math | Negation, absolute value, copy sign, floor, ceiling, truncation, Blood's `round` and square root on supported lowered paths. |
| `std.f32.fma`, `std.f64.fma` | [Fused multiply-add](../blood_gbc/fma.asm) retains the full 128-bit product through alignment and cancellation, rounding once at the destination precision. |
| `x.sin_cos()`, `std.f32.atan2(y, x)` | [The angles cartridge](../tests/programs/angles.blood) compiles Blood's own library implementations, including a packed pair of results. It also exercises min, max, minimum, maximum, copy sign and finiteness. |

Blood's wasm32 exporter promotes half-precision arithmetic to binary32 before converting the result back to binary16. The cartridge implements the exporter's conversion helpers. For direct access to IEEE encodings, see [the precision cartridge](../tests/programs/precision.blood). The backend implements these operations in software on an 8-bit CPU. Keep repeated division, square root and trigonometry out of timing-sensitive loops. Some math and text formatting functions can depend on additional, unsupported library services.
