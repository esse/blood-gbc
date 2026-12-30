"""Group masks, hit callbacks, angles, lifetime and reuse in compiled cartridges."""

import json

import pytest
from conftest import DEBUG, STATUS, TRAP, pyboy
from libretro import Libretro
from test_engines import command, on
from test_import import embedded

from blood_gbc import CompileError
from blood_gbc.driver import build
from blood_gbc.gbs import import_project


def shot(**args):
    return command(
        "LAUNCH_PROJECTILE",
        spriteSheetId="player",
        **{"actorId": "player", "speed": 2, "lifeTime": 2, **args},
    )


def source(tmp_path):
    inc = command("INC_VALUE", variable="0")
    add = command("VARIABLE_MATH", vectorX="0", operation="add", value=10)
    scene = {
        "type": "SHMUP",
        "script": [
            command("SET_VALUE", variable="0", value=0),
            command("SET_VALUE", variable="1", value=64),
            on("a", shot(directionType="actor", otherActorId="player", initialOffset=4)),
            on(
                "b",
                shot(
                    actorId="target",
                    directionType="target",
                    targetActorId="player",
                    collisionGroup="2",
                    collisionMask=["player"],
                ),
            ),
            on("select", shot(directionType="anglevar", angleVariable="1", destroyOnHit=False)),
            on("start", shot(directionType="angle", angle=0, lifeTime=0.25)),
            on("up", shot(direction="right", lifeTime=0.1)),
            on("down", *[shot(direction="right") for _ in range(5)]),
        ],
        "actors": [
            {
                "id": "target",
                "spriteSheetId": "player",
                "x": 13,
                "y": 10,
                "collisionGroup": "1",
                "hit3Script": [inc],
                "hit2Script": [command("SET_VALUE", variable="0", value=99)],
            },
            {
                "id": "decoy",
                "spriteSheetId": "player",
                "x": 8,
                "y": 10,
                "collisionGroup": "2",
                "hit3Script": [command("SET_VALUE", variable="0", value=90)],
                "script": [inc],
            },
        ],
        "playerHit2Script": [add],
    }
    return embedded(
        tmp_path, scene=scene, settings={"startX": 2, "startY": 10, "startDirection": "right"}
    )


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("shots")
    path = source(tmp_path)
    dest = tmp_path / "port"
    report = import_project(path, dest, strict=True)
    assert report["scenes"][0]["projectiles"] == 3
    assert (dest / "projectiles.blood").is_file()
    return build(dest, tmp_path / "shoot.gbc", "FIRE", banked=True)


def play(press, score):
    assert score() == 0
    press("a", 5, 130)
    assert score() == 1
    press("b", 5, 130)
    assert score() == 11
    press("select", 5, 155)
    assert score() == 12
    press("up", 5, 110)
    assert score() == 12
    press("down", 5, 220)
    assert score() == 16
    press("a", 5, 120)
    assert score() == 17
    # Grouped actors are contact triggers. Stay in the hit box without
    # repeatedly applying the actor or player script.
    press("right", 24, 45)
    assert score() == 28
    press("left", 60, 20)
    press("right", 32, 50)
    assert score() == 39


def test_projectile_oam_and_hits(demo):
    with pyboy(demo, frames=220) as e:

        def press(name, n, wait):
            e.button(name, delay=n)
            e.tick(n + wait, True, False)
            assert e.memory[STATUS : TRAP + 1] == [1, 0]

        def sprites():
            return [tuple(e.memory[i : i + 2]) for i in range(0xFE00, 0xFEA0, 4) if e.memory[i]]

        orig = sprites()
        press("start", 3, 4)
        after = sprites()
        assert len(after) > len(orig)
        assert after[len(orig)][0] < orig[0][0]
        press("start", 3, 45)
        assert sprites() == orig
        play(press, lambda: e.memory[DEBUG + 5])


@pytest.mark.libretro
def test_projectile_cores(demo, core_path):
    with Libretro(core_path, demo) as other:
        other.advance(210)
        ram = other.regions[0xC000]

        def press(name, n, wait):
            other.advance(n, name)
            other.advance(wait)
            assert ram[0xA0:0xA2] == [1, 0]

        play(press, lambda: ram[0x105])


@pytest.mark.parametrize(
    "args",
    [
        {"speed": 9},
        {"lifeTime": -1},
        {"collisionMask": ["5"]},
        {"directionType": "angle", "angle": 300},
        {"spriteStateId": "missing"},
    ],
)
def test_bad_projectile_settings(tmp_path, args):
    project = source(tmp_path)
    obj = json.loads(project.read_text())
    obj["scenes"][0]["script"] = [shot(**args)]
    project.write_text(json.dumps(obj))
    with pytest.raises(CompileError):
        import_project(project, tmp_path / "port", strict=True)
    assert not (tmp_path / "port").exists()
