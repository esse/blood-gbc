"""Cross-check GB Studio script values, JavaScript helpers and cartridge arithmetic."""

import json

import pytest
from conftest import DEBUG, FRAMES, pyboy, run_controller
from test_engines import command, on
from test_import import embedded
from test_javascript import event

from blood_gbc import CompileError
from blood_gbc.driver import build, new_project
from blood_gbc.gbs import import_project
from blood_gbc.gbs.expressions import parse


@pytest.mark.parametrize(
    "text",
    [
        "1 +",
        "()",
        "min(1)",
        "max(1,2,3)",
        "0x10000",
        "3 * nope",
        "$1$[]",
        "len(2)",
        "len($1$[0])",
        "2**3",
        "@yo@; return",
        "1 + 3)",
        "(" * 80 + "0" + ")" * 80,
        "1" * 4097,
    ],
)
def test_bad_expression(text):
    with pytest.raises(CompileError, match="expression|literal"):
        parse(text)


def test_invalid_expressions_skip_whole_events_and_fail_strict_import(tmp_path):
    def assign(text):
        return command("VARIABLE_MATH_EVALUATE", variable="0", expression=text)

    branch = command("IF_EXPRESSION", expression="3 +")
    branch["children"] = {"true": [assign("1234")], "false": [assign("4321")]}
    source = embedded(tmp_path, scene={"script": [branch, assign("bad()"), assign("42")]})
    report = import_project(source, tmp_path / "game")
    warnings = "\n".join(report["warnings"])
    assert "skipped EVENT_IF_EXPRESSION" in warnings
    assert "skipped EVENT_VARIABLE_MATH_EVALUATE" in warnings
    room = (tmp_path / "game/room0.blood").read_text()
    assert "1234i16" not in room and "4321i16" not in room and "g.vars[0] = 42i16" in room
    with pytest.raises(CompileError, match="EVENT_IF_EXPRESSION"):
        import_project(source, tmp_path / "strict", strict=True)


def test_expression_precedence_and_variables():
    parsed = parse("$L1$[$0003$ + 1] + 2 * -@id@ < 10 && !false || TRUE")
    assert parsed["type"] == "or"
    lhs = parsed["valueA"]
    assert lhs["type"] == "and" and lhs["valueB"]["type"] == "not"
    cmp = lhs["valueA"]
    assert cmp["type"] == "lt"
    add = cmp["valueA"]
    assert add["type"] == "add"
    assert add["valueA"]["index"]["type"] == "add"
    assert add["valueB"]["type"] == "mul"
    assert add["valueB"]["valueB"]["value"] == {"type": "constant", "value": "id"}


@pytest.fixture(scope="module")
def cart(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("expression")
    folder = tmp / "plugins/Calculus/events"
    event(
        folder,
        """
        h.variableSetToValue("1", 1);
        h.variableDataTableLookup("1", {
          variables: ["1", "2", "3"].map(value => ({type:"variable", value})),
          rows: [{values: []}, {values: [{type: "number", value: -7},
                {type: "constant", value: "bonus"}, {type: "number", value: 257}]}]
        });
        h.variableDataTableLookup("1", {variables:["2"],rows:[{values:[{type:"number",value:7}]}]});
        h.arraySetToScriptValues("6", [1,2,4,8]);
        h.variableEvaluateExpression("4", "$6$[$2$ - 9] + len($6$) * 2 + @bonus@");
        h.ifExpression("$1$ == -7 && $2$ == 11 && $3$ == 257 && $4$ == 23", () => h.variableInc("0"));
        h.variableEvaluateExpression("4", "min(-4, 9) * 2 + max(1, $2$) + abs($1$)");
        h.ifExpression("$4$ == 10 && (7 / -2) == -3 && (-7 % 2) == -1", () => h.variableInc("0"));
        h.ifExpression("((~0 >> 17) == 32767) && (0xFFFF << 2) == -4 && !0", () => h.variableInc("0"));
        h.ifExpression("isqrt(-1) == 255 && isqrt(25) == 5 && isqrt(99) == 9", () => h.variableInc("0"));
        h.ifExpression("atan2(-1,0) == 0 && atan2(0, 1) == 64 && atan2(17, -19) == 162",
                       () => h.variableInc("0"));
        h.variableSetToRandom("4", 2, 1);
        h.variablesOperation("4", ".MUL", "3", true);
        h.variableValueOperation("4", ".ADD", 5);
        h.variableRandomOperation("4", ".SUB", 1, 1, true);
        h.ifExpression("$4$ == 255 && (8 / 0 == 0) && (-32768 / -1 == -32768)", () => h.variableInc("0"));
        h.seedRng();
        h.arrayShuffle("6");
        h.ifExpression("($6$[0] | $6$[1] | $6$[2] | $6$[3]) == 15 && rnd(1) == 0", () => h.variableInc("0"));
        h.ifDeviceGBA(() => h.variableInc("0"), () => h.variableInc("0"));
        h.rateLimitConstValue({type:"number", value:30}, "frames", "5", () => h.variableInc("0"));
        h.rateLimitConstValue({type:"number", value:1}, "time", "5", () => h.variableInc("0"));
    """,
    )
    rate = {
        **command("RATE_LIMIT", variable="5", time=0.5),
        "children": {"true": [command("INC_VALUE", variable="0")]},
    }
    source = embedded(
        tmp,
        scene={
            "script": [
                command("SET_VALUE", variable="0", value=0),
                command("SCORE"),
                on("a", rate),
                on(
                    "b",
                    command("VARIABLE_MATH_EVALUATE", variable="0", expression="($0$ + 1) << 1"),
                ),
                on(
                    "start",
                    command(
                        "SET_VALUE",
                        variable="0",
                        value={"type": "expression", "value": "rnd(1)+42"},
                    ),
                ),
            ]
        },
    )
    data = json.loads(source.read_text())
    data["variables"] = [{"id": "6", "type": "array", "length": 4}]
    data["constants"] = [{"id": "bonus", "value": 11}]
    source.write_text(json.dumps(data))
    port = tmp / "port"
    import_project(source, port, strict=True, javascript=True)
    return build(port, tmp / "math.gbc", "SCRIPT MATH", banked=True)


def play(press):
    assert press(5)[5] == 9
    press(5, "a")
    assert press(4)[5] == 10
    press(4, "a")
    assert press(35)[5] == 10
    press(5, "a")
    assert press(6)[5] == 11
    press(6, "b")
    assert press(6)[5] == 24
    press(6, "start")
    assert press(6)[5] == 42


def test_math_cart(cart):
    run_controller(cart, play)


@pytest.mark.libretro
def test_math_libretro(cart, core_path):
    run_controller(cart, play, core_path)


def test_console_word_results(tmp_path):
    path = tmp_path / "rng"
    new_project(path)
    (path / "main.blood").write_text("""namespace game
pub fn main() {
    provide { gbc.Console } {
        gbc.Console.seed(0)
        for i in 0..50 {
            let word = gbc.Console.random_word()
            gbc.Console.write((i * 2).to_u8(), word.to_u8())
            gbc.Console.write((i * 2 + 1).to_u8(), (word >> 8).to_u8())
        }
        while gbc.Console.frames() < 1000 {
            let now = gbc.Console.frames()
            gbc.Console.write(100, now.to_u8())
            gbc.Console.write(101, (now >> 8).to_u8())
            gbc.Console.present()
        }
    }
}
""")
    rom = build(path, tmp_path / "rng.gbc", "RANDOM")
    with pyboy(rom, frames=400) as emu:
        values = bytearray()
        x = 1
        for _ in range(50):
            x ^= (x << 7) & 65535
            x ^= x >> 9
            x ^= (x << 8) & 65535
            values.extend(x.to_bytes(2, "little"))
        assert bytes(emu.memory[DEBUG : DEBUG + 100]) == values
        now = int.from_bytes(emu.memory[FRAMES : FRAMES + 2], "little")
        assert now > 255 and int.from_bytes(emu.memory[DEBUG + 100 : DEBUG + 102], "little") in (
            now - 1,
            now,
        )


def test_engine_constants_use_ordered_manifest_values(tmp_path):
    source = embedded(
        tmp_path,
        scene={
            "script": [
                command(
                    "VARIABLE_MATH_EVALUATE",
                    variable="0",
                    expression="@engine::MAX_HEALTH@ + @engine::PLATFORM_DASH_READY@",
                )
            ]
        },
    )
    for folder, order, value in (("Battery", 3, 29), ("Well", 1, 5)):
        path = tmp_path / "plugins" / folder
        (path / "engine").mkdir(parents=True)
        (path / "plugin.json").write_text(json.dumps({"order": order}))
        (path / "engine/engine.json").write_text(json.dumps({"consts": {"MAX_HEALTH": value}}))
    import_project(source, tmp_path / "game", strict=True)
    assert "g.vars[0] = (29i16 + 16i16)" in (tmp_path / "game/room0.blood").read_text()


@pytest.fixture(scope="module")
def device_cart(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("boot_device")
    src = tmp_path / "device.blood"
    src.write_text("""namespace game
pub fn main() {
    provide { gbc.Console } {
        gbc.Console.write(0, gbc.Console.on_gba())
    }
}
""")
    return build(src, tmp_path / "device.gbc", "BOOT MODE")


@pytest.mark.parametrize("boot_b, expected", [(0, 0), (1, 1), (255, 0)])
def test_device_check_uses_boot_register(device_cart, boot_b, expected):
    from pyboy import PyBoy

    emu = PyBoy(str(device_cart), window="null", sound_emulated=False, log_level="ERROR")
    try:
        emu.set_emulation_speed(0)

        def boot(device):
            device.register_file.B = boot_b

        emu.hook_register(0, 0x100, boot, emu)
        emu.tick(180, False, False)
        assert emu.memory[0xC0A0] == 2
        assert emu.memory[DEBUG] == expected
    finally:
        emu.stop(save=False)
