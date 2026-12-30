"""Small original tracker fixtures. Each order has four independent patterns."""

import struct


def uge(
    rows,
    *,
    speed=6,
    version=6,
    macro=False,
    timer=False,
    divider=192,
    title="SOUND CHECK",
    waves=None,
):
    data = bytearray()

    def word(value):
        data.extend(struct.pack("<I", value))

    def string(value):
        data.extend(struct.pack("256p", value.encode("ascii")))

    word(version)
    string(title)
    string("Blood GBC")
    string("")
    for index in range(45 if version >= 3 else 15):
        kind = index // 15 if version >= 3 else index % 3
        word(kind)
        string(f"Test {index}")
        word(0)
        data.extend((0, 12))
        word(1)
        data.append(0)
        word(0)
        word(0)
        word(0)
        data.append(2)
        word(1)
        word(0)
        if version >= 6:
            word(0)
            data.append(int(macro and index == 0))
            for n in range(64):
                data.extend(struct.pack("<IIIIB", 36 + n % 3, 0, 1 if n == 2 else 0, 0, 0))
        else:
            data.extend(bytes(12 + (6 if version >= 4 else 0)))
    for i in range(16):
        wave = (waves or {}).get(i, bytes(range(16)) + bytes(range(15, -1, -1)))
        assert len(wave) == 32
        data.extend(wave)
        if version < 3:
            data.append(0)
    word(speed)
    if version >= 6:
        data.append(int(timer))
        word(divider)
    count = max([0, *rows]) // 64 + 1
    word(4 * count)
    for position in range(count):
        for ch in range(4):
            if version >= 5:
                word(position * 4 + ch)
            for i in range(64):
                note, inst, fx, param = rows.get(64 * position + i, {}).get(ch, (90, 0, 0, 0))
                word(note)
                word(inst)
                if version >= 6:
                    word(0)
                word(fx)
                data.append(param)
    for ch in range(4):
        word(count + 1)
        for pos in range(count):
            word(pos * 4 + ch)
        word(0)
    data.extend(bytes(64))
    return bytes(data)


def mod(rows):
    data = bytearray(1084 + 1024)
    data[:9] = b"MOD CHECK"
    data[950] = 1
    data[1080:1084] = b"M.K."
    for row, cells in rows.items():
        for channel, (period, instrument, effect, param) in cells.items():
            pos = 1084 + 16 * row + channel * 4
            data[pos : pos + 4] = bytes(
                [
                    instrument & 240 | period >> 8,
                    period & 255,
                    (instrument & 15) << 4 | effect,
                    param,
                ]
            )
    return bytes(data)
