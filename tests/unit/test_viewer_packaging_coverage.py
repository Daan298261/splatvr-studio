import json
import stat
import struct
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import pytest

from splatvr_studio.reconstruction import file_sha256
from splatvr_studio.vive_package import export_vive_package, unpack_vive_package
from tests.unit.test_cli_additional_coverage import run_cli
from tests.unit.test_ply import SPARSE, write_fixture
from tests.unit.test_vive_package import _result


def test_scene_archive_cli_round_trip_and_refuses_to_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    result = _result(tmp_path, gaussian=True)
    scene = result / "scene.ply"
    original = scene.read_bytes()
    points = result / "points_sparse.ply"
    write_fixture(points, SPARSE, struct.pack("<3f3B", 1, 2, 3, 10, 20, 30))
    manifest = {
        "schemaVersion": 1,
        "scene": {"path": scene.name, "sha256": file_sha256(scene), "vertices": 1},
        "points": {"path": points.name, "sha256": file_sha256(points), "vertices": 1},
    }
    (result / "exports.json").write_text(json.dumps(manifest), encoding="utf-8")
    archive, target = tmp_path / "scene.zip", tmp_path / "restored"

    assert run_cli(monkeypatch, "pack-scene", result, archive) == 0
    assert Path(capsys.readouterr().out.strip()) == archive
    assert run_cli(monkeypatch, "unpack-scene", archive, target) == 0
    assert Path(capsys.readouterr().out.strip()) == target

    assert run_cli(monkeypatch, "unpack-scene", archive, target) == 1
    assert str(target) in capsys.readouterr().err
    assert (target / scene.name).read_bytes() == original
    assert scene.read_bytes() == original
    assert (target / points.name).read_bytes() == points.read_bytes()


@pytest.mark.parametrize(
    ("case", "message"),
    [
        ("extra-file", "archive entries"),
        ("wrong-member", "archive entries"),
        ("bad-target", "Unsupported Vive package"),
        ("bad-hash", "checksum"),
        ("bad-height", "camera height"),
        ("no-assets", "assets are missing"),
        ("wrong-asset-path", "invalid scene asset"),
        ("compressed", "member type"),
        ("symlink", "member type"),
        ("truncated", "Invalid or corrupted"),
        ("comment", "directory format"),
    ],
)
def test_untrusted_vive_zip_fails_without_publishing(
    tmp_path: Path, case: str, message: str
) -> None:
    source = export_vive_package(_result(tmp_path, gaussian=True), tmp_path / "good.zip", 165)
    with ZipFile(source) as valid:
        payload = valid.read("scene.ply")
        doc = json.loads(valid.read("vive-scene.json"))

    if case == "bad-target":
        doc["target"] = "not-a-vive-target"
    elif case == "bad-hash":
        doc["assets"]["scene"]["sha256"] = "0" * 64
    elif case == "bad-height":
        doc["captureHeightM"] = True
    elif case == "no-assets":
        doc.pop("assets")
    elif case == "wrong-asset-path":
        doc["assets"]["scene"]["path"] = "foreign.ply"

    archive = tmp_path / "bad.zip"
    with ZipFile(archive, "w") as damaged:
        damaged.writestr("vive-scene.json", json.dumps(doc))
        name = "../scene.ply" if case == "wrong-member" else "scene.ply"
        entry = ZipInfo(name)
        if case == "symlink":
            entry.create_system = 3
            entry.external_attr = stat.S_IFLNK << 16
        elif case == "compressed":
            entry.compress_type = ZIP_DEFLATED
        damaged.writestr(entry, payload)
        if case == "extra-file":
            damaged.writestr("untrusted.txt", b"unwanted")
        if case == "comment":
            damaged.comment = b"unexpected"
    if case == "truncated":
        archive.write_bytes(b"PK")

    target = tmp_path / "restored"
    with pytest.raises((TypeError, ValueError), match=message):
        unpack_vive_package(archive, target)
    assert not target.exists()
    assert not (tmp_path / "scene.ply").exists()
    assert not list(tmp_path.glob(".vive-unpack-*"))
    assert unpack_vive_package(source, tmp_path / "verified").is_dir()


def test_zip64_archive_round_trip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import zipfile

    monkeypatch.setattr(zipfile, "ZIP64_LIMIT", 100)
    result = _result(tmp_path, gaussian=True)
    archive = export_vive_package(result, tmp_path / "large.zip", 165)
    assert b"PK\x06\x06" in archive.read_bytes()
    restored = unpack_vive_package(archive, tmp_path / "restored")
    manifest = json.loads((restored / "vive-scene.json").read_text(encoding="utf-8"))
    assert file_sha256(restored / "scene.ply") == manifest["assets"]["scene"]["sha256"]


def test_viewer_launch_prefers_only_verified_local_candidates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os
    from unittest.mock import patch

    from splatvr_studio import godot_viewer

    template = tmp_path / "template"
    bundled = template / "bin" / ("Godot.exe" if os.name == "nt" else "Godot")
    bundled.parent.mkdir(parents=True)
    monkeypatch.setattr(godot_viewer, "TEMPLATE", template)
    monkeypatch.delenv("SPLATVR_GODOT", raising=False)
    project = tmp_path / "prepared room"
    project.mkdir()

    with (
        patch("splatvr_studio.godot_viewer.shutil.which", return_value=None) as path_lookup,
        patch("splatvr_studio.godot_viewer.subprocess.Popen") as start,
    ):
        assert godot_viewer.launch(project) is None
        start.assert_not_called()
        bundled.touch()
        assert godot_viewer.launch(project) is start.return_value
        start.assert_called_once_with([str(bundled), "--path", str(project)], cwd=project)

        path_install = tmp_path / "path-godot"
        path_install.touch()
        path_lookup.return_value = str(path_install)
        assert godot_viewer.godot_executable() == path_install

        override = tmp_path / "preferred-godot"
        override.touch()
        monkeypatch.setenv("SPLATVR_GODOT", str(override))
        assert godot_viewer.godot_executable() == override
        monkeypatch.setenv("SPLATVR_GODOT", str(tmp_path / "missing"))
        assert godot_viewer.launch(project) is None
        assert start.call_count == 1
