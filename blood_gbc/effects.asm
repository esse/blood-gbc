; One prioritized effect borrows either pulse 1 or noise. A shadow of the
; tracker's registers lets the song keep advancing while the voice is lent.
PUSHS
SECTION "Effect state", WRAM0[$c0d8]
wEffectFrames: ds 1
wEffectPriority: ds 1
wEffectBase: ds 1
wEffectMask: ds 1
wEffectShadow: ds $24 - $10
wEffectEnd:
ASSERT wEffectEnd <= $c0f0
POPS

EffectReset:
IF DEF(SOUND_CLIPS)
    call ClipTimerOff
    ld hl, wClipWave
    ld bc, 16
    call Clear
ENDC
    ld hl, wEffectFrames
    ld bc, wEffectEnd - wEffectFrames
    jp Clear

; Called for validated APU writes, C = register, A = value. Preserve BC, HL.
EffectWrite:
IF DEF(SOUND_CLIPS)
    jp ClipShadow
ELSE
    ld d, a
    ld a, c
    cp $15
    jr c, .shadow
    cp $20
    jr c, .write
    cp $24
    jr nc, .write
.shadow:
    push hl
    add LOW(wEffectShadow) - $10
    ld l, a
    ld h, HIGH(wEffectShadow)
    ld [hl], d
    pop hl
    ld a, c
    and $f0
    ld e, a
    ld a, [wEffectBase]
    cp e
    ret z
.write:
    ld a, d
    ldh [c], a
    ret

ENDC

; The hardware frequency registers are write-only. Replay the latest
; shadow, retriggering only after the envelope and pitch are in place.
EffectRelease:
    ld a, [wEffectBase]
IF DEF(SOUND_CLIPS)
    or a
    jp z, ClipRelease
ENDC
    ld c, a
    xor a
    ld [wEffectFrames], a
    ld [wEffectBase], a
    ld [wEffectMask], a
    ld a, [wMusicActive]
    or a
    jp z, MusicPowerOff
    ld a, c
    ld b, 5
    cp $10
    jr z, .pulse
    dec b
.pulse:
    add LOW(wEffectShadow) - $10
    ld l, a
    ld h, HIGH(wEffectShadow)
.reg:
    ld a, [hli]
    dec b
    jr z, .trigger
    ldh [c], a
    inc c
    jr .reg
.trigger:
    or $80
    ldh [c], a
    ld a, [wMusicPan]
    jp MusicPan

gbc_effect:
    ld a, [wArgs + 3]
    or a
    jp z, BadArgument
    ld a, [wArgs + 4]
    cp 3
    jp nc, BadArgument
    ld a, [wArgs]
    cp 1
    jr z, .pulse
    cp 4
    jp nz, BadArgument
    ld a, [wArgs + 2]
    or a
    jp nz, BadArgument
    jr .start
.pulse:
    ld a, [wArgs + 2]
    cp 8
    jp nc, BadArgument
.start:
    di
    ld a, [wEffectFrames]
    or a
    jr z, .ready
    ld a, [wEffectPriority]
    ld b, a
    ld a, [wArgs + 4]
    cp b
    jr c, .done
    call EffectRelease
.ready:
    ld a, [wMusicActive]
    or a
    jr nz, .play
    xor a
    ld [wMusicPan], a
IF DEF(PARALLAX)
    ldh a, [$ff0f]
    res 0, a
ENDC
    ldh [$ff0f], a
    ld a, $80
    ldh [$ff26], a
    ld a, $77
    ldh [$ff24], a
    ld a, 1
IF DEF(PARALLAX)
    ld a, [$ffff]
    set 0, a
ENDC
    ld [$ffff], a
.play:
    ld a, [wArgs + 3]
    ld [wEffectFrames], a
    ld a, [wArgs + 4]
    ld [wEffectPriority], a
    ld a, [wArgs]
    cp 1
    jr nz, .noise
    ld a, $10
    ld [wEffectBase], a
    xor a
    ldh [$ff10], a
    ld a, $01
    ldh [$ff11], a
    ld a, $f0
    ldh [$ff12], a
    ld a, [wArgs + 1]
    ldh [$ff13], a
    ld a, [wArgs + 2]
    or $80
    ldh [$ff14], a
    ld a, $11
    jr .route
.noise:
    ld a, $20
    ld [wEffectBase], a
    ld a, $01
    ldh [$ff20], a
    ld a, $f2
    ldh [$ff21], a
    ld a, [wArgs + 1]
    ldh [$ff22], a
    ld a, $80
    ldh [$ff23], a
    ld a, $88
.route:
    ld [wEffectMask], a
IF DEF(SOUND_CLIPS)
    ld a, $ff
    ld [wClipPan], a
ENDC
    ld a, [wMusicPan]
    call MusicPan
.done:
    ei
    ret
