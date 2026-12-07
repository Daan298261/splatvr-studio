import hashlib
import json
import shutil
import struct
from pathlib import Path
from typing import Any

import pytest

from splatvr_studio.room_scale import camera_centers
from splatvr_studio.steamvr_dropin import write_dropin_from_result
from splatvr_studio.vive_package import export_vive_package, unpack_vive_package
from tests.unit.test_vive_package import _result


def write_camera_binary(path: Path, height: float = 2.0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(
        struct.pack("<Qi7di", 1, 1, 1, 0, 0, 0, 0, height, 0, 1)
        + b"frame.jpg\0"
        + struct.pack("<Q", 0)
    )


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def manifest_from(result: Path) -> dict[str, Any]:
    doc: dict[str, Any] = json.loads((result / "exports.json").read_text("utf-8"))
    return doc


def publish_fixture(result: Path, kind: str) -> dict[str, Any]:
    doc = manifest_from(result)
    if kind == "colmap":
        (result / "transforms.json").unlink()
        attachment = result / "images.bin"
        write_camera_binary(attachment)
        fmt, world = "colmap-images-bin", "colmap-reconstruction"
        doc["sourceModelSha256"] = {"images.bin": sha(attachment)}
    else:
        attachment = result / "transforms.json"
        fmt, world = "nerfstudio-transforms", "lingbot-map-prediction"
    doc["coordinateFrame"] = {"world": world}
    doc["cameraPoses"] = {
        "path": attachment.name,
        "format": fmt,
        "count": 1,
        "sha256": sha(attachment),
        "world": world,
    }
    write_manifest(result, doc)
    return doc


def write_manifest(result: Path, doc: dict[str, Any]) -> None:
    (result / "exports.json").write_text(json.dumps(doc), encoding="utf-8")


@pytest.mark.parametrize("kind", ["colmap", "lingbot"])
def test_detached_result_carries_the_correct_camera_pose_into_both_outputs(
    tmp_path: Path, kind: str
) -> None:
    source = _result(tmp_path, gaussian=True)
    document = publish_fixture(source, kind)
    standalone = tmp_path / "detached" / "portable result"
    shutil.copytree(source, standalone)
    assert not (standalone.parent / "work").exists()
    assert camera_centers(standalone) == [(0.0, 2.0, 0.0)]
    initial = sha(standalone / "scene.ply")
    archive = export_vive_package(standalone, tmp_path / "export.zip", 165)
    unpacked = unpack_vive_package(archive, tmp_path / "unpacked")
    info = json.loads((unpacked / "vive-scene.json").read_text("utf-8"))
    assert info["roomScale"] == pytest.approx(0.825)
    assert info["coordinateFrame"]["source"] == document["coordinateFrame"]["world"]
    dropin = write_dropin_from_result(standalone, tmp_path / "steamvr", 165)
    assert (dropin / "viewer/vive-scene.json").is_file()
    assert sha(standalone / "scene.ply") == initial == sha(source / "scene.ply")


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("path", "../transforms.json"),
        ("format", "colmap-images-bin"),
        ("world", "unknown-space"),
        ("sha256", "0" * 64),
        ("count", 2),
        ("count", True),
    ],
)
def test_declared_pose_errors_do_not_fall_back_to_other_local_pose_files(
    tmp_path: Path, key: str, value: object
) -> None:
    result = _result(tmp_path, gaussian=True)
    document = publish_fixture(result, "lingbot")
    write_camera_binary(result / "images.bin")  # tempting but belongs to the wrong world
    document["cameraPoses"][key] = value
    write_manifest(result, document)
    with pytest.raises(ValueError):
        camera_centers(result)


def test_missing_declared_file_routes_to_no_export_not_faux_scale(tmp_path: Path) -> None:
    result = _result(tmp_path, gaussian=True)
    publish_fixture(result, "colmap")
    (result / "images.bin").unlink()
    write_camera_binary(tmp_path / "work" / "colmap" / "authoritative" / "images.bin")
    with pytest.raises(ValueError):
        export_vive_package(result, tmp_path / "failed.zip", 165)
    assert not (tmp_path / "failed.zip").exists()


def legacy_attempt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Path, Path, Path, dict[str, Any]]:
    project = tmp_path / "exact-project"
    checkpoint = project / "checkpoints"
    checkpoint.mkdir(parents=True)
    job = "a22ed4ce914b"
    result = project / "runs" / job / "result"
    result.mkdir(parents=True)
    key = hashlib.sha256(str(project.resolve()).lower().encode()).hexdigest()[:16]
    base = tmp_path / "local-data"
    monkeypatch.setenv("LOCALAPPDATA", str(base))
    recorded = base / "SplatVR" / "work" / key
    work = recorded / job
    native = work / "native"
    native_registry = native / ".cli-task-records"
    native_registry.mkdir(parents=True)
    subtask = native / "completed-job"
    binary = subtask / "work/colmap/authoritative/images.bin"
    write_camera_binary(binary)
    task = "a9bfe96b-99f0-424c-b33a-eb0f652ce1e0"
    (checkpoint / "work-root.json").write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "path": str(recorded),
                "project": str(project),
            }
        )
    )
    attempt = {"runId": job, "status": "completed", "nativeTaskId": task, "workRoot": str(work)}
    (checkpoint / "manifest.json").write_text(
        json.dumps({"schemaVersion": 1, "attempts": [attempt]})
    )
    (native_registry / "tasks.json").write_text(
        json.dumps(
            {
                "tasks": {
                    task: {"task_id": task, "project_path": str(subtask), "status": "completed"},
                    "decoy": {
                        "task_id": "decoy",
                        "project_path": str(native / "other"),
                        "status": "completed",
                    },
                }
            }
        )
    )
    write_camera_binary(native / "other" / "work/colmap/authoritative/images.bin", height=5)
    exports = {
        "backend": "ooosplat",
        "coordinateFrame": {"world": "colmap-reconstruction"},
        "sourceModelSha256": {"images.bin": sha(binary)},
    }
    write_manifest(result, exports)
    return result, binary, checkpoint, attempt


def test_legacy_recovery_is_scoped_to_exact_completed_task_and_digest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result, binary, _, _ = legacy_attempt(tmp_path, monkeypatch)
    assert camera_centers(result) == [(0.0, 2.0, 0.0)]
    assert not (result / "images.bin").exists(), "legacy reads must never change published results"
    write_camera_binary(binary, height=3)
    with pytest.raises(ValueError):
        camera_centers(result)


def test_legacy_wrong_run_status_and_detached_directory_fail_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result, _, checkpoint, attempt = legacy_attempt(tmp_path, monkeypatch)
    elsewhere = tmp_path / "detached"
    shutil.copytree(result, elsewhere)
    with pytest.raises(ValueError):
        camera_centers(elsewhere)
    attempt["status"] = "stopped"
    (checkpoint / "manifest.json").write_text(
        json.dumps({"schemaVersion": 1, "attempts": [attempt]})
    )
    with pytest.raises(ValueError):
        camera_centers(result)


def test_resumed_legacy_result_requires_reciprocal_run_link(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result, _, checkpoint, first = legacy_attempt(tmp_path, monkeypatch)
    project = result.parents[2]
    resumed_id = "b22ed4ce914b"
    resumed = project / "runs" / resumed_id / "result"
    shutil.copytree(result, resumed)
    resumed_record = {**first, "runId": resumed_id, "resumedFrom": first["runId"]}
    first.update(status="resumed", resumedBy=resumed_id)
    manifest_path = checkpoint / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "attempts": [first, resumed_record],
            }
        )
    )
    assert camera_centers(resumed) == [(0.0, 2.0, 0.0)]
    first["resumedBy"] = "0" * 12
    manifest_path.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "attempts": [first, resumed_record],
            }
        )
    )
    with pytest.raises(ValueError):
        camera_centers(resumed)


@pytest.mark.parametrize("world", ["colmap-reconstruction", "lingbot-map-prediction"])
def test_known_legacy_world_never_guesses_an_unverified_pose_format(
    tmp_path: Path,
    world: str,
) -> None:
    result = tmp_path / "result"
    result.mkdir()
    write_camera_binary(result / "images.bin")
    write_manifest(result, {"coordinateFrame": {"world": world}})
    with pytest.raises(ValueError):
        camera_centers(result)
