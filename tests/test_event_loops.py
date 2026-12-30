"""Loop helpers expand once on the host and run against live cartridge values."""

import json

import pytest
from conftest import FRAMES, pyboy, run_controller
from test_engines import command, on, switch
from test_import import embedded
from test_plugins import write
from tracker import uge

from blood_gbc import CompileError
from blood_gbc.driver import build
from blood_gbc.gbs import import_project
from blood_gbc.gbs.event_js import PluginError, read_event


def block(name, *body, **args):
    return {**command(name, **args), "children": {"true": list(body)}}


def variable(name):
    return {"type": "variable", "value": name}


def count(var, first, op, last, step, amount, *body):
    return block(
        "LOOP_FOR",
        *body,
        variable=var,
        comparison=op,
        to=last,
        operation=step,
        value=amount,
        **{"from": first},
    )


def set_value(name, value):
    return command("SET_VALUE", variable=name, value=value)


def add(value):
    return command("VARIABLE_MATH", vectorX="0", operation="add", value=value)


@pytest.fixture(scope="module")
def cart(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("loops")
    path = embedded(tmp)
    data = json.loads(path.read_text())
    scene = data["scenes"][0]
    write(
        tmp / "plugins/Stage/events/eventRepeat.js",
        """
        module.exports = { id: "EVENT_REPEAT", compile(input, h) {
            const start = h.getNextLabel();
            h.variableSetToValue("3", 0);
            h.labelDefine(start);
            h.ifVariableCompareScriptValue("3", ".LT", input.limit, () => {
                h.compileEvents(input.true);
                h.variablesScriptValueOperation("3", ".ADD", { type:"number", value:1 });
                h.labelGoto(start);
            });
            h.whileScriptValue({type:"variable", value:"3"}, () => {
                h.variableDec("3");
                h.variableInc("0");
            });
            h.ifVariableTrue("3", () => h.variableSetToValue("0", 99),
                             () => h.variableAdd("0", 1));
        }};
        """,
    )
    write(
        tmp / "plugins/Stage/events/eventWatch.js",
        """
        module.exports = { id: "EVENT_WATCH", compile(input, h) {
            const top = h.getNextLabel();
            h.labelDefine(top);
            h.compileEvents(input.true);
            h.labelGoto(top);
        }};
        """,
    )
    title = [
        set_value("0", 0),
        command("MUSIC_PLAY", musicId="pulse", loop=True),
        # 1+2+3 with a live inner bound, then 3+2+1.
        count("1", 1, "<=", 3, "+=", 1, count("2", 0, "<", variable("1"), "+=", 1, add(1))),
        count("1", 3, ">", 0, "-=", 1, add(variable("1"))),
        block("REPEAT", add(2), limit=3),  # 12 + 6 + 3 + 1
        block("WATCH", block("IF_INPUT", switch("test", 5, 10), input="start")),
        set_value("0", 99),
    ]
    script = [
        on("a", count("1", 1, "<", 16, "*=", 2, add(variable("1")))),
        on("b", count("1", 32, ">", 1, "/=", 2, add(1))),
        on("right", count("1", 7, "!=", 0, "%=", 4, add(3), command("DEC_VALUE", variable="1"))),
        on("left", count("1", 1, "<", 3, "/=", variable("3"), add(1))),
        on("up", block("LOOP_WHILE", command("DEC_VALUE", variable="0"), condition=variable("0"))),
        on("down", count("1", 0, "<", 130, "+=", 1, add(1))),
        on("select", block("LOOP", add(2), command("END")), set_value("0", 99)),
        on("start", block("LOOP", block("IF_INPUT", switch("done", 4, 10), input="a"))),
    ]
    data["scenes"] = [
        {**scene, "type": "LOGO", "script": title},
        {**scene, "id": "test", "script": script},
        {**scene, "id": "done", "script": [command("MUSIC_STOP")]},
    ]
    music = tmp / "assets/music"
    music.mkdir()
    (music / "tone.uge").write_bytes(uge({0: {0: (33, 1, 0, 0)}, 1: {0: (35, 1, 0, 0)}}))
    data["music"] = [{"id": "pulse", "filename": "tone.uge"}]
    path.write_text(json.dumps(data))
    game = tmp / "game"
    import_project(path, game, strict=True)
    return build(game, tmp / "loops.gbc", "EVENT LOOPS", banked=True)


def play(press):
    def tap(key, frames=30):
        press(4, key)
        return press(frames)

    assert press(5)[5] == 22
    assert tap("start", 62)[:6] == [1, 5, 10, 0, 0, 22]
    assert tap("a")[5] == 37
    assert tap("b")[5] == 42
    assert tap("right")[5] == 51  # (7 - 1) % 4, (2 - 1) % 4, (1 - 1) % 4
    assert tap("left")[5] == 52  # zero divisor exits after the first body
    assert tap("up")[5] == 0
    assert tap("down")[5] == 130
    assert tap("select")[5] == 132  # END returns from the input script
    assert tap("start")[0] == 1
    assert tap("a", 62)[0] == 2


def test_loops(cart):
    run_controller(cart, play)


@pytest.mark.libretro
def test_loops_on_cores(cart, core_path):
    run_controller(cart, play, core_path)


def test_tracker_and_presentation_in_a_wait_free_loop(cart):
    with pyboy(cart, frames=220) as emu:
        frame = int.from_bytes(bytes(emu.memory[FRAMES : FRAMES + 2]), "little")
        assert emu.memory[0xC0F0] == 1
        delay = emu.memory[0xC0F2]
        emu.tick(1, False, False)
        assert emu.memory[0xC0F2] != delay
        emu.tick(119, False, False)
        assert int.from_bytes(bytes(emu.memory[FRAMES : FRAMES + 2]), "little") == frame + 120


@pytest.mark.parametrize(
    "body",
    [
        "h.labelGoto('x')",
        "const x=h.getNextLabel(); h.labelGoto(x)",
        "const x=h.getNextLabel(); h.labelDefine(x)",
        "const x=h.getNextLabel(); h.labelDefine(x); h.labelDefine(x)",
        "const x=h.getNextLabel(); h.labelDefine(x); h.ifInput('a',()=>h.labelGoto(x))",
        "h.whileScriptValue(1,(v)=>h.variableInc(v))",
        "let x=2; h.whileScriptValue(1,()=>{x=3;})",
        "h.whileScriptValue(1,()=>require('fs'))",
    ],
)
def test_unstructured_jumps_and_callbacks_are_rejected(tmp_path, body):
    source = 'module.exports = {id:"EVENT_ILLEGAL", compile(v,h){' + body + "}}"
    plugin = read_event(write(tmp_path / "eventBad.js", source))
    with pytest.raises(PluginError):
        plugin.expand({}, {})


@pytest.mark.parametrize(
    "event",
    [
        block("LOOP", add(5), command("UNKNOWN_STOP")),
        block("LOOP_WHILE", add(1), condition={"type": "expression", "value": "a"}),
        count("1", 0, "<", 5, "invalid", 1, add(1)),
        count("1", 0, "bad", 5, "+=", 1, add(1)),
    ],
)
def test_broken_loops_warn_without_leaving_a_hanging_body(tmp_path, event):
    path = embedded(tmp_path, scene={"script": [event, set_value("0", 4)]})
    target = tmp_path / "game"
    report = import_project(path, target)
    assert any("skipped EVENT_LOOP" in message for message in report["warnings"])
    room = (target / "room0.blood").read_text()
    assert "g.vars[0] = 4i16" in room and "while !g.next" not in room
    with pytest.raises(CompileError, match="EVENT_LOOP"):
        import_project(path, tmp_path / "strict", strict=True)


def test_signed_updates_and_zero_steps(tmp_path):
    def divide(divisor):
        return command("VARIABLE_MATH", vectorX="0", operation="div", value=divisor)

    script = [
        set_value("0", -32768),
        divide(-1),
        divide(0),
        block("IF_VALUE", set_value("0", 40), variable="0", operator="==", comparator=-32768),
        count("1", 1, "<", 2, "/=", 0, add(1)),
        count("1", 6, ">", 0, "%=", 0, add(1)),
    ]
    path = embedded(tmp_path, scene={"script": script})
    game = tmp_path / "game"
    import_project(path, game, strict=True)
    cart = build(game, tmp_path / "div.gbc", "SIGNED STEPS", banked=True)
    with pyboy(cart, frames=220) as emu:
        assert emu.memory[0xC105] == 42
