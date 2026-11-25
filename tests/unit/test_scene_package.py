import json
import stat
import struct
import zipfile
from pathlib import Path

import pytest

from splatvr_studio.reconstruction import file_sha256
from splatvr_studio.scene_package import export_package, unpack_package
from tests.unit.test_ply import GAUSSIAN, SPARSE, write_fixture


@pytest.mark.parametrize("zip64", [False, True])
def test_package_preserves_paired_outputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, zip64: bool
) -> None:
    if zip64:
        # Exercise the standard ZIP64 writer and reader without allocating a multi-GiB fixture.
        monkeypatch.setattr(zipfile, "ZIP64_LIMIT", 100)
    result = tmp_path / "result"
    result.mkdir()
    scene, cloud = result / "scene.ply", result / "points_sparse.ply"
    write_fixture(scene, GAUSSIAN, struct.pack("<14f", *range(14)))
    write_fixture(cloud, SPARSE, struct.pack("<3f3B", 1, 2, 3, 128, 128, 128))
    exports = {
        "schemaVersion": 1,
        "scene": {"path": scene.name, "sha256": file_sha256(scene), "vertices": 1},
        "points": {"path": cloud.name, "sha256": file_sha256(cloud), "vertices": 1},
    }
    (result / "exports.json").write_text(json.dumps(exports), encoding="utf-8")
    archive = tmp_path / "scene.zip"
    export_package(result, archive)
    target = tmp_path / "restored"
    unpack_package(archive, target)
    assert (target / scene.name).read_bytes() == scene.read_bytes()
    assert (target / cloud.name).read_bytes() == cloud.read_bytes()
    assert (target / "scene-package.json").is_file()
    with pytest.raises(FileExistsError):
        unpack_package(archive, target)
    with pytest.raises(FileExistsError):
        export_package(result, archive)

    with zipfile.ZipFile(archive) as clean:
        members = {name: clean.read(name) for name in clean.namelist()}
    for reason in ("checksum", "version", "symlink"):
        tampered = tmp_path / f"{reason}.zip"
        with zipfile.ZipFile(tampered, "w") as package:
            for name, original in members.items():
                entry = zipfile.ZipInfo(name)
                data = original
                if reason == "checksum" and name == scene.name:
                    data = data[:-1] + b"\x3f"
                if reason == "version" and name == "scene-package.json":
                    manifest = json.loads(data)
                    manifest["schemaVersion"] = 99
                    data = json.dumps(manifest).encode()
                if reason == "symlink" and name == scene.name:
                    entry.create_system = 3
                    entry.external_attr = stat.S_IFLNK << 16
                package.writestr(entry, data)
        with pytest.raises(ValueError, match=r"checksum|version|member type"):
            unpack_package(tampered, tmp_path / "rejected")
        assert not (tmp_path / "rejected").exists()

    scene.write_bytes(b"overwritten")
    with pytest.raises(ValueError):
        export_package(result, tmp_path / "bad.zip")
    assert not (tmp_path / "bad.zip").exists()


@pytest.mark.parametrize("name", ["../escape.ply", "C:/outside.ply", "payload.exe"])
def test_package_rejects_unknown_entries(tmp_path: Path, name: str) -> None:
    archive = tmp_path / "bad.zip"
    with zipfile.ZipFile(archive, "w") as package:
        package.writestr(name, b"not a scene")
        package.writestr("scene-package.json", b"{}")
        package.writestr("points_sparse.ply", b"not a point cloud")
    with pytest.raises(ValueError, match="entries"):
        unpack_package(archive, tmp_path / "restored")
    assert not (tmp_path / "restored").exists()


def test_archive_directory_and_json_are_bounded(tmp_path: Path) -> None:
    from splatvr_studio.scene_package import MAX_MANIFEST, check_archive_directory, read_manifest

    archive = tmp_path / "good-directory.zip"
    with zipfile.ZipFile(archive, "w") as package:
        for name in ("scene-package.json", "scene.ply", "points_sparse.ply"):
            package.writestr(name, b"content")
    data = bytearray(archive.read_bytes())
    directory_offset = struct.unpack_from("<I", data, len(data) - 6)[0]
    unsupported = tmp_path / "unsupported-directory.zip"
    new_version = data.copy()
    struct.pack_into("<H", new_version, directory_offset + 6, 255)
    unsupported.write_bytes(new_version)
    with pytest.raises(ValueError, match="corrupted scene ZIP"):
        unpack_package(unsupported, tmp_path / "unsupported")
    assert not (tmp_path / "unsupported").exists()
    struct.pack_into("<I", data, len(data) - 10, MAX_MANIFEST + 10)
    archive.write_bytes(data)
    with archive.open("rb") as stream, pytest.raises(ValueError, match="directory extent"):
        check_archive_directory(stream)
    with pytest.raises(ValueError, match="nested too deeply"):
        read_manifest(b"[" * 5000 + b"]" * 5000)
    with pytest.raises(ValueError, match="duplicate"):
        read_manifest(b'{"schemaVersion":1,"schemaVersion":2}')
