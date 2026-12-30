"""Run locally supplied GBVM state sources on original fixture rooms."""

from __future__ import annotations

import argparse
import json
import shutil
import tempfile
from pathlib import Path

from conftest import run_controller
from libretro import find_core
from test_engines import command, on, switch
from test_import import embedded

from blood_gbc.driver import build
from blood_gbc.gbs import import_project

STATES = ("logo", "topdown", "pointnclick", "shmup", "adventure", "platform")


def route(mode, advance):
    start = advance(1)
    assert start[16] == (1 if mode == "logo" else 6)
    if mode == "logo":
        assert start[:3] == [0, 0, 0] and advance(20, "right")[:3] == [0, 0, 0]
        return
    if mode == "topdown":
        assert advance(45, "right")[1:3] == [7, 10]
        assert advance(12, "up")[2] < 10
        return
    if mode == "pointnclick":
        assert start[5] == 0 and advance(12, "a")[5] == 1
        assert advance(50, "right")[1] > 10
        return
    if mode == "shmup":
        assert advance(130)[12:14] == [144, 0]
        assert advance(12, "up")[2] < 10
        return
    if mode == "platform":
        assert advance(12, "a")[2] < 9
        assert advance(70, "right")[2] == 10
    else:
        assert advance(45, "right")[1] > 6
        before = advance(20)[1:3]
        assert advance(20, "up")[2] < before[1]


def settings(name):
    scene = {"type": name.upper()}
    if name == "platform":
        scene["collisions"] = [0] * (38 * 11) + [15] * 38
    elif name == "topdown":
        scene["collisions"] = [0] * (38 * 10 + 9) + [15]
    elif name == "pointnclick":
        scene["triggers"] = [
            {
                "id": "switch",
                "x": 4,
                "y": 10,
                "width": 2,
                "height": 1,
                "script": [command("INC_VALUE", variable="0")],
            }
        ]
    return scene


def verify(root, names, cores):
    def play(advance):
        for index, name in enumerate(names):
            assert advance(1)[0] == index
            route(name, advance)
            if len(names) > 1:
                advance(4, "select")
                advance(70)
        if len(names) > 1:
            assert advance(1)[0] == 0

    with tempfile.TemporaryDirectory(prefix="blood-gbvm-") as tmp:
        directory = Path(tmp)
        states = directory / "base/src/states"
        states.mkdir(parents=True)
        source = embedded(directory, width=38, settings={"startDirection": "right"})
        data = json.loads(source.read_text())
        base = data["scenes"].pop()
        for index, name in enumerate(names):
            shutil.copyfile(root / f"{name}.c", states / f"{name}.c")
            scene = {**base, **settings(name), "id": name}
            if len(names) > 1:
                target = names[(index + 1) % len(names)]
                scene["script"] = [on("select", switch(target, 4, 10))]
            data["scenes"].append(scene)
        source.write_text(json.dumps(data))
        package = directory / "game"
        result = import_project(source, package, engine=directory / "base", strict=True)
        image = result["native"]
        assert image["controllers"] == {name.upper(): name for name in names}
        if len(names) == len(STATES):
            assert len(image["bank_bytes"]) > 1
        for name in names:
            assert (package / f"native/src/states/{name}.c").read_text() == (
                root / f"{name}.c"
            ).read_text()
        rom = build(package, directory / "game.gbc", "NATIVE", banked=True)
        for label, core in cores.items():
            run_controller(rom, play, core)
            print(f"{','.join(names)} {image['bank_bytes']} bytes {label} passed", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("states", type=Path, help="Local GBVM src/states directory")
    parser.add_argument("names", nargs="*", help="State names to test, defaults to all six")
    parser.add_argument(
        "--combined", action="store_true", help="switch between states in one MBC5 cartridge"
    )
    args = parser.parse_args()
    cores = {"pyboy": None}
    for name in ("mgba", "gambatte"):
        if (core := find_core(name)) is None:
            parser.error(f"install libretro-{name} or set {name.upper()}_CORE")
        cores[name] = core
    names = args.names or STATES
    for name in names:
        if name not in STATES:
            parser.error(f"unknown state {name!r}")
    if len(set(names)) != len(names):
        parser.error("state names must be distinct")
    if args.combined:
        verify(args.states, names, cores)
    else:
        for name in names:
            verify(args.states, [name], cores)


if __name__ == "__main__":
    main()
