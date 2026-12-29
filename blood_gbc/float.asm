; Binary16 / binary32 / binary64 arithmetic. No floating-point instructions or
; host calls. The internal representation has a 64-bit normalized significand
; (including bit 63), a signed unbiased exponent, a sign bit and a class.
; Class 0 = zero, 1 = finite nonzero, 2 = infinity, 3 = NaN.
PUSHS
SECTION "Floating point scratch", WRAM0[$c230]
wFWidth: ds 1
wFSigned: ds 1
wFLimit: ds 1
wFLow: ds 8
wFX: ds 8
wFEX: ds 2
wFSX: ds 1
wFCX: ds 1
wFY: ds 8
wFEY: ds 2
wFSY: ds 1
wFCY: ds 1
POPS

FPGetX:
    ld a, [wFEX]
    ld l, a
    ld a, [wFEX + 1]
    ld h, a
    ret
FPGetY:
    ld a, [wFEY]
    ld e, a
    ld a, [wFEY + 1]
    ld d, a
    ret
FPExpUp:
    call FPGetX
    inc hl
    jr FPSetX
FPExpDown:
    call FPGetX
    dec hl
FPSetX:
    ld a, l
    ld [wFEX], a
    ld a, h
    ld [wFEX + 1], a
    ret
FPExpDiff:
    call FPGetX
    call FPGetY
    ld a, l
    sub e
    ld l, a
    ld a, h
    sbc d
    ld h, a
    ret

FPSwap:
    ld hl, wFX
    ld de, wFY
    ld b, wFY - wFX
.loop:
    ld a, [de]
    ld c, [hl]
    ld [hli], a
    ld a, c
    ld [de], a
    inc de
    dec b
    jr nz, .loop
    ret

FPTest:
    ld hl, wFX
FPTest8:
    xor a
    REPT 7
        or [hl]
        inc hl
    ENDR
    or [hl]
    ret
FPClear:
    ld hl, wFX
    ld bc, 8
    jp Clear

FPLeft:
    and a
FPRotateLeft:
    ld hl, wFX
    REPT 7
        rl [hl]
        inc hl
    ENDR
    rl [hl]
    ret
FPRight:
    and a
FPRotateRight:
    ld hl, wFX + 7
    REPT 7
        rr [hl]
        dec hl
    ENDR
    rr [hl]
    ret

; Shift right A positions. C accumulates every discarded bit for rounding.
FPDiscard:
    ld c, 0
    or a
    ret z
    cp 64
    jr c, .bytes
    call FPTest
    push af
    call FPClear
    pop af
    ld c, a
    ret
.bytes:
    cp 8
    jr c, .bits
    sub 8
    ld b, a
    ld hl, wFX
    ld a, [hl]
    or c
    ld c, a
    FOR I, 1, 8
        ld a, [wFX + I]
        ld [hli], a
    ENDR
    ld [hl], 0
    ld a, b
    or a
    ret z
    jr .bytes
.bits:
    ld b, a
.next:
    call FPRight
    jr nc, .skip
    ld c, 1
.skip:
    dec b
    jr nz, .next
    ret

; Right shift by min(HL, 64) with a sticky least-significant bit.
FPAlign:
    ld a, h
    or a
    ld a, l
    jr z, .short
    ld a, 64
.short:
    call FPDiscard
    ld a, c
    or a
    ret z
FPSticky:
    ld hl, wFX
    set 0, [hl]
    ret

FPNormalize:
    call FPTest
    jr z, FPZero
    ld a, 1
    ld [wFCX], a
.loop:
    ld a, [wFX + 7]
    bit 7, a
    ret nz
    call FPLeft
    call FPExpDown
    jr .loop
FPZero:
    xor a
    ld [wFCX], a
    ret

; Convert raw operands in place, keeping all precisions on the same path.
FPUnpackPair:
    call FPUnpack
    call FPSwap
    call FPUnpack
    jp FPSwap
FPUnpack:
    ld a, [wFWidth]
    cp 2
    jr nz, .single
    ld a, [wFX + 1]
    ld b, a
    and $80
    ld [wFSX], a
    ld a, b
    and 3
    ld [wFX + 7], a
    ld a, [wFX]
    ld [wFX + 6], a
    xor a
    FOR I, 6
        ld [wFX + I], a
    ENDR
    REPT 5
        call FPLeft
    ENDR
    ld a, b
    rrca
    rrca
    and 31
    ld l, a
    ld h, 0
    ld bc, -15
    ld de, 31
    jp .class
.single:
    cp 4
    jr nz, .double
    ld a, [wFX + 3]
    ld b, a
    and $80
    ld [wFSX], a
    ld a, [wFX + 2]
    rlca
    ld a, b
    rla
    ld l, a
    ld h, 0
    ld a, [wFX + 2]
    and $7f
    ld [wFX + 7], a
    ld a, [wFX + 1]
    ld [wFX + 6], a
    ld a, [wFX]
    ld [wFX + 5], a
    xor a
    FOR I, 5
        ld [wFX + I], a
    ENDR
    ld bc, -127
    ld de, 255
    jr .class
.double:
    ld a, [wFX + 7]
    ld b, a
    and $80
    ld [wFSX], a
    ld a, b
    swap a
    and 7
    ld h, a
    ld a, b
    swap a
    and $f0
    ld l, a
    ld a, [wFX + 6]
    swap a
    and $0f
    or l
    ld l, a
    push hl
    ld a, [wFX + 6]
    and $0f
    ld [wFX + 7], a
    FOR I, 6
        ld a, [wFX + 5 - I]
        ld [wFX + 6 - I], a
    ENDR
    xor a
    ld [wFX], a
    REPT 3
        call FPLeft
    ENDR
    pop hl
    ld bc, -1023
    ld de, 2047
.class:
    ld a, h
    cp d
    jr nz, .finite
    ld a, l
    cp e
    jr nz, .finite
    call FPTest
    ld a, 2
    jr z, .store
    inc a
.store:
    ld [wFCX], a
    ret
.finite:
    ld a, h
    or l
    jr z, .small
    add hl, bc
    call FPSetX
    ld hl, wFX + 7
    set 7, [hl]
    ld a, 1
    jr .store
.small:
    inc hl
    add hl, bc
    call FPSetX
    jp FPNormalize

; Round the normalized result once, including gradual underflow.
FPPack:
    ld a, [wFCX]
    cp 1
    jp nz, FPSpecial
    call FPGetX
    ld a, [wFWidth]
    cp 2
    ld bc, 15
    jr z, .bias
    cp 4
    ld bc, 127
    jr z, .bias
    ld bc, 1023
.bias:
    add hl, bc
    bit 7, h
    jr nz, .underflow
    ld a, h
    or l
    jr nz, .normal
.underflow:
    ld a, 1
    sub l
    ld l, a
    ld a, 0
    sbc h
    ld h, a
    call FPAlign
    ld hl, 1
.normal:
    call FPSetX
    ld a, [wFWidth]
    cp 2
    jr nz, .wider
    ld a, 52
    jr .round
.wider:
    cp 4
    ld a, 39
    jr z, .round
    ld a, 10
.round:
    call FPDiscard
    call FPRight
    jr nc, .rounded
    ld a, [wFX]
    and 1
    or c
    jr z, .rounded
    ld hl, wFX
    REPT 7
        inc [hl]
        jr nz, .rounded
        inc hl
    ENDR
.rounded:
    ld a, [wFWidth]
    cp 2
    jr nz, .single
    ld a, [wFX + 1]
    bit 3, a
    jr z, .encode16
    call FPRight
    call FPExpUp
.encode16:
    call FPGetX
    ld a, h
    or a
    jp nz, FPInfinity
    ld a, l
    cp 31
    jp nc, FPInfinity
    ld a, [wFX + 1]
    bit 2, a
    jr nz, .full16
    ld l, 0
.full16:
    and 3
    sla l
    sla l
    or l
    ld hl, wFSX
    or [hl]
    ld [wFX + 1], a
    ret
.single:
    cp 4
    jr nz, .double
    ld a, [wFX + 3]
    or a
    jr z, .encode32
    call FPRight
    call FPExpUp
.encode32:
    call FPGetX
    ld a, h
    or a
    jp nz, FPInfinity
    ld a, l
    cp 255
    jp nc, FPInfinity
    ld a, [wFX + 2]
    bit 7, a
    jr nz, .full32
    ld l, 0
.full32:
    and $7f
    ld b, a
    ld a, l
    rrca
    and $80
    or b
    ld [wFX + 2], a
    ld a, [wFSX]
    srl l
    or l
    ld [wFX + 3], a
    ret
.double:
    ld a, [wFX + 6]
    bit 5, a
    jr z, .encode64
    call FPRight
    call FPExpUp
.encode64:
    call FPGetX
    ld a, h
    cp 8
    jr nc, FPInfinity
    cp 7
    jr nz, .fits
    ld a, l
    cp $ff
    jr z, FPInfinity
.fits:
    ld a, [wFX + 6]
    bit 4, a
    jr nz, .full64
    ld hl, 0
.full64:
    and $0f
    ld b, a
    ld a, l
    swap a
    and $f0
    or b
    ld [wFX + 6], a
    ld a, l
    swap a
    and $0f
    swap h
    or h
    ld hl, wFSX
    or [hl]
    ld [wFX + 7], a
    ret

FPInfinity:
    ld a, 2
    jr FPSpecial
FPNaN:
    ld a, 3
    jr FPSpecial
FPSignedZero:
    xor a
FPSpecial:
    ld [wFCX], a
    call FPClear
    ld a, [wFWidth]
    cp 2
    jr nz, .wider
    ld hl, wFX + 1
    ld a, [wFCX]
    or a
    jr z, .sign
    cp 3
    ld a, $7c
    jr nz, .sign
    or 2
    jr .sign
.wider:
    cp 4
    ld hl, wFX + 2
    ld b, $80
    ld c, $40
    jr z, .write
    ld hl, wFX + 6
    ld b, $f0
    ld c, $08
.write:
    ld a, [wFCX]
    or a
    jr z, .zero
    cp 3
    ld a, b
    jr nz, .special
    or c
.special:
    ld [hli], a
    ld a, $7f
    jr .sign
.zero:
    inc hl
.sign:
    ld b, a
    ld a, [wFSX]
    or b
    ld [hl], a
    ret

; Return comparison flags as if CP were applied to the two magnitudes.
FPAnyNaN:
    ld a, [wFCX]
    cp 3
    ret z
    ld a, [wFCY]
    cp 3
    ret

FPMagnitude:
    ld a, [wFCX]
    ld hl, wFCY
    cp [hl]
    ret nz
    cp 1
    jr z, .finite
    xor a
    ret
.finite:
    ld a, [wFEY + 1]
    xor $80
    ld b, a
    ld a, [wFEX + 1]
    xor $80
    cp b
    ret nz
    ld a, [wFEX]
    ld hl, wFEY
    cp [hl]
    ret nz
FPSigCompare:
    ld de, wFX + 7
    ld hl, wFY + 7
    REPT 7
        ld a, [de]
        cp [hl]
        ret nz
        dec de
        dec hl
    ENDR
    ld a, [de]
    cp [hl]
    ret

FPSigns:
    ld a, [wFSX]
    ld hl, wFSY
    xor [hl]
    ret

FPCompare:
    call FPUnpackPair
    call FPAnyNaN
    ld a, 8
    ret z
    ld a, [wFCX]
    ld hl, wFCY
    or [hl]
    ld a, 2
    ret z
    call FPSigns
    jr nz, .positive
    call FPMagnitude
    ld a, 2
    ret z
    jr nc, .positive
    ld a, [wFSX]
    or a
    ld a, 1
    ret z
    ld a, 4
    ret
.positive:
    ld a, [wFSX]
    or a
    ld a, 4
    ret z
    ld a, 1
    ret

; The significand helpers preserve BC, including loop counters.
FPAddY:
    and a
    ld hl, wFX
    FOR I, 8
        ld a, [wFY + I]
        adc [hl]
        ld [hli], a
    ENDR
    ret
FPSubY:
    and a
    ld hl, wFY
    FOR I, 8
        ld a, [wFX + I]
        sbc [hl]
        ld [wFX + I], a
        inc hl
    ENDR
    ret

FPSub:
    call FPUnpackPair
    ld a, [wFSY]
    xor $80
    ld [wFSY], a
    jr FPAddReady
FPAdd:
    call FPUnpackPair
FPAddReady:
    call FPAnyNaN
    jp z, FPNaN
    call FPMagnitude
    call c, FPSwap
    ld a, [wFCX]
    or a
    jr z, .zeros
    cp 2
    jr nz, .finite
    ld a, [wFCY]
    cp 2
    jp nz, FPInfinity
    call FPSigns
    jp nz, FPNaN
    jp FPInfinity
.zeros:
    ld a, [wFSX]
    ld hl, wFSY
    and [hl]
    ld [wFSX], a
    jp FPSignedZero
.finite:
    ld a, [wFCY]
    or a
    jp z, FPPack
    call FPExpDiff
    push hl
    call FPSwap
    pop hl
    call FPAlign
    call FPSwap
    call FPSigns
    jr nz, .minus
    call FPAddY
    jp nc, FPPack
    call FPRotateRight
    call c, FPSticky
    call FPExpUp
    jp FPPack
.minus:
    call FPSubY
    call FPNormalize
    ld a, [wFCX]
    or a
    jp nz, FPPack
    ; Exact cancellation in round-to-nearest mode yields positive zero.
    ld [wFSX], a
    jp FPSignedZero

FPProductSign:
    call FPUnpackPair
    call FPSigns
    ld [wFSX], a
    jp FPAnyNaN

FPMul:
    call FPFullProduct
FPFinishProduct:
    ld a, [wFCX]
    cp 1
    jp nz, FPPack
    ld hl, wFLow
    call FPTest8
    call nz, FPSticky
    jp FPPack

; Retain the full normalized product for FMA, including out-of-range exponents.
FPFullProduct:
    call FPProductSign
    jr z, .nan
    ld a, [wFCX]
    ld hl, wFCY
    or [hl]
    ret z
    cp 2
    jr nz, .notMixed
    ld a, [wFCX]
    and [hl]
    jr nz, .infinity
.nan:
    ld a, 3
    jr .store
.infinity:
    ld a, 2
.store:
    ld [wFCX], a
    ret
.notMixed:
    cp 3
    jr z, .infinity
    ld a, [wFCX]
    and [hl]
    jr z, .store
    call FPGetX
    call FPGetY
    add hl, de
    call FPSetX
    ld de, wFX
    ld hl, wFLow
    ld bc, 8
    call Copy
    call FPClear
    ; Form the full 128-bit product before taking the sticky bit.
    ld b, 64
.loop:
    ld a, [wFLow]
    and 1
    call nz, FPAddY
    call FPRotateRight
    ld hl, wFLow + 7
    REPT 8
        rr [hl]
        dec hl
    ENDR
    dec b
    jr nz, .loop
    ld a, [wFX + 7]
    bit 7, a
    jr z, .shift
    jp FPExpUp
.shift:
    and a
    ld hl, wFLow
    REPT 8
        rl [hl]
        inc hl
    ENDR
    jp FPRotateLeft

FPDiv:
    call FPProductSign
    jp z, FPNaN
    ld a, [wFCX]
    ld hl, wFCY
    cp [hl]
    jr nz, .different
    cp 1
    jp nz, FPNaN
    jr .finite
.different:
    cp 2
    jp z, FPInfinity
    or a
    jp z, FPSignedZero
    ld a, [hl]
    or a
    jp z, FPInfinity
    jp FPSignedZero
.finite:
    call FPExpDiff
    call FPSetX
    call FPSigCompare
    jr nc, .start
    call FPExpDown
    call FPLeft
.start:
    ; The first normalized quotient bit is one. When the shifted remainder
    ; has a 65th bit the next subtraction is unconditional.
    ld b, 64
.subtract:
    call FPSubY
    scf
.bit:
    ld hl, wFLow
    REPT 8
        rl [hl]
        inc hl
    ENDR
    dec b
    jr z, .done
    call FPLeft
    jr c, .subtract
    call FPSigCompare
    jr nc, .subtract
    and a
    jr .bit
.done:
    call FPTest
    push af
    ld de, wFLow
    ld hl, wFX
    ld bc, 8
    call Copy
    pop af
    call nz, FPSticky
    jp FPPack

; LLVM frem uses truncation of the exact quotient. Long division avoids a
; conversion to a bounded integer even for max-finite modulo min-subnormal.
FPRem:
    call FPUnpackPair
    call FPAnyNaN
    jp z, FPNaN
    ld a, [wFCX]
    cp 2
    jp z, FPNaN
    ld a, [wFCY]
    or a
    jp z, FPNaN
    call FPMagnitude
    jp c, FPPack
    call FPExpDiff
    ld b, h
    ld c, l
    ld h, d
    ld l, e
    call FPSetX
.compare:
    call FPSigCompare
    jr c, .next
.subtract:
    call FPSubY
    call FPTest
    jp z, FPSignedZero
.next:
    ld a, b
    or c
    jr z, .done
    dec bc
    call FPLeft
    jr c, .subtract
    jr .compare
.done:
    call FPNormalize
    jp FPPack

FPNegate:
    xor a
    ld hl, wFX
    REPT 8
        ld a, 0
        sbc [hl]
        ld [hli], a
    ENDR
    ret

FPFromInt:
    ld a, [wFSigned]
    or a
    jr z, .unsigned
    ld a, [wFX + 7]
    and $80
.unsigned:
    ld [wFSX], a
    call nz, FPNegate
    ld hl, 63
    call FPSetX
    call FPNormalize
    jp FPPack

; Blood lowers float-to-integer casts to llvm.fpto[su]i.sat.
; NaN converts to zero, infinities and out-of-range values saturate.
FPToInt:
    call FPUnpack
    ld a, [wFCX]
    or a
    jp z, FPClear
    cp 3
    jp z, FPClear
    ld a, [wFSigned]
    or a
    jr nz, .range
    ld a, [wFSX]
    or a
    jp nz, FPClear
.range:
    ld a, [wFCX]
    cp 2
    jr z, .clamp
    call FPGetX
    bit 7, h
    jp nz, FPClear
    ld a, h
    or a
    jr nz, .clamp
    ld a, [wFLimit]
    cp l
    jr c, .clamp
    jr z, .clamp
    ld a, 63
    sub l
    call FPDiscard
    ld a, [wFSX]
    or a
    ret z
    jp FPNegate
.clamp:
    call FPClear
    ld a, [wFLimit]
    ld b, a
.ones:
    scf
    call FPRotateLeft
    dec b
    jr nz, .ones
    ld a, [wFSX]
    or a
    ret z
    ld hl, wFX
    REPT 8
        ld a, [hl]
        cpl
        ld [hli], a
    ENDR
    ret

; Round a finite number to an integer, retaining its floating-point type.
; B matches the sign only when a fractional part should increase the magnitude.
FPCeil:
    call FPUnpack
    ld b, 0
    jr FPIntegral
FPFloor:
    call FPUnpack
    ld b, $80
    jr FPIntegral
FPTrunc:
    call FPUnpack
    ld b, 1
FPIntegral:
    ld a, [wFCX]
    cp 1
    jp nz, FPPack
    ld a, [wFSX]
    xor b
    ld [wFSigned], a
    call FPGetX
    bit 7, h
    jr nz, .small
    ld a, h
    or a
    jp nz, FPPack
    ld a, l
    cp 63
    jp nc, FPPack
    ld a, 63
    sub l
    call FPDiscard
    ld a, c
    or a
    jr z, .finish
    ld a, [wFSigned]
    or a
    jr nz, .finish
    ld hl, wFX
    REPT 8
        inc [hl]
        jr nz, .finish
        inc hl
    ENDR
.finish:
    ld hl, 63
    call FPSetX
    call FPNormalize
    jp FPPack
.small:
    ld a, [wFSigned]
    or a
    jp nz, FPSignedZero
    call FPClear
    ld hl, 0
    call FPSetX
    ld a, $80
    ld [wFX + 7], a
    jp FPPack

; Binary digit-by-digit square root. The input supplies two bits per step.
; Trial holds twice the partial root between steps. Its ninth byte and the
; ninth remainder byte retain carries during the final trial subtraction.
PUSHS
SECTION "Square root scratch", WRAM0[$c260]
wFTrial: ds 9
wFRem: ds 9
POPS

FPSqrt:
    call FPUnpack
    ld a, [wFCX]
    or a
    jp z, FPSignedZero
    ld a, [wFSX]
    or a
    jp nz, FPNaN
    ld a, [wFCX]
    cp 1
    jp nz, FPPack
    ld hl, wFLow
    ld bc, 8
    call Clear
    ld hl, wFTrial
    ld bc, 18
    call Clear
    call FPGetX
    sra h
    rr l
    call FPSetX
    ; FPSetX preserves carry. Even exponents need an initial right shift.
    call nc, FPRight
    ld b, 64
.loop:
    call FPSqrtShift
    call FPSqrtShift
    ld hl, wFTrial
    scf
    REPT 9
        rl [hl]
        inc hl
    ENDR
    ld hl, wFTrial + 8
    ld de, wFRem + 8
    ld c, 9
.compare:
    ld a, [de]
    cp [hl]
    jr c, .reject
    jr nz, .take
    dec hl
    dec de
    dec c
    jr nz, .compare
.take:
    ld hl, wFTrial
    ld de, wFRem
    ld c, 9
    and a
.subtract:
    ld a, [de]
    sbc [hl]
    ld [de], a
    inc de
    inc hl
    dec c
    jr nz, .subtract
    ; The trial ends in binary 01, so +/-1 cannot cross a byte.
    ld hl, wFTrial
    inc [hl]
    jr .next
.reject:
    ld hl, wFTrial
    dec [hl]
.next:
    dec b
    jr nz, .loop
    ld hl, wFTrial + 8
    srl [hl]
    REPT 8
        dec hl
        rr [hl]
    ENDR
    ld de, wFTrial
    ld hl, wFX
    ld bc, 8
    call Copy
    ld hl, wFRem
    call FPTest8
    ld hl, wFRem + 8
    or [hl]
    call nz, FPSticky
    jp FPPack

FPSqrtShift:
    and a
    ld hl, wFLow
    REPT 16
        rl [hl]
        inc hl
    ENDR
    ld hl, wFRem
    REPT 9
        rl [hl]
        inc hl
    ENDR
    ret
