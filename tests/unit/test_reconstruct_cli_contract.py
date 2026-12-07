import json
import struct
import sys
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from splatvr_studio import __main__ as cli
from splatvr_studio.reconstruction import file_sha256, project_source, sources_support_erp
from tests.unit.test_ply import GAUSSIAN, SPARSE, write_fixture
from tests.unit.test_vive_package import _result


def invoke(monkeypatch: pytest.MonkeyPatch, *args: str | Path) -> int:
    monkeypatch.setattr(sys, "argv", ["splatvr-studio", *map(str, args)])
    return cli.main()


def test_import_sources_recursion_and_single_source_rule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for label, colour, alternate in (("red", "red", "orange"), ("blue", "blue", "cyan")):
        folder = tmp_path / label / "weekend"
        folder.mkdir(parents=True)
        Image.new("RGB", (64, 32), colour).save(folder / "frame.png")
        Image.new("RGB", (64, 32), alternate).save(folder / "frame2.png")
    project = tmp_path / "imported project"
    assert (
        invoke(
            monkeypatch,
            "import-sources",
            project,
            tmp_path / "red",
            tmp_path / "blue",
            "--recursive",
        )
        == 0
    )
    assert Path(capsys.readouterr().out.strip()) == project / "project.json"
    with pytest.raises(ValueError, match="single-clip"):
        project_source(project)


def test_cli_scene_pack_unpack_and_fail_without_clobbering(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    result = tmp_path / "result"
    result.mkdir()
    scene, cloud = result / "scene.ply", result / "points_sparse.ply"
    write_fixture(scene, GAUSSIAN, struct.pack("<14f", *range(14)))
    write_fixture(cloud, SPARSE, struct.pack("<3f3B", 1, 2, 3, 10, 20, 30))
    (result / "exports.json").write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "scene": {"path": scene.name, "sha256": file_sha256(scene), "vertices": 1},
                "points": {"path": cloud.name, "sha256": file_sha256(cloud), "vertices": 1},
            }
        )
    )
    archive, unpacked = tmp_path / "case.zip", tmp_path / "restored"
    assert invoke(monkeypatch, "pack-scene", result, archive) == 0
    assert Path(capsys.readouterr().out.strip()) == archive
    original = archive.read_bytes()
    assert invoke(monkeypatch, "pack-scene", result, archive) == 1
    assert capsys.readouterr().err and archive.read_bytes() == original
    assert invoke(monkeypatch, "unpack-scene", archive, unpacked) == 0
    assert Path(capsys.readouterr().out.strip()) == unpacked
    assert (unpacked / scene.name).read_bytes() == scene.read_bytes()
    assert (unpacked / cloud.name).read_bytes() == cloud.read_bytes()


@pytest.mark.parametrize("command", ["pack-vive", "pack-vive-folder"])
def test_cli_applies_recorded_camera_height_to_vive_artifact(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: str,
) -> None:
    import zipfile

    source = _result(tmp_path, gaussian=True)
    target = tmp_path / ("case.zip" if command == "pack-vive" else "dropin")
    assert invoke(monkeypatch, command, source, target, "--height-cm", "170") == 0
    assert Path(capsys.readouterr().out.strip()) == target
    if target.is_file():
        with zipfile.ZipFile(target) as package:
            info = json.loads(package.read("vive-scene.json"))
    else:
        matches = list(target.rglob("vive-scene.json"))
        assert len(matches) == 2
        assert matches[0].read_bytes() == matches[1].read_bytes()
        info = json.loads(matches[0].read_text())
    assert info["captureHeightM"] == pytest.approx(1.7)
    assert info["roomScale"] == pytest.approx(0.85)


@pytest.mark.parametrize(
    ("photo", "video", "expected"),
    [
        ({"resolutions": ["1024x512", "1280x640"]}, {"width": 1024, "height": 512}, True),
        ({"resolutions": []}, {}, False),
        ({"resolutions": [None]}, {}, False),
        ({"resolutions": ["ERRx512"]}, {}, False),
        ({"resolutions": ["32x16"]}, {}, False),
        ({"resolutions": ["2048x1024", "1200x900"]}, {}, False),
        ({"resolutions": ["1024x512"]}, {"width": 1024}, False),
        (
            {"resolutions": ["1024x512"]},
            {"width": 1024, "height": 512, "rotationDegrees": 90},
            False,
        ),
    ],
)
def test_projection_classification_validates_every_photo_and_video(
    tmp_path: Path, photo: dict[str, Any], video: dict[str, Any], expected: bool
) -> None:
    folder = tmp_path / "photos"
    folder.mkdir()
    assert sources_support_erp([folder, tmp_path / "clip.mp4"], [photo, video]) is expected
