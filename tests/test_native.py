"""C, ASxxxx, the cartridge bridge and independent SM83 cores."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
from conftest import DEBUG, STATUS, TRAP, pyboy
from libretro import Libretro
from pyboy import PyBoy

from blood_gbc import CompileError
from blood_gbc.cli import main
from blood_gbc.driver import build, new_project, tool
from blood_gbc.native.compiler import compile_engine, generate, parse_hex, read_tree
from blood_gbc.native.image import Image

try:
    tool("sdcc")
    tool("sdasgb")
except CompileError:
    have_sdcc = False
else:
    have_sdcc = True
needs_sdcc = pytest.mark.skipif(not have_sdcc, reason="install SDCC or run make setup-native")

C_SOURCE = """#pragma bank 255
#include "plugin.h"
int16_t timer = 0x0052;
uint8_t visits;
void bump(void);
void blood_dispatch(void) BANKED {
    static int16_t local = 123;
    bump();
    script_memory[1] = ++timer + blood_state[1] * visits;
    blood_state[0] += blood_entry;
    script_memory[2] = local++;
    script_memory[0] = blood_state_len + blood_variable_count;
}
"""
ASSEMBLY = """    .area _CODE_255
    .globl _bump,_visits
_bump::
    ld hl, #_visits
    inc (hl)
    ret
"""
PROGRAM = """namespace game
pub fn main() {
    provide { gbc.Console } {
        let state: [i16; 20] = [0; 20]
        let vars: [i16; 6] = [0; 6]
        state[1] = 23
        game.engine_code.invoke(3, mut state, mut vars)
        gbc.Console.write(0, vars[1].to_u8())
        game.engine_code.invoke(5, mut state, mut vars)
        gbc.Console.write(1, vars[1].to_u8())
        gbc.Console.write(2, vars[0].to_u8())
        gbc.Console.write(3, state[0].to_u8())
        gbc.Console.write(4, vars[2].to_u8())
    }
}
"""


def native_source(p):
    new_project(p)
    (p / "main.blood").write_text(PROGRAM)
    native = p / "native"
    (native / "src").mkdir(parents=True)
    (native / "include").mkdir()
    (native / "src/event.c").write_text(C_SOURCE)
    (native / "src/bump.s").write_text(ASSEMBLY)
    (native / "include/plugin.h").write_text('#include "blood.h"\n')
    (native / "interface.json").write_text(json.dumps({"state_words": 2, "variable_words": 2}))


@pytest.fixture(scope="module", params=[False, True], ids=["plain", "mbc5"])
def native_cart(request, tmp_path_factory):
    p = tmp_path_factory.mktemp("native") / "game"
    native_source(p)
    report = generate(p)
    assert report["data_bytes"] == 5 and report["initialized_bytes"] == 2
    assert (
        report["startup"]
        and report["symbols"]["timer"] == 0xC313
        and report["symbols"]["visits"] == 0xC310
    )
    return build(p, p.with_suffix(".gbc"), "SM83 BRIDGE", banked=request.param)


@needs_sdcc
def test_native_bridge(native_cart):
    with pyboy(native_cart) as e:
        assert e.memory[STATUS : TRAP + 1] == [2, 0]
        assert e.memory[DEBUG : DEBUG + 5] == [106, 130, 26, 8, 124]
        assert e.memory[0xC310:0xC315] == [2, 125, 0, 84, 0]


@needs_sdcc
@pytest.mark.libretro
def test_native_bridge_on_independent_core(native_cart, core_path):
    with Libretro(core_path, native_cart) as core:
        core.advance(200)
        ram = core.regions[0xC000]
        assert ram[0xA0:0xA2] == [2, 0]
        assert ram[0x100:0x105] == [106, 130, 26, 8, 124]


@needs_sdcc
def test_refresh_and_check(tmp_path, capsys):
    p = tmp_path / "game"
    native_source(p)
    assert main(["native", str(p)]) == 0
    assert main(["native", str(p), "--check"]) == 0
    before = (p / "engine_code.blood").read_bytes()
    (p / "native/src/event.c").write_text(C_SOURCE.replace("0x0052", "0x0055"))
    assert main(["native", str(p), "--check"]) == 1
    assert "stale" in capsys.readouterr().err
    (p / "native/src/event.c").write_text("this is not valid C;")
    assert main(["native", str(p)]) == 1
    assert "sdcc failed" in capsys.readouterr().err
    assert (p / "engine_code.blood").read_bytes() == before
    (p / "native/src/event.c").write_text(C_SOURCE)
    (p / "engine_code.blood").write_text("handwritten")
    with pytest.raises(CompileError, match="overwrite"):
        generate(p)


@needs_sdcc
def test_missing_dispatch_and_excess_ram():
    with pytest.raises(CompileError, match="blood_dispatch"):
        compile_engine({"src/plugin.c": "void plugin(void) {}"})
    with pytest.raises(CompileError, match="WRAM"):
        compile_engine({"src/plugin.c": "char too_large[8000]; void blood_dispatch(void) {}"})


@pytest.mark.parametrize(
    "data",
    [
        ":01400000C9F5\n:00000001FF",
        ":01400000C9F6",
        ":01400000C9F6\n:01400000C9F6\n:00000001FF",
        ":01800000C9B6\n:00000001FF",
        ":00000001FF\n:01400000C9F6",
        ":020000040001F9\n:00000001FF",
    ],
)
def test_bad_engine_hex(data):
    with pytest.raises(CompileError, match="native"):
        parse_hex(data)


def test_checked_image():
    image = Image(parse_hex(":01400000C9F6\n:00000001FF"), 0, 16, 1, 1)
    assert Image.decode(image.literal()[2:-1].encode()) == image
    for changes in (
        {"ram": 15},
        {"entry": 1},
        {"fields": 0},
        {"variables": 0},
        {"count": 1},
        {"dst": 16},
        {"code": bytes(16385)},
    ):
        with pytest.raises(CompileError, match="native"):
            replace(image, **changes)
    for data in (b"@@@@", b"", b"YQ=="):
        with pytest.raises(CompileError, match="native"):
            Image.decode(data)


def test_native_source_boundaries(tmp_path):
    (tmp_path / "indirect.c").symlink_to(tmp_path / "other")
    with pytest.raises(CompileError, match="symlink"):
        read_tree(tmp_path)
    with pytest.raises(CompileError, match="path"):
        compile_engine({"src/../../bad.c": ""})


@pytest.mark.parametrize(
    ("image", "trap"),
    [
        (Image(b"\xc9", 0, 16, 21, 1), 6),
        (Image(b"\xc9", 0, 16, 1, 7), 6),
        (Image(bytes.fromhex("21 10 c3 34 c9"), 0, 16, 1, 1), 10),
    ],
)
def test_native_guards(tmp_path, image, trap):
    p = tmp_path / "game"
    new_project(p)
    (p / "main.blood").write_text(
        PROGRAM.replace("game.engine_code.invoke(", f"gbc.Console.native_call({image.literal()}, ")
    )
    path = build(p, p.with_suffix(".gbc"), "GUARDS")
    e = PyBoy(str(path), window="null", sound_emulated=False, log_level="ERROR")
    try:
        e.set_emulation_speed(0)
        e.tick(190, False, False)
        assert e.memory[STATUS : TRAP + 1] == [255, trap]
    finally:
        e.stop(save=False)
