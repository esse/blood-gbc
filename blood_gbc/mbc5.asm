; Always resident in ROM bank 0. BC = bank number, HL = entry address.
; The old mapping lives on the CPU stack across nested calls.
BankCall:
    ld a, [wBank]
    ld e, a
    ld a, [wBank + 1]
    ld d, a
    push de
    call SelectBank
    call .invoke
    pop bc
    jp SelectBank
.invoke:
    jp hl

SelectBank:
    ld a, c
    ld [wBank], a
    ld [$2000], a
    ld a, b
    ld [wBank + 1], a
    ld [$3000], a
    ret

; Map a flat address in 0..32767 to one of four 8 KiB SRAM banks.
SaveAddress:
    ld a, [wArgs]
    ld l, a
    ld a, [wArgs + 1]
    bit 7, a
    jp nz, BadArgument
    ld b, a
    and $1f
    or $a0
    ld h, a
    ld a, $0a
    ld [$0000], a
    ld a, b
    REPT 3
        rlca
    ENDR
    and 3
    ld [$4000], a
    ret

gbc_save_read:
    call SaveAddress
    ld b, [hl]
    xor a
    ld [$0000], a
    ld a, b
    ret

gbc_save_write:
    call SaveAddress
    ld a, [wArgs + 2]
    ld [hl], a
    xor a
    ld [$0000], a
    ret
