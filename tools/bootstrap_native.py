#!/usr/bin/env python3
"""Find SDCC or unpack the distribution's SDCC and libraries without root."""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / ".tools"
LOCAL = ROOT / "sdcc"


def find(name):
    if override := os.environ.get(name.upper()):
        if not (path := shutil.which(override)):
            raise RuntimeError(f"{name.upper()} does not name an executable: {override}")
        return path
    binary = LOCAL / "usr/bin" / name
    return str(binary) if binary.is_file() else shutil.which(name)


def main():
    if not find("sdcc") or not find("sdasgb"):
        if LOCAL.exists() or not (shutil.which("apt-get") and shutil.which("dpkg-deb")):
            raise RuntimeError("install SDCC with the sm83 port, including sdasgb and libraries")
        ROOT.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT) as temp:
            stage = Path(temp) / "sdcc"
            subprocess.run(["apt-get", "download", "sdcc", "sdcc-libraries"], cwd=temp, check=True)
            for archive in sorted(Path(temp).glob("*.deb")):
                subprocess.run(["dpkg-deb", "-x", archive, stage], check=True)
            if not all((stage / "usr/bin" / name).is_file() for name in ("sdcc", "sdasgb")):
                raise RuntimeError("distribution packages do not contain the SM83 tools")
            stage.rename(LOCAL)
    version = subprocess.check_output([find("sdcc"), "--version"], text=True).splitlines()[0]
    if "sm83" not in version:
        raise RuntimeError(f"SDCC has no sm83 port: {version}")
    print(version)
    print(f"Assembler: {find('sdasgb')}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as err:
        sys.exit(f"bootstrap-native: {err}")
