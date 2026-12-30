"""SDCC controller overlays retain shared WRAM and use the cartridge's real banks."""

import json
from dataclasses import replace

import pytest
from conftest import run_controller
from test_engines import command, on, switch
from test_import import embedded
from test_native import needs_sdcc

from blood_gbc import CompileError
from blood_gbc.driver import build
from blood_gbc.gbs import import_project
from blood_gbc.native.banks import Layout
from blood_gbc.native.compiler import compile_engine, generate
from blood_gbc.native.image import Image

SOURCES = ["src/alpha.c", "src/beta.c"]
GROUPS = [{"sources": [path], "scenes": [i]} for i, path in enumerate(SOURCES)]


@pytest.mark.parametrize(
    "groups,selector",
    [
        ([], 1),
        (["file.c"], 0),
        ([{"sources": [], "scenes": [0]}], 0),
        ([{"sources": ["src/missing.c"], "scenes": [0]}], 0),
        ([{"sources": SOURCES, "scenes": [-1]}], 0),
        ([{"sources": SOURCES, "scenes": [256]}], 0),
        ([{"sources": SOURCES, "scenes": [1, 1]}], 0),
        (GROUPS * 2, 0),
    ],
)
def test_invalid_controller_groups(groups, selector):
    with pytest.raises(CompileError, match="native"):
        Layout.read(groups, selector, SOURCES, 1)


def test_native_bank_directory():
    image = Image(
        b"abcde", 0, 20, 2, 1, common=3, selector=1, routes=bytes([0, 1]), overlays=(b"xy",)
    )
    assert list(image.banks()) == [b"abcde", b"abcxy"]
    raw = image.literal()[2:-1].encode()
    assert Image.decode(raw) == image
    for changes in ({"selector": 2}, {"common": 0}, {"routes": b"\x02"}, {"overlays": (b"",)}):
        with pytest.raises(CompileError, match="native"):
            replace(image, **changes)
    for count in (4, 8, 24):
        with pytest.raises(CompileError, match="native"):
            Image.decode(raw[:-count])


@needs_sdcc
def test_small_groups_pack_and_oversized_groups_fail():
    sources = {
        SOURCES[0]: "void alpha(void) { blood_state[0] = 3; }",
        SOURCES[1]: "void beta(void) { blood_state[0] = 7; }",
        "src/dispatch.c": """void alpha(void);
void beta(void);
void blood_dispatch(void) { if (blood_state[0]) beta(); else alpha(); }
""",
    }
    linked = compile_engine(sources, groups=GROUPS)
    assert not linked.image.overlays
    assert len(linked.report()["bank_bytes"]) == 1
    sources[SOURCES[1]] += "const unsigned char oversize[16400] = { 1 };"
    with pytest.raises(CompileError, match="16 KiB"):
        compile_engine(sources, groups=GROUPS)


@pytest.fixture(scope="module")
def cart(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("controller-banks")
    project = embedded(tmp)
    data = json.loads(project.read_text())
    base = data["scenes"][0]
    names = ("topdown", "adventure", "logo", "shmup", "pointnclick", "platform")
    data["scenes"] = [
        {
            **base,
            "type": name.upper(),
            "id": name,
            "script": [
                command("NATIVE_CALL", function="platform_bonus"),
                on("select", switch(names[(i + 1) % len(names)], 4, 10)),
            ],
        }
        for i, name in enumerate(names)
    ]
    project.write_text(json.dumps(data))
    engine = tmp / "assets/engine/src"
    states = engine / "states"
    states.mkdir(parents=True)
    (engine / "blood.c").write_text("""
unsigned char shared = 5;
void blood_init(void) { ++shared; }
void blood_update(void) {}
""")
    # Six separate banks exercise the type 04 extended linear address records
    # ASlink emits after the first 64 KiB of a cartridge.
    for i, name in enumerate(names):
        (states / f"{name}.c").write_text(f"""
#include "blood_engine.h"
extern unsigned char shared;
const unsigned char {name}_padding[9000] = {{ {i + 2} }};
static unsigned char visits = {i * 10};
void {name}_init(void) {{
    script_memory[0] = shared + ++visits + {name}_padding[blood_entry];
}}
void {name}_update(void) {{}}
""")
    with (states / "platform.c").open("a") as out:
        out.write("void platform_bonus(void) { script_memory[0] += 5; }\n")
    directory = tmp / "game"
    result = import_project(project, directory, native=True, strict=True)["native"]
    assert sorted(result["scene_banks"]) == list(range(6))
    assert result["event_banks"] == {"2": result["scene_banks"][5]}
    assert len(result["bank_bytes"]) == 6 and result["common_bytes"] > 0
    assert result["code_bytes"] == sum(result["bank_bytes"])
    assert generate(directory, check=True)["scene_banks"] == result["scene_banks"]
    with pytest.raises(CompileError, match="require --mbc5"):
        build(directory, tmp / "unbanked.gbc", "OVERLAY")
    rom = build(directory, tmp / "banked.gbc", "OVERLAY", banked=True)
    assert rom.stat().st_size >= 128 * 1024
    return rom


def switch_controllers(advance):
    for trip in range(2):
        for i in range(6):
            state = advance(1)
            assert state[0] == i
            assert state[5] == 14 + 12 * i + 7 * trip
            advance(4, "select")
            advance(45)


@needs_sdcc
def test_bank_switching(cart):
    run_controller(cart, switch_controllers)


@needs_sdcc
@pytest.mark.libretro
def test_core_bank_switching(cart, core_path):
    run_controller(cart, switch_controllers, core_path)


@needs_sdcc
def test_direct_call_between_controller_banks_is_rejected():
    with pytest.raises(CompileError, match="different native bank"):
        compile_engine(
            {
                SOURCES[0]: """void beta(void);
const unsigned char a[9500] = { 1 };
void alpha(void) { beta(); }
""",
                SOURCES[1]: """const unsigned char b[9500] = { 2 };
void beta(void) { blood_state[0] = 9; }
""",
                "src/dispatch.c": "void alpha(void); void blood_dispatch(void) { alpha(); }",
            },
            groups=GROUPS,
        )
