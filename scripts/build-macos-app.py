"""Build a local Finder app against a prepared, local macOS engine and Python."""

import argparse
import os
import platform
import plistlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from reconstruct import engine_tools

ROOT = Path(__file__).resolve().parents[1]
APP = "SplatVR Studio.app"
LAUNCHER = """#!/bin/bash
set -euo pipefail
resources="$(cd "$(dirname "$0")/../Resources" && pwd -P)"
IFS= read -r python < "$resources/python-path"
IFS= read -r backend < "$resources/backend-path"
export PYTHONPATH="$resources/src"
export PYTHONNOUSERSITE=1
export SPLATVR_FFPROBE="$backend/engines/macos/arm64/bin/ffprobe"
exec "$python" "$resources/scripts/desktop.py" --upstream "$backend" "$@"
"""


def stage(destination: Path, python: Path, backend: Path) -> None:
    """Stage only app code, never archives, upstream binaries, or user content."""
    contents = destination / "Contents"
    resources = contents / "Resources"
    executable = contents / "MacOS" / "SplatVRStudio"
    executable.parent.mkdir(parents=True)
    for folder in ("src", "scripts", "viewer"):
        shutil.copytree(
            ROOT / folder,
            resources / folder,
            ignore=shutil.ignore_patterns("__pycache__", "bin", "*.pyc"),
        )
    executable.write_text(LAUNCHER, encoding="utf-8")
    executable.chmod(0o755)
    (resources / "python-path").write_text(f"{python}\n", encoding="utf-8")
    (resources / "backend-path").write_text(f"{backend}\n", encoding="utf-8")
    with (contents / "Info.plist").open("wb") as stream:
        plistlib.dump(
            {
                "CFBundleExecutable": executable.name,
                "CFBundleIdentifier": "com.splatvr.studio",
                "CFBundleName": "SplatVR Studio",
                "CFBundlePackageType": "APPL",
                "CFBundleVersion": "1",
                "CFBundleShortVersionString": "0.1.0",
                "LSMinimumSystemVersion": "15.0",
                "LSArchitecturePriority": ["arm64"],
                "LSRequiresNativeExecution": True,
            },
            stream,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("upstream", type=Path)
    parser.add_argument("destination", type=Path, help="New directory for the .app")
    args = parser.parse_args()
    mac_ver = platform.mac_ver()[0]
    if (
        sys.platform != "darwin"
        or platform.machine() != "arm64"
        or not mac_ver
        or int(mac_ver.split(".")[0]) < 15
    ):
        parser.error("Use an Apple Silicon Mac with macOS 15 or newer.")
    backend = args.upstream.resolve(strict=True)
    python = Path(sys.executable)
    if any("\n" in str(path) or "\r" in str(path) for path in (backend, python)):
        parser.error("Engine and Python paths cannot contain line breaks.")
    engine_tools(backend)
    if not (backend / ".cache/html-viewer/runtime.js").is_file():
        parser.error("The offline viewer runtime is missing; see docs/MACOS.md.")
    subprocess.run(
        [str(python), "-c", "import tkinter as tk; r=tk.Tk(); r.withdraw(); r.destroy()"],
        check=True,
        timeout=30,
    )
    destination = args.destination.absolute()
    with tempfile.TemporaryDirectory(prefix=".splatvr-macos-", dir=destination.parent) as tmp:
        bundle = Path(tmp) / APP
        stage(bundle, python, backend)
        subprocess.run(
            ["/usr/bin/plutil", "-lint", str(bundle / "Contents/Info.plist")],
            check=True,
            timeout=10,
        )
        destination.mkdir()  # refuses to overwrite an existing destination
        os.rename(bundle, destination / APP)
    print(destination / APP)


if __name__ == "__main__":
    main()
