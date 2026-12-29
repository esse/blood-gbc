"""Round-trip a full PNG through Blood, the linker and all three emulators."""

import numpy as np
import pytest
from conftest import STATUS, pyboy
from libretro import Libretro
from PIL import Image

from blood_gbc.art import pack_png, palettes_for
from blood_gbc.cli import main
from blood_gbc.driver import build, new_project


def pattern(cols, rows):
    # Every palette has four disjoint colors. Reuse the first pattern three
    # times with different palette IDs and flips. The rest spill into bank 0.
    rng = np.random.default_rng(42)
    inks = np.array([[(v * 13 % 32) * 8, (31 - v) * 8, v * 8] for v in range(32)], np.uint8)
    tiles = rng.integers(0, 4, (cols * rows, 8, 8))
    tiles[1:4] = tiles[0, :, ::-1], tiles[0, ::-1, :], tiles[0, ::-1, ::-1]
    ids = tiles + 4 * (np.arange(cols * rows) % 8)[:, None, None]
    return inks[ids.reshape(rows, cols, 8, 8).transpose(0, 2, 1, 3).reshape(rows * 8, cols * 8)]


@pytest.fixture(scope="module")
def background(tmp_path_factory):
    project = tmp_path_factory.mktemp("background") / "game"
    new_project(project)
    pixels = pattern(20, 18)
    image = project / "pond.png"
    Image.fromarray(pixels).save(image)
    assert main(["art", str(image)]) == 0
    assert main(["art", str(image), "--check"]) == 0
    art = image.with_suffix(".blood").read_text()
    assert "gbc.Console.tiles_alt(0," in art
    assert "gbc.Console.tiles(128," in art
    (project / "main.blood").write_text(
        "namespace game\npub fn main() { provide { gbc.Console } { game.art.load() } }\n"
    )
    return build(project, project / "pond.gbc", "PNG CHECK"), pixels


def test_png_two_banks_and_all_flips(background):
    path, expected = background
    with pyboy(path) as emu:
        assert emu.memory[STATUS] == 2
        assert emu.memory[0x9800:0x9804] == [0] * 4
        assert [x & 0x68 for x in emu.memory[1, 0x9800:0x9804]] == [8, 40, 72, 104]
        np.testing.assert_array_equal(emu.screen.ndarray[:, :, :3], expected)


@pytest.mark.libretro
def test_png_libretro(background, core_path):
    path, expected = background
    with Libretro(core_path, path) as other:
        other.advance(160)
        np.testing.assert_array_equal(other.rgb, expected)


def test_png_limits_and_no_clobber(tmp_path, capsys):
    source = tmp_path / "main.png"
    target = tmp_path / "main.blood"
    target.write_text("hand-written game")
    Image.new("RGB", (8, 8), "white").save(source)
    assert main(["art", str(source)]) == 1
    assert "refusing to overwrite" in capsys.readouterr().err
    assert target.read_text() == "hand-written game"
    assert main(["art", str(source), "--check"]) == 1
    assert "needs regeneration" in capsys.readouterr().err
    for image, message in [
        (Image.new("RGB", (9, 8)), "divisible by 8"),
        (Image.new("RGBA", (8, 8)), "opaque"),
        (Image.fromarray(np.arange(64, dtype=np.uint8).reshape((8, 8))), "four RGB555 colors"),
        (Image.fromarray(pattern(32, 13)), "384 unique tiles"),
    ]:
        image.save(source)
        with pytest.raises(ValueError, match=message):
            pack_png(source, "game.art")
    with pytest.raises(ValueError, match="32 RGB555 colors"):
        palettes_for([(i,) for i in range(33)])
    with pytest.raises(ValueError, match="eight palettes"):
        palettes_for([(0, 1, 2, i) for i in range(3, 12)])


def test_palette_assignment_uses_shared_subsets():
    needs = [(0, 1, 2), (0, 1, 3), (0, 2), (2, 3), (1,), (4, 5, 6, 7)]
    assert palettes_for(needs) == [[4, 5, 6, 7], [0, 1, 2, 3]]
