; The CPU stack holds return addresses. Saved register slots and addressable
; local objects use a second stack growing down towards the heap in WRAM.
; BC = size. Return the new top in HL and preserve BC.
RecReserve:
    ld a, [wRecTop]
    sub c
    ld l, a
    ld a, [wRecTop + 1]
    sbc b
    ld h, a
    ld a, [wHeapEnd]
    ld e, a
    ld a, [wHeapEnd + 1]
    ld d, a
    ld a, l
    sub e
    ld a, h
    sbc d
    jp c, RecOverflow
    jr RecSet

; BC = size. Return the old top in DE so the caller can copy its spill back.
RecRelease:
    ld a, [wRecTop]
    ld e, a
    ld l, a
    ld a, [wRecTop + 1]
    ld d, a
    ld h, a
    add hl, bc
RecSet:
    ld a, l
    ld [wRecTop], a
    ld a, h
    ld [wRecTop + 1], a
    ret

RecOverflow:
    ld a, 8
    jp Trap
