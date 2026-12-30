; Optional bulk I/O for scrolling worlds and multi-tile actors.
; Every slice is consumed synchronously, while the caller's ROM bank is live.
gbc_lookup:
    ld hl, wArgs + 2
    call Slice
    ld a, [wArgs]
    ld l, a
    sub c
    ld a, [wArgs + 1]
    ld h, a
    sbc b
    jp nc, BadArgument
    add hl, de
    ld a, [hl]
    ret

gbc_clear_sprites:
    ld hl, wOAM
    ld bc, 160
    jp Clear

; Each part is [relative x, relative y, tile, attributes].
gbc_metasprite:
    ld hl, wArgs + 3
    call Slice
    call SpriteAddress
    ld a, c
    and 3
    or b
    jp nz, BadArgument
    ld a, c
    or a
    ret z
    add l
    jp c, BadArgument
    cp 161
    jp nc, BadArgument
.loop:
    ld a, [de]
    inc de
    ld b, a
    ld a, [wArgs + 1]
    add b
    add 8
    ld b, a
    ld a, [de]
    inc de
    push bc
    ld b, a
    ld a, [wArgs + 2]
    add b
    add 16
    ld [hli], a
    pop bc
    ld a, b
    ld [hli], a
    ld a, [de]
    inc de
    ld [hli], a
    ld a, [de]
    inc de
    ld [hli], a
    ld a, c
    sub 4
    ld c, a
    jr nz, .loop
    ret

; Interleaved pairs. Offset and stride count tiles. Wrap destination at
; 32x32 so an edge strip can be prefetched before scrolling across a seam.
gbc_blit:
    ld hl, wArgs + 7
    call Slice
    bit 0, c
    jp nz, BadArgument
    srl b
    rr c
    push de
    ld a, [wArgs + 5]
    ld l, a
    ld a, [wArgs + 6]
    ld h, a
    push hl
    ld a, [wArgs + 2]
    dec a
    cp 32
    jp nc, BadArgument
    inc a
    ld e, a
    ld d, 0
    add hl, de
    jp c, BadArgument
    ld a, [wArgs + 4]
    cp e
    jp c, BadArgument
    ld e, a
    ld a, [wArgs + 3]
    dec a
    cp 32
    jp nc, BadArgument
    or a
    jr z, .check
.stride:
    add hl, de
    jp c, BadArgument
    dec a
    jr nz, .stride
.check:
    ld a, c
    sub l
    ld a, b
    sbc h
    jp c, BadArgument
    pop hl
    pop de
    add hl, hl
    add hl, de
    ld d, h
    ld e, l
    ld a, [wArgs]
    and 31
    ld [wArgs], a
.row:
    ld a, [wArgs + 1]
    and 31
    ld [wArgs + 1], a
    call MapAddress
    ld a, [wArgs + 2]
    ld c, a
    push de
.cell:
    WAIT_VRAM
    ld a, [de]
    ld [hl], a
    END_VRAM
    inc de
    ld a, 1
    ldh [rVBK], a
    WAIT_VRAM
    ld a, [de]
    ld [hl], a
    END_VRAM
    inc de
    xor a
    ldh [rVBK], a
    ld a, l
    inc a
    and 31
    ld b, a
    ld a, l
    and $e0
    or b
    ld l, a
    dec c
    jr nz, .cell
    pop de
    ld hl, wArgs + 3
    dec [hl]
    ret z
    ld hl, wArgs + 1
    inc [hl]
    ld a, [wArgs + 4]
    ld l, a
    ld h, 0
    add hl, hl
    add hl, de
    ld d, h
    ld e, l
    jr .row

; Text window on the second tile map. Empty data hides the window. A full
; page consists of exactly (18 - top) rows of 20 ASCII tile IDs each.
gbc_window:
    ld hl, wArgs + 2
    call Slice
    ld a, b
    or c
    jr nz, .show
    ld [wWindow], a
    ret
.show:
    ld a, [wArgs]
    cp 18
    jp nc, BadArgument
    ld h, a
    ld a, 18
    sub h
    ld l, a
    ld h, 0
    add hl, hl
    add hl, hl
    push de
    ld d, h
    ld e, l
    add hl, hl
    add hl, hl
    add hl, de
    pop de
    ld a, l
    cp c
    jp nz, BadArgument
    ld a, h
    cp b
    jp nz, BadArgument
    ld hl, $9c00
.row:
    push bc
    ld b, 20
.cell:
    WAIT_VRAM
    ld a, [de]
    inc de
    ld [hl], a
    END_VRAM
    ld a, 1
    ldh [rVBK], a
    WAIT_VRAM
    ld a, [wArgs + 1]
    ld [hli], a
    END_VRAM
    xor a
    ldh [rVBK], a
    dec b
    jr nz, .cell
    ld bc, 12
    add hl, bc
    pop bc
    ld a, c
    sub 20
    ld c, a
    ld a, b
    sbc 0
    ld b, a
    or c
    jr nz, .row
    ld a, [wArgs]
    add a
    add a
    add a
    ld [wWindow + 1], a
    ld a, $60
    ld [wWindow], a
    ret

; Shadow OAM stays intact. Suppress only the hardware sprites touching the
; text window after DMA during VBlank. Even 40 clipped entries fit in the
; remaining blanking interval, and closing the window restores them on DMA.
ClipWindowSprites:
    ld a, [wWindow + 1]
    add 9
    ld c, a
    ld b, 40
    ld hl, $fe00
    ld de, 4
.loop:
    ld a, [hl]
    cp c
    jr c, .keep
    ld [hl], 0
.keep:
    add hl, de
    dec b
    jr nz, .loop
    ret
