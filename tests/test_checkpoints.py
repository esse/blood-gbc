"""Battery interop, saved event continuations and interrupted updates."""

import binascii
import json

import pytest
from conftest import run_controller
from test_engines import command, on, switch
from test_import import embedded
from test_javascript import event

from blood_gbc import CompileError
from blood_gbc.driver import build
from blood_gbc.gbs import import_project

EMPTY = bytes([0xAB]) * 32768


def value(n):
    return command("SET_VALUE", variable="0", value=n)


def project(tmp):
    folder = tmp / "plugins/Keep/events"
    event(
        folder,
        """
        switch(input.action) {
          case "save":
            h.dataSave(0, () => h.variableAdd("0",3), () => h.variableAdd("0",40));
            h.variableInc("0");
            break;
          case "boot":
            h.ifDataSaved(0, () => h.dataPeek(0, "0", "0"), () => h.variableSetToValue("0",10));
            break;
          case "load": h.dataLoad(0); break;
          case "clear": h.dataClear(0); break;
        }
    """,
    )
    sub = {"type": "variable", "value": "5", "index": {"type": "number", "value": 2}}
    script = [
        value(77),
        command("SCORE", action="boot"),
        command("ARRAY_SET", array="5", values=[5, 23, -123]),
        on(
            "a",
            {
                **command("IF_TRUE", variable="0"),
                "children": {
                    "true": [command("SCORE", action="save"), command("INC_VALUE", variable="0")],
                    "false": [value(83)],
                },
            },
            command("INC_VALUE", variable="0"),
        ),
        on("b", command("PEEK_DATA", saveSlot=0, variableSource=sub, variableDest="0")),
        on("select", switch("port", 6, 4)),
        on("start", command("LOAD_DATA", saveSlot=0)),
        on("up", command("SCORE", action="clear")),
        on("down", command("SET_VALUE", variable="0", value=sub)),
        on(
            "left",
            {
                **command("RATE_LIMIT", variable="4", units="frames", frames=90),
                "children": {
                    "true": [command("VARIABLE_MATH_EVALUATE", variable="0", expression="rnd(251)")]
                },
            },
        ),
    ]
    source = embedded(tmp, scene={"script": script})
    data = json.loads(source.read_text())
    data["variables"] = [{"id": "5", "type": "array", "length": 4}]
    data["scenes"].append(
        {
            **data["scenes"][0],
            "id": "port",
            "script": [
                value(28),
                command("ARRAY_SET", array="5", values=[0, 0, 1]),
                on("start", command("SCORE", action="load")),
                on("b", command("CLEAR_DATA", saveSlot=2)),
                on(
                    "a",
                    {
                        **command("SAVE_DATA", saveSlot=2),
                        "children": {"true": [value(44)], "load": [value(66)]},
                    },
                ),
                on(
                    "select",
                    {
                        **command("IF_SAVED_DATA", saveSlot=2),
                        "children": {
                            "true": [command("LOAD_DATA", saveSlot=2)],
                            "false": [value(77)],
                        },
                    },
                ),
            ],
        }
    )
    source.write_text(json.dumps(data))
    return source


@pytest.fixture(scope="module")
def cart(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("checkpoint")
    port = tmp / "game"
    report = import_project(project(tmp), port, strict=True, javascript=True)
    layout = report["saves"]
    assert layout["slots"] == 3 and layout["handlers"] == 2
    assert 20 < layout["record_bytes"] < 4096
    return build(port, tmp / "checkpoints.gbc", "CHECKPOINTS", banked=True)


def play(cart, save, steps, core=None):
    return run_controller(cart, steps, core, save=save)


def first_save(press):
    assert press(1)[5] == 10
    press(21, "right")
    x = press(10)[1]
    assert x > 4
    press(10, "a")
    assert press(45)[5] == 16
    press(8, "b")
    assert press(30)[5] == 133
    press(8, "select")
    port = press(60)
    assert port[0] == 1 and port[5] == 28
    press(8, "start")
    restored = press(80)
    assert restored[0] == 0 and restored[1] == x and restored[5] == 53
    press(8, "down")
    assert press(8)[5] == 133


@pytest.fixture(scope="module")
def saved(cart):
    data = play(cart, EMPTY, first_save)
    assert data[0] == 0xBC and data[4096:] == EMPTY[4096:]
    size = int.from_bytes(data[10:12], "little")
    assert binascii.crc_hqx(data[3:size], 65535) == int.from_bytes(data[1:3], "little")
    return data


def next_save(press):
    assert press(1)[5] == 10
    press(8, "start")
    assert press(80)[5] == 53
    press(8, "a")
    assert press(45)[5] == 59


def cold_load(cart, data, expected, core=None):
    def steps(press):
        assert press(1)[5] == expected
        press(8, "start")
        assert press(75)[5] == expected + 43

    assert play(cart, data, steps, core) == data


def test_save_across_cold_boots(cart, saved):
    second = play(cart, saved, next_save)
    assert second[:4096] == saved[:4096] and second[4096] == 0xBC
    cold_load(cart, second, 53)
    for position in (4096, 4097, 4104, 4111):
        damaged = bytearray(second)
        damaged[position] ^= 1
        cold_load(cart, bytes(damaged), 10)

    def clear(press):
        assert press(1)[5] == 53
        press(12, "up")
        press(12)
        press(12, "b")
        assert press(30)[5] == 0
        press(8, "start")
        assert press(40)[5] == 0

    erased = play(cart, second, clear)
    assert erased[0] == erased[4096] == 0
    assert erased[8192:] == EMPTY[8192:]


def test_sequence_wrap_and_stale_layout(cart, saved):
    last = bytearray(saved)
    last[8:10] = b"\xff\xff"
    size = int.from_bytes(last[10:12], "little")
    last[1:3] = binascii.crc_hqx(last[3:size], 65535).to_bytes(2, "little")
    wrapped = play(cart, bytes(last), next_save)
    assert wrapped[4104:4106] == b"\0\0"
    cold_load(cart, wrapped, 53)
    # A previous build can have a valid checksum and different variable order.
    stale = bytearray(wrapped)
    stale[4100] ^= 1
    stale[4097:4099] = binascii.crc_hqx(stale[4099 : 4096 + size], 65535).to_bytes(2, "little")
    cold_load(cart, bytes(stale), 10)


def test_reload_preserves_random_sequence_and_rate_limit(cart):
    def store(press):
        press(8, "left")
        assert press(5)[5] == 21
        press(10, "a")
        assert press(36)[5] == 27

    def resume(press):
        press(280)
        press(6, "start")
        assert press(45)[5] == 64
        press(6, "left")
        assert press(10)[5] == 64
        press(110)
        press(6, "left")
        assert press(6)[5] == 11

    saved = play(cart, EMPTY, store)
    assert play(cart, saved, resume) == saved


def test_empty_and_independent_slots(cart):
    def steps(press):
        assert press(1)[5] == 10
        press(8, "b")
        assert press(28)[5] == 0
        press(8, "select")
        assert press(50)[0] == 1
        press(8, "select")
        assert press(26)[5] == 77
        press(8, "a")
        assert press(40)[5] == 44
        press(8, "select")
        assert press(80)[5] == 66
        press(8, "b")
        press(10)
        press(8, "select")
        assert press(30)[5] == 77

    data = play(cart, EMPTY, steps)
    assert data[:16384] == EMPTY[:16384] and data[24576:] == EMPTY[24576:]


@pytest.mark.libretro
def test_checkpoint_interop(cart, saved, core_path):
    cold_load(cart, saved, 10, core_path)
    second = play(cart, saved, next_save, core_path)
    cold_load(cart, second, 53)


def test_save_requires_cartridge_ram(tmp_path):
    src = embedded(tmp_path, scene={"script": [command("SAVE_DATA")]})
    dest = tmp_path / "game"
    import_project(src, dest, strict=True)
    with pytest.raises(CompileError, match="requires --mbc5"):
        build(dest, tmp_path / "flat.gbc", "NO SAVE")


def test_bad_slot(tmp_path):
    src = embedded(tmp_path, scene={"script": [command("CLEAR_DATA", saveSlot=3)]})
    with pytest.raises(CompileError, match="save slot"):
        import_project(src, tmp_path / "game")
