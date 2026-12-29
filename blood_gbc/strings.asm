; Blood's 24-byte strings. A high byte $80..$97 stores the inline length.
; A zero capacity or borrowed tag describes read-only data. Only a positive
; capacity owns the pointed-to block. Temporary output survives heap calls.
PUSHS
SECTION "String arguments", WRAM0[$c280]
wStrOut: ds 24
wStrPlace: ds 2
wStrOther: ds 2
wStrLeft: ds 2
wStrLength: ds 2
wStrRight: ds 2
wStrCount: ds 2
wStrCap: ds 2
wStrSpare: ds 2
wStrBCD: ds 10
wStrNumber: ds 8
wStrDigits: ds 20
wStrEnd:
POPS

StringInit:
    ld hl, wStrOut
    ld bc, wStrEnd - wStrOut
    jp Clear

; HL = descriptor, returning DE = data, BC = length, HL = owned capacity.
StringRead:
    push hl
    ld de, 23
    add hl, de
    ld a, [hl]
    and $e0
    cp $80
    jr nz, .external
    ld a, [hl]
    and 31
    ld c, a
    ld b, 0
    pop de
    ld hl, 0
    ret
.external:
    bit 7, [hl]
    pop hl
    push af
    ld a, [hli]
    ld e, a
    ld d, [hl]
    ld bc, 7
    add hl, bc
    ld a, [hli]
    ld c, a
    ld b, [hl]
    pop af
    jr nz, .borrowed
    push de
    ld de, 7
    add hl, de
    ld a, [hli]
    ld h, [hl]
    ld l, a
    pop de
    ret
.borrowed:
    ld hl, 0
    ret

StringLeft:
    HEAP_GET l, wStrPlace, h
    call StringRead
    HEAP_PUT e, wStrLeft, d
    HEAP_PUT c, wStrLength, b
    ret
StringRight:
    HEAP_GET l, wStrOther, h
    call StringRead
    HEAP_PUT e, wStrRight, d
    HEAP_PUT c, wStrCount, b
    ret

StringJoin:
    call StringLeft
    call StringRight
    jr StringBuild

StringPush:
    call StringLeft
    HEAP_PUT l, wStrCap, h
    jr StringBuild

StringReserve:
    call StringPush
    HEAP_GET l, wStrPlace, h
    ld de, wStrOut
    ld bc, 24
    jp Copy

StringClear:
    call StringLeft
    ld a, l
    or h
    HEAP_GET l, wStrPlace, h
    ld bc, 24
    jp z, Clear
    ld bc, 8
    add hl, bc
    jp Clear

StringBuild:
    HEAP_GET l, wStrLength, h
    HEAP_GET c, wStrCount, b
    add hl, bc
    jp c, HeapOOM
    HEAP_PUT l, wHeapLen, h
    HEAP_GET c, wStrSpare, b
    add hl, bc
    jp c, HeapOOM
    HEAP_GET c, wStrCap, b
    ld a, b
    or c
    jr nz, .owned
    ld a, h
    or a
    jr nz, .allocate
    ld a, l
    cp 24
    jr nc, .allocate
    ; A with_capacity call has no source and explicitly wants a heap block.
    ld a, [wStrSpare]
    or a
    jr z, .inline
    ld a, [wStrPlace]
    ld b, a
    ld a, [wStrPlace + 1]
    or b
    jr z, .allocate
.inline:
    ld a, [wHeapLen]
    or a
    ret z
    or $80
    ld [wStrOut + 23], a
    ld hl, wStrOut
    HEAP_GET e, wStrLeft, d
    HEAP_GET c, wStrLength, b
    ld a, b
    or c
    call nz, Copy
    jp .suffix
.owned:
    ; Preserve spare capacity after clear and reserve.
    ld a, c
    sub l
    ld a, b
    sbc h
    jr c, .allocate
    ld h, b
    ld l, c
.allocate:
    HEAP_PUT l, wHeapCap, h
    HEAP_GET e, wStrLeft, d
    HEAP_PUT e, wHeapOld, d
    HEAP_GET c, wStrLength, b
    HEAP_PUT c, wHeapKeep, b
    ld hl, 1
    HEAP_PUT l, wHeapElem, h
    HEAP_GET l, wStrCap, h
    ld a, h
    or l
    ld [wHeapOwned], a
    call HeapResize
    HEAP_GET l, wHeapCap, h
    HEAP_PUT l, wStrOut + 16, h
    HEAP_GET l, wHeapLen, h
    HEAP_PUT l, wStrOut + 8, h
    HEAP_GET l, wHeapNew, h
    HEAP_PUT l, wStrOut, h
    HEAP_GET c, wStrLength, b
    add hl, bc
.suffix:
    HEAP_GET c, wStrCount, b
    ld a, b
    or c
    ret z
    HEAP_GET e, wStrRight, d
    jp Copy

StringEqual:
    call StringLeft
    call StringRight
    HEAP_GET l, wStrLength, h
    ld a, l
    cp c
    jr nz, .no
    ld a, h
    cp b
    jr nz, .no
    call StringCompare
    or a
    jr nz, .no
    ld a, 1
    ret
.no:
    xor a
    ret

StringCompare:
    HEAP_GET l, wStrRight, h
    HEAP_GET e, wStrLeft, d
    HEAP_GET c, wStrCount, b
.loop:
    ld a, b
    or c
    ret z
    ld a, [de]
    cp [hl]
    jr nz, .different
    inc hl
    inc de
    dec bc
    jr .loop
.different:
    ld a, 1
    ret nc
    ld a, $ff
    ret

; The portable std.text.push_u64 implementation contains SIMD digit packing.
; Accumulate 64 input bits in ten packed BCD bytes, then strip leading zeros.
StringDecimal:
    ld b, 64
.bit:
    ld hl, wStrNumber
    and a
    REPT 8
        rl [hl]
        inc hl
    ENDR
    ld hl, wStrBCD
    REPT 10
        ld a, [hl]
        adc a, a
        daa
        ld [hli], a
    ENDR
    dec b
    jr nz, .bit
    ld hl, wStrDigits
    ld de, wStrBCD + 9
    ld b, 10
.unpack:
    ld a, [de]
    swap a
    and $f
    add '0'
    ld [hli], a
    ld a, [de]
    and $f
    add '0'
    ld [hli], a
    dec de
    dec b
    jr nz, .unpack
    ld hl, wStrDigits
    ld c, 20
.trim:
    ld a, c
    cp 1
    jr z, .append
    ld a, [hl]
    cp '0'
    jr nz, .append
    inc hl
    dec c
    jr .trim
.append:
    HEAP_PUT l, wStrRight, h
    ld a, c
    ld [wStrCount], a
    jp StringReserve
