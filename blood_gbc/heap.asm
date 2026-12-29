; Non-moving first-fit allocator for the Blood buffer and Box ABI.
; Blocks start on 16-byte boundaries. Bytes 0..1 hold the total block span,
; with bit 0 set on free blocks. The aligned payload starts at +16. Keep an
; eight-byte zero guard after every buffer (including an empty allocation).
PUSHS
SECTION "Heap arguments", WRAM0[$c0c4]
wHeapOld: ds 2
wHeapOwned: ds 1
wHeapElem: ds 2
wHeapKeep: ds 2
wHeapLen: ds 2
wHeapCap: ds 2
wHeapSpan: ds 2
wHeapNew: ds 2
wHeapSize: ds 2
POPS

HeapOOM:
    ld a, 7
    jp Trap
HeapInvalid:
    ld a, 9
    jp Trap

; Little-endian loads and stores for a 16-bit object in static memory.
MACRO HEAP_GET
    ld a, [\2]
    ld \1, a
    ld a, [\2 + 1]
    ld \3, a
ENDM
MACRO HEAP_PUT
    ld a, \1
    ld [\2], a
    ld a, \3
    ld [\2 + 1], a
ENDM

; DE elements -> HL bytes. The factor is usually 1, 2, 4 or 8.
HeapBytes:
    ld hl, 0
    ld a, d
    or e
    ret z
    HEAP_GET c, wHeapElem, b
    ld a, b
    or c
    ret z
.loop:
    add hl, de
    jp c, HeapOOM
    ld a, h
    cp $20
    jp nc, HeapOOM
    dec bc
    ld a, b
    or c
    jr nz, .loop
    ret

; A push doubles the old length (minimum four elements).
HeapGrow:
    HEAP_GET l, wHeapLen, h
    add hl, hl
    jp c, HeapOOM
    ld a, h
    or a
    jr nz, .ready
    ld a, l
    cp 4
    jr nc, .ready
    ld l, 4
.ready:
    HEAP_PUT l, wHeapCap, h
    jr HeapResize

; Byte-buffer mode keeps a byte count and publishes the requested length.
HeapBytesMode:
    HEAP_GET l, wHeapCap, h
    HEAP_PUT l, wHeapLen, h
    HEAP_GET e, wHeapKeep, d
    ld a, l
    sub e
    ld a, h
    sbc d
    jr nc, .fits
    HEAP_PUT l, wHeapKeep, h
.fits:
    ld hl, 1
    HEAP_PUT l, wHeapElem, h
    call HeapAtLeastOne
    jr HeapResize

; Clamp a clone or resize to its requested capacity and preserve live items.
HeapItems:
    call HeapAtLeastOne
    HEAP_GET l, wHeapLen, h
    HEAP_GET e, wHeapCap, d
    ld a, l
    sub e
    ld a, h
    sbc d
    jr c, .fits
    ld l, e
    ld h, d
    HEAP_PUT l, wHeapLen, h
.fits:
    HEAP_PUT l, wHeapKeep, h
    jr HeapResize

; A zero capacity marks borrowed data in the ABI. A clone or resize always
; returns owned storage, even if the buffer is empty.
HeapAtLeastOne:
    HEAP_GET e, wHeapCap, d
    ld a, d
    or e
    ret nz
    inc a
    ld [wHeapCap], a
    ret

HeapResize:
    HEAP_GET e, wHeapCap, d
    call HeapBytes
    HEAP_PUT l, wHeapSize, h
    ld bc, 16 + 8 + 15
    add hl, bc
    ld a, l
    and $f0
    ld l, a
    HEAP_PUT l, wHeapSpan, h
    HEAP_GET e, wHeapKeep, d
    call HeapBytes
    HEAP_PUT l, wHeapKeep, h
    ld a, [wHeapOwned]
    or a
    jr z, .allocate
    HEAP_GET l, wHeapOld, h
    ld a, l
    or h
    jr z, .allocate
    ld de, -16
    add hl, de
    call HeapRead
    bit 0, c
    jp nz, HeapInvalid
    HEAP_GET e, wHeapSpan, d
    ld a, c
    sub e
    ld a, b
    sbc d
    jr nc, .reuse
    push hl
    add hl, bc
    call HeapAtEnd
    pop hl
    jr nz, .allocate
    ; A top block expands in place. Clear its extension, including the guard.
    push hl
    add hl, de
    call HeapSetEnd
    pop hl
    ld a, e
    ld [hli], a
    ld [hl], d
    dec hl
    add hl, bc
    ld a, e
    sub c
    ld c, a
    ld a, d
    sbc b
    ld b, a
    call Clear
.reuse:
    HEAP_GET l, wHeapOld, h
    HEAP_PUT l, wHeapNew, h
    ; A shrink can place the new guard inside the original live data.
    HEAP_GET e, wHeapSize, d
    add hl, de
    ld bc, 8
    jp Clear
.allocate:
    call HeapAllocate
    HEAP_GET e, wHeapOld, d
    ld a, d
    or e
    ret z
    HEAP_GET c, wHeapKeep, b
    ld a, b
    or c
    jr z, .release
    HEAP_GET l, wHeapNew, h
    call Copy
.release:
    ld a, [wHeapOwned]
    or a
    ret z
    HEAP_GET l, wHeapOld, h
    jp HeapFree

; Load a block span into BC, keeping HL at the header.
HeapRead:
    ld a, [hli]
    ld c, a
    ld b, [hl]
    dec hl
    ret

HeapAtEnd:
    ld a, [wHeapEnd]
    cp l
    ret nz
    ld a, [wHeapEnd + 1]
    cp h
    ret

; Reject an allocation before changing any heap metadata or live contents.
HeapSetEnd:
    push bc
    HEAP_GET c, wRecTop, b
    ld a, c
    sub l
    ld a, b
    sbc h
    jp c, HeapOOM
    pop bc
    HEAP_PUT l, wHeapEnd, h
    ret

HeapAllocate:
    ld hl, DynamicBase
    HEAP_GET e, wHeapSpan, d
.scan:
    call HeapAtEnd
    jr z, .append
    call HeapRead
    bit 0, c
    jr z, .next
    res 0, c
    ld a, c
    sub e
    ld a, b
    sbc d
    jr nc, .found
.next:
    add hl, bc
    jr .scan
.found:
    ; Split a larger hole, leaving another free block after the new one.
    ld a, c
    sub e
    ld c, a
    ld a, b
    sbc d
    ld b, a
    or c
    jr z, .claim
    push hl
    add hl, de
    set 0, c
    ld a, c
    ld [hli], a
    ld [hl], b
    pop hl
    jr .claim
.append:
    push hl
    add hl, de
    call HeapSetEnd
    pop hl
.claim:
    ld a, e
    ld [hli], a
    ld [hl], d
    ld bc, 15
    add hl, bc
    HEAP_PUT l, wHeapNew, h
    ld a, e
    sub 16
    ld c, a
    ld a, d
    sbc 0
    ld b, a
    jp Clear

; Validate the exact payload address. Merge adjacent holes and release any
; free tail back to the downward-growing stack, even after out-of-order frees.
HeapFree:
    ld a, l
    or h
    ret z
    ld de, -16
    add hl, de
    ld d, h
    ld e, l
    ld hl, DynamicBase
.find:
    call HeapAtEnd
    jp z, HeapInvalid
    call HeapRead
    ld a, e
    cp l
    jr nz, .advance
    ld a, d
    cp h
    jr z, .found
.advance:
    res 0, c
    add hl, bc
    jr .find
.found:
    bit 0, c
    jp nz, HeapInvalid
    set 0, [hl]
    ld hl, DynamicBase
.sweep:
    call HeapAtEnd
    ret z
    call HeapRead
    bit 0, c
    jr nz, .hole
    add hl, bc
    jr .sweep
.hole:
    ld d, h
    ld e, l
.next:
    res 0, c
    add hl, bc
    call HeapAtEnd
    jr z, .trim
    call HeapRead
    bit 0, c
    jr nz, .next
    ; Write one free span from DE up to this live block.
    ld a, l
    sub e
    ld c, a
    ld a, h
    sbc d
    ld b, a
    ld a, c
    or 1
    ld [de], a
    inc de
    ld a, b
    ld [de], a
    jr .sweep
.trim:
    HEAP_PUT e, wHeapEnd, d
    ret
