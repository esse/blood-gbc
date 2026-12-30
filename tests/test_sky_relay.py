"""Play an original split-resource project through all six scene controllers."""

import numpy as np
import pytest
from conftest import ROOT, pyboy
from libretro import Libretro
from PIL import Image
from pyboy import PyBoy

from blood_gbc.driver import build
from blood_gbc.gbs import import_project


@pytest.fixture(scope="module")
def relay(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("sky-relay")
    source = ROOT / "samples/sky-relay/project.gbsproj"
    report = import_project(source, tmp / "game", strict=True)
    assert not report["warnings"]
    assert report["plugins"]["Relay"]["events"] == {"EVENT_RELAY_PING": "javascript"}
    assert report["plugins"]["Relay"]["assets"]["music"] == ["aerogram"]
    assert report["plugins"]["Relay"]["assets"]["sound"] == ["radio"]
    assert report["sounds"][0]["format"] == "WAV" and report["sounds"][0]["ticks"] == 96
    music = report["music"]["aerogram"]
    assert music["format"] == "UGE 6" and music["frames"] == 896
    assert [s["engine"] for s in report["scenes"]] == [
        "LOGO",
        "ADVENTURE",
        "PLATFORM",
        "POINTNCLICK",
        "SHMUP",
        "TOPDOWN",
    ]
    flight = report["scenes"][4]
    assert flight["camera_bounds"] == {"left": 0, "right": 34, "top": 0, "bottom": 0}
    assert [b["speed"] for b in flight["parallax"]] == [128, 2, 0]
    return build(tmp / "game", tmp / "relay.gbc", "SKY RELAY", banked=True)


def play(advance, read):
    """Drive only the joypad. Compare static pictures and check moving positions in RAM."""

    def press(n, *keys, wait=0):
        advance(n, *keys)
        if wait:
            advance(wait)
        assert read(0xA0, 2) == [1, 0]
        return read(0x100, 19)

    def presents():
        return int.from_bytes(read(0xA2, 2), "little")

    title = press(225)
    assert title[0] == 0 and title[16] == 1 and read(0xF0, 1) == [1]
    yield "title"
    assert press(5, "start", wait=52)[:3] == [1, 4, 11]
    yield "terminal"
    assert press(35, "right", wait=14)[1] == 7
    yield "pilot"
    assert press(4, "a", wait=13)[4] == 1
    yield "letter"
    assert press(4, "a", wait=15)[4] == 0
    press(8, "down", wait=8)
    gantry = press(86, "right", wait=24)
    assert gantry[0] == 2 and gantry[16:18] == [3, 1]
    press(39, "right")
    jump = press(20, "right", "a")
    assert jump[17] == 0 and 40 < jump[10] < 65
    assert press(104, "right", wait=42)[0] == 3
    yield "chart"
    # The host can deliver an edge on either side of the joypad poll.
    # Aim at the same pixel in each core using only directional input.
    for offset, target, ticks, key, reverse in (
        (10, 48, 20, "up", "down"),
        (8, 116, 42, "right", "left"),
    ):
        pos = press(ticks, key, wait=6)[offset]
        assert abs(pos - target) <= 2
        if pos != target:
            forward = (pos > target) == (key == "up")
            pos = press(1, key if forward else reverse, wait=6)[offset]
        assert pos == target
    assert read(0x100, 3) == [3, 14, 6]
    yield "hover"
    flight = press(4, "a", wait=32)
    assert flight[0] == 4 and flight[16] == 5 and flight[5] == 0
    before = presents()
    assert press(4, "a", wait=58)[5] == 1
    assert (presents() - before) % 65536 >= 58
    press(16, "up", wait=6)
    for _ in range(5):
        if press(4, "a", wait=30)[5] == 2:
            break
    assert read(0x105, 1) == [2]
    press(16, "down", wait=6)
    for _ in range(8):
        if press(4, "a", wait=29)[5] == 3:
            break
    summit = press(65)
    assert summit[0] == 5 and summit[5] == 3 and summit[16] == 0
    assert summit[8:16] == [40, 0, 96, 0, 0, 0, 0, 0]
    yield "summit"
    assert press(42, "right", wait=20)[1] == 11
    yield "recipient"
    assert press(5, "a", wait=14)[4:6] == [1, 3] and read(0xF0, 1) == [0]
    yield "delivered"
    assert press(5, "a", wait=11)[4] == 1
    yield "replay"
    replay = press(5, "a", wait=55)
    assert replay[:6] == title[:6] and read(0xF0, 1) == [1]
    yield "again"


@pytest.fixture(scope="module")
def playthrough(relay):
    emu = PyBoy(str(relay), window="null", sound_emulated=True, log_level="ERROR", randomize=True)
    held = set()

    def advance(n, *keys):
        for key in held.difference(keys):
            emu.button_release(key)
        for key in set(keys) - held:
            emu.button_press(key)
        held.clear()
        held.update(keys)
        emu.tick(n, True, True)

    def read(offset, size):
        return emu.memory[0xC000 + offset : 0xC000 + offset + size]

    try:
        emu.set_emulation_speed(0)
        images = {}
        for name in play(advance, read):
            images[name] = emu.screen.ndarray[:, :, :3].copy()
            if name == "delivered":
                assert bytes(emu.memory[0x9C41:0x9C4D]) == b"Beacons: 3/3"
            if name == "title":
                assert np.ptp(emu.sound.ndarray[:, 0]) > 0
        return images
    finally:
        emu.stop(save=False)


def test_mail_run(playthrough):
    np.testing.assert_array_equal(playthrough["title"], playthrough["again"])
    for name in ("title", "terminal", "hover", "delivered"):
        with Image.open(ROOT / f"docs/sky-relay/{name}.png") as image:
            np.testing.assert_array_equal(playthrough[name], np.asarray(image), err_msg=name)


@pytest.mark.libretro
def test_mail_run_on_cores(relay, core_path, playthrough):
    with Libretro(core_path, relay, capture_audio=True) as other:
        ram = other.regions[0xC000]
        for name in play(other.advance, lambda offset, size: ram[offset : offset + size]):
            np.testing.assert_array_equal(other.rgb, playthrough[name], err_msg=name)
            if name == "title":
                assert np.ptp(np.frombuffer(other.audio, dtype="<i2").astype(np.int32)) > 0


def test_cannot_depart_without_the_letter(relay):
    with pyboy(relay, frames=210) as emu:
        for button, duration in (("a", 5), ("down", 10), ("right", 115)):
            emu.button(button, delay=duration)
            emu.tick(duration + 32, True, False)
        assert emu.memory[0xC100] == 1 and emu.memory[0xC104] == 1
        assert bytes(emu.memory[0x9C21:0x9C31]) == b"Pick up the mail"
