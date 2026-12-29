; Single-rounding fused multiply-add. The product of two binary64 significands
; can have 106 significant bits. Keep both halves until after cancellation.
PUSHS
SECTION "FMA operands", WRAM0[$c2d0]
wFZ: ds 8
wFWideY: ds 16
POPS

FPFma:
    call FPFullProduct
    call FPSwap
    ld de, wFZ
    ld hl, wFX
    ld bc, 8
    call Copy
    call FPUnpack
    call FPSwap
    ld a, [wFCX]
    cp 1
    jp nz, FPAddReady
    ld a, [wFCY]
    or a
    jp z, FPFinishProduct
    cp 1
    jp nz, FPAddReady

    ; Put the larger magnitude in X. At equal high halves the product's
    ; nonnegative low half breaks the tie in its favor.
    ld hl, wFWideY
    ld bc, 8
    call Clear
    call FPMagnitude
    jr nc, .ordered
    call FPSwap
    ld de, wFLow
    ld hl, wFWideY
    ld bc, 8
    call Copy
    ld hl, wFLow
    ld bc, 8
    call Clear
.ordered:
    ld de, wFY
    ld hl, wFWideY + 8
    ld bc, 8
    call Copy
    call FPExpDiff
    call FPAlignWide
    call FPSigns
    jr nz, .subtract
    ld hl, wFLow
    ld de, wFWideY
    ld b, 16
.add:
    ld a, [de]
    adc [hl]
    ld [hli], a
    inc de
    dec b
    jr nz, .add
    jp nc, FPFinishProduct
    call FPRotateRight
    call c, FPSticky
    call FPExpUp
    jp FPFinishProduct
.subtract:
    ld de, wFLow
    ld hl, wFWideY
    ld b, 16
    and a
.sub:
    ld a, [de]
    sbc [hl]
    ld [de], a
    inc hl
    inc de
    dec b
    jr nz, .sub
    call FPTest
    jr nz, .normalize
    ld hl, wFLow
    call FPTest8
    jr nz, .normalize
    ld [wFSX], a
    jp FPSignedZero
.normalize:
    ld a, [wFX + 7]
    bit 7, a
    jp nz, FPFinishProduct
    call FPExpDown
    ld hl, wFLow
    and a
    REPT 8
        rl [hl]
        inc hl
    ENDR
    call FPRotateLeft
    jr .normalize

; Shift a nonzero 128-bit addend right by HL with a sticky low bit.
FPAlignWide:
    ld a, h
    or a
    jr nz, .tiny
    ld a, l
    or a
    ret z
    cp 128
    jr nc, .tiny
    ld b, l
    ld c, 0
.loop:
    ld hl, wFWideY + 15
    and a
    REPT 16
        rr [hl]
        dec hl
    ENDR
    jr nc, .next
    ld c, 1
.next:
    dec b
    jr nz, .loop
    ld a, c
    or a
    ret z
    jr .sticky
.tiny:
    ld hl, wFWideY
    ld bc, 16
    call Clear
.sticky:
    ld hl, wFWideY
    set 0, [hl]
    ret
