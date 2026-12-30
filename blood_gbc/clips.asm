; One active file effect. A timer interrupt advances it at 256 Hz, independent
; of the display rate. BGM still uses VBlank. Both players save the ROM bank.
PUSHS
SECTION "Sound timer", ROM0[$50]
    jp ClipInterrupt
SECTION "Sound cursor", WRAM0[$c0fa]
wClipDelay: ds 1
wClipPtr: ds 2
wClipBank: ds 2
wClipPan: ds 1
SECTION "Tracker wave shadow", WRAM0[$c2e8]
wClipWave: ds 16
POPS

ClipTimerOff:
    xor a
    ldh [$ff07], a
    ld [wClipDelay], a
    ld a, [$ffff]
    res 2, a
    ld [$ffff], a
    ldh a, [$ff0f]
    res 2, a
    ldh [$ff0f], a
    ret

ClipTimerOn:
    ; The CGB timer follows CPU speed. TAC clock 00 is 4096 or 8192 Hz.
    ldh a, [$ff4d]
    bit 7, a
    ld a, 256 - 16
    jr z, .reload
    ld a, 256 - 32
.reload:
    ldh [$ff06], a
    ldh [$ff05], a
    ld a, 4
    ldh [$ff07], a
    ret

; A = priority, D = duplicated channel mask, BC:HL = checked packet stream.
gbc_sound_play:
    cp 3
    jp nc, BadArgument
    di
    ld e, a
    ld a, [wEffectFrames]
    or a
    jr z, .start
    ld a, [wEffectPriority]
    cp e
    jr c, .replace
    jr z, .replace
    ei
    ret
.replace:
    push bc
    push de
    push hl
    call EffectRelease
    pop hl
    pop de
    pop bc
.start:
    ld a, [wMusicActive]
    or a
    jr nz, .ready
    ld [wMusicPan], a
    ld a, $80
    ldh [$ff26], a
    ld a, $77
    ldh [$ff24], a
.ready:
    ld a, d
    ld [wEffectMask], a
    ld a, e
    ld [wEffectPriority], a
    ld a, l
    ld [wClipPtr], a
    ld a, h
    ld [wClipPtr + 1], a
    ld a, c
    ld [wClipBank], a
    ld a, b
    ld [wClipBank + 1], a
    ; Silence only the borrowed voices until their first trigger.
    xor a
    ld [wEffectBase], a
    bit 0, d
    jr z, .two
    ldh [$ff12], a
.two:
    bit 1, d
    jr z, .three
    ldh [$ff17], a
.three:
    bit 2, d
    jr z, .four
    ldh [$ff1a], a
.four:
    bit 3, d
    jr z, .pan
    ldh [$ff21], a
.pan:
    ld a, $ff
    ld [wClipPan], a
    ld a, [wMusicPan]
    call MusicPan
    ld a, 1
    ld [wEffectFrames], a
    ld [wClipDelay], a
    ldh a, [$ff0f]
    res 2, a
    ldh [$ff0f], a
    call ClipTimerOn
IF DEF(PARALLAX)
    ld a, [$ffff]
    or 5
ELSE
    ld a, 5
ENDC
    ld [$ffff], a
    ei
    ret

; Mirror all four tracker voices, including wave RAM. A borrowed voice keeps
; advancing in the shadow until the clip releases it. Preserve BC and HL.
ClipShadow:
    ld d, a
    ld a, c
    cp $30
    jr nc, .wave
    cp $24
    jr nc, .write
    push hl
    add LOW(wEffectShadow) - $10
    ld l, a
    ld h, HIGH(wEffectShadow)
    ld [hl], d
    pop hl
    ld a, c
    cp $16
    jr c, .one
    cp $1a
    jr c, .two
    cp $20
    jr c, .three
    ld a, [wEffectMask]
    bit 3, a
    ret nz
    jr .write
.one:
    ld a, [wEffectMask]
    bit 0, a
    ret nz
    jr .write
.two:
    ld a, [wEffectMask]
    bit 1, a
    ret nz
    jr .write
.wave:
    push hl
    add LOW(wClipWave) - $30
    ld l, a
    ld h, HIGH(wClipWave)
    ld [hl], d
    pop hl
.three:
    ld a, [wEffectMask]
    bit 2, a
    ret nz
.write:
    ld a, d
    ldh [c], a
    ret

; Restore each touched voice with its latest pitch and envelope.
MACRO RESTORE_VOICE
    FOR reg, \1, \2
        ld a, [wEffectShadow + reg - $10]
        ldh [$ff00 + reg], a
    ENDR
    ld a, [wEffectShadow + \2 - $10]
    or $80
    ldh [$ff00 + \2], a
ENDM

ClipRelease:
    call ClipTimerOff
    ld a, [wEffectMask]
    ld b, a
    xor a
    ld [wEffectMask], a
    ld [wEffectFrames], a
    ld a, [wMusicActive]
    or a
    jp z, MusicPowerOff
    bit 0, b
    jr z, .two
    RESTORE_VOICE $10, $14
.two:
    bit 1, b
    jr z, .three
    RESTORE_VOICE $16, $19
.three:
    bit 2, b
    jr z, .four
    xor a
    ldh [$ff1a], a
    ld hl, wClipWave
    FOR reg, $ff30, $ff40
        ld a, [hli]
        ldh [reg], a
    ENDR
    RESTORE_VOICE $1a, $1e
.four:
    bit 3, b
    jr z, .pan
    RESTORE_VOICE $20, $23
.pan:
    ld a, [wMusicPan]
    jp MusicPan

ClipInterrupt:
    push af
    push hl
    ld hl, wClipDelay
    dec [hl]
    jr nz, .done
    push bc
    push de
IF DEF(PARALLAX)
    ; A wave packet can span several scanlines. Let STAT preempt the
    ; decoder without allowing nested bank switches or another timer.
    ld a, [$ffff]
    push af
    and 2
    ld [$ffff], a
    ei
ENDC
IF DEF(BANKED)
    ld a, [wBank]
    ld c, a
    ld a, [wBank + 1]
    ld b, a
    push bc
    call ClipSelect
ENDC
    call ClipTick
IF DEF(BANKED)
    pop bc
    call SelectBank
ENDC
IF DEF(PARALLAX)
    di
    pop af
    ld b, a
    ld a, [wClipDelay]
    or a
    jr nz, .restore
    res 2, b
    ld a, [wMusicActive]
    or a
    jr nz, .restore
    res 0, b
.restore:
    ld a, b
    ld [$ffff], a
ENDC
    pop de
    pop bc
.done:
    pop hl
    pop af
    reti

IF DEF(BANKED)
ClipSelect:
    ld a, [wClipBank]
    ld c, a
    ld a, [wClipBank + 1]
    ld b, a
    jp SelectBank
ENDC

ClipTick:
    ld a, [wClipPtr]
    ld l, a
    ld a, [wClipPtr + 1]
    ld h, a
.read:
    ld a, [hli]
    or a
    jr nz, .packet
    ld a, [hli]
    or a
    jp z, ClipRelease
    ld a, [hli]
    ld e, a
    ld a, [hli]
    ld d, a
IF DEF(BANKED)
    ld a, [hli]
    ld [wClipBank], a
    ld a, [hl]
    ld [wClipBank + 1], a
    call ClipSelect
ENDC
    ld h, d
    ld l, e
    jr .read
.packet:
    ld [wClipDelay], a
    ld a, [hli]
    cp $ff
    jr z, .pcm
    ld b, a
    or a
    jr z, .store
.write:
    ld a, [hli]
    ld c, a
    cp $25
    ld a, [hli]
    jr z, .pan
    ldh [c], a
.next:
    dec b
    jr nz, .write
.store:
    ld a, l
    ld [wClipPtr], a
    ld a, h
    ld [wClipPtr + 1], a
    ret
.pan:
    ld [wClipPan], a
    ld a, [wMusicPan]
    call MusicPan
    jr .next
.pcm:
    ; One complete wave table contains 32 four-bit samples. Period $700
    ; advances exactly one table per timer tick at 8192 samples per second.
    xor a
    ldh [$ff1a], a
    FOR reg, $ff30, $ff40
        ld a, [hli]
        ldh [reg], a
    ENDR
    ld a, $80
    ldh [$ff1a], a
    ld a, $20
    ldh [$ff1c], a
    xor a
    ldh [$ff1d], a
    ld a, $87
    ldh [$ff1e], a
    jr .store
