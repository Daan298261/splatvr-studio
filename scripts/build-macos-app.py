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
import zipfile
from pathlib import Path

from reconstruct import engine_root, engine_tools, macos_engine_directory

from splatvr_studio.build_info import BUILD_NUMBER

ROOT = Path(__file__).resolve().parents[1]
APP = "SplatVR Studio.app"
TKDND_WHEEL = ROOT / ".verify" / "vendor" / "tkinterdnd2-0.7.0-py3-none-any.whl"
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
BUNDLED_LAUNCHER = """#!/bin/bash
set -euo pipefail
resources="$(cd "$(dirname "$0")/../Resources" && pwd -P)"
backend="$resources/backend"
if [[ -d "$backend/engines/macos/x86_64/.pixi/envs/default" ]]; then
    engine="$backend/engines/macos/x86_64/.pixi/envs/default"
elif [[ -d "$backend/engines/macos/arm64" ]]; then
    engine="$backend/engines/macos/arm64"
else
    echo "Bundled macOS engine is missing." >&2
    exit 1
fi
python=""
for candidate in python3.15 python3.14 python3.13 python3.12 python3.11 python3; do
    if [[ -x "$engine/bin/$candidate" ]]; then
        python="$engine/bin/$candidate"
        break
    fi
done
if [[ -z "$python" ]]; then
    IFS= read -r python < "$resources/python-path"
    if [[ "$python" != /* ]]; then
        python="$resources/$python"
    fi
fi
unset PYTHONHOME PYTHONPATH PYTHONSTARTUP
export PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="$resources/src"
if [[ -d "$engine/lib/tcl8.6" ]]; then
    export TCL_LIBRARY="$engine/lib/tcl8.6" TK_LIBRARY="$engine/lib/tk8.6"
fi
if [[ -d "$engine/lib/qt6/plugins" ]]; then
    export QT_PLUGIN_PATH="$engine/lib/qt6/plugins"
fi
export SPLATVR_FFPROBE="$engine/bin/ffprobe"
if [[ "${1:-}" == "--check" ]]; then
    "$python" -c 'import tkinter as tk; r=tk.Tk(); r.withdraw(); r.destroy()'
    exec "$backend/src-tauri/target/debug/splatstudio" --engine-dir "$engine" health
fi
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
                "NSSupportsAutomaticGraphicsSwitching": False,
            },
            stream,
        )


def runtime_python(backend: Path, arch: str, fallback: Path) -> Path:
    """Prefer the engine's own Python when the Intel pixi runtime is present."""
    engine = macos_engine_directory(backend, arch)
    for name in ("python3.15", "python3.14", "python3.13", "python3.12", "python3.11", "python3"):
        candidate = engine / "bin" / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    return fallback


def copy_tkdnd(resources: Path, arch: str) -> None:
    """Vendor the matching tkdnd build from the pinned local wheel when it is present."""
    if not TKDND_WHEEL.is_file():
        return
    build = "osx-arm64" if arch == "arm64" else "osx-x64"
    destination = resources / "src" / "vendor" / "tkdnd"
    destination.mkdir(parents=True, exist_ok=True)
    prefix = f"tkinterdnd2/tkdnd/{build}/"
    with zipfile.ZipFile(TKDND_WHEEL) as bundle:
        for member in bundle.infolist():
            if member.is_dir() or not member.filename.startswith(prefix):
                continue
            target = destination / Path(member.filename).name
            target.write_bytes(bundle.read(member))


def copy_godot(resources: Path) -> None:
    source = ROOT / ".verify" / "tools" / "godot-mac" / "Godot.app" / "Contents" / "MacOS" / "Godot"
    if not source.is_file():
        return
    destination = resources / "viewer" / "godot" / "bin"
    destination.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination / "Godot")
    (destination / "Godot").chmod(0o755)


def source_revision() -> str:
    result = subprocess.run(
        ["/usr/bin/git", "-C", str(ROOT), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    return result.stdout.strip() if result.returncode == 0 else ""


def bundle_app(
    destination: Path,
    python: Path,
    backend: Path,
    arch: str,
    *,
    build_number: str = "1",
) -> None:
    """Stage a self-contained Finder app with the backend copied into Resources."""
    stage(destination, python, backend, arch, build_number=build_number)
    contents = destination / "Contents"
    resources = contents / "Resources"
    bundled_backend = resources / "backend"
    shutil.copytree(
        backend,
        bundled_backend,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        dirs_exist_ok=False,
    )
    engine = macos_engine_directory(bundled_backend, arch)
    python = runtime_python(bundled_backend, arch, python)
    try:
        recorded_python = python.relative_to(bundled_backend)
        recorded_python = Path("backend") / recorded_python
    except ValueError:
        recorded_python = python
    (contents / "MacOS" / "SplatVRStudio").write_text(BUNDLED_LAUNCHER, encoding="utf-8")
    (contents / "MacOS" / "SplatVRStudio").chmod(0o755)
    (resources / "python-path").write_text(f"{recorded_python}\n", encoding="utf-8")
    (resources / "backend-path").write_text("backend\n", encoding="utf-8")
    (resources / "engine-path").write_text(f"{engine.relative_to(resources)}\n", encoding="utf-8")
    (resources / "ffprobe-path").write_text(
        f"{(engine / 'bin' / 'ffprobe').relative_to(resources)}\n", encoding="utf-8"
    )
    copy_tkdnd(resources, arch)
    copy_godot(resources)
    info_path = contents / "Info.plist"
    with info_path.open("rb") as stream:
        info = plistlib.load(stream)
    info["CFBundleIdentifier"] = (
        "com.splatvr.studio.intelpreview" if arch == "x86_64" else "com.splatvr.studio"
    )
    revision = source_revision()
    if revision:
        info["SplatVRSourceRevision"] = revision
    with info_path.open("wb") as stream:
        plistlib.dump(info, stream)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("upstream", type=Path)
    parser.add_argument("destination", type=Path, help="New directory for the .app")
    parser.add_argument("--build-number", default="1", help="Build number shown in the app")
    parser.add_argument(
        "--reference-local",
        action="store_true",
        help="Point the app at the existing local Python and engine instead of bundling them",
    )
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
    python = runtime_python(backend, arch, Path(sys.executable))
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
        staged = Path(tmp) / APP
        if args.reference_local:
            stage(staged, python, backend, arch, build_number=args.build_number)
        else:
            bundle_app(staged, python, backend, arch, build_number=args.build_number)
        subprocess.run(
            ["/usr/bin/plutil", "-lint", str(staged / "Contents/Info.plist")],
            check=True,
            timeout=10,
        )
        destination.mkdir()  # refuses to overwrite an existing destination
        os.rename(staged, destination / APP)
    print(destination / APP)


if __name__ == "__main__":
    main()
