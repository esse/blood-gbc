"""Frontend, RGBDS and cartridge checks. Build in isolation from user files."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import CompileError
from .ir import TARGET

PACKAGE = Path(__file__).resolve().parent
ROOT = PACKAGE.parent
# RGBFIX supplies the 48-byte boot logo. Validate it independently of both checksums.
LOGO_SHA256 = "daf4cabdc852baa0291849203f0b41fd0b4ecd58e0d7aff4a509f5de4d7f9a2e"


def new_project(path: Path, source: Path | None = None) -> None:
    if path.exists():
        raise CompileError(f"refusing to overwrite {path}; choose a new directory")
    path.mkdir(parents=True)
    shutil.copyfile(PACKAGE / "template/package.blood", path / "package.blood")
    shutil.copyfile(PACKAGE / "sdk/console.blood", path / "console.blood")
    shutil.copyfile(source or PACKAGE / "template/main.blood", path / "main.blood")


def tool(name: str) -> str:
    env = os.environ.get(name.upper())
    if env:
        found = shutil.which(env)
        if found:
            return str(Path(found).absolute())
        raise CompileError(f"{name.upper()} does not name an executable: {env}")
    for directory in (
        ROOT / ".tools" / "blood-0.0.26",
        ROOT / ".tools" / "rgbds",
        ROOT / ".tools" / "sdcc/usr/bin",
        ROOT / ".tools",
    ):
        local = directory / name
        if local.is_file() and os.access(local, os.X_OK):
            return str(local)
    found = shutil.which(name)
    if found:
        return str(Path(found).absolute())
    raise CompileError(f"missing {name}. Run python3 tools/bootstrap.py or add it to PATH")


def run(name: str, *args, cwd: Path) -> str:
    result = subprocess.run(
        [tool(name), *args],
        cwd=cwd,
        check=False,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        errors="replace",
    )
    if result.returncode:
        raise CompileError(f"{name} exited with {result.returncode}\n{result.stdout.strip()}")
    return result.stdout.strip()


def export_ir(project: Path, entry: str | None, out: Path) -> None:
    if not (project / "package.blood").is_file() and not (project / "workspace.blood").is_file():
        raise CompileError(f"{project}: expected a Blood package or workspace")
    args = [entry] if entry else []
    # Blood supersedes a concurrent build/check that shares its store.
    # Give each export its own workspace store; Blood's std cache stays shared.
    with tempfile.TemporaryDirectory(prefix="blood-gbc-store-") as directory:
        run(
            "blood",
            "--db",
            Path(directory) / "db",
            "build",
            *args,
            "--target",
            TARGET,
            "--emit",
            "ir",
            "-o",
            out.resolve(),
            cwd=project,
        )


def validate_rom(rom: bytes, *, banked: bool = False) -> None:
    if len(rom) < 32768 or rom[0x143] != 0xC0 or rom[0x100:0x104] != bytes.fromhex("00 C3 50 01"):
        raise CompileError("invalid Game Boy Color cartridge entry or color flag")
    if hashlib.sha256(rom[0x104:0x134]).hexdigest() != LOGO_SHA256:
        raise CompileError("invalid cartridge boot logo")
    if rom[0x148] > 8 or len(rom) != 32768 << rom[0x148]:
        raise CompileError("incorrect ROM size in cartridge header")
    if banked:
        if rom[0x147] != 0x1B or rom[0x149] != 3:
            raise CompileError("expected MBC5 with 32 KiB of battery-backed RAM")
    elif any(rom[0x147:0x14A]):
        raise CompileError("expected a 32 KiB ROM-only Game Boy Color cartridge")
    if rom[0x14D] != (-sum(rom[0x134:0x14D]) - 25) & 255:
        raise CompileError("invalid cartridge header checksum")
    checksum = (sum(rom[:0x14E]) + sum(rom[0x150:])) & 65535
    if checksum != int.from_bytes(rom[0x14E:0x150], "big"):
        raise CompileError("invalid cartridge global checksum")


def assemble(assembly: str, title: str, work: Path, *, banked: bool = False) -> bytes:
    if not (1 <= len(title) <= 15 and title.isascii() and title.isprintable()):
        raise CompileError("the cartridge title must be 1–15 printable ASCII characters")
    (work / "game.asm").write_text(assembly)
    try:
        run("rgbasm", "-E", "-Wall", "-Werror", "-o", "game.o", "game.asm", cwd=work)
        flags = [] if banked else ["-t"]
        run(
            "rgblink",
            *flags,
            "-w",
            "-p",
            "0xff",
            "-m",
            "game.map",
            "-n",
            "game.sym",
            "-o",
            "game.gbc",
            "game.o",
            cwd=work,
        )
    except CompileError as exc:
        message = str(exc)
        if not any(
            term in message
            for term in ("grew too big", "greater than last address", "Unable to place")
        ):
            raise
        if banked:
            hint = (
                "MBC5 sections must fit one 16 KiB bank. Split a large function or asset load, "
                "or reduce shared data in bank 0."
            )
        else:
            hint = (
                "32 KiB ROM limit exceeded. Use --mbc5 to bank functions or reduce code and data."
            )
        raise CompileError(f"{hint}\n{message}") from exc
    cart = ["-m", "0x1b", "-r", "3", "-p", "0xff"] if banked else []
    run("rgbfix", "-v", "-C", "-t", title, *cart, "game.gbc", cwd=work)
    result = (work / "game.gbc").read_bytes()
    validate_rom(result, banked=banked)
    return result


def build(
    project: Path,
    output: Path,
    title: str,
    entry: str | None = None,
    *,
    from_ir: bool = False,
    banked: bool = False,
) -> Path:
    from .codegen import compile_ir

    if output.suffix.lower() != ".gbc":
        raise CompileError("use a .gbc output filename")
    with tempfile.TemporaryDirectory(prefix="blood-gbc-") as tmp:
        work = Path(tmp)
        ir = project if from_ir else work / "ir"
        if from_ir and entry:
            raise CompileError("--entry cannot change the entry of prebuilt IR")
        if not from_ir:
            if project.is_file() and project.suffix == ".blood":
                if project.name in ("package.blood", "workspace.blood"):
                    project = project.parent
                else:
                    new_project(work / "project", project)
                    project = work / "project"
            export_ir(project, entry, ir)
        assembly = compile_ir(ir, banked=banked)
        assemble(assembly, title, work, banked=banked)
        output.parent.mkdir(exist_ok=True, parents=True)
        destinations = [output.with_suffix(ext) for ext in (".asm", ".map", ".sym", output.suffix)]
        # Stage a complete set on the destination filesystem, then publish the
        # cartridge last. Failed compilation or copying leaves the old ROM intact.
        with tempfile.TemporaryDirectory(prefix=".blood-gbc-", dir=output.parent) as stage:
            for dest in destinations:
                if dest.is_dir():
                    raise CompileError(f"output path is a directory: {dest}")
                shutil.copyfile(work / f"game{dest.suffix.lower()}", Path(stage) / dest.name)
            for dest in destinations:
                os.replace(Path(stage) / dest.name, dest)
    return output
