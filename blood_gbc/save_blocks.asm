; Block services stay entirely inside one 8 KiB SRAM bank. Validate the
; complete range before writing a single byte. HL = SRAM, BC = byte count.
SaveRange:
    push bc
    call SaveAddress
    pop bc
    push hl
    add hl, bc
    jr c, SaveInvalid
    ld a, h
    cp $c0
    jr c, .valid
    jr nz, SaveInvalid
    ld a, l
    or a
    jr nz, SaveInvalid
.valid:
    pop hl
    ret

SaveInvalid:
    xor a
    ld [$0000], a
    jp BadArgument

IF DEF(USE_SAVE_CRC16)
; CRC-16/CCITT-FALSE. DE = remainder, starting with $ffff.
gbc_save_crc16:
    ld a, [wArgs + 2]
    ld c, a
    ld a, [wArgs + 3]
    ld b, a
    call SaveRange
    ld de, $ffff
    ld a, b
    or c
    jr z, .done
.loop:
    ; x = (high ^ input), folded with its upper four bits
    ld a, [hli]
    xor d
    ld d, a
    swap a
    and 15
    xor d
    ld d, a
    ; remainder = (low << 8) ^ (x << 12) ^ (x << 5) ^ x
    swap a
    and $f0
    xor e
    ld e, a
    ld a, d
    rrca
    rrca
    rrca
    and $1f
    xor e
    ld e, a
    ld a, d
    rrca
    rrca
    rrca
    and $e0
    xor d
    ld d, e
    ld e, a
    dec bc
    ld a, b
    or c
    jr nz, .loop
.done:
    xor a
    ld [$0000], a
    ld b, d
    ld a, e
    ret
ENDC

IF DEF(USE_SAVE_READ_WORDS) || DEF(USE_SAVE_WRITE_WORDS)
; Arguments are a u16 SRAM offset, 32-bit pointer and 32-bit element count.
; Require live program WRAM, excluding runtime pages and the CPU stack.
SaveWords:
    ld hl, wArgs + 4
    ld a, [hli]
    or [hl]
    ld hl, wArgs + 8
    or [hl]
    inc hl
    or [hl]
    jp nz, BadArgument
    ld a, [wArgs + 6]
    ld c, a
    ld a, [wArgs + 7]
    ld b, a
    sla c
    rl b
    jp c, BadArgument
    ld a, [wArgs + 2]
    ld l, a
    ld a, [wArgs + 3]
    ld h, a
    ld a, l
    sub LOW(wFramesBase)
    ld a, h
    sbc HIGH(wFramesBase)
    jp c, BadArgument
    push hl
    add hl, bc
    jp c, BadArgument
    ld a, LOW(wStack)
    sub l
    ld a, HIGH(wStack)
    sbc h
    jp c, BadArgument
    pop de
    call SaveRange
    ld a, b
    or c
    ret

IF DEF(USE_SAVE_READ_WORDS)
gbc_save_read_words:
    call SaveWords
    jr z, SaveClose
    push de
    ld d, h
    ld e, l
    pop hl
    jr SaveCopy
ENDC
IF DEF(USE_SAVE_WRITE_WORDS)
gbc_save_write_words:
    call SaveWords
    jr z, SaveClose
ENDC
SaveCopy:
    call Copy
SaveClose:
    xor a
    ld [$0000], a
    ret
ENDC
