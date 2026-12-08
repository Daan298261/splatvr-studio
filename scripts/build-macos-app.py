"""Build a local Finder app against a prepared, local macOS engine and Python."""

import argparse
import json
import os
import platform
import plistlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from reconstruct import engine_root, engine_tools, macos_engine_directory

from splatvr_studio.build_info import BUILD_NUMBER

ROOT = Path(__file__).resolve().parents[1]
APP = "SplatVR Studio.app"
LAUNCHER = """#!/bin/bash
set -euo pipefail
resources="$(cd "$(dirname "$0")/../Resources" && pwd -P)"
IFS= read -r python < "$resources/python-path"
IFS= read -r backend < "$resources/backend-path"
IFS= read -r ffprobe < "$resources/ffprobe-path"
export PYTHONPATH="$resources/src"
export PYTHONNOUSERSITE=1
export SPLATVR_FFPROBE="$ffprobe"
exec "$python" "$resources/scripts/desktop.py" --upstream "$backend" "$@"
"""


def stage(
    destination: Path, python: Path, backend: Path, arch: str, *, build_number: str = "1"
) -> None:
    """Stage only app code, never archives, upstream binaries, or user content."""
    if arch not in {"arm64", "x86_64"}:
        raise ValueError(f"Unsupported macOS architecture: {arch}")
    if not BUILD_NUMBER.fullmatch(build_number):
        raise ValueError(f"Invalid macOS bundle build number: {build_number}")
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
    ffprobe = macos_engine_directory(backend, arch) / "bin" / "ffprobe"
    (resources / "ffprobe-path").write_text(f"{ffprobe}\n", encoding="utf-8")
    with (contents / "Info.plist").open("wb") as stream:
        plistlib.dump(
            {
                "CFBundleExecutable": executable.name,
                "CFBundleIdentifier": "com.splatvr.studio",
                "CFBundleName": "SplatVR Studio",
                "CFBundlePackageType": "APPL",
                "CFBundleVersion": build_number,
                "CFBundleShortVersionString": "0.1.0",
                "LSMinimumSystemVersion": "15.0",
                "LSArchitecturePriority": [arch],
                "LSRequiresNativeExecution": True,
            },
            stream,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("upstream", type=Path)
    parser.add_argument("destination", type=Path, help="New directory for the .app")
    parser.add_argument("--build-number", default="1", help="Build number shown in the app")
    args = parser.parse_args()
    mac_ver = platform.mac_ver()[0]
    arch = platform.machine()
    if (
        sys.platform != "darwin"
        or arch not in {"arm64", "x86_64"}
        or not mac_ver
        or int(mac_ver.split(".")[0]) < 15
    ):
        parser.error("Use a native Intel or Apple Silicon Mac with macOS 15 or newer.")
    backend = args.upstream.resolve(strict=True)
    python = Path(sys.executable)
    if any("\n" in str(path) or "\r" in str(path) for path in (backend, python)):
        parser.error("Engine and Python paths cannot contain line breaks.")
    local_tools = engine_tools(backend)
    # Verify the engine executables actually include the current architecture.
    for executable in local_tools.values():
        subprocess.run(["/usr/bin/lipo", str(executable), "-verify_arch", arch], check=True)
    health = subprocess.run(
        [str(local_tools["ooosplatCli"]), "--engine-dir", str(engine_root(backend)), "health"],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    statuses = json.loads(health.stdout)
    if not statuses or not all(status["canStart"] for status in statuses):
        parser.error(f"One or more local engines failed preflight: {health.stdout}")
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
        stage(bundle, python, backend, arch, build_number=args.build_number)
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
