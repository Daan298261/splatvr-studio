"""Persistence and restore contracts for the desktop's project and run state."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from splatvr_studio import checkpoints
from splatvr_studio.method_card import card, describe, estimate_seconds, format_duration
from splatvr_studio.workspace import RunSummary, last_run, local_time, recent, recent_path, remember


def test_recent_location_unset_and_saved_rows_are_filtered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("LOCALAPPDATA")
    if sys.platform == "darwin":
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        assert (
            recent_path() == tmp_path / "Library/Application Support/SplatVR/recent-projects.json"
        )
    else:
        with pytest.raises(OSError, match="LOCALAPPDATA"):
            recent_path()
    assert recent() == []

    real = tmp_path / "existing"
    real.mkdir()
    (real / "project.json").write_text("{}", encoding="utf-8")
    store = tmp_path / "prefs" / "recent-projects.json"
    store.parent.mkdir()
    invalid_stores: tuple[object, ...] = ([], {"projects": None}, {"projects": "not a list"})
    for incomplete in invalid_stores:
        store.write_text(json.dumps(incomplete), encoding="utf-8")
        assert recent(path=store) == []
    store.write_text(
        json.dumps({"projects": [8, {"path": 10}, {"path": str(real)}, {"path": str(tmp_path)}]}),
        encoding="utf-8",
    )
    assert recent(path=store) == [real]
    remember(real, path=store)
    data = json.loads(store.read_text(encoding="utf-8"))
    assert [row["path"] for row in data["projects"]] == [str(real), str(tmp_path)]
    assert data["projects"][0]["openedAt"]


def test_run_summary_preserves_unknown_label_and_only_shows_unfinished_progress() -> None:
    assert RunSummary("A", "awaiting_review", percent=17).describe() == "Awaiting_review"
    assert RunSummary("B", "paused", stage="Frames").describe() == "Paused \u00b7 Frames"
    assert RunSummary("A", "completed").settings_text() == ""
    damaged_timestamp = "2026-12-07 08:15 (timezone unreadable)"
    assert local_time(damaged_timestamp) == "2026-12-07 08:15"
    cloud = RunSummary("C", "stopped", settings={"requestedOutputs": "cloud"})
    assert cloud.settings_text() == "? \u00b7 perspective \u00b7 ? FPS \u00b7 point cloud only"


def test_newest_checkpoint_uses_default_log_and_shortens_failure_message(tmp_path: Path) -> None:
    checkpoints.save_attempt(
        tmp_path, {"runId": "new", "status": "failed", "detail": "Cause: " + "#" * 500 + "\nextra"}
    )
    log = tmp_path / "runs" / "new" / "native.log"
    log.parent.mkdir(parents=True)
    log.write_text("37.50% Reconstructing: Registering image pair\n", encoding="utf-8")
    summary = last_run(tmp_path)
    assert summary is not None
    assert summary.percent == 37.5 and summary.stage == "Camera reconstruction"
    assert summary.detail is not None
    assert len(summary.detail) == 300 and summary.detail.startswith("Cause: ")
    assert summary.started_at is None and summary.settings == {}


def test_numerical_and_unmeasured_estimates_do_not_misrepresent_their_methods() -> None:
    assert format_duration(0) == "about 1 min"
    assert format_duration(89 * 60) == "about 89 min"
    assert format_duration(90 * 60) == "about 1.5 h"
    assert estimate_seconds("lingbot-map", "balanced") - estimate_seconds(
        "ooosplat", "balanced"
    ) == pytest.approx(6)
    assert describe([], "balanced").splitlines()[0] == "Select a reconstruction method."
    for method, resolution in (
        ("spirula", "COLMAP frames"),
        ("lingbot-map-v2", "512x288 center crop"),
    ):
        result = card(method, "balanced")
        assert result["resolution"] == resolution
        assert result["estimateSeconds"] is None
        assert result["estimate"] == "no general estimate"


def _registry(work: Path, contents: object) -> Path:
    record = work / "native" / ".cli-task-records" / "tasks.json"
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps(contents), encoding="utf-8")
    return record


def test_multiple_native_tasks_expose_latest_without_silently_adopting(
    tmp_path: Path,
) -> None:
    work = tmp_path / "work"
    native = work / "native" / "job"
    native.mkdir(parents=True)
    _registry(
        work,
        {
            "tasks": [
                {"task_id": "oldest", "updated_at": "2026-12-01T10:00:00Z"},
                False,
                {
                    "task_id": "newest",
                    "updated_at": "2026-12-02T10:00:00Z",
                    "project_path": str(native),
                },
            ]
        },
    )
    task = checkpoints.native_task(work)
    assert task is not None and task["task_id"] == "newest"
    assert checkpoints.native_task_count(work) == 3
    checkpoints.save_attempt(
        tmp_path,
        {
            "runId": "crashed",
            "status": "interrupted",
            "schemaVersion": 123,
            "workRoot": str(work),
            "sources": [],
            "engineBinarySha256": {},
        },
    )
    candidate = checkpoints.resume_candidate(tmp_path, sources=[], engines={})
    assert candidate is not None and not candidate.compatible
    assert candidate.problems == (
        "The checkpoint was written by an unsupported version.",
        "The native checkpoint record is missing.",
    )
    assert "nativeTaskId" not in candidate.attempt


@pytest.mark.parametrize("contents", [None, ["not a record"], {"tasks": "unexpected"}])
def test_unreadable_native_task_records_do_not_invent_jobs(
    tmp_path: Path, contents: object
) -> None:
    _registry(tmp_path, contents)
    assert checkpoints.native_task_count(tmp_path) == 0
    assert checkpoints.native_task(tmp_path) is None


def test_long_project_does_not_invent_work_root_without_local_app_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    monkeypatch.setattr(checkpoints, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.delenv("LOCALAPPDATA")
    monkeypatch.setattr(checkpoints, "MAX_PROJECT_LOCAL_ROOT", 1)
    project = tmp_path / "case"
    with pytest.raises(OSError, match="requires LOCALAPPDATA"):
        checkpoints.durable_work_root(project)
    old = project / "checkpoints" / "work-root.json"
    old.parent.mkdir(parents=True)
    old.write_text('{"schemaVersion":1,"path":"relative-cache"}', encoding="utf-8")
    corrected = checkpoints.durable_work_root(project, local_app_data=str(tmp_path / "isolated"))
    assert corrected.is_absolute()
    assert json.loads(old.read_text(encoding="utf-8"))["path"] == str(corrected)


def test_running_and_completed_cache_state_transitions(tmp_path: Path) -> None:
    project, work = tmp_path / "case", tmp_path / "native-work"
    work.mkdir()
    (work / "checkpoint.dat").write_bytes(b"persist")
    entry = {"runId": "run", "status": "running", "ownerPid": os.getpid(), "workRoot": str(work)}
    checkpoints.save_attempt(project, entry)
    with pytest.raises(ValueError, match="Stop the run"):
        checkpoints.set_aside_work(project, "run")
    assert (work / "checkpoint.dat").read_bytes() == b"persist"
    checkpoints.save_attempt(project, {**entry, "status": "completed"})
    preserved = checkpoints.set_aside_work(project, "run")
    assert (preserved / "checkpoint.dat").read_bytes() == b"persist"
    (state,) = checkpoints.attempts(project)
    assert state["status"] == "completed" and state["cacheSetAside"] == str(preserved)
    with pytest.raises(ValueError, match="no intermediate cache"):
        checkpoints.set_aside_work(project, "run")
