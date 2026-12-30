"""Check tile hit scripts when the scrolling camera pushes a stationary ship."""

import json

import pytest
from conftest import DEBUG, STATUS, TRAP, pyboy
from libretro import Libretro
from test_engines import command, on, switch
from test_import import embedded

from blood_gbc import CompileError
from blood_gbc.driver import build
from blood_gbc.gbs import import_project

# Spawn, directional wall, expected position when stopped and final camera.
FLIGHTS = [
    ("right", 4, 9, 7, 9, 4, (40, 72), (96, 0)),
    ("left", 24, 9, 22, 9, 8, (184, 72), (0, 0)),
    ("down", 9, 4, 10, 6, 1, (72, 40), (0, 96)),
    ("up", 9, 24, 9, 22, 2, (72, 184), (0, 0)),
]


def make_project(tmp_path, group="COLLISION_GROUP_2"):
    project = embedded(
        tmp_path, width=32, height=30, settings={"startY": 9, "startDirection": "right"}
    )
    data = json.loads(project.read_text())
    base = data["scenes"][0]
    rooms = data["scenes"] = []
    for i, (direction, _, _, x, y, tile, *_) in enumerate(FLIGHTS):
        cells = [0] * (32 * 30)
        cells[32 * y + x] = tile
        dest, px, py, *_ = FLIGHTS[(i + 1) % len(FLIGHTS)]
        rooms.append(
            {
                **base,
                "type": "SHMUP",
                "id": direction,
                "collisions": cells,
                "script": [
                    command("SET_VALUE", variable="0", value=0),
                    command("ENGINE_FIELD_SET", engineFieldKey="shooter_scroll_speed", value=0),
                    on("a", command("ENGINE_FIELD_SET", engineFieldKey="shooter_scroll_speed")),
                    on("select", switch(dest, px, py, dest)),
                ],
                "playerHit1Script": [command("SET_VALUE", variable="0", value=90)],
                "playerHit2Script": [command("INC_VALUE", variable="0")],
            }
        )
    data["engineFieldValues"] = [
        {"id": "SHOOTER_WALL_COLLISION_GROUP", "value": group},
        {"id": "shooter_scroll_speed", "value": 16},
    ]
    project.write_text(json.dumps(data))
    return project


@pytest.fixture(scope="module")
def cart(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("scroll")
    import_project(make_project(tmp), tmp / "game", strict=True)
    return build(tmp / "game", tmp / "walls.gbc", "WALLS", banked=True)


def play(press):
    for i, (direction, x, y, _, _, _, stop, end) in enumerate(FLIGHTS):
        start = press(12)
        assert start[:3] == [i, x, y] and start[5] == 0, (direction, start)
        press(4, "a")
        contact = press(20)
        assert contact[5] == 1, (direction, contact)
        assert tuple(contact[8:12:2]) == stop, (direction, contact)
        finish = press(120)
        assert tuple(finish[12:16:2]) == end, (direction, finish)
        assert 1 <= finish[5] <= 4
        # The edge of the game map itself must not count as a wall.
        press(90, direction)
        assert press(40, direction)[5] == finish[5]
        press(5, "select")
        press(28)


def test_scrolling_wall_hits(cart):
    with pyboy(cart, frames=220) as e:

        def press(n, *keys):
            for key in keys:
                e.button(key, delay=n)
            e.tick(n, False, False)
            assert e.memory[STATUS : TRAP + 1] == [1, 0]
            return e.memory[DEBUG : DEBUG + 19]

        play(press)


@pytest.mark.libretro
def test_scrolling_wall_cores(cart, core_path):
    with Libretro(core_path, cart) as other:
        other.advance(220)
        ram = other.regions[0xC000]

        def press(n, *keys):
            other.advance(n, *keys)
            assert ram[0xA0:0xA2] == [1, 0]
            return ram[0x100:0x113]

        play(press)


def test_validate_wall_group(tmp_path):
    with pytest.raises(CompileError, match="SHOOTER_WALL_COLLISION_GROUP"):
        import_project(make_project(tmp_path, "UNKNOWN"), tmp_path / "game", strict=True)
