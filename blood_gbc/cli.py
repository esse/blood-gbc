"""Command-line entry point."""

import argparse
import sys
from pathlib import Path

from . import CompileError
from .driver import build, new_project, run


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="blood-gbc", description="Compile Blood to native Game Boy Color cartridges"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    new = sub.add_parser("new", help="create a standalone Blood package with the console SDK")
    new.add_argument("directory", type=Path)
    sub.add_parser("doctor", help="print compiler and toolchain versions")
    art = sub.add_parser("art", help="convert a PNG background or .tiles file to a Blood module")
    art.add_argument("source", type=Path)
    art.add_argument("--namespace", default="game.art", help="module name (default game.art)")
    art.add_argument(
        "-o", "--output", type=Path, help="defaults to the source with a .blood suffix"
    )
    art.add_argument("--check", action="store_true", help="check the output without changing it")
    compile_cmd = sub.add_parser(
        "build", help="build a package, workspace or standalone .blood file"
    )
    compile_cmd.add_argument("project", type=Path, help="directory or standalone source file")
    compile_cmd.add_argument("--entry", help="qualified Blood entry, defaults to the package entry")
    compile_cmd.add_argument(
        "--mbc5", action="store_true", help="switchable ROM banks and 32 KiB battery-backed saves"
    )
    compile_cmd.add_argument(
        "--from-ir", action="store_true", help="input is an exported Blood IR directory"
    )
    compile_cmd.add_argument(
        "-o", "--output", type=Path, help="output .gbc (also writes .asm, .sym and .map)"
    )
    compile_cmd.add_argument("--title", help="cartridge title, 1–15 ASCII characters")
    args = parser.parse_args(argv)
    try:
        if args.command == "new":
            new_project(args.directory)
            print(
                f"Created {args.directory}. Edit main.blood and run blood-gbc build {args.directory}"
            )
        elif args.command == "art":
            from .art import generate

            output = args.output or args.source.with_suffix(".blood")
            generate(args.source, output, args.namespace, args.check)
            if not args.check:
                print(f"{output}  call {args.namespace}.load() before presenting the scene")
        elif args.command == "doctor":
            import llvmlite

            print(f"llvmlite {llvmlite.__version__}")
            for name in ("blood", "rgbasm", "rgblink", "rgbfix"):
                print(run(name, "--version", cwd=Path.cwd()))
        else:
            project = args.project.resolve()
            name = project.stem if project.is_file() else project.name
            out = args.output or Path("build") / (name + ".gbc")
            title = args.title if args.title is not None else out.stem.upper()[:15]
            build(project, out, title, args.entry, from_ir=args.from_ir, banked=args.mbc5)
            kind = "MBC5 + RAM + battery" if args.mbc5 else "ROM only"
            print(f"{out}  {out.stat().st_size // 1024} KiB  CGB  {kind}  {title}")
    except (CompileError, OSError, RuntimeError) as exc:
        print(f"blood-gbc: {exc}", file=sys.stderr)
        return 1
    return 0
