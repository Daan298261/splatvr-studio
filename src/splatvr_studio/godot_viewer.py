"""Prepare the Godot OpenXR project for one baked Vive scene and launch it when Godot is local."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from .local_files import local_path

TEMPLATE = Path(__file__).resolve().parents[2] / "viewer" / "godot"


def godot_executable() -> Path | None:
    override = os.environ.get("SPLATVR_GODOT")
    if override:
        path = Path(override)
        return path if path.is_file() else None
    found = shutil.which("godot")
    if found:
        return Path(found)
    bundled = TEMPLATE / "bin" / ("Godot.exe" if os.name == "nt" else "Godot")
    if bundled.is_file():
        return bundled
    if sys.platform == "darwin":
        for candidate in (
            TEMPLATE / "bin" / "Godot.app" / "Contents" / "MacOS" / "Godot",
            Path("/Applications/Godot.app/Contents/MacOS/Godot"),
            Path.home() / "Applications" / "Godot.app" / "Contents" / "MacOS" / "Godot",
        ):
            if candidate.is_file():
                return candidate
    return None


def prepare_project(destination: Path, scene_ply: Path, manifest: Path) -> Path:
    """Copy the viewer and the baked scene into ``destination``."""
    destination = local_path(destination)
    if destination.exists():
        raise FileExistsError(destination)
    if not TEMPLATE.joinpath("project.godot").is_file():
        raise FileNotFoundError("The Godot viewer project is missing.")
    destination.mkdir(parents=True)
    for relative in ("project.godot", "scenes/main.tscn", "scripts/vive_room.gd"):
        source = TEMPLATE / relative
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    addon = TEMPLATE / "addons" / "gdgs"
    if addon.is_dir():
        shutil.copytree(addon, destination / "addons" / "gdgs")
    shutil.copyfile(local_path(scene_ply), destination / "scene.ply")
    shutil.copyfile(local_path(manifest), destination / "vive-scene.json")
    return destination


def prepare_from_package(package_dir: Path, destination: Path) -> Path:
    """``package_dir`` is an unpacked Vive package with ``scene.ply`` and ``vive-scene.json``."""
    package_dir = local_path(package_dir)
    return prepare_project(
        destination,
        package_dir / "scene.ply",
        package_dir / "vive-scene.json",
    )


def launch(project: Path) -> subprocess.Popen[bytes] | None:
    """Start the local Godot binary. Returns None when no binary is installed."""
    binary = godot_executable()
    if binary is None:
        return None
    return subprocess.Popen(  # noqa: S603 - explicit local binary and fixed arguments
        [str(binary), "--path", str(local_path(project))],
        cwd=local_path(project),
    )


def eye_height(project: Path) -> float:
    document = json.loads((local_path(project) / "vive-scene.json").read_text("utf-8"))
    return float(document["captureHeightM"])
