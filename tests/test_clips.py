"""GB Studio sound files, timer rate, banking, mixer priority and stereo output."""

import gzip
import io
import json
import struct
import wave

import numpy as np
import pytest
from conftest import STATUS, TRAP
from libretro import Libretro
from pyboy import PyBoy
from test_engines import command, on
from test_import import embedded
from tracker import uge

from blood_gbc import CompileError
from blood_gbc.cli import main
from blood_gbc.driver import build, new_project
from blood_gbc.gbs import import_project
from blood_gbc.music import generate, sound, stream

FRAMES, PRIORITY, MASK, MUSIC, DELAY, BANK = 0xC0D8, 0xC0D9, 0xC0DB, 0xC0F0, 0xC0FA, 0xC0FD


def pcm(data, rate=8192, channels=1, width=1):
    output = io.BytesIO()
    with wave.open(output, "wb") as w:
        w.setparams((channels, width, rate, 0, "NONE", "NONE"))
        w.writeframes(data)
    return output.getvalue()


def vgm(commands):
    header = bytearray(0x100)
    header[:4] = b"Vgm "
    struct.pack_into("<II", header, 4, len(header) + len(commands) - 4, 0x161)
    struct.pack_into("<I", header, 0x34, 0x100 - 0x34)
    struct.pack_into("<I", header, 0x80, 4194304)
    return bytes(header) + commands


def pulse(hz=660, pan=0x11):
    period = round(2048 - 131072 / hz)
    registers = [
        (0x16, 0x80),
        (0x14, 0x77),
        (0x15, pan),
        (0, 0),
        (1, 0x80),
        (2, 0xF0),
        (3, period & 255),
        (4, (period >> 8) | 0x80),
    ]
    commands = b"".join(bytes((0xB3, reg, data)) for reg, data in registers)
    return vgm(commands + struct.pack("<BHB", 0x61, 44100, 0x66))


def hammer():
    data = bytearray(0x8000)
    data[9:18] = b"FX HAMMER"
    data[0x303] = 0xF0
    data[0x700:0x708] = bytes([32, 0x20, 0xF0, 0x80, 0x40 + 33 * 2, 0, 0, 0])
    data[0x304] = 0x0F
    data[0x800:0x808] = bytes([64, 0, 0, 0, 0, 0x88, 0xF1, 0x52])
    return bytes(data)


def sample():
    # 512 Hz square wave for four seconds. Two full sections cannot share a ROM bank.
    return pcm((bytes([16] * 8 + [240] * 8)) * 2048)


def clip(name, priority="medium", effect=0):
    return command("SOUND_PLAY_EFFECT", type=name, effect=effect, priority=priority)


def source(tmp, mode):
    play = command("MUSIC_PLAY", musicId="song", loop=True)
    path = embedded(
        tmp,
        scene={
            "type": mode,
            "script": [
                play,
                on("a", clip("pulse", "high")),
                on("b", clip("voice")),
                on("select", command("MUSIC_STOP")),
                on("start", play),
                on("up", command("CLACK")),
                on("down", clip("bank", effect=4)),
                on(
                    "right",
                    command(
                        "SOUND_PLAY_EFFECT",
                        type="tone",
                        frequency=330,
                        duration=0.75,
                        priority="high",
                        wait=False,
                    ),
                ),
                on("left", command("MUTE_CHANNEL", channels=[])),
            ],
        },
    )
    folder = tmp / "plugins/Kit/sounds"
    folder.mkdir(parents=True)
    (folder / "test.sav").write_bytes(hammer())
    (folder / "test.sav.gbsres").write_text(
        json.dumps(
            {"_resourceType": "sound", "id": "bank", "filename": "test.sav", "type": "fxhammer"}
        )
    )
    events = tmp / "plugins/Kit/events"
    events.mkdir()
    (events / "eventClack.js").write_text(
        'module.exports = {id:"EVENT_CLACK", compile(i,h){h.soundPlay("bank","medium",3);}};'
    )
    sounds = tmp / "assets/sounds"
    sounds.mkdir()
    (sounds / "voice.wav").write_bytes(sample())
    (sounds / "tone.vgm").write_bytes(pulse())
    tracks = tmp / "assets/music"
    tracks.mkdir()
    (tracks / "signal.uge").write_bytes(uge({0: {0: (33, 1, 0, 0)}, 1: {0: (90, 0, 11, 1)}}))
    obj = json.loads(path.read_text())
    obj["sounds"] = [
        {"id": "pulse", "filename": "tone.vgm"},
        {"id": "voice", "filename": "voice.wav"},
    ]
    obj["music"] = [{"id": "song", "filename": "signal.uge"}]
    path.write_text(json.dumps(obj))
    return path


def compile_assets(tmp, mode):
    dest = tmp / "port"
    report = import_project(source(tmp, mode), dest, strict=True)
    assert report["plugins"]["Kit"]["assets"]["sound"] == ["bank"]
    assert [(s["format"], s["ticks"], s["channels"]) for s in report["sounds"]] == [
        ("VGM", 256, 1),
        ("WAV", 1024, 4),
        ("FX HAMMER", 128, 2),
        ("FX HAMMER", 256, 8),
    ]
    return build(dest, tmp / "sound.gbc", "SOUND", banked=True)


@pytest.fixture(scope="module", params=["LOGO", "ADVENTURE"])
def cart(tmp_path_factory, request):
    return compile_assets(tmp_path_factory.mktemp("clip"), request.param)


def frequency(samples, hz, channel=0):
    x = samples[:, channel].astype(float)
    assert np.ptp(x) > 0
    # Narrow pulses have a strong second harmonic. Oversample the FFT so
    # a fundamental between bins is measured as accurately as its harmonics.
    n = len(x) * 8
    spectrum = np.abs(np.fft.rfft((x - x.mean()) * np.hanning(len(x)), n=n))
    return spectrum.argmax() * hz / n


def exercise(press, read, capture, rate):
    def pitch(hz):
        samples = capture(16)
        actual = frequency(samples, rate)
        assert abs(actual - hz) < 10, (hz, actual)

    assert read(MUSIC) == 1
    pitch(440)
    press("a")
    assert read(PRIORITY) == 2 and read(MASK) == 0x11
    press("b")  # lower priority
    assert read(MASK) == 0x11
    pitch(660)
    press(None, 30)
    assert read(DELAY) != 0
    press(None, 8)
    assert read(FRAMES) == read(MASK) == 0
    pitch(440)
    press("left")  # mute the tracker, leaving sound clips routed
    press("up")
    assert read(MASK) == 0x22
    stereo = capture(16)
    assert abs(frequency(stereo, rate) - 440) < 10
    assert np.std(stereo[:, 0]) > 5 * np.std(stereo[:, 1])
    press(None, 12)
    assert read(FRAMES) == 0
    press("down")
    assert read(MASK) == 0x88
    press("b")
    assert read(MASK) == 0x44
    pitch(512)
    press("right")
    assert read(MASK) == 0x11 and read(DELAY) == 0
    pitch(330)
    press("start")
    assert read(FRAMES) == read(DELAY) == 0 and read(MUSIC) == 1
    press("b")
    bank = read(BANK)
    press("select")
    assert read(MUSIC) == 0 and read(MASK) == 0x44
    press(None, 112)
    assert read(DELAY) == 1 and read(BANK) != bank
    pitch(512)
    press(None, 94)
    assert read(DELAY) == 1
    press(None, 13)
    assert read(FRAMES) == read(DELAY) == 0
    assert read(STATUS) == 1 and read(TRAP) == 0


def test_clip_playback(cart):
    e = PyBoy(str(cart), window="null", sound_emulated=True, log_level="ERROR", randomize=True)
    try:
        e.set_emulation_speed(0)
        e.tick(220, False, True)

        def press(name, n=5):
            if name:
                e.button(name, delay=3)
            e.tick(n, False, True)

        def capture(n):
            samples = []
            for _ in range(n):
                e.tick(1, False, True)
                samples.append(e.sound.ndarray.copy())
            return np.concatenate(samples)

        exercise(press, lambda address: e.memory[address], capture, len(e.sound.ndarray) * 60)
        assert e.memory[0xFF07] & 4 == 0 and e.memory[0xFF26] & 128 == 0
    finally:
        e.stop(save=False)


@pytest.mark.libretro
def test_clip_cores(cart, core_path):
    with Libretro(core_path, cart, capture_audio=True) as other:
        other.advance(180)
        ram = other.regions[0xC000]

        def press(name, n=5):
            if name:
                other.advance(3, name)
                n -= 3
            other.advance(n)

        def capture(n):
            other.audio.clear()
            other.advance(n)
            return np.frombuffer(bytes(other.audio), dtype="<i2").reshape(-1, 2)

        exercise(press, lambda address: ram[address - 0xC000], capture, 32768)


def test_stereo_pcm_downmix_and_resampling():
    # Opposite phases cancel before quantization.
    stereo = struct.pack("<hhhh", -16384, 16384, 8192, -8192) * 32
    block = sound.wav(pcm(stereo, rate=16384, channels=2, width=2))
    assert block == sound.MAGIC + bytes([4, 1, 255]) + bytes([0x88] * 16)
    # Half-rate unsigned data is expanded, then the short frame padded to silence.
    assert sound.wav(pcm(bytes([0, 255]), 4096))[7:] == b"\x00\xff" + b"\x88" * 14
    for width in (2, 3, 4):
        lo = (-(1 << (width * 8 - 1))).to_bytes(width, "little", signed=True)
        hi = ((1 << (width * 8 - 1)) - 1).to_bytes(width, "little", signed=True)
        assert sound.wav(pcm(lo + hi, width=width))[7] == 15


def test_clip_files_and_generator(tmp_path):
    path = tmp_path / "tone.vgz"
    path.write_bytes(gzip.compress(pulse()))
    text, info = sound.convert(path, "game.tone")
    assert info["channels"] == 1 and info["ticks"] == 256
    assert "gbc.Console.sound_play" in text
    assert main(["sound", str(path), "--namespace", "game.tone", "--strict"]) == 0
    output = tmp_path / "tone.blood"
    assert output.read_text() == text
    assert main(["sound", str(path), "--namespace", "game.tone", "--check"]) == 0
    output.write_text("hand written")
    assert main(["sound", str(path)]) == 1
    assert output.read_text() == "hand written"
    assert main(["sound", str(path), "--check"]) == 1
    assert main(["sound", str(path), "--effect", "3"]) == 1
    path = tmp_path / "kit.sav"
    path.write_bytes(hammer())
    assert main(["sound", str(path), "--effect", "3"]) == 0
    assert main(["sound", str(path), "--effect", "4", "--check"]) == 1
    assert main(["sound", str(path), "--effect", "4"]) == 0
    # Stereo routing, 50 and 60 Hz waits, short waits and long empty runs.
    reg = b"\xb3\x11\xf0"
    data = vgm(reg + b"\x62\x63\x7f\x70\x61\xff\xff\x66")
    binary = sound.vgm(data, [])
    assert sum(block[0] for _, block in sound.packets(binary)) == round(
        (735 + 882 + 17 + 65535) * 256 / 44100
    )
    assert binary[4] == 8
    path = tmp_path / "loop.vgm"
    path.write_bytes(vgm(b"\xb3\x14\x44" + reg + b"\x62\x66"))
    assert main(["sound", str(path), "--strict"]) == 1 and not path.with_suffix(".blood").exists()


@pytest.mark.parametrize(
    "filename,data",
    [
        ("bad.wav", b"bad wave"),
        ("bad.wav", pcm(b"\x80" * 12, channels=3)),
        ("bad.wav", sample()[:-1]),
        ("bad.vgz", b"\x1f\x8b\x08"),
        ("bad.vgm", vgm(b"\xb3")),
        ("bad.vgm", vgm(b"\xb3\x37\x00\x66")),
        ("bad.vgm", vgm(b"\x52\x00\x00\x66")),
        ("bad.vgm", vgm(b"\x66")),
        ("bad.vgm", vgm(b"\xb3\x00\x01" * 65 + b"\x66")),
        ("bad.sav", b"FX HAMMER"),
        ("bad.sav", hammer()),
        ("bad.dat", b""),
    ],
)
def test_bad_files(tmp_path, filename, data):
    path = tmp_path / filename
    path.write_bytes(data)
    with pytest.raises(CompileError, match=filename):
        sound.convert(path, "game.bad")


@pytest.mark.parametrize(
    "payload",
    [
        b"\x01\x00\x01\x12\xff",  # zero delay would be a bank link
        b"\x01\x01\x01\x40\xff",  # LCD control
        b"\x01\x01\x01\x26\x80",  # APU power
        b"\x02\x01\x01\x12\xf1",  # wrong voice mask
        b"\x04\x01\xff\x80",  # short PCM block
        b"\x08\x02\x01\x22",  # missing register value
    ],
)
def test_literal_validator(payload):
    with pytest.raises(CompileError):
        list(sound.packets(sound.MAGIC + payload))


def test_recheck_inline_packet_and_reject_runtime_data(tmp_path):
    src = tmp_path / "bad.blood"
    rom = tmp_path / "bad.gbc"
    payload = stream.literal(sound.MAGIC + bytes([1, 1, 1, 0x40, 0]))
    src.write_text(
        "namespace game\npub fn main() { provide { gbc.Console } { gbc.Console.sound_play("
        + payload
        + ", 1) } }"
    )
    with pytest.raises(CompileError, match="invalid sound register"):
        build(src, rom, "INVALID")
    assert not rom.exists()
    src.write_text("""namespace game
pub fn main() {
    provide { gbc.Console } {
        let data = [1u8, gbc.Console.buttons()]
        gbc.Console.sound_play(data, 0)
    }
}
""")
    with pytest.raises(CompileError, match="constant sound byte literal"):
        build(src, rom, "INVALID")
    assert not rom.exists()


def test_unbanked_wave_restore_and_silence(tmp_path):
    project = tmp_path / "game"
    new_project(project)
    note = tmp_path / "wave.uge"
    note.write_bytes(uge({0: {2: (45, 1, 0, 0)}, 16: {0: (90, 0, 11, 1)}}))
    generate(note, project / "song.blood", "game.song", strict=True)
    alert = tmp_path / "alert.wav"
    alert.write_bytes(pcm(bytes([16] * 8 + [240] * 8) * 384))
    sound.generate(alert, project / "alert.blood", "game.alert", strict=True)
    (project / "main.blood").write_text("""namespace game
pub fn main() {
    provide { gbc.Console } {
        game.song.play(1)
        let previous = 0u8
        loop {
            gbc.Console.present()
            let keys = gbc.Console.buttons()
            if keys & gbc.A != 0 && previous & gbc.A == 0 { game.alert.play(1) }
            if keys & gbc.B != 0 { gbc.Console.silence() }
            if keys & gbc.START != 0 { break }
            previous = keys
        }
    }
}
""")
    rom = build(project, tmp_path / "wave.gbc", "WAVE")
    assert rom.stat().st_size == 32768
    e = PyBoy(str(rom), window="null", sound_emulated=True, log_level="ERROR", randomize=True)
    try:
        e.set_emulation_speed(0)
        e.tick(200, False, True)

        def pitch(hz):
            samples = []
            for _ in range(16):
                e.tick(1, False, True)
                samples.append(e.sound.ndarray.copy())
            actual = frequency(np.concatenate(samples), len(samples[0]) * 60)
            assert abs(actual - hz) < 10, (hz, actual)

        pitch(440)
        wave_ram = e.memory[0xC2E8:0xC2F8]
        assert wave_ram[:4] == [1, 0x23, 0x45, 0x67]
        e.button("a", delay=3)
        e.tick(5, False, True)
        assert e.memory[MASK] == 0x44
        pitch(512)
        e.tick(26, False, True)
        assert e.memory[DELAY] == 0 and e.memory[MUSIC] == 1
        assert e.memory[0xC2E8:0xC2F8] == wave_ram
        pitch(440)
        e.button("a", delay=3)
        e.tick(5, False, True)
        assert e.memory[DELAY] == 1
        e.button("b", delay=3)
        e.tick(10, False, True)
        assert e.memory[DELAY] == e.memory[MUSIC] == e.memory[FRAMES] == 0
        assert e.memory[0xFF07] & 4 == 0 and e.memory[0xFF26] & 128 == 0
        assert e.memory[STATUS] == 1 and e.memory[TRAP] == 0
    finally:
        e.stop(save=False)
