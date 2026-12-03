"""Write the Vive folder zip and the headset guide into dist/.

The zip is the drop-in folder. A reconstructed scene replaces the placeholder
when Save Vive folder or pack-vive-folder is used.
"""

from __future__ import annotations

import json
import shutil
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1] / "src"))

from splatvr_studio.prerequisites import GODOT_NAME, verify_godot_archive  # noqa: E402
from splatvr_studio.steamvr_dropin import write_dropin  # noqa: E402


def _add_godot(viewer: Path) -> None:
    archive = HERE.parents[1] / "viewer-bin" / GODOT_NAME
    if not archive.is_file():
        return
    verify_godot_archive(archive)
    with zipfile.ZipFile(archive) as package:
        names = []
        for name in package.namelist():
            lowered = name.lower()
            usable = lowered.endswith(".exe") and not lowered.endswith("_console.exe")
            if usable and ".." not in name:
                names.append(name)
        if len(names) == 1:
            (viewer / "Godot.exe").write_bytes(package.read(names[0]))


def build(destination: Path) -> Path:
    destination.mkdir(parents=True, exist_ok=True)
    scene = destination / "placeholder-scene"
    if scene.exists():
        shutil.rmtree(scene)
    scene.mkdir()
    (scene / "scene.ply").write_bytes(b"placeholder-ply")
    (scene / "vive-scene.json").write_text(
        json.dumps({"captureHeightM": 1.65, "schemaVersion": 1}), encoding="utf-8"
    )
    folder = destination / "SplatVR-Room"
    if folder.exists():
        shutil.rmtree(folder)
    write_dropin(scene, folder)
    _add_godot(folder / "viewer")
    archive = destination / "SplatVR-Vive-headset.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED) as package:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                package.write(path, path.relative_to(folder.parent).as_posix())
    guide = HERE.parents[1] / "docs" / "VIVE-HEADSET.txt"
    text = guide.read_text(encoding="utf-8")
    (destination / "VIVE-HEADSET.txt").write_text(text, encoding="utf-8")
    return archive


def main() -> int:
    archive = build(Path("dist"))
    print(archive)
    return 0


if __name__ == "__main__":
    sys.exit(main())
