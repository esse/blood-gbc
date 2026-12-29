"""Public CLI, resource lifetime, input validation and reproducibility."""

import gc
from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import ROOT, STATUS, pyboy

from blood_gbc import CompileError
from blood_gbc.art import encode, pack, rgb555
from blood_gbc.cli import main
from blood_gbc.codegen import compile_ir
from blood_gbc.driver import build, export_ir, new_project


def test_new_project_and_standalone_file(tmp_path, capsys):
    project = tmp_path / "new game"
    output = tmp_path / "game.gbc"
    assert main(["new", str(project)]) == 0
    assert main(["new", str(project)]) == 1
    assert "refusing to overwrite" in capsys.readouterr().err
    assert main(["build", str(project), "-o", str(output)]) == 0
    golden = output.read_bytes()
    for ext in (".asm", ".map", ".sym"):
        assert output.with_suffix(ext).stat().st_size
    with pyboy(output) as emu:
        assert emu.memory[STATUS] == 1
        emu.button_press("a")
        emu.tick(8, True, False)
        assert emu.memory[STATUS] == 2
        assert bytes(emu.memory[0x9925:0x992F]) == b"WELL DONE!"
    script = project / "main.blood"
    assert main(["build", str(script), "-o", str(output)]) == 0
    assert output.read_bytes() == golden
    script.write_text(script.read_text().replace("HELLO", "HOWDY"))
    assert main(["build", str(project), "-o", str(output)]) == 0
    assert output.read_bytes() != golden


def test_ir_roundtrip_and_reproducibility(tmp_path):
    project = ROOT / "examples/hello"
    out = tmp_path / "cart.gbc"
    ir = tmp_path / "IR with spaces"
    export_ir(project, None, ir)
    build(ir, out, "IR TEST", from_ir=True)
    expected = out.read_bytes()
    build(project, out, "IR TEST")
    assert out.read_bytes() == expected
    assert b"IR TEST" in expected
    with pytest.raises(CompileError, match="title"):
        build(ir, out, "a" * 16, from_ir=True)
    assert out.read_bytes() == expected


def test_concurrent_exports_share_a_workspace(tmp_path):
    # Blood cancels earlier operations when concurrent commands share a database.
    entries = ["hello.main", "glow.main", "counter.main"]
    destinations = [tmp_path / name for name in entries]
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(export_ir, [ROOT] * 3, entries, destinations))
    for path in destinations:
        assert any(path.glob("*.ll"))


def test_diagnostics_leave_previous_rom_intact(tmp_path, capsys):
    project = tmp_path / "game"
    new_project(project)
    out = tmp_path / "previous.gbc"
    out.write_bytes(b"last good build")
    for definition, message in [
        (
            "pub fn main() { provide { gbc.Console } { gbc.Console.write(1, true) } }",
            "type_mismatch",
        ),
        (
            (
                'extern service Mystery { fn unknown() = "gbc_mystery" }\n'
                "pub fn main() { provide { Mystery } { Mystery.unknown() } }"
            ),
            "unavailable host function",
        ),
        (
            (
                'extern service Oops { fn fnc(x:u8) = "gbc_buttons" }\n'
                "pub fn main() { provide { Oops } { Oops.fnc(5) } }"
            ),
            "expected gbc_buttons",
        ),
        (
            (
                "pub fn main() { provide { gbc.Console } { let a: [u8; 8000] = [1;8000]\n"
                "gbc.Console.write(0,a[gbc.Console.buttons().to_u64()]) } }"
            ),
            "WRAM exhausted",
        ),
        (
            "pub fn main() { provide { gbc.Console } { gbc.Console.save_write(5, 1) } }",
            "requires --mbc5",
        ),
    ]:
        (project / "main.blood").write_text(f"namespace game\n{definition}\n")
        assert main(["build", str(project), "-o", str(out)]) == 1
        assert message in capsys.readouterr().err
        assert out.read_bytes() == b"last good build"
        # Failed compiler traces can form Python cycles. All backing LLVM modules
        # must have been freed before their contexts regardless of GC timing.
        gc.collect()
    (project / "main.blood").write_text("namespace game\npub fn main() {}\n")
    assert main(["build", str(project), "-o", str(out)]) == 0
    assert out.stat().st_size == 32768


def test_malformed_and_wrong_target_ir(tmp_path):
    with pytest.raises(CompileError, match="no Blood LLVM shards"):
        compile_ir(tmp_path)
    path = tmp_path / "shard.ll"
    for text, error in [
        ("not an IR file", "invalid Blood IR"),
        ('target triple = "x86_64-pc-linux-gnu"', "expected wasm32-unknown-unknown"),
        ('target triple = "wasm32-unknown-unknown"', "no main wrapper"),
    ]:
        path.write_text(text)
        with pytest.raises(CompileError, match=error):
            compile_ir(tmp_path)
        gc.collect()


def test_art_format_and_committed_data():
    assert rgb555("ff0000") == 31
    assert rgb555("00ff00") == 31 << 5
    assert rgb555("0000ff") == 31 << 10
    assert encode(["123....."] * 8) == bytes([0xA0, 0x60] * 8)
    with pytest.raises(ValueError):
        encode(["01234000"] * 8)
    path = ROOT / "examples/glow/art.tiles"
    assert pack(path.read_text(), "glow.art") == path.with_suffix(".blood").read_text()


def test_reject_invalid_output(tmp_path):
    source = tmp_path / "unrelated.blood"
    source.write_text("unchanged")
    with pytest.raises(CompileError, match=".gbc output"):
        build(tmp_path, source, "OK")
    assert source.read_text() == "unchanged"


def test_output_suffix_staging_and_rom_budget(tmp_path):
    from blood_gbc.driver import assemble

    path = tmp_path / "Game.GBC"
    path.with_suffix(".map").mkdir()
    with pytest.raises(CompileError, match="directory"):
        build(ROOT / "examples/hello", path, "GAME")
    assert not list(tmp_path.glob("*.asm"))
    assert not list(tmp_path.glob(".blood-gbc-*"))
    path.with_suffix(".map").rmdir()
    build(ROOT / "examples/hello", path, "GAME")
    assert path.stat().st_size == 32768
    assembly = path.with_suffix(".asm").read_text()
    with pytest.raises(CompileError, match="32 KiB ROM limit exceeded"):
        assemble(assembly + "    ds 32768\n", "BIG", tmp_path)
    with pytest.raises(CompileError, match="16 KiB bank"):
        assemble('SECTION "Large", ROMX\n    ds 16385\n', "BIG", tmp_path, banked=True)


@pytest.mark.parametrize(("banked", "depth"), [(True, 32), (False, 96)])
def test_call_depth_budget(tmp_path, banked, depth):
    project = tmp_path / "game"
    new_project(project)
    lines = ["namespace game", "fn f0() needs { gbc.Console } { gbc.Console.write(0, 77) }"]
    for i in range(1, depth):
        lines.append(f"fn f{i}() needs {{ gbc.Console }} {{ f{i - 1}() }}")
    lines.append(f"pub fn main() {{ provide {{ gbc.Console }} {{ f{depth - 1}() }} }}")
    (project / "main.blood").write_text("\n".join(lines))
    with pytest.raises(CompileError, match=f"{depth}-level cartridge stack limit"):
        build(project, tmp_path / "deep.gbc", "DEEP", banked=banked)


def test_runtime_signatures_and_indirect_calls_are_checked(tmp_path):
    source = (ROOT / "tests/fixtures/allocator/allocator.ll").read_text()
    shard = tmp_path / "input.ll"
    shard.write_text(
        source.replace("@malloc(i32)", "@malloc()").replace("@malloc(i32 %word)", "@malloc()")
    )
    with pytest.raises(CompileError, match="expected malloc with type"):
        compile_ir(tmp_path)
    shard.write_text(
        source.replace(
            "%block = call ptr @malloc(i32 %word)",
            """
        %callback = inttoptr i32 %word to ptr
        %block = call ptr %callback(i32 %word)
    """,
        )
    )
    with pytest.raises(CompileError, match="indirect calls are unsupported"):
        compile_ir(tmp_path)
