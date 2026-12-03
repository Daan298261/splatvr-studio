"""A folder that can be copied onto the Vive PC and opened from SteamVR.

SteamVR does the headset connection and the two-base-station tracking. This
folder is the custom application SteamVR launches. Stock Godot can open the
project; Gaussian rendering still needs a GDGS build.

# TODO: pin a GDGS Godot export and place that exe in the viewer folder.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from .godot_viewer import TEMPLATE, prepare_project
from .local_files import local_path
from .vive_package import stage_vive_scene

README = """SplatVR room for the original HTC Vive

Copy this whole folder onto the Vive PC. Steam and SteamVR must already be
installed there. This folder does not install SteamVR, the GPU driver, or the
headset drivers.

1. Connect the headset and turn on both Lighthouse base stations.
2. Start SteamVR once so the room is set up.
3. Double-click Open-in-SteamVR.bat.
4. Put on the headset. The app is registered with SteamVR as "SplatVR Room".
   If it does not appear, add Open-in-SteamVR.bat in Steam as a non-Steam game
   and set SteamVR as its compatibility tool.

The scene is in metres, Y up, with the floor at 0. Eye height is the recording
camera height stored in scene/vive-scene.json.

viewer/ contains Godot's project and the GDGS 3.3.0 plugin. Open-in-SteamVR.bat
starts SPLATVR_GODOT when that variable is set, otherwise viewer\\Godot.exe.
The project selects the GDGS Raster backend.

This folder does not by itself prove stereo, tracking, controllers, or frame time.
"""

BAT = r"""@echo off
setlocal
set "ROOT=%~dp0"
set "MANIFEST=%ROOT%steamvr\splatvr.vrmanifest"
set "VRPATH=%ProgramFiles(x86)%\Steam\steamapps\common\SteamVR\bin\win64\vrpathreg.exe"
if exist "%VRPATH%" (
  "%VRPATH%" addmanifest "%MANIFEST%"
) else (
  echo SteamVR was not found. Install SteamVR, then run this file again.
  echo You can also add this bat in Steam as a non-Steam game.
)
if defined SPLATVR_GODOT (
  start "" "%SPLATVR_GODOT%" --path "%ROOT%viewer"
  exit /b 0
)
if exist "%ROOT%viewer\Godot.exe" (
  start "" "%ROOT%viewer\Godot.exe" --path "%ROOT%viewer"
  exit /b 0
)
echo The room folder is ready at %ROOT%viewer
echo Set SPLATVR_GODOT to a local Godot binary that includes GDGS.
exit /b 0
"""


def _manifest() -> dict[str, object]:
    return {
        "source": "builtin",
        "applications": [
            {
                "app_key": "splatvr.studio.room",
                "launch_type": "binary",
                "binary_path_windows": "..\\Open-in-SteamVR.bat",
                "is_dashboard_overlay": False,
                "strings": {
                    "en_us": {
                        "name": "SplatVR Room",
                        "description": "Open the baked Gaussian room on the Vive through SteamVR.",
                    }
                },
            }
        ],
    }


def write_dropin(scene_dir: Path, destination: Path) -> Path:
    """Copy a baked Vive scene and the viewer into a new folder."""
    scene_dir, destination = local_path(scene_dir), local_path(destination)
    if destination.exists():
        raise FileExistsError(destination)
    ply = scene_dir / "scene.ply"
    manifest = scene_dir / "vive-scene.json"
    if not ply.is_file() or not manifest.is_file():
        raise ValueError("The drop-in needs scene.ply and vive-scene.json.")
    if not TEMPLATE.joinpath("project.godot").is_file():
        raise FileNotFoundError("The Godot viewer project is missing.")
    destination.mkdir(parents=True)
    scene = destination / "scene"
    scene.mkdir()
    shutil.copyfile(ply, scene / "scene.ply")
    shutil.copyfile(manifest, scene / "vive-scene.json")
    prepare_project(destination / "viewer", scene / "scene.ply", scene / "vive-scene.json")
    steam = destination / "steamvr"
    steam.mkdir()
    (steam / "splatvr.vrmanifest").write_text(
        json.dumps(_manifest(), indent=2) + "\n", encoding="utf-8"
    )
    (destination / "Open-in-SteamVR.bat").write_text(BAT, encoding="utf-8", newline="\r\n")
    (destination / "README.txt").write_text(README, encoding="utf-8")
    guide = Path(__file__).resolve().parents[2] / "docs" / "VIVE-HEADSET.txt"
    if guide.is_file():
        shutil.copyfile(guide, destination / "VIVE-HEADSET.txt")
    return destination


def write_dropin_from_result(result: Path, destination: Path, capture_height_cm: object) -> Path:
    """Bake the metric scene, then write the SteamVR folder. The source PLY stays."""
    result, destination = local_path(result), local_path(destination)
    if destination.exists():
        raise FileExistsError(destination)
    staged = destination.with_name(destination.name + "-scene-tmp")
    if staged.exists():
        raise FileExistsError(staged)
    try:
        stage_vive_scene(result, staged, capture_height_cm)
        return write_dropin(staged, destination)
    finally:
        if staged.exists():
            shutil.rmtree(staged)
