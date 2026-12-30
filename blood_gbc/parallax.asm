; Upper screen bands use an independent horizontal scroll and share a
; vertical origin. The final band uses Console.scroll. Only present()
; publishes a new table, so a busy frame repeats the last complete split.
PUSHS
SECTION "Scanline interrupt", ROM0[$48]
    jp BandInterrupt
SECTION "Scroll bands", HRAM[$ff90]
hBandStage: ds 5
hBandPtr: ds 1
; Each row contains LYC for the following row, SCX and SCY.
hBandTop: ds 3
hBandMid: ds 3
hBandBase: ds 3
POPS

gbc_parallax:
    ld hl, wArgs
    ld a, [hli]
    call .validate
    ld b, a
    inc hl
    ld a, [hl]
    or a
    jr z, .copy
    call .validate
    cp b
    jp z, BadArgument
    jp c, BadArgument
    ld a, b
    or a
    jp z, BadArgument
.copy:
    ld de, wArgs
    ld hl, hBandStage
    ld bc, 5
    jp Copy
.validate:
    cp 144
    jp nc, BadArgument
    bit 0, a
    jp nz, BadArgument
    bit 1, a
    jp nz, BadArgument
    bit 2, a
    jp nz, BadArgument
    ret

BandOff:
    xor a
    ldh [rSTAT], a
    ld a, [$ffff]
    res 1, a
    ld [$ffff], a
    ldh a, [$ff0f]
    res 1, a
    ldh [$ff0f], a
    ret

BandPublish:
    call BandOff
    ldh a, [hBandStage]
    or a
    jr nz, .split
    ld a, [wScrollX]
    ldh [rSCX], a
    ld a, [wScrollY]
    ldh [rSCY], a
    ret
.split:
    dec a
    ld hl, hBandTop
    ld [hli], a
    ldh [$ff45], a
    ldh a, [hBandStage + 1]
    ld [hli], a
    ldh [rSCX], a
    ldh a, [hBandStage + 4]
    ld [hli], a
    ldh [rSCY], a
    ldh a, [hBandStage + 2]
    or a
    jr z, .base
    dec a
    ld [hli], a
    ldh a, [hBandStage + 3]
    ld [hli], a
    ldh a, [hBandStage + 4]
    ld [hli], a
.base:
    ld a, 144
    ld [hli], a
    ld a, [wScrollX]
    ld [hli], a
    ld a, [wScrollY]
    ld [hl], a
    ld a, LOW(hBandMid)
    ldh [hBandPtr], a
    ld a, $40
    ldh [rSTAT], a
    ld a, [$ffff]
    set 1, a
    ld [$ffff], a
    ret

; LYC fires on the line before the split. Write both scroll registers in
; HBlank, then reset to the first band in VBlank even without present().
BandInterrupt:
    push af
    push bc
    push hl
    ldh a, [hBandPtr]
    ld l, a
    ld h, $ff
    ld a, [hli]
    ldh [$ff45], a
    cp 144
    ld a, [hli]
    ld b, a
    ld a, [hli]
    ld c, a
    ld a, l
    jr nz, .next
    ld a, LOW(hBandTop)
.next:
    ldh [hBandPtr], a
.wait:
    ldh a, [rSTAT]
    and 2
    jr nz, .wait
    ld a, b
    ldh [rSCX], a
    ld a, c
    ldh [rSCY], a
    pop hl
    pop bc
    pop af
    reti
