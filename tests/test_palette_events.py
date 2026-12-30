"""Palette swaps persist through fades and restore the packed colors from the scene."""

import json

import numpy as np
import pytest
from conftest import STATUS, TRAP, pyboy
from libretro import Libretro
from test_engines import command, on
from test_import import embedded

from blood_gbc import CompileError
from blood_gbc.driver import build
from blood_gbc.gbs import import_project


@pytest.fixture(scope="module")
def cart(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("colors")
    plugins = tmp / "plugins/Dye/events"
    plugins.mkdir(parents=True)
    (plugins / "eventWash.js").write_text("""
module.exports = {
  id: "EVENT_WASH",
  compile(i, h) {
    h.paletteSetBackground([i.sky, "keep"]);
    h.paletteSetSprite([i.coat]);
    h.paletteSetUI(i.ui);
  }
};
""")
    path = embedded(
        tmp,
        scene={
            "script": [
                on("a", command("WASH", sky="sky", coat="coat", ui="caption")),
                on(
                    "b",
                    command("PALETTE_SET_BACKGROUND", palette0="restore"),
                    command("PALETTE_SET_SPRITE", palette0="restore"),
                    command("PALETTE_SET_UI", palette="restore"),
                ),
                on("up", command("PALETTE_SET_SPRITE", palette0="restore")),
                on("down", command("TEXT", text="WIND")),
                on("start", command("FADE_OUT", speed=1)),
                on("select", command("FADE_IN", speed=1)),
            ]
        },
    )
    data = json.loads(path.read_text())
    data["palettes"] = [
        {"id": "sky", "colors": ["081828"] * 4},
        {"id": "coat", "colors": ["F04808"] * 4},
        {"id": "caption", "colors": ["C0F8A8", "F8F8F8", "D08850", "502028"]},
    ]
    path.write_text(json.dumps(data))
    out = tmp / "port"
    import_project(path, out, strict=True)
    assert "colors: [u8; 128]" in (out / "main.blood").read_text()
    return build(out, tmp / "dye.gbc", "COLORS", banked=True)


def play(press):
    original = press()
    recolored = press("a")
    colors, counts = np.unique(recolored.reshape(-1, 3), axis=0, return_counts=True)
    np.testing.assert_array_equal(colors, [[8, 24, 40], [240, 72, 8]])
    assert counts[1] > 30
    text = press("down")
    shades = set(map(tuple, text.reshape(-1, 3)))
    assert {(192, 248, 168), (80, 32, 40)} <= shades
    press("a")
    sky = press("up")
    np.testing.assert_array_equal(sky[0, 0], [8, 24, 40])
    actor = np.all(recolored == [240, 72, 8], axis=-1)
    np.testing.assert_array_equal(sky[actor], original[actor])
    assert np.all(press("start") == 248)
    assert np.all(press("a") == 248)  # update while hidden
    np.testing.assert_array_equal(press("select"), recolored)
    np.testing.assert_array_equal(press("b"), original)
    assert np.all(press("start") == 248)
    np.testing.assert_array_equal(press("select"), original)


def test_pyboy_color_events(cart):
    with pyboy(cart, frames=210) as e:

        def tap(key=None):
            if key:
                e.button(key, delay=4)
            e.tick(26, True, False)
            assert e.memory[STATUS : TRAP + 1] == [1, 0]
            return e.screen.ndarray[:, :, :3].copy()

        play(tap)


@pytest.mark.libretro
def test_libretro_color_events(cart, core_path):
    with Libretro(core_path, cart) as e:
        e.advance(210)

        def tap(key=None):
            e.advance(4, *([key] if key else []))
            e.advance(22)
            assert e.regions[0xC000][0xA0:0xA2] == [1, 0]
            return e.rgb

        play(tap)


def test_keep_costs_no_extra_wram_and_diagnose_unknown_color(tmp_path):
    path = embedded(
        tmp_path, scene={"script": [command("PALETTE_SET_BACKGROUND", palette0="keep")]}
    )
    import_project(path, tmp_path / "unchanged", strict=True)
    assert "colors: [u8; 128]" not in (tmp_path / "unchanged/main.blood").read_text()
    data = json.loads(path.read_text())
    data["scenes"][0]["script"] = [command("PALETTE_SET_UI", palette="missing")]
    path.write_text(json.dumps(data))
    with pytest.raises(CompileError, match="missing palette"):
        import_project(path, tmp_path / "bad")
