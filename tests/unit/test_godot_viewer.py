import json
from pathlib import Path

import pytest

from splatvr_studio.godot_viewer import eye_height, godot_executable, prepare_from_package


def test_prepared_project_uses_the_capture_height(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scene = tmp_path / "scene"
    scene.mkdir()
    (scene / "scene.ply").write_bytes(b"ply")
    (scene / "vive-scene.json").write_text(
        json.dumps({"captureHeightM": 1.65}), encoding="utf-8"
    )
    project = prepare_from_package(scene, tmp_path / "godot")
    assert (project / "project.godot").read_text(encoding="utf-8").find("gl_compatibility") > 0
    script = (project / "scripts/vive_room.gd").read_text(encoding="utf-8")
    assert "XRCamera3D" in (project / "scenes/main.tscn").read_text(encoding="utf-8")
    assert "captureHeightM" in script
    assert eye_height(project) == 1.65
    monkeypatch.setenv("SPLATVR_GODOT", str(tmp_path / "missing-godot"))
    monkeypatch.setattr("splatvr_studio.godot_viewer.shutil.which", lambda _name: None)
    assert godot_executable() is None
