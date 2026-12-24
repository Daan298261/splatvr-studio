import json
import os
from pathlib import Path

import pytest

from splatvr_studio import checkpoints
from splatvr_studio.checkpoints import (
    attempts,
    durable_work_root,
    load_manifest,
    manifest_path,
    resume_candidate,
    save_attempt,
    set_aside_work,
    training_checkpoint,
    write_json_atomic,
)

ENGINES = {"ooosplatCli": "a" * 64}
SOURCES = [("clip.mp4", "b" * 64)]


def native_record(work: Path, task_id: str = "task-1") -> Path:
    project_dir = work / "native" / "20261126-clip_1"
    project_dir.mkdir(parents=True)
    registry = work / "native" / ".cli-task-records"
    registry.mkdir()
    (registry / "tasks.json").write_text(
        json.dumps(
            {
                "tasks": {
                    task_id: {
                        "task_id": task_id,
                        "created_at": "2026-11-26T10:00:00Z",
                        "project_path": str(project_dir),
                        "status": "interrupted",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    return project_dir


def attempt(
    work: Path, run_id: str = "run1", status: str = "stopped", **extra: object
) -> dict[str, object]:
    row = {
        "schemaVersion": 1,
        "runId": run_id,
        "status": status,
        "startedAt": f"2026-11-26T10:00:0{len(run_id)}Z",
        "settings": {"samplingFps": 5.0, "quality": "high"},
        "sources": [list(item) for item in SOURCES],
        "engineBinarySha256": ENGINES,
        "workRoot": str(work),
        "nativeTaskId": "task-1",
    }
    row.update(extra)
    return row


def test_short_projects_keep_native_work_inside_the_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(checkpoints, "MAX_PROJECT_LOCAL_ROOT", len(str(tmp_path)) + 20)
    project = tmp_path / "p"
    project.mkdir()
    root = durable_work_root(project, local_app_data=str(tmp_path / "lad"))
    assert root == project / "cache" / "work"
    record = json.loads((project / "checkpoints" / "work-root.json").read_text("utf-8"))
    assert record["reason"] == "project-local"
    assert durable_work_root(project) == root  # Stable for later resumes.


def test_deep_projects_use_a_durable_short_root_not_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    monkeypatch.setattr(checkpoints, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(checkpoints, "MAX_PROJECT_LOCAL_ROOT", len(str(tmp_path)) + 20)
    project = tmp_path / ("deep-folder-" * 8) / "case"
    project.mkdir(parents=True)
    root = durable_work_root(project, local_app_data=str(tmp_path / "lad"))
    assert root.parent == tmp_path / "lad" / "SplatVR" / "work"
    reason = json.loads((project / "checkpoints" / "work-root.json").read_text("utf-8"))["reason"]
    assert "too long" in reason


def test_manifest_write_is_atomic_and_corruption_is_set_aside(tmp_path: Path) -> None:
    save_attempt(tmp_path, attempt(tmp_path))
    assert [row["runId"] for row in load_manifest(tmp_path)["attempts"]] == ["run1"]
    assert not list((tmp_path / "checkpoints").glob("*.partial"))
    manifest_path(tmp_path).write_text("{ interrupted write", encoding="utf-8")
    recovered = load_manifest(tmp_path)
    assert recovered["attempts"] == []
    assert (tmp_path / "checkpoints" / recovered["recoveredFromCorrupt"]).is_file()


def test_interrupted_partial_write_keeps_previous_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    save_attempt(tmp_path, attempt(tmp_path))

    def crash(*_: object) -> None:
        raise OSError("power loss")

    monkeypatch.setattr("splatvr_studio.checkpoints.os.replace", crash)
    with pytest.raises(OSError, match="power loss"):
        write_json_atomic(manifest_path(tmp_path), {"schemaVersion": 1, "attempts": []})
    monkeypatch.undo()
    assert [row["runId"] for row in load_manifest(tmp_path)["attempts"]] == ["run1"]


def test_compatible_checkpoint_is_validated_not_trusted(tmp_path: Path) -> None:
    project, work = tmp_path / "p", tmp_path / "w"
    save_attempt(project, attempt(work))
    candidate = resume_candidate(project, sources=SOURCES, engines=ENGINES)
    assert candidate is not None
    assert "native checkpoint record is missing" in " ".join(candidate.problems)
    native_record(work)
    candidate = resume_candidate(project, sources=SOURCES, engines=ENGINES)
    assert candidate is not None and candidate.compatible


@pytest.mark.parametrize(
    ("sources", "engines", "message"),
    [
        ([("clip.mp4", "c" * 64)], ENGINES, "Source files changed"),
        (SOURCES, {"ooosplatCli": "d" * 64}, "engine changed"),
    ],
)
def test_changed_inputs_or_engine_block_resume(
    tmp_path: Path, sources: list[tuple[str, str]], engines: dict[str, str], message: str
) -> None:
    project, work = tmp_path / "p", tmp_path / "w"
    native_record(work)
    save_attempt(project, attempt(work))
    candidate = resume_candidate(project, sources=sources, engines=engines)
    assert candidate is not None and message in " ".join(candidate.problems)


def test_missing_native_folder_blocks_resume(tmp_path: Path) -> None:
    project, work = tmp_path / "p", tmp_path / "w"
    folder = native_record(work)
    folder.rename(folder.with_name("moved"))
    save_attempt(project, attempt(work))
    candidate = resume_candidate(project, sources=SOURCES, engines=ENGINES)
    assert candidate is not None and "folder is missing" in " ".join(candidate.problems)


def test_only_the_newest_attempt_can_resume(tmp_path: Path) -> None:
    project, work = tmp_path / "p", tmp_path / "w"
    native_record(work)
    save_attempt(project, attempt(work, "run1", "stopped"))
    save_attempt(project, attempt(work, "run22", "completed"))
    assert resume_candidate(project, sources=SOURCES, engines=ENGINES) is None


def test_running_attempt_without_live_owner_is_interrupted(tmp_path: Path) -> None:
    save_attempt(tmp_path, attempt(tmp_path, status="running", ownerPid=2**30))
    assert attempts(tmp_path)[0]["status"] == "interrupted"
    save_attempt(tmp_path, attempt(tmp_path, status="running", ownerPid=os.getpid()))
    assert attempts(tmp_path)[0]["status"] == "running"


def test_clearing_a_cache_moves_it_and_never_deletes(tmp_path: Path) -> None:
    project, work = tmp_path / "p", tmp_path / "w"
    native_record(work)
    (work / "frames.bin").write_bytes(b"frames")
    save_attempt(project, attempt(work))
    target = set_aside_work(project, "run1")
    assert target == project / "delete this" / "cache-run1"
    assert (target / "frames.bin").read_bytes() == b"frames"
    assert not work.exists()
    assert attempts(project)[0]["status"] == "cache-cleared"
    assert resume_candidate(project, sources=SOURCES, engines=ENGINES) is None
    with pytest.raises(ValueError, match="Unknown run"):
        set_aside_work(project, "nope")


def test_crashed_owner_without_task_id_adopts_the_single_native_task(tmp_path: Path) -> None:
    """Regression: real run ecdd71aea9ab was killed before its task id was recorded."""
    project, work = tmp_path / "p", tmp_path / "w"
    native_record(work, "task-9")
    save_attempt(project, attempt(work, status="interrupted", nativeTaskId=None))
    candidate = resume_candidate(project, sources=SOURCES, engines=ENGINES)
    assert candidate is not None and candidate.compatible
    assert candidate.attempt["nativeTaskId"] == "task-9"


def test_training_checkpoint_reports_the_newest_engine_checkpoint(tmp_path: Path) -> None:
    """STAB-02: the UI can say from which Brush step training resumes (ADR 0007)."""
    work = tmp_path / "w"
    native = native_record(work)
    row = attempt(work)
    assert training_checkpoint(row) is None  # No training output yet.

    def keep(folder: str, step: int, total: int = 8000, name: str | None = None) -> None:
        directory = native / "work" / "brush" / folder / "checkpoints"
        directory.mkdir(parents=True, exist_ok=True)
        name = name or f"step-{step}.ply"
        (directory / f"step-{step}.ply").write_bytes(b"ply")
        manifest = {"format": 1, "iteration": step, "total": total, "file": name}
        (directory / "checkpoint.json").write_text(json.dumps(manifest), encoding="utf-8")

    keep("collection-training-0", 3200)
    assert training_checkpoint(row) == (3200, 8000)
    keep("collection-training-1", 4800)
    assert training_checkpoint(row) == (4800, 8000)
    keep("collection-training-1", 8000)  # A final step is not a resume point.
    assert training_checkpoint(row) == (3200, 8000)
    keep("collection-training-0", 1600, name="../step-1600.ply")  # Never leaves the folder.
    assert training_checkpoint(row) is None
    assert training_checkpoint({"workRoot": "relative"}) is None
