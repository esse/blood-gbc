#!/usr/bin/env python3
"""Install pinned Blood and RGBDS under .tools without requiring root."""

import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / ".tools"
BLOOD = "0.0.26"
RGBDS = "1.0.5"
BLOOD_HASHES = {
    "linux-arm64": "5dfb7513c951b806aa32caf6c2bfedefd07e509571634624f5f27062ad219870",
    "linux-x86_64": "48d8559540831112ae35d5699db990eec5176566eee8e3ac29505fd34e62c1e6",
    "macos-arm64": "d057a989731a975d68da322a5cee546b72dff5a0553ae9a7df0bf3cdbe2bf028",
}
RGBDS_HASH = "c638f6037200f2b76242d79fced9e48513531454fd1f767e5c492be894a59798"
BINARIES = ("rgbasm", "rgblink", "rgbfix")


def unpack(url, sha256, target):
    archive = target / "release.tar.gz"
    print(f"Downloading {url}", flush=True)
    with urllib.request.urlopen(url, timeout=120) as response, archive.open("wb") as stream:
        shutil.copyfileobj(response, stream)
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != sha256:
            raise RuntimeError(f"release digest mismatch for {url}")
    with tarfile.open(archive, "r:gz") as tar:
        tar.extractall(target, filter="data")
    archive.unlink()


def install_blood(target):
    system = {"Darwin": "macos", "Linux": "linux"}.get(platform.system())
    machine = {"aarch64": "arm64", "arm64": "arm64", "x86_64": "x86_64"}.get(platform.machine())
    host = f"{system}-{machine}"
    if host not in BLOOD_HASHES:
        raise RuntimeError(f"no pinned Blood archive for {platform.system()} {platform.machine()}")
    url = (
        f"https://github.com/anomalyco/blood/releases/download/v{BLOOD}/blood-{BLOOD}-{host}.tar.gz"
    )
    with tempfile.TemporaryDirectory(dir=ROOT) as temp:
        stage = Path(temp) / "blood"
        stage.mkdir(mode=0o755)
        unpack(url, BLOOD_HASHES[host], stage)
        subprocess.run([stage / "blood", "--version"], check=True)
        stage.rename(target)


def install_rgbds(target):
    url = f"https://github.com/gbdev/rgbds/releases/download/v{RGBDS}/rgbds-source.tar.gz"
    with tempfile.TemporaryDirectory(dir=ROOT) as temp:
        unpack(url, RGBDS_HASH, Path(temp))
        source = next(Path(temp).glob("*/Makefile")).parent
        jobs = min(6, os.cpu_count() or 1)
        subprocess.run(
            ["make", f"-j{jobs}", "CXXFLAGS=-O2 -DNDEBUG", *BINARIES], cwd=source, check=True
        )
        stage = Path(temp) / "bin"
        stage.mkdir()
        for name in BINARIES:
            shutil.copy2(source / name, stage / name)
        shutil.copy2(source / "LICENSE", stage)
        stage.rename(target)


def main():
    if not hasattr(tarfile, "data_filter"):
        raise RuntimeError("Python 3.11.4+ with tarfile.data_filter is required")
    ROOT.mkdir(mode=0o755, exist_ok=True)
    blood = ROOT / f"blood-{BLOOD}"
    if not blood.exists():
        install_blood(blood)
    rgbds = ROOT / "rgbds"
    if not rgbds.exists():
        install_rgbds(rgbds)
    for binary, expected in [(blood / "blood", BLOOD), *((rgbds / n, RGBDS) for n in BINARIES)]:
        version = subprocess.check_output([binary, "--version"], text=True).strip()
        if expected not in version:
            raise RuntimeError(f"{binary} reports {version}; expected {expected}")
        print(f"{binary}: {version}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError, tarfile.TarError) as err:
        sys.exit(f"bootstrap: {err}")
