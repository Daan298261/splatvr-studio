"""What the installer already carries, and what the Vive PC still has to provide.

The Windows installer includes Python, Tcl/Tk, FFmpeg, COLMAP and Brush.
SteamVR, the GPU driver and the headset tools stay on the machine because
they are not ours to redistribute. Godot 4.3 can be fetched once, at install
time, and is then used offline. That build does not include GDGS.

# TODO: pin a GDGS Godot build before splat rendering can be installed with the app.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

GODOT_URL = (
    "https://github.com/godotengine/godot-builds/releases/download/"
    "4.3-stable/Godot_v4.3-stable_win64.exe.zip"
)
GODOT_NAME = "Godot_v4.3-stable_win64.exe.zip"
GODOT_BYTES = 57_381_972
GODOT_SHA512 = (
    "ad09b7e19949327700dfbe64e35880a2a08091c0751277f5cc21b915e5df9b4f"
    "e93fb43c50d6bdfb9d16b46168592491aa698e0d2dbe9f92132e163dd77b97e1"
)


def requirement_report() -> list[dict[str, str]]:
    return [
        {
            "name": "Python, Tcl/Tk, FFmpeg, COLMAP, Brush",
            "status": "included",
            "detail": "Copied into the Windows installer from the pinned local engines.",
        },
        {
            "name": "LingBot-Map and LingBot-Map v2",
            "status": "install-time download",
            "detail": "Chosen in the desktop. Hash-checked once, then offline.",
        },
        {
            "name": "Godot 4.3",
            "status": "install-time download",
            "detail": "Optional fetch: install_prerequisites.py --fetch-godot. Not GDGS.",
        },
        {
            "name": "GDGS Raster",
            "status": "todo",
            "detail": "No reviewed binary is pinned, so it is not downloaded or bundled.",
        },
        {
            "name": "SteamVR, GPU driver, Vive drivers",
            "status": "host",
            "detail": "Install these on the Vive PC. SplatVR does not download or ship them.",
        },
    ]


def sha512(path: Path) -> str:
    digest = hashlib.sha512()
    with path.open("rb") as stream:
        while block := stream.read(8 * 2**20):
            digest.update(block)
    return digest.hexdigest()


def verify_godot_archive(path: Path) -> None:
    """Reject a Godot zip whose size or SHA-512 is not the pinned 4.3 release."""
    size = path.stat().st_size
    if size != GODOT_BYTES or sha512(path) != GODOT_SHA512:
        raise ValueError("Godot archive failed its size or SHA-512 check; it was not installed.")
