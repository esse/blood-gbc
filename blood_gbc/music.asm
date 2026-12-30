; Only cartridges with timed audio use the VBlank interrupt. Playback can interrupt
; ROMX code, but never shadow OAM publication. No callback enters Blood here.
PUSHS
SECTION "Music interrupt", ROM0[$40]
    jp MusicInterrupt
SECTION "Music state", WRAM0[$c0f0]
wMusicActive: ds 1
wMusicLoop: ds 1
wMusicDelay: ds 1
wMusicCues: ds 1
wMusicPtr: ds 2
wMusicBank: ds 2
wMusicPan: ds 1
wMusicMute: ds 1
POPS

; D = timer modulo + 1 or zero for VBlank. HL = first packet.
; BC = ROM bank, A = loop flag. A validated stream never
; retains an address in a Blood stack frame or a borrowed WRAM buffer.
gbc_music_play:
    di
    ld [wMusicLoop], a
IF DEF(TIMER_MUSIC)
    ld a, d
    ld [wMusicRate], a
    ld a, 240
    ld [wMusicPhase], a
ENDC
    ld a, l
    ld [wMusicPtr], a
    ld a, h
    ld [wMusicPtr + 1], a
    ld a, c
    ld [wMusicBank], a
    ld a, b
    ld [wMusicBank + 1], a
IF DEF(EFFECTS)
    call EffectReset
ENDC
    xor a
    ldh [$ff26], a
    ld [wMusicCues], a
IF DEF(PARALLAX)
    ldh a, [$ff0f]
    res 0, a
ENDC
    ldh [$ff0f], a
    ld a, $80
    ldh [$ff26], a
    ld a, $77
    ldh [$ff24], a
    ld a, $ff
    call MusicPan
    ld a, 1
    ld [wMusicActive], a
    ld [wMusicDelay], a
IF DEF(PARALLAX)
    ld a, [$ffff]
    set 0, a
ENDC
    ld [$ffff], a
IF DEF(TIMER_MUSIC)
    call AudioTimerRefresh
ENDC
    ei
    ret

gbc_music_active:
    ld a, [wMusicActive]
    ret

gbc_music_channels:
    di
    ld a, [wArgs]
    cpl
    and 15
    ld b, a
    swap a
    or b
    ld [wMusicMute], a
    ld a, [wMusicPan]
    call MusicPan
    ei
    ret

MusicPan:
    ld [wMusicPan], a
    ld c, a
    ld a, [wMusicMute]
    cpl
    and c
IF DEF(EFFECTS)
    ld c, a
    ld a, [wEffectMask]
IF DEF(SOUND_CLIPS)
    cpl
    and c
    ld c, a
    push hl
    ld hl, wEffectMask
    ld a, [wClipPan]
    and [hl]
    pop hl
ENDC
    or c
ENDC
    ldh [$ff25], a
    ret

gbc_music_cues:
    di
    ld a, [wMusicCues]
    ld b, a
    xor a
    ld [wMusicCues], a
    ld a, b
    ei
    ret

gbc_music_stop:
    di
    xor a
    ld [wMusicCues], a
IF DEF(EFFECTS) || DEF(PARALLAX)
    call MusicEnd
    ei
    ret
ENDC
MusicEnd:
    xor a
    ld [wMusicActive], a
IF DEF(TIMER_MUSIC)
    ld [wMusicRate], a
    call AudioTimerRefresh
    xor a
ENDC
IF DEF(EFFECTS)
    ld a, [wEffectFrames]
    or a
    jr z, MusicPowerOff
    xor a
    jp MusicPan
MusicPowerOff:
    xor a
ENDC
    ldh [$ff26], a
IF DEF(PARALLAX)
    ld a, [$ffff]
    and 2
ENDC
    ld [$ffff], a
    ret

MusicInterrupt:
    push af
    push hl
IF DEF(SOUND_CLIPS)
    ld a, [wClipDelay]
    or a
    jr nz, .track
ENDC
IF DEF(EFFECTS)
    ld hl, wEffectFrames
    ld a, [hl]
    or a
    jr z, .track
    dec [hl]
    jr nz, .track
    push bc
    call EffectRelease
    pop bc
.track:
    ld a, [wMusicActive]
    or a
    jr z, .done
ENDC
IF DEF(TIMER_MUSIC)
    ld a, [wMusicRate]
    or a
    jr nz, .done
ENDC
    call MusicStep
.done:
    pop hl
    pop af
    reti

MusicStep:
    ld hl, wMusicDelay
    dec [hl]
    ret nz
    push bc
    push de
IF DEF(BANKED)
    ld a, [wBank]
    ld c, a
    ld a, [wBank + 1]
    ld b, a
    push bc
    call MusicSelect
ENDC
    call MusicTick
IF DEF(BANKED)
    pop bc
    call SelectBank
ENDC
    pop de
    pop bc
    ret

IF DEF(BANKED)
MusicSelect:
    ld a, [wMusicBank]
    ld c, a
    ld a, [wMusicBank + 1]
    ld b, a
    jp SelectBank
ENDC

MusicTick:
    ld a, [wMusicPtr]
    ld l, a
    ld a, [wMusicPtr + 1]
    ld h, a
.read:
    ld a, [hli]
    or a
    jr nz, .packet
    ; A zero delay introduces a linker-generated far continuation or loop.
    ld a, [hli]
    or a
    jr nz, .jump
    ld a, [wMusicLoop]
    or a
    jp z, MusicEnd
.jump:
    ld a, [hli]
    ld e, a
    ld a, [hli]
    ld d, a
IF DEF(BANKED)
    ld a, [hli]
    ld [wMusicBank], a
    ld a, [hl]
    ld [wMusicBank + 1], a
    call MusicSelect
ENDC
    ld h, d
    ld l, e
    jr .read
.packet:
    ld [wMusicDelay], a
    ld a, [hli]
    ld b, a
    or a
    jr z, .store
.write:
    ld a, [hli]
    ld c, a
    cp $25
    jr z, .pan
    or a
    ld a, [hli]
    jr z, .cue
IF DEF(EFFECTS)
    call EffectWrite
ELSE
    ldh [c], a
ENDC
.next:
    dec b
    jr nz, .write
.store:
    ld a, l
    ld [wMusicPtr], a
    ld a, h
    ld [wMusicPtr + 1], a
    ret
.cue:
    ld c, a
    ld a, [wMusicCues]
    or c
    ld [wMusicCues], a
    jr .next
.pan:
    ld a, [hli]
    call MusicPan
    jr .next
