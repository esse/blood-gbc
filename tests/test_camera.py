"""Camera travel bounds are independent of actor movement and scene size."""

import json

import pytest
from conftest import pyboy, run_controller
from test_engines import command, on, switch
from test_import import embedded

from blood_gbc import CompileError
from blood_gbc.driver import build
from blood_gbc.gbs import import_project


@pytest.fixture(scope="module")
def cart(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("camera")
    path = embedded(tmp, width=64, height=30, settings={"startX": 14, "startY": 10})
    data = json.loads(path.read_text())
    base = data["scenes"][0]
    bounds = {"x": 9, "y": 4, "width": 32, "height": 22}
    data["scenes"] = []
    for i, engine in enumerate(("TOPDOWN", "ADVENTURE", "SHMUP")):
        data["scenes"].append(
            {
                **base,
                "id": engine,
                "type": engine,
                "scrollBounds": bounds,
                "script": [
                    on("select", switch(("ADVENTURE", "SHMUP", "TOPDOWN")[i], 14, 10)),
                    on("start", command("ACTOR_SET_POSITION", actorId="player", x=55, y=20)),
                    on("a", command("ACTOR_SET_POSITION", actorId="player", x=23, y=15)),
                ],
            }
        )
    path.write_text(json.dumps(data))
    out = tmp / "game"
    import_project(path, out, strict=True)
    return build(out, tmp / "camera.gbc", "FRAME", banked=True)


def play(press):
    def tap(key, settle=35):
        press(5, key)
        return press(settle)

    def xy(state):
        return [int.from_bytes(state[i : i + 2], "little") for i in (8, 10, 12, 14)]

    for i in (0, 1):
        assert xy(press(10)) == [112, 80, 72, 32]
        assert xy(tap("start")) == [440, 160, 168, 64]
        assert xy(tap("a")) == [184, 120, 112, 48]
        press(200, "left")
        assert xy(press(16))[2:] == [72, 48]
        assert tap("select")[0] == i + 1
    assert xy(press(100))[2:] == [168, 32]
    assert xy(tap("select")) == [112, 80, 72, 32]


def test_bounds(cart):
    run_controller(cart, play)
    with pyboy(cart, frames=220) as e:
        assert e.memory[0xFE00] != 0
        # The character goes 272 pixels to the right of the camera.
        # Wrapping that delta to one byte would incorrectly show it again.
        e.button("start", delay=5)
        e.tick(50, True, False)
        assert e.memory[0xFE00] == 0


@pytest.mark.libretro
def test_bounds_cores(cart, core_path):
    run_controller(cart, play, core_path)


@pytest.mark.parametrize(
    "bounds",
    [
        {"x": 1, "y": 0, "width": 20, "height": 18},
        {"x": 0, "y": 0, "width": 19, "height": 18},
        {"x": 0, "y": 0, "width": 20, "height": 17},
        {"x": 0, "y": 0, "width": 20, "height": 19},
        "invalid",
    ],
)
def test_bad_bounds(tmp_path, bounds):
    path = embedded(tmp_path, scene={"scrollBounds": bounds})
    with pytest.raises(CompileError, match="scrollBounds"):
        import_project(path, tmp_path / "bad")
