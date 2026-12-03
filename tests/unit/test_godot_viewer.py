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
    project_text = (project / "project.godot").read_text(encoding="utf-8")
    assert "forward_plus" in project_text and 'rendering/backend="Raster"' in project_text
    script = (project / "scripts/vive_room.gd").read_text(encoding="utf-8")
    assert "XRCamera3D" in (project / "scenes/main.tscn").read_text(encoding="utf-8")
    assert "captureHeightM" in script
    assert "GaussianSplatNode" in script
    assert (project / "addons/gdgs/plugin.cfg").is_file()
    assert 'version="3.3.0"' in (project / "addons/gdgs/plugin.cfg").read_text(encoding="utf-8")
    assert eye_height(project) == 1.65
    monkeypatch.setenv("SPLATVR_GODOT", str(tmp_path / "missing-godot"))
    monkeypatch.setattr("splatvr_studio.godot_viewer.shutil.which", lambda _name: None)
    assert godot_executable() is None
