"""Verify every visible pixel across scroll bands, map wraps and simultaneous audio."""

import json

import numpy as np
import pytest
from conftest import DEBUG, STATUS, TRAP, pyboy
from libretro import Libretro
from PIL import Image
from test_clips import clip, sample
from test_engines import command, on, switch
from test_import import embedded
from tracker import uge

from blood_gbc import CompileError
from blood_gbc.driver import build, new_project
from blood_gbc.gbs import import_project


def band(height, speed):
    return {"height": height, "speed": speed}


@pytest.fixture(scope="module")
def cart(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("bands")
    path = embedded(tmp, width=64, height=56, settings={"startX": 17, "startY": 14})
    data = json.loads(path.read_text())
    sky = tmp / "assets/backgrounds/sea.png"
    with Image.open(sky) as src:
        image = src.copy()
    for x in range(64):
        for y in range(56):
            image.putpixel((8 * x + x % 8, 8 * y + 4 + y % 4), (32, 144, 104))
            image.putpixel((8 * x + x // 8, 8 * y + 1), (32, 144, 104))
    image.save(sky)
    base = data["scenes"][0]
    data["scenes"] = []
    layouts = [
        [band(3, 2), band(4, 1), band(0, 0)],
        [band(6, 128), band(0, 0)],
        [],
    ]
    for i, layout in enumerate(layouts):
        data["scenes"].append(
            {
                **base,
                "type": ("ADVENTURE", "TOPDOWN", "ADVENTURE")[i],
                "id": str(i),
                "parallax": layout,
                "script": [
                    command("ACTOR_HIDE", actorId="player"),
                    command("MUSIC_PLAY", musicId="song", loop=True),
                    on("a", clip("voice")),
                    on("b", command("MUSIC_STOP")),
                    on("select", switch(str((i + 1) % 3), 19, 17)),
                    on("start", command("ACTOR_SET_POSITION", actorId="player", x=62, y=55)),
                ],
            }
        )
    data["sounds"] = [{"id": "voice", "filename": "radio.wav"}]
    data["music"] = [{"id": "song", "filename": "song.uge"}]
    (tmp / "assets/sounds").mkdir()
    (tmp / "assets/music").mkdir()
    (tmp / "assets/sounds/radio.wav").write_bytes(sample())
    (tmp / "assets/music/song.uge").write_bytes(
        uge({0: {0: (33, 1, 0, 0)}, 1: {0: (90, 0, 11, 1)}})
    )
    path.write_text(json.dumps(data))
    out = tmp / "game"
    import_project(path, out, strict=True)
    return build(out, tmp / "bands.gbc", "BANDS", banked=True), np.asarray(image)


def play(advance, read, screen, src):
    def check(mode, audio):
        assert read(STATUS, 2) == [1, 0]
        state = read(DEBUG, 19)
        assert state[0] == mode
        assert (read(0xC0F0, 1)[0], bool(read(0xC0FA, 1)[0])) == audio
        x, y = (int.from_bytes(state[i : i + 2], "little") for i in (12, 14))
        expected = src[y : y + 144, x : x + 160].copy()
        if mode == 0:
            expected[:24] = src[:24, x // 4 : x // 4 + 160]
            expected[24:56] = src[24:56, x // 2 : x // 2 + 160]
        elif mode == 1:
            expected[:48] = src[:48, :160]
        actual = screen()
        rows = np.nonzero(np.any(actual != expected, axis=(1, 2)))[0]
        assert not len(rows), (mode, x, y, rows)
        return x, y

    assert check(0, (1, False)) == (64, 40)
    advance(4, "a")
    advance(16)
    for _ in range(18):
        check(0, (1, True))
        advance(1)
    advance(86, "down", "right")
    advance(15)
    x, y = check(0, (1, True))
    assert x > 64 and y > 64
    advance(5, "b")
    advance(12)
    check(0, (0, True))
    advance(5, "start")
    advance(38)
    assert check(0, (0, True)) == (352, 304)
    advance(120)
    check(0, (0, False))
    advance(243, "left", "up")
    advance(15)
    x, y = check(0, (0, False))
    assert x < 352 and y < 256
    for mode in (1, 2, 0):
        advance(5, "select")
        advance(50)
        check(mode, (1, False))
        advance(153, "right")
        advance(16)
        check(mode, (1, False))


def test_layers(cart):
    rom, src = cart
    with pyboy(rom, frames=220) as e:

        def advance(n, *keys):
            for key in keys:
                e.button_press(key)
            e.tick(n, True, False)
            for key in keys:
                e.button_release(key)

        play(advance, lambda a, n: e.memory[a : a + n], lambda: e.screen.ndarray[:, :, :3], src)


@pytest.mark.libretro
def test_layers_cores(cart, core_path):
    rom, src = cart
    with Libretro(core_path, rom) as other:
        other.advance(220)
        play(other.advance, lambda a, n: list(other.read_wram(a, n)), lambda: other.rgb, src)


@pytest.mark.parametrize(
    "layout",
    [
        "invalid",
        [band(3, 1)] * 4,
        [band(0, 1), band(0, 0)],
        [band(10, 1), band(8, 1), band(0, 0)],
        [band(3, 9), band(0, 0)],
    ],
)
def test_bad_layers(tmp_path, layout):
    path = embedded(tmp_path, scene={"parallax": layout})
    with pytest.raises(CompileError, match="parallax"):
        import_project(path, tmp_path / "bad")


def test_unbanked_scanlines_and_bad_splits(tmp_path):
    # A single present must keep the split alive even while Blood is busy.
    from blood_gbc.art import byte_literal

    project = tmp_path / "source"
    new_project(project)
    pixels = bytes([255, 0] * 8 + [0, 255] * 8 + [255, 255] * 8)
    pairs = bytes([1, 0, 2, 0, 3, 0]) * 18
    (project / "main.blood").write_text(f"""namespace game
pub fn main() {{
    provide {{ gbc.Console }} {{
        gbc.Console.bg_color(1, 31)
        gbc.Console.bg_color(2, 992)
        gbc.Console.bg_color(3, 31744)
        gbc.Console.tiles(1, {byte_literal(pixels)})
        gbc.Console.map(0, 0, 3, {byte_literal(pairs)})
        gbc.Console.scroll(16, 0)
        gbc.Console.parallax(8, 0, 136, 8, 0)
        gbc.Console.present()
        loop {{
            let key = gbc.Console.buttons()
            if key & gbc.A != 0 {{ gbc.Console.parallax(8,0,8,0,0) }}
            if key & gbc.B != 0 {{ gbc.Console.parallax(0,0,16,0,0) }}
            if key & gbc.UP != 0 {{ gbc.Console.parallax(144,0,0,0,0) }}
            if key & gbc.DOWN != 0 {{ gbc.Console.parallax(9,0,0,0,0) }}
            if key & gbc.START != 0 {{
                gbc.Console.parallax(0, 0, 0, 0, 0)
                break
            }}
        }}
    }}
}}
""")
    rom = build(project, tmp_path / "static.gbc", "STRIPES")
    assert rom.stat().st_size == 32768
    for key in ("a", "b", "up", "down", "start"):
        with pyboy(rom) as e:
            stripe = np.zeros((144, 3), dtype=np.uint8)
            stripe[:8, 0] = 248
            stripe[8:136, 1] = 248
            stripe[136:, 2] = 248
            np.testing.assert_array_equal(e.screen.ndarray[:, 0, :3], stripe)
            e.button(key, delay=5)
            e.tick(18, True, False)
            assert not e.memory[0xFFFF] & 2
            if key == "start":
                assert e.memory[STATUS : TRAP + 1] == [2, 0]
                stripe[:] = [0, 0, 248]
                np.testing.assert_array_equal(e.screen.ndarray[:, 0, :3], stripe)
            else:
                assert e.memory[STATUS : TRAP + 1] == [255, 6]
                assert bytes(e.memory[0x9906:0x990D]) == b"TRAP 06"
