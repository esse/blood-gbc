"""Named animation states from events, JS helpers and scene controllers."""

import json

import numpy as np
import pytest
from conftest import DEBUG, pyboy
from libretro import Libretro
from PIL import Image
from test_engines import command, on, switch
from test_import import embedded

from blood_gbc import CompileError
from blood_gbc.driver import build
from blood_gbc.gbs import import_project


def source(tmp):
    path = embedded(tmp, settings={"startDirection": "right", "startAnimSpeed": 3})
    data = json.loads(path.read_text())
    # Solid stripes encode the state in the number of black pixels on screen.
    image = Image.new("RGB", (64, 8), (0, 255, 0))
    for i in range(8):
        image.paste((0, 0, 0), (i * 8, 0, i * 8 + i + 1, 8))
    image.save(tmp / "assets/sprites/actor.png")

    def state(name, *columns):
        frames = [{"tiles": [{"sliceX": x * 8}]} for x in columns]
        return {
            "id": f"state-{name}",
            "name": name,
            "animationType": "fixed",
            "animations": [{"frames": frames}],
        }

    sheet = data["spriteSheets"][0]
    sheet["spriteMode"] = "8x8"
    sheet["states"] = [
        state("", 0),
        state("Run", 1),
        state("Push", 2),
        state("Blink", 3, 4, 5),
        state("Rise", 6),
        state("Drop", 7),
        state("Unused", 127),  # Deliberately outside this build's sprite sheet.
    ]
    options = {
        "FEAT_ADVENTURE_RUN": 1,
        "ADVENTURE_RUN_ANIM": "Run",
        "FEAT_ADVENTURE_PUSH": 1,
        "adv_push_delay_frames": 4,
        "ADVENTURE_PUSH_ANIM": "state-Push",
        "PLATFORM_JUMP_ANIM": "Rise",
        "PLATFORM_FALL_ANIM": "Drop",
    }
    data["engineFieldValues"] = [{"id": k, "value": v} for k, v in options.items()]
    events = tmp / "plugins/FX/events"
    events.mkdir(parents=True)
    (events / "eventBlink.js").write_text("""
module.exports = {
  id: "EVENT_BLINK",
  compile(input, h) {
    h.actorSetActive(input.actorId);
    h.actorSetAnimationSpeed(3);
    h.actorSetAnimate(true);
    h.actorSetState("Blink", false);
  }
};
""")
    box = {"id": "box", "spriteSheetId": "player", "x": 12, "y": 10}
    base = data["scenes"][0]
    floor = [0] * (20 * 11) + [15] * 20
    data["scenes"] = [
        {
            **base,
            "type": "ADVENTURE",
            "actors": [box],
            "script": [
                on("a", command("BLINK", actorId="box")),
                on(
                    "select",
                    command("ACTOR_SET_ANIMATE", actorId="box", animate=False),
                    command("ACTOR_SET_FRAME", actorId="box", frame={"type": "number", "value": 1}),
                ),
                on("start", switch("platform", 4, 10)),
            ],
        },
        {
            **base,
            "id": "platform",
            "type": "PLATFORM",
            "collisions": floor,
            "script": [
                command("ACTOR_SET_STATE", actorId="player", spriteStateId="state-Push"),
                on("start", switch("field", 4, 10)),
            ],
        },
    ]
    path.write_text(json.dumps(data))
    return path


@pytest.fixture(scope="module")
def cart(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("states")
    out = tmp / "game"
    report = import_project(source(tmp), out, strict=True)
    assert report["warnings"] == []
    assert [r["sprite_parts"] for r in report["scenes"]] == [2, 1]
    assert [r["sprite_tiles"] for r in report["scenes"]] == [6, 4]
    return build(out, tmp / "states.gbc", "STATES", banked=True)


def play(press):
    def stripes(n, *keys):
        state, rgb = press(n, *keys)
        black = np.all(rgb == 0, axis=2)
        return [np.count_nonzero(area) // 8 for area in (black[:, :96], black[:, 96:])], state

    assert stripes(4)[0] == [1, 1]
    assert stripes(12, "right", "b")[0] == [2, 1]
    blocked, pos = stripes(58, "right")
    assert pos[8] == 80 and blocked == [3, 1]
    assert stripes(5)[0] == [1, 1]
    assert stripes(3, "a")[0] == [1, 4]
    assert stripes(14)[0] == [1, 6]
    assert stripes(260)[0] == [1, 6]  # no-loop must survive shared tick wrap
    stripes(4, "select")
    assert stripes(14)[0] == [1, 5]
    stripes(4, "start")
    assert stripes(35)[0] == [3, 0]
    assert stripes(5, "a")[0] == [7, 0]
    assert stripes(11)[0] == [8, 0]
    assert stripes(40)[0] == [3, 0]
    stripes(4, "start")
    assert stripes(35)[0] == [1, 1]


def test_animation_states(cart):
    with pyboy(cart, frames=200) as e:

        def press(n, *keys):
            for key in keys:
                e.button(key, delay=n)
            e.tick(n, True, False)
            return e.memory[DEBUG : DEBUG + 19], e.screen.ndarray[:, :, :3]

        play(press)


@pytest.mark.libretro
def test_animation_states_cores(cart, core_path):
    with Libretro(core_path, cart) as core:
        core.advance(200)

        def press(n, *keys):
            core.advance(n, *keys)
            return core.regions[0xC000][0x100:0x113], core.rgb

        play(press)


def test_unknown_state_is_reported(tmp_path):
    path = source(tmp_path)
    data = json.loads(path.read_text())
    data["engineFieldValues"][1]["value"] = "Missing"
    path.write_text(json.dumps(data))
    with pytest.raises(CompileError, match="ADVENTURE_RUN_ANIM.*Missing"):
        import_project(path, tmp_path / "out", strict=True)
    data["scenes"][0]["script"] = [
        command("ACTOR_SET_STATE", actorId="box", spriteStateId="Absent")
    ]
    path.write_text(json.dumps(data))
    with pytest.raises(CompileError, match="no state 'Absent'"):
        import_project(path, tmp_path / "out")
