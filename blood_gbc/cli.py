"""Command-line entry point."""

import argparse
import sys
import tempfile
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
    native = sub.add_parser(
        "native", help="compile native/src C and SM83 assembly into a Blood module"
    )
    native.add_argument("directory", type=Path, help="Blood package containing native/src")
    native.add_argument("--check", action="store_true", help="verify the embedded native image")
    art = sub.add_parser("art", help="convert a PNG background or .tiles file to a Blood module")
    art.add_argument("source", type=Path)
    art.add_argument("--namespace", default="game.art", help="module name (default game.art)")
    art.add_argument(
        "-o", "--output", type=Path, help="defaults to the source with a .blood suffix"
    )
    art.add_argument("--check", action="store_true", help="check the output without changing it")
    music = sub.add_parser("music", help="convert a .uge or four-channel .mod to a Blood module")
    music.add_argument("source", type=Path)
    music.add_argument("--namespace", default="game.music", help="module name (default game.music)")
    music.add_argument("-o", "--output", type=Path, help="output .blood path")
    music.add_argument("--check", action="store_true", help="check an existing generated module")
    music.add_argument("--strict", action="store_true", help="reject tracker warnings")
    music.add_argument("--no-speed-conversion", action="store_true", help="keep MOD ticks per row")
    sound = sub.add_parser("sound", help="convert WAV, Game Boy VGM or FX HAMMER to Blood")
    sound.add_argument("source", type=Path)
    sound.add_argument("--namespace", default="game.sound", help="Blood module name")
    sound.add_argument("-o", "--output", type=Path, help="output .blood path")
    sound.add_argument("--effect", type=int, default=0, help="FX HAMMER slot (0..59)")
    sound.add_argument("--check", action="store_true", help="check an existing generated module")
    sound.add_argument("--strict", action="store_true", help="reject sound conversion warnings")
    importer = sub.add_parser("import-gbs", help="convert a GB Studio project to editable Blood")
    importer.add_argument("source", type=Path, help=".gbsproj file or its directory")
    importer.add_argument("directory", type=Path, help="new Blood package directory")
    importer.add_argument("--strict", action="store_true", help="reject imports with warnings")
    compile_cmd = sub.add_parser(
        "build", help="build a package, workspace, .blood or .gbsproj file"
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
    compile_cmd.add_argument(
        "--strict", action="store_true", help="reject GB Studio import warnings"
    )
    compile_cmd.add_argument("--title", help="cartridge title, 1–15 ASCII characters")
    for command in (importer, compile_cmd):
        command.add_argument(
            "--native", action="store_true", help="compile trusted engine plugins with SDCC"
        )
        command.add_argument(
            "--engine", type=Path, help="trusted base engine source tree (enables --native)"
        )
        command.add_argument(
            "--javascript", action="store_true", help="run GB Studio event plugins in QuickJS"
        )
    args = parser.parse_args(argv)
    try:
        if args.command == "new":
            new_project(args.directory)
            print(
                f"Created {args.directory}. Edit main.blood and run blood-gbc build {args.directory}"
            )
        elif args.command == "import-gbs":
            from .gbs import import_project

            report = import_project(
                args.source,
                args.directory,
                strict=args.strict,
                javascript=args.javascript,
                native=args.native,
                engine=args.engine,
            )
            for warning in report["warnings"]:
                print(f"warning: {warning}", file=sys.stderr)
            print(
                f"Imported {len(report['scenes'])} scene(s) into {args.directory}. See import.json"
            )
            print(f"Build with blood-gbc build {args.directory} --mbc5")
        elif args.command == "native":
            from .native.compiler import generate

            report = generate(args.directory, check=args.check)
            for warning in report["warnings"]:
                print(f"warning: {warning}", file=sys.stderr)
            if not args.check:
                print(
                    f"{args.directory / 'engine_code.blood'}  {report['code_bytes']} ROM bytes, "
                    f"{report['data_bytes']} data bytes"
                )
        elif args.command == "art":
            from .art import generate

            output = args.output or args.source.with_suffix(".blood")
            generate(args.source, output, args.namespace, args.check)
            if not args.check:
                print(f"{output}  call {args.namespace}.load() before presenting the scene")
        elif args.command == "music":
            from .music import generate

            output = args.output or args.source.with_suffix(".blood")
            report = generate(
                args.source,
                output,
                args.namespace,
                check=args.check,
                strict=args.strict,
                convert_speed=not args.no_speed_conversion,
            )
            for warning in report["warnings"]:
                print(f"warning: {warning}", file=sys.stderr)
            if not args.check:
                print(
                    f"{output}  {report['frames']} frames, {report['bytes']} bytes  call {args.namespace}.play(1)"
                )
        elif args.command == "sound":
            from .music.sound import generate

            output = args.output or args.source.with_suffix(".blood")
            report = generate(
                args.source,
                output,
                args.namespace,
                effect=args.effect,
                check=args.check,
                strict=args.strict,
            )
            for warning in report["warnings"]:
                print(f"warning: {warning}", file=sys.stderr)
            if not args.check:
                print(
                    f"{output}  {report['ticks']} ticks, {report['bytes']} bytes  call {args.namespace}.play(1)"
                )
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
            if project.suffix.lower() == ".gbsproj":
                if args.entry or args.from_ir:
                    raise CompileError("a .gbsproj uses its own start scene and entry point")
                from .gbs import import_project

                with tempfile.TemporaryDirectory(prefix="blood-gbs-") as tmp:
                    imported = Path(tmp) / "game"
                    report = import_project(
                        project,
                        imported,
                        strict=args.strict,
                        javascript=args.javascript,
                        native=args.native,
                        engine=args.engine,
                    )
                    for warning in report["warnings"]:
                        print(f"warning: {warning}", file=sys.stderr)
                    build(imported, out, title, banked=args.mbc5)
            else:
                if args.native or args.engine:
                    raise CompileError("--native and --engine apply only to .gbsproj input")
                if args.javascript:
                    raise CompileError("--javascript applies only to .gbsproj input")
                if args.strict:
                    raise CompileError("--strict applies only to .gbsproj input")
                build(project, out, title, args.entry, from_ir=args.from_ir, banked=args.mbc5)
            kind = "MBC5 + RAM + battery" if args.mbc5 else "ROM only"
            print(f"{out}  {out.stat().st_size // 1024} KiB  CGB  {kind}  {title}")
    except (CompileError, OSError, RuntimeError) as exc:
        print(f"blood-gbc: {exc}", file=sys.stderr)
        return 1
    return 0
