"""Dash inputs, cooldowns and collision masks on the target machine."""

import json

import pytest
from conftest import run_controller
from test_engines import command, on, switch
from test_import import embedded

from blood_gbc import CompileError
from blood_gbc.driver import build
from blood_gbc.gbs import import_project


def source(tmp_path, **options):
    path = embedded(
        tmp_path, width=48, settings={"startX": 4, "startY": 12, "startDirection": "right"}
    )
    data = json.loads(path.read_text())
    fields = {
        "FEAT_ADVENTURE_DASH": 1,
        "adv_dash_dist": 512,
        "adv_dash_frames": 4,
        "adv_dash_ready_frames": 24,
        "FEAT_PLATFORM_DASH": 1,
        "INPUT_PLATFORM_DASH": "DASH_INPUT_B",
        "plat_dash_dist": 768,
        "plat_dash_frames": 3,
        "plat_dash_ready_frames": 15,
        "plat_dash_mask": 255 - 16,
        "plat_dash_from": 1,
        **options,
    }
    data["engineFieldValues"] = [{"id": k, "value": v} for k, v in fields.items()]
    base = data["scenes"][0]
    cells = [0] * (48 * 18)
    cells[48 * 13 : 48 * 14] = [15] * 48
    for y in range(7, 13):
        for x in (13, 17):
            cells[y * 48 + x] = 15
    inc = command("INC_VALUE", variable="0")

    def gate(idx, x):
        return {
            "id": idx,
            "x": x,
            "y": 1,
            "width": 1,
            "height": 12,
            "script": [inc],
            "leaveScript": [inc],
        }

    def toggle(value):
        return command("ENGINE_FIELD_SET", engineFieldKey="adv_dash_active", value=value)

    data["scenes"] = [
        {
            **base,
            "type": "ADVENTURE",
            "collisions": cells,
            "triggers": [gate("first", 7)],
            "script": [
                on("select", switch("platform", 7, 12)),
                on("a", toggle(0)),
                on("b", toggle(None)),
            ],
        },
        {
            **base,
            "id": "platform",
            "type": "PLATFORM",
            "collisions": cells,
            "triggers": [gate("second", 10)],
            "script": [
                on("select", switch("field", 4, 12)),
                on("start", command("ACTOR_SET_POSITION", actorId="player", x=5, y=12)),
                on("up", command("ACTOR_SET_POSITION", actorId="player", x=9, y=12)),
            ],
        },
    ]
    path.write_text(json.dumps(data))
    return path


@pytest.fixture(scope="module")
def cart(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("dash")
    import_project(source(tmp), tmp / "game", strict=True)
    return build(tmp / "game", tmp / "dash.gbc", "DASH", banked=True)


def play(press):
    def tap(key):
        press(2, key)
        press(3)
        press(2, key)
        return press(7)

    assert tap("right")[5] == 2
    assert 63 <= press(2)[8] <= 68
    assert tap("right")[8] < 75  # cooling down
    press(25)
    assert tap("right")[8] == 88  # first solid column
    press(26)
    press(4, "a")
    assert tap("left")[8] >= 82  # disabled
    press(4, "b")
    assert 47 < tap("left")[8] < 56
    press(28)
    assert 61 < tap("up")[10] < 66
    press(4, "select")
    assert press(33)[:3] == [1, 7, 12]
    # The rightward dash would finish inside the first wall.
    press(4, "b")
    assert press(28)[8] == 56
    press(4, "start")
    assert press(20)[5:9:3] == [3, 40]  # entering the first gate on the way back also counted
    press(5, "b")
    after = press(25)
    assert after[8] == 88 and after[5] == 5, after
    press(5, "b")
    after = press(25)
    assert after[8] == 88, after  # second wall blocks landing too
    # Start two tiles further left, dash through the wall and land in the gap.
    press(5, "up")
    assert press(20)[8] == 72
    press(5, "b")
    assert press(25)[8] == 120
    press(4, "a")
    before = press(3)
    press(4, "b")
    after = press(4)
    assert after[8] == before[8] and after[17] == 0


def test_dash(cart):
    run_controller(cart, play)


@pytest.mark.libretro
def test_dash_cores(cart, core_path):
    run_controller(cart, play, core_path)


@pytest.mark.parametrize(
    "key,value",
    [("adv_dash_frames", 0), ("plat_dash_dist", 5121), ("INPUT_ADVENTURE_DASH", "INVALID")],
)
def test_bad_options(tmp_path, key, value):
    with pytest.raises(CompileError, match=key):
        import_project(source(tmp_path, **{key: value}), tmp_path / "game", strict=True)
