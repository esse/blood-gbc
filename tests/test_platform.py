"""Optional platform settings, tile shapes and controller state read from Blood."""

import json

import pytest
from conftest import DEBUG, STATUS, TRAP, pyboy
from libretro import Libretro
from test_engines import command, on, switch
from test_import import embedded

from blood_gbc.driver import build
from blood_gbc.gbs import import_project


def store(key):
    return command("ENGINE_FIELD_STORE", engineFieldKey="plat_" + key, value="0")


def active(key, value):
    return command("ENGINE_FIELD_SET", engineFieldKey="plat_" + key + "_active", value=value)


def move(x, y):
    return command("ACTOR_SET_POSITION", actorId="player", x=x, y=y)


def project(tmp_path):
    p = embedded(
        tmp_path, width=32, settings={"startX": 8, "startY": 14, "startDirection": "right"}
    )
    data = json.loads(p.read_text())
    fields = {
        "FEAT_PLATFORM_FLOAT": 1,
        "FEAT_PLATFORM_WALL_JUMP": 1,
        "FEAT_PLATFORM_DOUBLE_JUMP": 1,
        "FEAT_PLATFORM_LADDERS_JUMP": 1,
        "INPUT_PLATFORM_FLOAT": "FLOAT_INPUT_HOLD_UP",
        "INPUT_PLATFORM_DROP_THROUGH": "DROP_THRU_INPUT_DOWN_TAP",
        "plat_float_vel": 1024,
        "plat_wall_slide": 1,
        "plat_wall_slide_vel": 2048,
        "plat_wall_kick": 4096,
        "plat_walk_vel": 4096,
        "plat_walk_acc": 512,
        "plat_dec": 512,
        "plat_air_dec": 512,
        "plat_jump_reduction": 4096,
        "plat_extra_jumps": 2,
    }
    data["engineFieldValues"] = [{"id": k, "value": v} for k, v in fields.items()]
    base = data["scenes"][0]
    floor = [0] * (32 * 15) + [15] * (32 * 3)
    wall = floor.copy()
    for y in range(1, 15):
        wall[y * 32 + 10] = 15
    ledge = floor.copy()
    ledge[11 * 32 : 12 * 32] = [1] * 32
    for y in range(6, 15):
        ledge[y * 32 + 18] |= 16
    ramps = floor.copy()
    ramps[14 * 32 + 10 : 14 * 32 + 18] = [0x42, 0x6A, 15, 15, 15, 15, 0x76, 0x52]
    ramps[14 * 32 + 22 : 14 * 32 + 26] = [0x2A, 15, 15, 0x36]

    def room(name, tiles, *events):
        return {**base, "type": "PLATFORM", "id": name, "collisions": tiles, "script": list(events)}

    data["scenes"] = [
        room(
            "wall",
            wall,
            on("b", store("jump_type")),
            on("start", store("wall_jump_counter")),
            on("down", store("wall_col")),
            on("select", switch("float", 4, 14)),
        ),
        room(
            "float",
            floor,
            on("start", move(4, 2)),
            on("b", store("jump_type")),
            on("down", active("float", 0)),
            on("left", active("float", None)),
            on("select", switch("ledge", 4, 10)),
        ),
        room(
            "ledge",
            ledge,
            on("start", move(17, 14)),
            on("b", store("jump_type")),
            on("select", switch("hill", 5, 14)),
        ),
        room(
            "hill",
            ramps,
            on("b", store("extra_jumps_counter")),
            on("select", switch("wall", 8, 14)),
        ),
    ]
    p.write_text(json.dumps(data))
    return p


@pytest.fixture(scope="module")
def cart(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("platform")
    import_project(project(tmp), tmp / "game", strict=True)
    return build(tmp / "game", tmp / "air.gbc", "AIR", banked=True)


def play(press):
    def next_room(index):
        press(5, "select")
        state = press(42)
        assert state[0] == index and state[17] == 1, state

    press(4, "right")
    assert press(6, "right", "down")[5] == 1
    press(9, "right", "a")
    assert press(3, "right", "b")[5] == 1
    kick = press(6, "right", "a")
    assert kick[8] < 60 and kick[10] < 76 and kick[3] == 1, kick
    assert press(3, "b")[5] == 3
    assert press(3, "start")[5] == 0
    assert press(90)[17] == 1
    assert press(3, "start")[5] == 1
    next_room(1)
    for floating in (True, False, True):
        press(5, "start", "up")
        state = press(35, "up", "b")
        if floating:
            assert 21 <= state[10] <= 29 and state[5] == 4, state
        else:
            assert state[10] == 112 and state[17] == 1, state
        press(3, "down" if floating else "left")
    next_room(2)
    assert press(5)[10] == 80
    press(4, "down")
    assert press(35)[10] == 112
    press(5, "start")
    climb = press(16, "up")
    assert climb[18] == 1 and climb[10] < 105, climb
    press(4, "a")
    leap = press(3, "b")
    assert leap[18] == 0 and leap[5] == 1 and leap[10] < climb[10] - 12, leap
    next_room(3)
    # Both halves of a shallow slope, then a single steep tile.
    heights = []
    for _ in range(23):
        s = press(8, "right")
        heights.append((s[8], s[10]))
    assert heights[-1][0] >= 205, heights
    assert sum(104 <= y < 112 for _, y in heights) >= 8, heights
    assert press(220, "left")[8] < 20
    assert press(3, "b")[5] == 2
    press(6, "a")
    press(6)
    press(4, "a")
    assert press(3, "b")[5] == 1
    press(4, "a")
    assert press(3, "b")[5] == 0
    assert press(100)[17] == 1


def test_platform(cart):
    with pyboy(cart, frames=220) as e:

        def press(n, *keys):
            for key in keys:
                e.button(key, delay=n)
            e.tick(n, False, False)
            assert e.memory[STATUS : TRAP + 1] == [1, 0]
            return e.memory[DEBUG : DEBUG + 19]

        play(press)


@pytest.mark.libretro
def test_platform_cores(cart, core_path):
    with Libretro(core_path, cart) as other:
        other.advance(220)
        ram = other.regions[0xC000]

        def press(n, *keys):
            other.advance(n, *keys)
            assert ram[0xA0:0xA2] == [1, 0]
            return ram[0x100:0x113]

        play(press)
