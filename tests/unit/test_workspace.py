"""Recent projects and last-run summaries for the desktop start view."""

from __future__ import annotations

import json
from pathlib import Path

from splatvr_studio.checkpoints import save_attempt
from splatvr_studio.workspace import RECENT_LIMIT, last_run, recent, recent_path, remember


def project(root: Path, name: str) -> Path:
    folder = root / name
    folder.mkdir(parents=True)
    (folder / "project.json").write_text("{}", encoding="utf-8")
    return folder


def attempt(folder: Path, run_id: str, status: str, **extra: object) -> None:
    save_attempt(
        folder,
        {
            "schemaVersion": 1,
            "runId": run_id,
            "status": status,
            "startedAt": extra.pop("startedAt", "2026-11-26T12:54:00+00:00"),
            "settings": {
                "quality": "high",
                "projection": "equirectangular",
                "samplingFps": 5.0,
                "requestedOutputs": "both",
            },
            "nativeLog": f"runs/{run_id}/native.log",
            **extra,
        },
    )


def test_recent_projects_are_newest_first_deduplicated_and_skip_missing(tmp_path: Path) -> None:
    store = tmp_path / "recent.json"
    a, b = project(tmp_path, "A"), project(tmp_path, "B")
    remember(a, path=store)
    remember(b, path=store)
    remember(Path(str(a).upper()), path=store)  # Same folder, different case on Windows.
    assert [p.name.upper() for p in recent(path=store)] == ["A", "B"]
    (b / "project.json").unlink()
    assert [p.name.upper() for p in recent(path=store)] == ["A"]
    for index in range(RECENT_LIMIT + 3):
        remember(project(tmp_path, f"P{index}"), path=store)
    assert len(recent(path=store)) == RECENT_LIMIT


def test_corrupt_or_missing_recent_list_is_empty_and_recoverable(tmp_path: Path) -> None:
    store = tmp_path / "recent.json"
    assert recent(path=store) == []
    store.write_text("{not json", encoding="utf-8")
    assert recent(path=store) == []
    remember(project(tmp_path, "A"), path=store)
    assert json.loads(store.read_text("utf-8"))["schemaVersion"] == 1


def test_recent_path_uses_local_app_data(isolated_local_app_data: Path) -> None:
    assert recent_path() == isolated_local_app_data / "SplatVR" / "recent-projects.json"


def test_last_run_reports_status_stage_progress_and_settings(tmp_path: Path) -> None:
    folder = project(tmp_path, "Case")
    assert last_run(folder) is None
    attempt(folder, "old", "completed", startedAt="2026-11-26T09:00:00+00:00")
    attempt(folder, "new", "paused")
    log = folder / "runs" / "new" / "native.log"
    log.parent.mkdir(parents=True)
    log.write_text(" 53.13% Reconstructing: Registering image pair\n", encoding="utf-8")
    summary = last_run(folder)
    assert summary is not None
    assert summary.run_id == "new" and summary.unfinished
    assert summary.percent == 53.13
    assert summary.stage == "Camera reconstruction"
    text = summary.describe()
    assert text.startswith("Paused at 53%") and "Camera reconstruction" in text
    assert (
        summary.settings_text()
        == "High \u00b7 360\u00b0 \u00b7 5.0 FPS \u00b7 point cloud + splats"
    )


def test_finished_and_crashed_runs_are_described_plainly(tmp_path: Path) -> None:
    folder = project(tmp_path, "Case")
    attempt(folder, "done", "completed")
    summary = last_run(folder)
    assert summary is not None and not summary.unfinished
    assert summary.describe().startswith("Completed \u00b7 started ")
    attempt(
        folder,
        "crash",
        "running",
        ownerPid=999_999_999,
        startedAt="2026-11-26T13:00:00+00:00",
    )
    crashed = last_run(folder)
    assert crashed is not None and crashed.status == "interrupted" and crashed.unfinished
    assert crashed.describe().startswith("Interrupted (the app closed or crashed)")
    attempt(
        folder,
        "bad",
        "failed",
        detail="Reconstruction stopped: no initial pair\nLog: x",
        startedAt="2026-11-26T14:00:00+00:00",
    )
    failed = last_run(folder)
    assert failed is not None and failed.detail == "Reconstruction stopped: no initial pair"
