; One complete CGB palette update. Read a 128-byte RGB555 palette in the
; caller's bank, apply a five-step mask, then write BG and OBJ in one blank.
; No shadow buffer is kept in WRAM.
gbc_palette_step:
    ld hl, wArgs
    call Slice
    ld a, b
    or a
    jp nz, BadArgument
    ld a, c
    cp 128
    jp nz, BadArgument
    ld a, [wArgs + 8]
    cp 6
    jp nc, BadArgument
    ld b, a
    ld a, [wArgs + 9]
    cp 2
    jp nc, BadArgument
    or a
    ld a, b
    jr z, .index
    ld a, 5
    sub b
.index:
    add a
    ld c, a
    ld b, 0
    ld hl, .masks
    add hl, bc
    ld c, [hl]
    inc hl
    ld b, [hl]
    ld h, d
    ld l, e
    ld d, b
    ld e, c
IF DEF(MUSIC) || DEF(PARALLAX)
    di
ENDC
    ldh a, [rLCDC]
    bit 7, a
    jr z, .upload
.wait:
    call WaitBlank
IF DEF(SOUND_CLIPS) || DEF(PARALLAX)
    ; A long timer packet can straddle the start of VBlank. Leave at
    ; least seven scanlines for the 128 writes even at single CPU speed.
    ldh a, [rLY]
    cp 147
    jr c, .upload
    ei
    nop
    di
    jr .wait
ENDC
.upload:
    ld a, [wArgs + 9]
    or a
    jr nz, .black
    call .white_bank
    jr .done
.black:
    call .black_bank
.done:
IF DEF(MUSIC) || DEF(PARALLAX)
    ei
ENDC
    ret

.masks:
    dw 0, $0421, $0c63, $1ce7, $3def, $7fff

; One pass of 32 colors is 320 M-cycles. Only the mask operation differs.
FOR STYLE, 2
IF STYLE == 0
.white_bank:
ELSE
.black_bank:
ENDC
    ld a, $80
    ldh [rBCPS], a
    ldh [rOCPS], a
    ld c, LOW(rBCPD)
    ld b, 2
.loop{d:STYLE}:
    REPT 32
        ld a, [hli]
IF STYLE == 0
        or e
ELSE
        and e
ENDC
        ldh [c], a
        ld a, [hli]
IF STYLE == 0
        or d
ELSE
        and d
ENDC
        ldh [c], a
    ENDR
    ld c, LOW(rOCPD)
    dec b
    jp nz, .loop{d:STYLE}
    ret
ENDR
