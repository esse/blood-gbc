; Each native bank starts at $4000. All controllers share data at $c310.
; Only the first 16 bytes of wNative belong to the bridge. All other RAM
; survives across calls, including a C translation unit's static locals.
NativeBoot:
    ld hl, wNative
    ld bc, NATIVE_RAM
    call Clear
IF NATIVE_COUNT || NATIVE_STARTUP
    IF DEF(BANKED)
        ld bc, BANK(NativeCode)
        call SelectBank
    ENDC
ENDC
IF NATIVE_COUNT
    ld de, NativeCode + NATIVE_SRC
    ld hl, wNative + NATIVE_DST
    ld bc, NATIVE_COUNT
    call Copy
ENDC
IF NATIVE_STARTUP
    jp NativeCode + NATIVE_STARTUP
ELSE
    ret
ENDC

; HL = pointer, BC = word count, DE = minimum size from the image header.
; Allow static frames, live heap and recursion storage, never the CPU stack.
NativeCheck:
    ld a, c
    sub e
    ld a, b
    sbc d
    jp c, BadArgument
    ld a, l
    sub LOW(wFramesBase)
    ld a, h
    sbc HIGH(wFramesBase)
    jp c, BadArgument
    push hl
    add hl, bc
    jp c, BadArgument
    add hl, bc
    jp c, BadArgument
    ld a, LOW(wStack)
    sub l
    ld a, HIGH(wStack)
    sbc h
    jp c, BadArgument
    pop hl
    ret

NativeInvoke:
    ld a, $35
    ld [wNativeCanary], a
    cpl
    ld [wNativeCanary + 1], a
    ld [wNative + 10], sp
    ld sp, wNativeStackEnd
IF DEF(BANKED)
IF DEF(NATIVE_ROUTES)
IF DEF(NATIVE_ENTRIES)
    ; An event implemented in a private controller file can also be called
    ; from scripts in other scenes. Select its owning bank for this call.
    ld a, [wNative]
IF NATIVE_ENTRIES < 256
    cp NATIVE_ENTRIES
    jr nc, .byScene
ENDC
    ld c, a
    ld b, 0
    ld hl, NativeEventBanks
    add hl, bc
    add hl, bc
    ld a, [hli]
    ld b, [hl]
    ld c, a
    or b
    jr nz, .chosen
.byScene:
ENDC
    ; The compiler checked that the selector word is inside the state
    ; slice. Its low byte is the scene ID used by blood_dispatch.
    ld hl, wNative + 2
    ld a, [hli]
    ld h, [hl]
    ld l, a
    ld bc, NATIVE_SELECTOR
    add hl, bc
    ld a, [hl]
IF NATIVE_ROUTES < 256
    cp NATIVE_ROUTES
    jr c, .known
    xor a
.known:
ENDC
    ld c, a
    ld b, 0
    ld hl, NativeBanks
    add hl, bc
    add hl, bc
    ld a, [hli]
    ld b, [hl]
    ld c, a
.chosen:
ELSE
    ld bc, BANK(NativeCode)
ENDC
    ld hl, NativeCode + NATIVE_ENTRY
    call BankCall
ELSE
    call NativeCode + NATIVE_ENTRY
ENDC
    ld hl, wNative + 10
    ld a, [hli]
    ld h, [hl]
    ld l, a
    ld sp, hl
    ld a, [wNativeCanary]
    cp $35
    jr nz, .damaged
    ld a, [wNativeCanary + 1]
    cp $ca
    ret z
.damaged:
    ld a, $0a
    jp Trap
