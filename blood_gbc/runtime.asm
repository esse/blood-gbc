; Resident in bank 0. Audio and scanline interrupts are optional.
DEF rP1   EQU $ff00
DEF rLCDC EQU $ff40
DEF rSTAT EQU $ff41
DEF rSCY  EQU $ff42
DEF rSCX  EQU $ff43
DEF rLY   EQU $ff44
DEF rDMA  EQU $ff46
DEF rVBK  EQU $ff4f
DEF rBCPS EQU $ff68
DEF rBCPD EQU $ff69
DEF rOCPS EQU $ff6a
DEF rOCPD EQU $ff6b

SECTION "OAM mirror and runtime", WRAM0[$c000]
wOAM: ds 160
wStatus: ds 1
wTrap: ds 1
wFrames: ds 2
wScrollX: ds 1
wScrollY: ds 1
wArgs: ds 16
IF DEF(SCENES)
wWindow: ds 2
ENDC
IF DEF(BANKED)
wBank: ds 2
ENDC
IF DEF(USE_SEED) || DEF(USE_RANDOM_WORD) || DEF(USE_RANDOM_STATE)
wRandom: ds 2
ENDC
IF DEF(USE_ON_GBA)
wBootB: ds 1
ENDC

IF DEF(DYNAMIC)
SECTION "Dynamic memory bounds", WRAM0[$c0c0]
wHeapEnd: ds 2
wRecTop: ds 2
ENDC

SECTION "Diagnostic page", WRAM0[$c100]
wDebug: ds 256

SECTION "Arithmetic scratch", WRAM0[$c200]
wX: ds 16
wY: ds 8
wProduct: ds 16
wSign: ds 1
wOverflow: ds 1

SECTION "Header", ROM0[$100]
    nop
    jp Start
    ds $150 - @, 0

SECTION "Cartridge", ROM0[$150]
Start:
    di
    ld sp, $e000
IF DEF(USE_ON_GBA)
    push bc
ENDC
    xor a
    ld [$ffff], a
    ldh [$ff0f], a
    ldh [$ff26], a
IF DEF(PARALLAX)
    ldh [hBandStage], a
    ldh [rSTAT], a
ENDC
IF DEF(AUDIO_TIMER)
    ; WaitBlank may run before the first WRAM clear.
    ldh [$ff07], a
IF DEF(SOUND_CLIPS)
    ld [wClipDelay], a
ENDC
IF DEF(TIMER_MUSIC)
    ld [wMusicRate], a
ENDC
ENDC
    call gbc_screen_off
    ; Select WRAM bank 1 and clear the OAM mirror, mailbox and debug page.
    ld a, 1
    ldh [$ff70], a
    ld hl, wOAM
    ld bc, $200
    call Clear
IF DEF(USE_ON_GBA)
    pop bc
    ld a, b
    ld [wBootB], a
ENDC
IF DEF(NATIVE)
    call NativeBoot
ENDC
IF DEF(DYNAMIC)
    ld a, LOW(DynamicBase)
    ld [wHeapEnd], a
    ld a, HIGH(DynamicBase)
    ld [wHeapEnd + 1], a
    ld a, HIGH(wStack)
    ld [wRecTop + 1], a
ENDC
    ld a, 1
    ldh [rVBK], a
    ld hl, $8000
    ld bc, $2000
    call Clear
    xor a
    ldh [rVBK], a
    ld hl, $8000
    ld bc, $2000
    call Clear
    ld de, DmaCode
    ld hl, hDMA
    ld bc, DmaEnd - DmaCode
    call Copy
    ld de, Font
    ld hl, $8000 + 32 * 16
    ld bc, FontEnd - Font
    call Copy
    ; Default palettes for programs that only call text().
    ld a, $80
    ldh [rBCPS], a
    ldh [rOCPS], a
    ld b, 8
.pal:
    ld hl, DefaultPalette
    ld c, 8
.color:
    ld a, [hli]
    ldh [rBCPD], a
    ldh [rOCPD], a
    dec c
    jr nz, .color
    dec b
    jr nz, .pal
    ld a, 1
    ld [wStatus], a
IF DEF(BANKED)
    ld bc, 1
    call SelectBank
    ld bc, BANK(BloodMain)
    ld hl, BloodMain
    call BankCall
ELSE
    call BloodMain
ENDC
    call gbc_present
    ld a, 2
    ld [wStatus], a
Stopped:
    halt
    nop
    jr Stopped

DefaultPalette:
    dw $2082, $414c, $179a, $7fff

BadArgument:
    ld a, 6
Trap:
    ld sp, $e000
    ld [wTrap], a
    ; Restore the blank tile and font even if a game replaced every glyph.
    call gbc_silence
    call gbc_screen_off
IF DEF(PARALLAX)
    xor a
    ldh [hBandStage], a
ENDC
    ld a, 1
    ldh [rVBK], a
    ld hl, $9800
    ld bc, 1024
    call Clear
    xor a
    ldh [rVBK], a
    ldh [rSCX], a
    ldh [rSCY], a
    ld hl, $8000
    ld bc, 16
    call Clear
    ld hl, $9800
    ld bc, 1024
    call Clear
    ld de, Font
    ld hl, $8000 + 32 * 16
    ld bc, FontEnd - Font
    call Copy
    ld a, $80
    ldh [rBCPS], a
    ld a, $0e
    ldh [rBCPD], a
    xor a
    ldh [rBCPD], a
    ld a, $86
    ldh [rBCPS], a
    ld a, $ff
    ldh [rBCPD], a
    ldh [rBCPD], a
    ld de, FaultText
    ld hl, $9800 + 8 * 32 + 6
    ld bc, 5
    call Copy
    ld a, [wTrap]
    swap a
    call .hex
    ld a, [wTrap]
    call .hex
    ld a, $91
    ldh [rLCDC], a
    ld a, $ff
    ld [wStatus], a
    jp Stopped
.hex:
    and 15
    cp 10
    jr c, .digit
    add 'A' - '0' - 10
.digit:
    add '0'
    ld [hli], a
    ret
FaultText:
    db "TRAP "

; BC must be positive for Clear / Copy.
Clear:
    xor a
    ld [hli], a
    dec bc
    ld a, b
    or c
    jr nz, Clear
    ret

Copy:
    ld a, [de]
    inc de
    ld [hli], a
    dec bc
    ld a, b
    or c
    jr nz, Copy
    ret

; Executed from HRAM. Wait at least 160 CPU machine cycles before touching WRAM.
DmaCode:
    ld a, HIGH(wOAM)
    ldh [rDMA], a
    ld a, 40
.wait:
    dec a
    jr nz, .wait
    ret
DmaEnd:

PUSHS
SECTION "DMA execution", HRAM[$ff80]
hDMA: ds DmaEnd - DmaCode

POPS

WaitBlank:
IF DEF(AUDIO_TIMER) || DEF(PARALLAX)
    ; Leave the timer and scanline interrupt running until the next refresh.
    ; Mask VBlank until the caller has published OAM or disabled the LCD.
    ld a, [$ffff]
    and 6
    jr z, .scan
    ld [$ffff], a
    ei
    call .scan
    di
IF DEF(MUSIC)
    ld a, [wMusicActive]
    or a
IF DEF(EFFECTS)
    jr nz, .enable
    ld a, [wEffectFrames]
    or a
ENDC
    ret z
.enable:
    ld a, [$ffff]
    set 0, a
    ld [$ffff], a
ENDC
    ret
ENDC
.scan:
    ldh a, [rLY]
    cp 144
    jr nc, .scan
.wait:
    ldh a, [rLY]
    cp 144
    jr c, .wait
    ret

gbc_screen_off:
    ldh a, [rLCDC]
    bit 7, a
    ret z
IF DEF(MUSIC) || DEF(PARALLAX)
    di
ENDC
    call WaitBlank
    xor a
    ldh [rLCDC], a
IF DEF(PARALLAX)
    call BandOff
ENDC
IF DEF(MUSIC) || DEF(PARALLAX)
    ei
ENDC
    ret

IF DEF(DOUBLE_SPEED)
; Switch while the LCD is off. Mask interrupts, deselect both joypad rows,
; then request KEY1 and STOP. LCD, APU and OAM DMA length in M-cycles do
; not need different software timings in double speed mode.
gbc_double_speed:
    ldh a, [$ff4d]
    bit 7, a
    ret nz
    ldh a, [rLCDC]
    bit 7, a
    jp nz, BadArgument
    di
    ld a, [$ffff]
    push af
    xor a
    ld [$ffff], a
    ld a, $30
    ldh [rP1], a
    ld a, 1
    ldh [$ff4d], a
    stop
    nop
IF DEF(AUDIO_TIMER)
    ldh a, [$ff07]
    bit 2, a
    call nz, AudioTimerOn
ENDC
    pop af
    ld [$ffff], a
IF DEF(MUSIC) || DEF(PARALLAX)
    ei
ENDC
    ret
ENDC

gbc_present:
IF DEF(MUSIC) || DEF(PARALLAX)
    ; Publish OAM, scroll and window first. The pending VBlank interrupt
    ; services the APU immediately afterwards, even on a busy display frame.
    di
ENDC
    ldh a, [rLCDC]
    bit 7, a
    call nz, WaitBlank
    call hDMA
IF DEF(PARALLAX)
    call BandPublish
ELSE
    ld a, [wScrollX]
    ldh [rSCX], a
    ld a, [wScrollY]
    ldh [rSCY], a
ENDC
IF DEF(SCENES)
    ld a, 7
    ldh [$ff4b], a
    ld a, [wWindow + 1]
    ldh [$ff4a], a
    ld a, [wWindow]
    or a
    call nz, ClipWindowSprites
    ld a, [wWindow]
    or $93
ELSE
    ld a, $93
ENDC
    ldh [rLCDC], a
    ld hl, wFrames
    inc [hl]
IF DEF(MUSIC) || DEF(PARALLAX)
    jr nz, .done
ELSE
    ret nz
ENDC
    inc hl
    inc [hl]
.done:
IF DEF(MUSIC) || DEF(PARALLAX)
    ei
ENDC
    ret

gbc_scroll:
    ld a, [wArgs]
    ld [wScrollX], a
    ld a, [wArgs + 1]
    ld [wScrollY], a
    ret

IF DEF(USE_FRAMES)
gbc_frames:
    ld a, [wFrames + 1]
    ld b, a
    ld a, [wFrames]
    ret
ENDC
IF DEF(USE_DIVIDER)
gbc_divider:
    ldh a, [$ff04]
    ret
ENDC
IF DEF(USE_ON_GBA)
gbc_on_gba:
    ; Color boot leaves B = 0 on CGB and B = 1 on AGB.
    ld a, [wBootB]
    cp 1
    ret z
    xor a
    ret
ENDC
IF DEF(USE_SEED)
gbc_seed:
    ld a, [wArgs]
    ld [wRandom], a
    ld a, [wArgs + 1]
    ld [wRandom + 1], a
    ret
ENDC
IF DEF(USE_RANDOM_STATE)
gbc_random_state:
    ld a, [wRandom + 1]
    ld b, a
    ld a, [wRandom]
    ret
ENDC
IF DEF(USE_RANDOM_WORD)
gbc_random_word:
    ; xorshift16 (7, 9, 8). WRAM starts clear, so map zero to one.
    ld hl, wRandom
    ld a, [hli]
    ld h, [hl]
    ld l, a
    or h
    jr nz, .ready
    inc l
.ready:
    ; x ^= x << 7
    ld a, h
    rra
    ld a, l
    rra
    xor h
    ld h, a
    ld a, l
    and 1
    rrca
    xor l
    ld l, a
    ; x ^= x >> 9
    ld a, h
    srl a
    xor l
    ld [wRandom], a
    ld l, a
    ; x ^= x << 8
    xor h
    ld [wRandom + 1], a
    ld b, a
    ld a, l
    ret
ENDC

gbc_buttons:
    ld a, $20
    call .poll
    ld b, a
    ld a, $10
    call .poll
    swap a
    or b
    ld b, a
    ld a, $30
    ldh [rP1], a
    ld a, b
    ret
.poll:
    ldh [rP1], a
IF DEF(DOUBLE_SPEED)
    REPT 4
        ldh a, [rP1]
    ENDR
ENDC
    REPT 4
        ldh a, [rP1]
    ENDR
    cpl
    and 15
    ret

gbc_read:
    ld a, [wArgs]
    ld l, a
    ld h, HIGH(wDebug)
    ld a, [hl]
    ret

gbc_write:
    ld a, [wArgs]
    ld l, a
    ld h, HIGH(wDebug)
    ld a, [wArgs + 1]
    ld [hl], a
    ret

; Access immediately in mode 0/1, or while LCD is off.
MACRO WAIT_VRAM
IF DEF(PARALLAX)
    ; Allow LYC to interrupt the polling loop, never the successful
    ; mode check and its immediately following VRAM access.
    jr .check\@
.wait\@:
    ei
    nop
.check\@:
    di
ELSE
IF DEF(AUDIO_TIMER)
    di
ENDC
.wait\@:
ENDC
    ldh a, [rSTAT]
    and 2
    jr nz, .wait\@
ENDM

MACRO END_VRAM
IF DEF(AUDIO_TIMER) || DEF(PARALLAX)
    ei
ENDC
ENDM

gbc_bg_color:
    ld c, LOW(rBCPS)
    jr Palette
gbc_obj_color:
    ld c, LOW(rOCPS)
Palette:
    ld a, [wArgs]
    cp 32
    jp nc, BadArgument
    add a
    or $80
    ldh [c], a
    inc c
    WAIT_VRAM
    ld a, [wArgs + 1]
    ldh [c], a
    END_VRAM
    WAIT_VRAM
    ld a, [wArgs + 2]
    ldh [c], a
    END_VRAM
    ret

; Each slice has a zero-extended address and a u32 byte count.
; HL points to the descriptor. Return DE = data, BC = byte count.
Slice:
    ld a, [hli]
    ld e, a
    ld a, [hli]
    ld d, a
    ld a, [hli]
    or [hl]
    jp nz, BadArgument
    inc hl
    ld a, [hli]
    ld c, a
    ld a, [hli]
    ld b, a
    ld a, [hli]
    or [hl]
    jp nz, BadArgument
    ret

gbc_tiles_alt:
    ld a, 1
    ldh [rVBK], a
gbc_tiles:
    ld hl, wArgs + 1
    call Slice
    ld a, c
    and 15
    jp nz, BadArgument
    ld a, [wArgs]
    ld h, 0
    ld l, a
    REPT 4
        add hl, hl
    ENDR
    set 7, h
    push hl
    add hl, bc
    jp c, BadArgument
    ld a, h
    cp $90
    jr c, .fits
    jp nz, BadArgument
    ld a, l
    or a
    jp nz, BadArgument
.fits:
    pop hl
    ld a, b
    or c
    jr z, .done
.loop:
    WAIT_VRAM
    ld a, [de]
    ld [hli], a
    END_VRAM
    inc de
    dec bc
    ld a, b
    or c
    jr nz, .loop
.done:
    xor a
    ldh [rVBK], a
    ret

; Convert x and y to $9800 + 32*y + x. Does not touch DE or BC.
MapAddress:
    ld a, [wArgs + 1]
    cp 32
    jp nc, BadArgument
    ld h, 0
    ld l, a
    REPT 5
        add hl, hl
    ENDR
    ld a, h
    add $98
    ld h, a
    ld a, [wArgs]
    cp 32
    jp nc, BadArgument
    or l
    ld l, a
    ret

gbc_cell:
    call MapAddress
    WAIT_VRAM
    ld a, [wArgs + 2]
    ld [hl], a
    END_VRAM
    ld a, 1
    ldh [rVBK], a
    WAIT_VRAM
    ld a, [wArgs + 3]
    ld [hl], a
    END_VRAM
    xor a
    ldh [rVBK], a
    ret

gbc_text:
    ld hl, wArgs + 3
    call Slice
    ld a, b
    or a
    jp nz, BadArgument
    ld a, [wArgs]
    add c
    jp c, BadArgument
    cp 33
    jp nc, BadArgument
    ld a, c
    or a
    ret z
    call MapAddress
.loop:
    WAIT_VRAM
    ld a, [de]
    ld [hl], a
    END_VRAM
    inc de
    ld a, 1
    ldh [rVBK], a
    WAIT_VRAM
    ld a, [wArgs + 2]
    ld [hli], a
    END_VRAM
    xor a
    ldh [rVBK], a
    dec c
    jr nz, .loop
    ret

SpriteAddress:
    ld a, [wArgs]
    cp 40
    jp nc, BadArgument
    add a
    add a
    ld l, a
    ld h, HIGH(wOAM)
    ret

gbc_sprite:
    call SpriteAddress
    ld a, [wArgs + 2]
    add 16
    ld [hli], a
    ld a, [wArgs + 1]
    add 8
    ld [hli], a
    ld a, [wArgs + 3]
    ld [hli], a
    ld a, [wArgs + 4]
    ld [hl], a
    ret

gbc_hide:
    call SpriteAddress
    xor a
    ld [hl], a
    ret

; Interleaved (tile, attribute) map batches. Check each row against 32x32 VRAM.
gbc_map:
    ld hl, wArgs + 3
    call Slice
    bit 0, c
    jp nz, BadArgument
    ld a, [wArgs + 2]
    or a
    jp z, BadArgument
    ld hl, wArgs
    add [hl]
    jp c, BadArgument
    cp 33
    jp nc, BadArgument
    ld a, b
    or c
    ret z
.row:
    call MapAddress
    ld a, [wArgs + 2]
    ld [wArgs + 11], a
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
    ld [hli], a
    END_VRAM
    inc de
    xor a
    ldh [rVBK], a
    dec bc
    dec bc
    ld a, [wArgs + 11]
    dec a
    ld [wArgs + 11], a
    jr z, .next
    ld a, b
    or c
    jp z, BadArgument
    jr .cell
.next:
    ld a, b
    or c
    ret z
    ld hl, wArgs + 1
    inc [hl]
    jr .row

; CH2 (square) and CH4 (noise) are independent, with a falling envelope.
; HL points to length and volume. Return B = hardware length, C = envelope.
Envelope:
    ld a, [hli]
    dec a
    cp 64
    jp nc, BadArgument
    cpl
    and 63
    ld b, a
    ld a, [hl]
    cp 16
    jp nc, BadArgument
    swap a
    or 2
    ld c, a
IF DEF(MUSIC)
    ld a, [wMusicActive]
    or a
    ret nz
ENDC
    ld a, $80
    ldh [$ff26], a
    ld a, $77
    ldh [$ff24], a
    ld a, $aa
    ldh [$ff25], a
    ret

gbc_pulse:
    ld a, [wArgs + 1]
    cp 8
    jp nc, BadArgument
    ld hl, wArgs + 2
    call Envelope
    ld a, b
    or $80
    ldh [$ff16], a
    ld a, c
    ldh [$ff17], a
    ld a, [wArgs]
    ldh [$ff18], a
    ld a, [wArgs + 1]
    or $c0
    ldh [$ff19], a
    ret

gbc_noise:
    ld hl, wArgs + 1
    call Envelope
    ld a, b
    ldh [$ff20], a
    ld a, c
    ldh [$ff21], a
    ld a, [wArgs]
    ldh [$ff22], a
    ld a, $c0
    ldh [$ff23], a
    ret

gbc_silence:
IF DEF(EFFECTS)
    di
    call EffectReset
ENDC
IF DEF(MUSIC)
    jp gbc_music_stop
ELSE
    xor a
    ldh [$ff26], a
    ret
ENDC
