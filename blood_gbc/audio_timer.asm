; 4096 Hz at normal CPU speed, 8192 Hz in CGB double speed. Keep a single
; 256 Hz interrupt source so a clip need not retime a playing tracker.
PUSHS
SECTION "Audio timer vector", ROM0[$50]
    jp AudioTimerInterrupt
IF DEF(TIMER_MUSIC)
SECTION "Tracker clock", WRAM0[$c2f8]
wMusicRate: ds 1
wMusicPhase: ds 1
ENDC
POPS

; Called with interrupts disabled. Do not disturb a running timer when a
; second consumer starts or stops, including during a banked clip release.
AudioTimerRefresh:
IF DEF(TIMER_MUSIC)
    ld a, [wMusicRate]
    or a
    jr nz, .need
ENDC
IF DEF(SOUND_CLIPS)
    ld a, [wClipDelay]
    or a
    jr nz, .need
ENDC
    xor a
    ldh [$ff07], a
    ld a, [$ffff]
    res 2, a
    ld [$ffff], a
    ldh a, [$ff0f]
    res 2, a
    ldh [$ff0f], a
    ret
.need:
    ld a, [$ffff]
    set 2, a
    ld [$ffff], a
    ldh a, [$ff07]
    bit 2, a
    ret nz
AudioTimerOn:
    ldh a, [$ff4d]
    bit 7, a
    ld a, 256 - 16
    jr z, .reload
    ld a, 256 - 32
.reload:
    ldh [$ff06], a
    ldh [$ff05], a
    ldh a, [$ff0f]
    res 2, a
    ldh [$ff0f], a
    ld a, 4
    ldh [$ff07], a
    ret

AudioTimerInterrupt:
    push af
    push hl
IF DEF(SOUND_CLIPS)
    call ClipStep
ENDC
IF DEF(TIMER_MUSIC)
    ld a, [wMusicRate]
    or a
    jr z, .done
    ; Advance by 16 of the tracker's 4096 Hz counts. Carry marks a tick.
    ; Reload with TMA plus the overshoot, keeping fractional periods exact
    ; on average even when 256 - TMA is not a multiple of 16.
    ld hl, wMusicPhase
    ld a, [hl]
    add 16
    ld [hl], a
    jr nc, .done
    ld a, [wMusicRate]
    dec a
    add [hl]
    ld [hl], a
    call MusicStep
.done:
ENDC
    pop hl
    pop af
    reti
