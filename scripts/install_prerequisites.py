"""Install-time checks. Reconstruction itself stays offline.

Prints what the installer includes. ``--fetch-public`` downloads the pinned
Godot archive, the Windows FFmpeg build, and the Windows wheels. A failed
checksum leaves nothing installed. OOOSplat, COLMAP and Brush stay in the
local engine checkout; they are not downloaded here.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve()
for candidate in (HERE.parents[1] / "src", HERE.parents[1]):
    if (candidate / "splatvr_studio").is_dir():
        sys.path.insert(0, str(candidate))
        break

from splatvr_studio.prerequisites import (  # noqa: E402
    GODOT_BYTES,
    GODOT_NAME,
    GODOT_URL,
    requirement_report,
    verify_godot_archive,
)

FFMPEG_NAME = "ffmpeg-n8.1.3-9-g29e619e767-win64-lgpl-shared-8.1.zip"
FFMPEG_URL = (
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/"
    "autobuild-2026-09-30-13-08/" + FFMPEG_NAME
)
FFMPEG_SHA256 = "3e47bda1607740550141e37c0e49d1e5182b34699f15adfd137ee266d346811a"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(8 * 2**20):
            digest.update(block)
    return digest.hexdigest()


def _download(url: str, target: Path, digest: str) -> Path:
    if target.is_file() and _sha256(target) == digest:
        return target
    part = target.with_name(target.name + ".part")
    part.unlink(missing_ok=True)
    with urllib.request.urlopen(url, timeout=180) as response, part.open("wb") as stream:
        while block := response.read(8 * 2**20):
            stream.write(block)
    if _sha256(part) != digest:
        part.unlink(missing_ok=True)
        raise ValueError(f"{target.name} failed its SHA-256 check and was not kept.")
    part.replace(target)
    return target


def _installer_module() -> object:
    path = HERE.parent / "stage-installer.py"
    spec = importlib.util.spec_from_file_location("stage_installer", path)
    if spec is None or spec.loader is None:
        raise ImportError(path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fetch_ffmpeg(destination: Path) -> Path:
    destination.mkdir(parents=True, exist_ok=True)
    return _download(FFMPEG_URL, destination / FFMPEG_NAME, FFMPEG_SHA256)


def _pypi_file_url(project: str, version: str, filename: str) -> str:
    address = f"https://pypi.org/pypi/{project}/{version}/json"
    with urllib.request.urlopen(address, timeout=60) as response:
        document = json.load(response)
    for item in document["urls"]:
        if item["filename"] == filename:
            return str(item["url"])
    raise ValueError(f"PyPI has no {filename}.")


def fetch_wheels(destination: Path) -> list[Path]:
    """Download the Windows wheels the installer copies, then check their pins."""
    installer = _installer_module()
    destination.mkdir(parents=True, exist_ok=True)
    packages = {"numpy": "2.4.6", "pillow": "12.3.0", "tkinterdnd2": "0.7.0"}
    expected = [
        (Path(relative).name, digest)
        for relative, digest, _version in installer.MASKING_WHEELS
    ]
    expected.append((Path(installer.DND_WHEEL[0]).name, installer.DND_WHEEL[1]))
    found: list[Path] = []
    for name, digest in expected:
        project = name.split("-", 1)[0]
        url = _pypi_file_url(project, packages[project], name)
        found.append(_download(url, destination / name, digest))
    return found


def fetch_godot(destination: Path) -> Path:
    destination.mkdir(parents=True, exist_ok=True)
    target = destination / GODOT_NAME
    part = target.with_name(target.name + ".part")
    if target.is_file():
        try:
            verify_godot_archive(target)
        except (OSError, ValueError):
            target.unlink()
        else:
            return target
    part.unlink(missing_ok=True)
    with urllib.request.urlopen(GODOT_URL, timeout=60) as response, part.open("wb") as stream:
        while block := response.read(8 * 2**20):
            stream.write(block)
    try:
        verify_godot_archive(part)
    except (OSError, ValueError):
        part.unlink(missing_ok=True)
        raise
    if part.stat().st_size != GODOT_BYTES:
        part.unlink(missing_ok=True)
        raise ValueError("Godot download was the wrong size.")
    part.replace(target)
    return target


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fetch-godot", action="store_true")
    parser.add_argument("--fetch-public", action="store_true")
    parser.add_argument("--godot-dir", type=Path, default=Path("viewer-bin"))
    parser.add_argument("--tools-dir", type=Path, default=Path(".verify/tools"))
    parser.add_argument("--vendor-dir", type=Path, default=Path(".verify/vendor"))
    args = parser.parse_args()
    for row in requirement_report():
        print(f"{row['status']}: {row['name']} — {row['detail']}", flush=True)
    if args.fetch_godot or args.fetch_public:
        print(f"Downloading pinned Godot 4.3 into {args.godot_dir}", flush=True)
        print(fetch_godot(args.godot_dir), flush=True)
    if args.fetch_public:
        print(fetch_ffmpeg(args.tools_dir), flush=True)
        for wheel in fetch_wheels(args.vendor_dir):
            print(wheel, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
