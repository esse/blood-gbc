"""Translate the pinned Blood allocation ABI into checked 16-bit WRAM requests."""

from . import CompileError
from .asm import Asm, Value

# Calls produced by the wasm32 LLVM exporter for Vec, buf and Box payloads.
# Names are checked before traversing the host implementation of std.rt.
WORD = Value(2, 1)
BUFFERS = {"buf_alloc_exact", "buf_alloc_exact_buf", "buf_alloc_checked", "buf_alloc_zeroed_buf"}
FREE = {
    "str_free_val",
    "buf_free_sized",
    "buf_free_bytes",
    "box_free_bytes",
    "box_free_16",
    "rt_free",
}
GROW = {"buf_grow_val", "buf_regrow_u8_val", "buf_copy_val"}
BOXES = {"box_alloc_cell", "box_alloc", "box_alloc_16", "rt_alloc"}


def heap_call(symbol: str) -> str | None:
    if symbol in ("__blood_cell_alloc", "free", "malloc", "calloc"):
        return symbol
    if not symbol.startswith("blood$std.rt."):
        return None
    name = symbol.split("$")[1].removeprefix("std.rt.")
    if name.removesuffix("_aligned") in BUFFERS | FREE | GROW | BOXES:
        return name
    return None


def narrow(a: Asm, value: Value) -> Value:
    """Fail before truncation, including for a dynamic 64-bit length."""
    if value.size < 2:
        raise CompileError("unexpected narrow heap argument")
    if isinstance(value.place, int):
        if value.place > 65535:
            a.emit("jp HeapOOM")
    else:
        for i in range(2, value.size):
            if value.byte(i) != "0":
                a.load(value, i)
                a.emit("or a", "jp nz, HeapOOM")
    return value.part(0, 2)


def generate(a: Asm, name: str, out: Value, args: list[Value]) -> None:
    """Map all three buffer return conventions without exposing target pointers."""
    base = name.removesuffix("_aligned")

    def field(key: str, v: Value):
        a.copy(Value(2, "wHeap" + key), narrow(a, v))

    def result(key: str, offset: int):
        a.copy(out.part(offset, 2), Value(2, "wHeap" + key))

    def alignment(v):
        if not isinstance(v.place, int) or v.place not in (1, 2, 4, 8, 16):
            raise CompileError("heap requires a known alignment of at most 16 bytes")

    if base in FREE or base == "free":
        # Box drops also use buf_free_sized, with a sentinel capacity.
        # The allocator owns the span and does not infer it from that tag.
        skipped = a.fresh()
        if base == "str_free_val":
            # Inline and borrowed strings use non-positive signed capacity
            # tags. Their first word can be arbitrary bytes, not a pointer.
            a.load(args[1], 7)
            a.emit("bit 7, a", f"jp nz, {skipped}")
            a.load(args[1])
            a.emit("ld b, a")
            for i in range(1, 8):
                a.load(args[1], i)
                a.emit("or b", "ld b, a")
            a.emit(f"jp z, {skipped}")
        a.pair("hl", narrow(a, args[0]))
        a.emit("call HeapFree")
        if base == "str_free_val":
            a.label(skipped)
        if out:
            a.copy(out, Value(out.size, 0))
        return

    if name.endswith("_aligned"):
        alignment(args[-2])
    a.emit("ld hl, wHeapOld", "ld bc, wHeapNew + 2 - wHeapOld", "call Clear")
    action = "HeapResize"
    if base in ("__blood_cell_alloc", "malloc", "calloc"):
        field("Cap", args[0])
        field("Elem", args[1] if base == "calloc" else WORD)
        if base == "__blood_cell_alloc":
            alignment(args[1])
    elif base in BOXES:
        if base == "box_alloc_cell":
            source, size, align, _ = args
            alignment(align)
            field("Old", source)
            field("Keep", size)
        elif base == "box_alloc_16":
            size = Value(2, 16)
        else:
            size = args[0]
            if base == "box_alloc":
                alignment(args[1])
        field("Cap", size)
        field("Elem", WORD)
    elif base in BUFFERS:
        field("Cap", args[0])
        field("Elem", args[1])
    elif base == "buf_copy_val":
        field("Old", args[0])
        field("Cap", args[1])
        field("Len", args[2])
        field("Elem", args[3])
        action = "HeapItems"
    elif base in GROW:
        # A zero-capacity source is a borrowed buffer. Copy it without freeing it.
        field("Old", args[0])
        field("Len", args[1])
        cap = narrow(a, args[2])
        a.load(cap)
        a.emit("ld b, a")
        a.load(cap, 1)
        a.emit("or b", "ld [wHeapOwned], a")
        if base == "buf_grow_val":
            field("Keep", args[1])
            field("Elem", args[3])
            action = "HeapGrow"
        else:
            field("Cap", args[4])
            flag = args[5].place
            if flag not in (0, 1):
                raise CompileError("expected constant byte or element mode for a buffer resize")
            if flag:
                field("Keep", args[3])
                action = "HeapBytesMode"
            else:
                field("Elem", args[3])
                action = "HeapItems"
    else:
        raise CompileError(f"unknown heap operation {name}")
    a.emit(f"call {action}")
    expected = 16 if base == "buf_grow_val" else 24 if base in GROW else 8
    if base in ("__blood_cell_alloc", "malloc", "calloc"):
        expected = 4
    if not out or out.size != expected:
        raise CompileError(f"unexpected result type for {name}")
    a.copy(out, Value(out.size, 0))
    result("New", 0)
    if expected == 24:
        result("Len", 8)
    if expected >= 16:
        result("Cap", expected - 8)
