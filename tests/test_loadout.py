"""Five projectile definitions with independent lifetime, speed and hit groups."""

import pytest
from conftest import run_controller
from test_engines import command, on, switch
from test_import import embedded
from test_scripts import add, assign

from blood_gbc import CompileError
from blood_gbc.driver import build
from blood_gbc.gbs import import_project
from blood_gbc.gbs.event_js import read_event


def load(index, group, speed):
    return command(
        "LOAD_PROJECTILE_SLOT",
        spriteSheetId="player",
        slot=index,
        speed=speed,
        collisionGroup=group,
        collisionMask=["1"],
        lifeTime=3,
    )


def fire(index):
    return command("LAUNCH_PROJECTILE_SLOT", slot=index, actorId="player", direction="right")


def source(tmp):
    folder = tmp / "plugins/Flight/events"
    folder.mkdir(parents=True)
    (folder / "eventLaunch.js").write_text("""
module.exports = {
  id: "EVENT_LAUNCH",
  compile(i, h) {
    h.actorSetActive("player");
    if (i.load) {
      h.loadProjectile(i.slot, "player", "", 4, 15, true, 3, 0, true, "3", ["1"]);
      h.launchProjectileInSourceActorDirection(i.slot, 0, 0);
    } else {
      const index = h.getProjectileIndex("player", "", 3, 15, true, 3, 0, true, "2", ["1"]);
      if (index < 0) return;
      h.launchProjectileTowardsActor(index, 0, 0, "target");
    }
  }
};
""")
    return embedded(
        tmp,
        scene={
            "actors": [
                {
                    "id": "target",
                    "spriteSheetId": "player",
                    "x": 13,
                    "y": 10,
                    "collisionGroup": "1",
                    "hit2Script": [add("0", 1)],
                    "hit3Script": [add("0", 10)],
                }
            ],
            "script": [
                assign("0", 0),
                load(4, "2", 1),
                on("a", fire(4), load(4, "3", 4)),
                on("b", fire(4)),
                on("up", command("LAUNCH", load=True, slot=0)),
                on("down", command("LAUNCH", load=False)),
                on("select", fire(0)),
                on("start", switch("field", 4, 10)),
            ],
        },
        settings={"startDirection": "right"},
    )


@pytest.fixture(scope="module")
def cart(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("slot-weapon")
    out = tmp / "game"
    info = import_project(source(tmp), out, strict=True)
    # Speed belongs to a definition. Profiles with the same art and hit
    # behavior can share the sprite and collision routines.
    assert info["scenes"][0]["projectiles"] == 2
    return build(out, tmp / "launch.gbc", "LAUNCH", banked=True)


def play(press):
    def fire_key(key, wait=50):
        press(4, key)
        return press(wait)[5]

    assert fire_key("select") == 0  # no definition yet
    assert fire_key("a", 5) == 0
    assert fire_key("b", 24) == 10  # faster replacement reached the target
    assert press(85)[5] == 11  # the first projectile retained its group
    assert fire_key("down") == 12
    assert fire_key("up") == 22
    assert fire_key("select") == 32
    assert fire_key("start") == 0
    assert fire_key("select") == 0  # cleared on scene switch


def test_pyboy_loadout(cart):
    run_controller(cart, play)


@pytest.mark.libretro
def test_libretro_loadout(cart, core_path):
    run_controller(cart, play, core_path)


@pytest.mark.parametrize("event", [load(-1, "2", 1), fire(5), fire(2)])
def test_bad_definition_or_unloaded_slot(tmp_path, event):
    path = embedded(tmp_path, scene={"script": [event]})
    with pytest.raises(CompileError, match="projectile slot"):
        import_project(path, tmp_path / "out", strict=True)


@pytest.mark.parametrize(
    "helper,mode,key,arg",
    [
        ("InDirection", "direction", "direction", "left"),
        ("InAngle", "angle", "angle", 128),
        ("InAngleVariable", "anglevar", "angleVariable", "0"),
        ("InActorDirection", "actor", "otherActorId", "other"),
        ("TowardsActor", "target", "targetActorId", "other"),
    ],
)
def test_plugin_aim_helpers(tmp_path, helper, mode, key, arg):
    path = tmp_path / "eventAim.js"
    path.write_text(f"""
    module.exports = {{ id:"EVENT_AIM", compile(i,h){{
      h.actorSetActive("source");
      h.launchProjectile{helper}(2, 3, 4, i.value);
    }} }};
    """)
    (event,) = read_event(path).expand({"value": arg}, {})
    assert event["command"] == "EVENT_LAUNCH_PROJECTILE_SLOT"
    assert event["args"] == {
        "slot": 2,
        "x": 3,
        "y": 4,
        "actorId": "source",
        "directionType": mode,
        key: arg,
    }
