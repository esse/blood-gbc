"""Coherent CGB palette frames across backgrounds, objects and audio interrupts."""

import json

import numpy as np
import pytest
from conftest import DEBUG, STATUS, TRAP, pyboy
from libretro import Libretro
from test_clips import clip, sample
from test_engines import command, on
from test_import import embedded
from tracker import uge

from blood_gbc import CompileError
from blood_gbc.driver import build, new_project
from blood_gbc.gbs import import_project


@pytest.fixture(scope="module", params=[False, True], ids=["normal", "bands-and-audio"])
def cart(request, tmp_path_factory):
    tmp = tmp_path_factory.mktemp("fade")
    folder = tmp / "plugins/Scene/events"
    folder.mkdir(parents=True)
    (folder / "eventFade.js").write_text("""
module.exports = {
  id: "EVENT_DISSOLVE",
  compile(i, h) {
    if (i.out) h.fadeOut("2");
    else { h.idle(); h.fadeIn(2); }
  }
};
""")
    busy = request.param
    fx = [clip("voice")] if busy else []
    path = embedded(
        tmp,
        scene={
            "autoFadeSpeed": 1,
            "script": [
                on("a", *fx, command("DISSOLVE", out=True)),
                on("b", command("DISSOLVE", out=False)),
                on(
                    "select",
                    command("ENGINE_FIELD_SET", engineFieldKey="fade_style", value=1),
                    command("ENGINE_FIELD_STORE", engineFieldKey="fade_style", value="0"),
                ),
                on("up", command("FADE_OUT", speed=0)),
                on("down", command("FADE_IN", speed=0)),
            ],
        },
    )
    if busy:
        data = json.loads(path.read_text())
        data["scenes"][0]["parallax"] = [{"height": 6, "speed": 1}, {"height": 0, "speed": 0}]
        data["scenes"][0]["script"].append(command("MUSIC_PLAY", musicId="music", loop=True))
        data["sounds"] = [{"id": "voice", "filename": "radio.wav"}]
        data["music"] = [{"id": "music", "filename": "test.uge"}]
        (tmp / "assets/sounds").mkdir()
        (tmp / "assets/music").mkdir()
        (tmp / "assets/sounds/radio.wav").write_bytes(sample())
        (tmp / "assets/music/test.uge").write_bytes(
            uge({0: {0: (33, 1, 0, 0)}, 1: {0: (90, 0, 11, 1)}})
        )
        path.write_text(json.dumps(data))
    out = tmp / "game"
    import_project(path, out, strict=True)
    return build(out, tmp / "fade.gbc", "FADES", banked=busy), busy


def check(frames, read, busy):
    original = frames(1)[0]
    assert np.unique(original.reshape(-1, 3), axis=0).shape[0] >= 5
    for black in (False, True):
        if black:
            frames(8, "select")
            assert read(5) == 1
        images = [original]
        for i in range(1, 6):
            if black:
                images.append(original & (((1 << (5 - i)) - 1) << 3))
            else:
                images.append(original | (((1 << i) - 1) << 3))
        for key in ("a", "b"):
            prev = 0 if key == "a" else 5
            changes = []
            for frame in frames(26, key):
                if np.array_equal(frame, images[prev]):
                    continue
                prev += 1 if key == "a" else -1
                assert 0 <= prev <= 5
                np.testing.assert_array_equal(
                    frame, images[prev], err_msg=f"{key} level {prev}, black={black}"
                )
                changes.append(prev)
            assert changes == ([1, 2, 3, 4, 5] if key == "a" else [4, 3, 2, 1, 0])
            if busy:
                assert read(-16) == 1 and read(-40) != 0  # music and WAV remain live
        np.testing.assert_array_equal(frames(7, "up")[-1], images[-1])
        np.testing.assert_array_equal(frames(7, "down")[-1], original)


def test_pyboy_fades(cart):
    path, busy = cart
    with pyboy(path, frames=220) as e:

        def frames(count, key=None):
            if key:
                e.button(key, delay=3)
            result = []
            for _ in range(count):
                e.tick(1, True, False)
                assert e.memory[STATUS : TRAP + 1] == [1, 0]
                result.append(e.screen.ndarray[:, :, :3].copy())
            return result

        check(frames, lambda i: e.memory[DEBUG + i], busy)


@pytest.mark.libretro
def test_libretro_fades(cart, core_path):
    path, busy = cart
    with Libretro(core_path, path) as e:
        e.advance(220)
        ram = e.regions[0xC000]

        def frames(count, key=None):
            result = []
            for i in range(count):
                e.advance(1, *([key] if key and i < 3 else []))
                assert ram[0xA0:0xA2] == [1, 0]
                result.append(e.rgb)
            return result

        check(frames, lambda i: ram[0x100 + i], busy)


def test_manual_entry_and_restore(tmp_path):
    path = embedded(
        tmp_path,
        scene={
            "autoFadeSpeed": None,
            "script": [command("WAIT", units="frames", frames=210), command("FADE_IN", speed=1)],
        },
    )
    project = tmp_path / "port"
    import_project(path, project, strict=True)
    with pyboy(build(project, tmp_path / "room.gbc", "RESTORE"), frames=145) as e:
        assert np.all(e.screen.ndarray[:, :, :3] == 248)
        e.tick(200, True, False)
        assert np.unique(e.screen.ndarray[:, :, :3].reshape(-1, 3), axis=0).shape[0] >= 5


@pytest.mark.parametrize("size,step,black", [(126, 0, 0), (128, 6, 0), (128, 0, 2)])
def test_bad_palette_arguments(tmp_path, size, step, black):
    project = tmp_path / "game"
    new_project(project)
    (project / "main.blood").write_text(f"""namespace game
pub fn main() {{
    provide {{ gbc.Console }} {{
        let colors: [u8; {size}] = [0; {size}]
        gbc.Console.present()
        for i in 0..180 {{ gbc.Console.present() }}
        gbc.Console.palette_step(colors, {step}, {black})
    }}
}}
""")
    with pyboy(build(project, tmp_path / "bad.gbc", "BAD FADE")) as e:
        e.tick(180, True, False)
        assert e.memory[STATUS : TRAP + 1] == [255, 6]


def test_bad_fade_setting(tmp_path):
    path = embedded(tmp_path, scene={"autoFadeSpeed": 7})
    with pytest.raises(CompileError, match="fade speed"):
        import_project(path, tmp_path / "out")
