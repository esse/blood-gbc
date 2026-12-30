"""Script-controlled focus, bounds, panning and camera plugin helpers."""

import json

import pytest
from conftest import pyboy, run_controller
from test_engines import command, on, switch
from test_import import embedded

from blood_gbc import CompileError
from blood_gbc.driver import build
from blood_gbc.gbs import import_project


def position(x, y):
    return command("CAMERA_SET_POSITION", x=x, y=y, units="pixels")


def project(tmp, modes):
    path = embedded(tmp, width=64, height=40, settings={"startX": 13, "startY": 11})
    data = json.loads(path.read_text())
    base = data["scenes"][0]
    data["scenes"] = []
    for i, mode in enumerate(modes):
        data["scenes"].append(
            {
                **base,
                "id": mode,
                "type": mode,
                "script": [
                    on("a", command("PAN", to=297)),
                    on(
                        "b",
                        position(73, 47),
                        command(
                            "CAMERA_SHAKE",
                            frames=46,
                            units="frames",
                            magnitude=5,
                            shakeDirection="diagonal",
                        ),
                    ),
                    on(
                        "start",
                        command("CAMERA_PROPERTY_SET", property="camera_offset_x", value=-5),
                        command("CAMERA_PROPERTY_SET", property="camera_deadzone_x", value=4),
                        command("CAMERA_LOCK", speed=1.5, axis=["x"], preventScroll=["left"]),
                    ),
                    on(
                        "up",
                        command(
                            "CAMERA_SET_BOUNDS", x=87, y=41, width=191, height=157, units="pixels"
                        ),
                        command("CAMERA_MOVE_TO", x=333, y=234, speed=0),
                    ),
                    on(
                        "down",
                        command("CAMERA_SET_BOUNDS", x=0, y=0, width=64, height=40),
                        command("CAMERA_SET_LOCK"),
                        command(
                            "ACTOR_SET_POSITION", actorId="player", x=361, y=195, units="pixels"
                        ),
                    ),
                    on("select", switch(modes[(i + 1) % len(modes)], 13, 11)),
                ],
            }
        )
    events = tmp / "plugins/View/events"
    events.mkdir(parents=True)
    (events / "eventPan.js").write_text("""
    module.exports = {id: "EVENT_PAN", compile(input, h) {
       const { cameraMoveToScriptValues } = h;
       cameraMoveToScriptValues({type:"number",value:input.to}, 121, 2.5, "pixels");
    }};
    """)
    path.write_text(json.dumps(data))
    out = tmp / "game"
    import_project(path, out, strict=True)
    return build(out, tmp / "camera.gbc", "CUTSCENE", banked=True)


@pytest.fixture(scope="module")
def cart(tmp_path_factory):
    return project(tmp_path_factory.mktemp("view"), ["ADVENTURE", "TOPDOWN"])


def xy(state):
    return tuple(int.from_bytes(state[i : i + 2], "little") for i in (8, 10, 12, 14))


def play(press):
    def tap(key, settle=35):
        press(5, key)
        return press(settle)

    for i in (0, 1):
        s = press(10)
        assert s[0] == i and xy(s) == (104, 88, 32, 16)
        x, y, cx, cy = xy(tap("a", 26))
        assert (x, y) == (104, 88) and 56 < cx < 112 and 34 < cy < 94, (cx, cy)
        assert xy(press(212)) == (104, 88, 297, 121)
        press(5, "b")
        observations = {xy(press(1))[2:] for _ in range(34)}
        assert observations == {(78, 47), (73, 52), (68, 47), (73, 42)}, observations
        assert xy(press(44)) == (104, 88, 73, 47)
        assert xy(tap("start", 78)) == (104, 88, 37, 16)
        press(18, "left")
        assert xy(press(18))[2:] == (37, 16)
        press(50, "right")
        x, y, cx, cy = xy(press(18))
        assert x > 113 and cx == x - 71 and cy == 16, (x, y, cx, cy)
        assert xy(tap("up", 54))[2:] == (118, 54)
        x, y, cx, cy = xy(tap("down", 65))
        assert (x, y) == (361, 195) and 290 <= cx <= 298 and cy == 123, (x, y, cx, cy)
        tap("select", 58)


def test_scripts(cart):
    run_controller(cart, play)
    with pyboy(cart, frames=220) as e:
        assert e.memory[0xFE00] != 0
        e.button("a", delay=5)
        e.tick(220, True, False)
        assert e.memory[0xFE00] == 0


@pytest.mark.libretro
def test_scripts_cores(cart, core_path):
    run_controller(cart, play, core_path)


def test_grid_only(tmp_path):
    rom = project(tmp_path, ["TOPDOWN"])
    with pyboy(rom, frames=220) as e:
        assert xy(e.memory[0xC100:0xC110]) == (104, 88, 32, 16)
        e.button("a", delay=5)
        e.tick(223, True, False)
        assert xy(e.memory[0xC100:0xC110]) == (104, 88, 297, 121)
        e.button("start", delay=5)
        e.tick(235, True, False)
        assert xy(e.memory[0xC100:0xC110]) == (104, 88, 37, 16)


@pytest.mark.parametrize(
    "event",
    [
        command("CAMERA_SET_POSITION", units="meters"),
        command("CAMERA_SET_LOCK", axis=["z"]),
        command("CAMERA_LOCK", preventScroll=["fast"]),
        command("CAMERA_PROPERTY_SET", property="invalid"),
        command("CAMERA_SHAKE", time=-1),
        command("CAMERA_SHAKE", shakeDirection="circle"),
    ],
)
def test_bad_script(tmp_path, event):
    path = embedded(tmp_path, scene={"script": [event]})
    with pytest.raises(CompileError, match="camera"):
        import_project(path, tmp_path / "bad")
