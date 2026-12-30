"""Saved and scripted GB Studio bounds, including one-pixel and empty boxes."""

import json

import pytest
from conftest import run_controller
from test_actors import position
from test_engines import command, on, switch
from test_import import embedded
from test_plugins import write

from blood_gbc import CompileError
from blood_gbc.driver import build
from blood_gbc.gbs import import_project


def box(actor, x, y, w, h):
    return command("ACTOR_SET_COLLISION_BOX", actorId=actor, x=x, y=y, width=w, height=h)


def sheet(key, x, y, width, height):
    return {
        "id": key,
        "filename": "actor.png",
        "boundsX": x,
        "boundsY": y,
        "boundsWidth": width,
        "boundsHeight": height,
    }


def move(actor, x):
    return command(
        "ACTOR_MOVE_TO", actorId=actor, x=x, y=80, units="pixels", collideWith=["actors"]
    )


@pytest.fixture(scope="module")
def cart(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("hitboxes")
    path = embedded(tmp, settings={"startDirection": "right", "startMoveSpeed": 8})
    data = json.loads(path.read_text())
    scene = data["scenes"][0]
    data["spriteSheets"] = [
        sheet("player", 4, 0, 8, 8),
        sheet("post", 5, 0, 1, 8),
        sheet("thin", 0, -1, 4, 1),
        {"id": "plain", "filename": "actor.png"},
    ]
    write(
        tmp / "plugins/Shapes/events/eventGrow.js",
        """
        module.exports = {id:"EVENT_GROW", compile(input, h) {
            h.actorSetBoundToScriptValues("player", 4, -8, 8, input.height);
        }};
        """,
    )
    inc = command("INC_VALUE", variable="0")
    zero = command("SET_VALUE", variable="0", value=0)

    def room(name, mode, target, *events, **kw):
        return {
            **scene,
            "id": name,
            "type": mode,
            **kw,
            "script": [zero, *events, on("start", switch(target, 4, 10))],
        }

    def post(key, x):
        return {"id": key, "spriteSheetId": "post", "x": x, "y": 10, "moveSpeed": 8}

    tiles = [0] * 360
    tiles[9 * 20 + 10] = 15
    floor = [0] * 300 + [1] * 20 + [0] * 40
    fire = command(
        "LAUNCH_PROJECTILE",
        spriteSheetId="thin",
        actorId="player",
        speed=2,
        direction="right",
        lifeTime=1,
        collisionMask=["1"],
        collisionGroup="3",
        destroyOnHit=True,
    )
    data["scenes"] = [
        room(
            "field",
            "TOPDOWN",
            "walk",
            on("b", box("sign", 0, 0, 0, 8)),
            actors=[{**post("sign", 8), "script": [inc]}],
        ),
        room(
            "walk",
            "ADVENTURE",
            "move",
            on(
                "a",
                command("SET_VALUE", variable="2", value=16),
                command("GROW", height={"type": "variable", "value": "2"}),
            ),
            on("b", box("pole", 0, 0, 0, 8)),
            on("select", box("player", 4, 0, 8, 8)),
            actors=[post("pole", 9)],
            collisions=tiles,
        ),
        room(
            "move",
            "TOPDOWN",
            "floor",
            on("a", move("player", 110), position("player")),
            on("b", move("gate", 8), position("gate")),
            on("select", command("ACTOR_SET_POSITION", actorId="player", x=4, y=10)),
            actors=[post("gate", 9)],
        ),
        room(
            "floor",
            "PLATFORM",
            "fire",
            box("player", 2, -4, 6, 8),
            on("b", box("player", 2, -4, 6, 4)),
            collisions=floor,
        ),
        room(
            "fire",
            "TOPDOWN",
            "touch",
            on("a", fire),
            on("b", box("relay", 5, -1, 1, 1), fire),
            actors=[{**post("relay", 10), "collisionGroup": "1", "hit3Script": [inc]}],
        ),
        room(
            "touch",
            "ADVENTURE",
            "plain",
            on("a", box("player", 4, -1, 8, 9)),
            on("b", box("player", 4, 0, 8, 8)),
            actors=[{**post("meter", 4), "y": 9, "collisionGroup": "1", "script": [inc]}],
        ),
        room("plain", "TOPDOWN", "field", playerSpriteSheetId="plain", collisions=tiles),
    ]
    path.write_text(json.dumps(data))
    game = tmp / "game"
    report = import_project(path, game, strict=True)
    assert [s["custom_collision_boxes"] for s in report["scenes"]] == [True] * 6 + [False]
    return build(game, tmp / "boxes.gbc", "ACTOR BOXES", banked=True)


def play(press):
    def tap(key, duration=38):
        press(4, key)
        return press(duration)

    # At x=56 the right edge is 68. The next tile crosses the post at 69.
    assert press(40, "right")[1] == 7
    press(8)
    assert tap("a")[5] == 1
    tap("b")
    assert press(25, "right")[1] > 9
    press(6)
    assert tap("start", 64)[0] == 1
    assert press(98, "right")[8] == 65  # exact, non-tile-aligned edge
    press(12)
    tap("a")
    tap("b")
    assert press(30, "right")[8] == 68  # top of the player meets the wall
    press(12)
    tap("select")
    assert press(50, "right")[8] > 100
    press(8)
    assert tap("start", 64)[0] == 2
    assert tap("a")[5] == 65  # high-speed scripted travel cannot skip a one-pixel obstacle
    tap("select")
    assert tap("b")[5] == 39  # NPC moving left toward the player
    floor = tap("start", 100)
    assert floor[0] == 3 and floor[10] == 116 and floor[17] == 1
    assert tap("b")[10] == 120
    assert tap("start", 64)[0] == 4
    assert tap("a", 80)[5] == 0  # edges touch without overlap
    assert tap("b", 80)[5] == 1
    assert tap("start", 64)[0] == 5
    assert tap("a")[5] == 1
    assert tap("a")[5] == 1  # contact stays latched
    tap("b")
    assert tap("a")[5] == 2
    assert tap("start", 64)[0] == 6
    assert press(32, "right")[1] > 10  # plain room uses feet again
    press(8)
    assert tap("start", 64)[0] == 0
    assert press(32, "right")[1] == 7  # saved bounds restored on re-entry


def test_hitboxes(cart):
    run_controller(cart, play)


@pytest.mark.libretro
def test_hitboxes_cores(cart, core_path):
    run_controller(cart, play, core_path)


def test_late_trigger_enables_boxes(tmp_path):
    trigger = {
        "id": "shrink",
        "x": 6,
        "y": 10,
        "width": 1,
        "height": 1,
        "script": [box("player", 0, 0, 8, 8)],
    }
    project = embedded(tmp_path, scene={"triggers": [trigger]})
    dest = tmp_path / "out"
    assert import_project(project, dest, strict=True)["scenes"][0]["custom_collision_boxes"]
    assert (dest / "boxes.blood").is_file()
    data = json.loads(project.read_text())
    data["scenes"][0]["triggers"] = []
    project.write_text(json.dumps(data))
    dest = tmp_path / "normal"
    assert not import_project(project, dest, strict=True)["scenes"][0]["custom_collision_boxes"]
    assert not (dest / "boxes.blood").exists() and "Hitbox" not in (dest / "main.blood").read_text()


@pytest.mark.parametrize(
    "prop,value", [("boundsX", 97), ("boundsY", -97), ("boundsWidth", -1), ("boundsHeight", 129)]
)
def test_bad_box_metadata(tmp_path, prop, value):
    path = embedded(tmp_path)
    data = json.loads(path.read_text())
    data["spriteSheets"][0][prop] = value
    path.write_text(json.dumps(data))
    with pytest.raises(CompileError, match="bounds"):
        import_project(path, tmp_path / "bad")


@pytest.fixture(scope="module")
def edges(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("surface")
    path = embedded(tmp, width=32, settings={"startDirection": "right"})
    data = json.loads(path.read_text())
    base = data["scenes"][0]
    data["spriteSheets"].extend(
        [
            sheet("tall", 0, -8, 16, 16),
            sheet("keyhole", 3, 0, 1, 1),
            sheet("boots", 4, 0, 8, 4),
            sheet("climb", 0, -8, 4, 8),
        ]
    )
    ceiling = [0] * (32 * 18)
    ceiling[9 * 32 + 9] = 15
    ceiling[7 * 32 : 8 * 32] = [2] * 32
    floor = [0] * (32 * 15) + [15] * 32 + [0] * 64
    hill = floor.copy()
    hill[14 * 32 + 10 : 14 * 32 + 15] = [0x2A, 15, 15, 15, 0x36]
    ladder = floor.copy()
    for row in range(6, 15):
        ladder[32 * row + 4] = 16
    data["engineFieldValues"] = [
        {"id": "plat_walk_vel", "value": 4096},
        {"id": "plat_walk_acc", "value": 1024},
    ]
    data["scenes"] = [
        {
            **base,
            "type": "ADVENTURE",
            "playerSpriteSheetId": "tall",
            "collisions": ceiling,
            "script": [
                command("SET_VALUE", variable="0", value=0),
                on("b", box("player", 0, 0, 16, 8)),
                on("start", switch("aim", 4, 10)),
            ],
        },
        {
            **base,
            "id": "aim",
            "type": "POINTNCLICK",
            "actors": [
                {
                    "id": "target",
                    "spriteSheetId": "keyhole",
                    "x": 4,
                    "y": 10,
                    "script": [command("INC_VALUE", variable="0")],
                }
            ],
            "script": [
                on(
                    "b", command("ACTOR_SET_POSITION", actorId="player", x=35, y=80, units="pixels")
                ),
                on("start", switch("hill", 5, 14)),
            ],
        },
        {
            **base,
            "id": "hill",
            "type": "PLATFORM",
            "playerSpriteSheetId": "boots",
            "collisions": hill,
            "script": [on("start", switch("ladder", 4, 13))],
        },
        {
            **base,
            "id": "ladder",
            "type": "PLATFORM",
            "playerSpriteSheetId": "climb",
            "collisions": ladder,
        },
    ]
    path.write_text(json.dumps(data))
    game = tmp / "game"
    import_project(path, game, strict=True)
    return build(game, tmp / "edges.gbc", "EDGE TEST", banked=True)


def play_edges(press):
    def tap(key, duration=20):
        press(4, key)
        return press(duration)

    assert press(68, "right")[8] == 56
    press(8)
    assert press(54, "up")[10] == 72  # head below the ceiling
    press(8)
    tap("b")
    assert press(54, "up")[10] == 64  # now the feet are the entire box
    press(8)
    assert tap("start", 64)[0] == 1
    assert tap("a")[5] == 0
    assert tap("b")[8] == 35
    assert tap("a")[5] == 1  # one pixel at (35,80), within the same tile
    hill = tap("start", 72)
    assert hill[0] == 2 and hill[10] == 116
    route = [press(8, "right") for _ in range(21)]
    assert any(91 <= s[8] <= 102 and s[10] == 108 for s in route), [(s[8], s[10]) for s in route]
    assert route[-1][8] > 126 and route[-1][10] == 116
    press(12)
    assert tap("start", 64)[0] == 3
    assert press(12, "up")[18] == 1  # ladder under custom center, not the next tile


def test_surface_edges(edges):
    run_controller(edges, play_edges)


@pytest.mark.libretro
def test_surface_edges_cores(edges, core_path):
    run_controller(edges, play_edges, core_path)
