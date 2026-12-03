"""Recent projects and the last run's state, for the desktop start view."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from splatvr_studio.checkpoints import RESUMABLE, attempts, utc_now, write_json_atomic
from splatvr_studio.local_files import local_path
from splatvr_studio.progress import latest, tail

RECENT_SCHEMA = 1
RECENT_LIMIT = 8
RECENT_KEEP = 20
STATUS_LABELS = {
    "running": "Running",
    "paused": "Paused",
    "stopped": "Stopped",
    "failed": "Failed",
    "hung": "Stopped responding",
    "interrupted": "Interrupted (the app closed or crashed)",
    "completed": "Completed",
    "resumed": "Continued in a later run",
}


def recent_path(local_app_data: str | None = None) -> Path:
    base = local_app_data or os.environ.get("LOCALAPPDATA")
    if not base:
        raise OSError("Recent projects need LOCALAPPDATA.")
    return Path(base) / "SplatVR" / "recent-projects.json"


def _same(a: str, b: str) -> bool:
    """True when both strings name the same folder, including case-insensitive disks."""
    left, right = Path(a), Path(b)
    try:
        if left.exists() and right.exists() and left.samefile(right):
            return True
    except OSError:
        pass
    folded = os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))
    return folded


def _load(path: Path) -> list[dict[str, Any]]:
    try:
        data = json.loads(local_path(path).read_text("utf-8"))
    except (OSError, ValueError):
        return []
    rows = data.get("projects") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict) and isinstance(row.get("path"), str)]


def remember(project: Path, *, path: Path | None = None) -> None:
    """Put a project at the top of the recent list (never touches the project)."""
    target = path or recent_path()
    text = str(project)
    rows = [row for row in _load(target) if not _same(row["path"], text)]
    rows.insert(0, {"path": text, "openedAt": utc_now()})
    local_path(target).parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(
        local_path(target), {"schemaVersion": RECENT_SCHEMA, "projects": rows[:RECENT_KEEP]}
    )


def recent(*, path: Path | None = None, limit: int = RECENT_LIMIT) -> list[Path]:
    """Recent project folders that still contain a project, newest first."""
    try:
        target = path or recent_path()
    except OSError:
        return []
    found = []
    for row in _load(target):
        project = Path(row["path"])
        try:
            if local_path(project / "project.json").is_file():
                found.append(project)
        except (OSError, ValueError):
            continue
        if len(found) >= limit:
            break
    return found


@dataclass(frozen=True)
class RunSummary:
    run_id: str
    status: str
    percent: float | None = None
    stage: str | None = None
    started_at: str | None = None
    detail: str | None = None
    settings: dict[str, Any] = field(default_factory=dict)

    @property
    def unfinished(self) -> bool:
        return self.status in RESUMABLE

    @property
    def status_label(self) -> str:
        return STATUS_LABELS.get(self.status, self.status.capitalize())

    def describe(self) -> str:
        parts = [self.status_label]
        if self.unfinished and self.percent is not None:
            parts[0] += f" at {self.percent:.0f}%"
        if self.unfinished and self.stage:
            parts.append(self.stage)
        if self.started_at:
            parts.append(f"started {local_time(self.started_at)}")
        return " \u00b7 ".join(parts)

    def settings_text(self) -> str:
        s = self.settings
        if not s:
            return ""
        outputs = {
            "both": "point cloud + splats",
            "cloud": "point cloud only",
            "splat": "splats only",
        }
        projection = "360\u00b0" if s.get("projection") == "equirectangular" else "perspective"
        return (
            f"{str(s.get('quality', '?')).capitalize()} \u00b7 {projection} \u00b7 "
            f"{s.get('samplingFps', '?')} FPS \u00b7 "
            f"{outputs.get(str(s.get('requestedOutputs')), '?')}"
        )


def local_time(stamp: str) -> str:
    try:
        return datetime.fromisoformat(stamp).astimezone().strftime("%d %b %H:%M")
    except ValueError:
        return stamp[:16]


def last_run(project: Path) -> RunSummary | None:
    """The newest run with its last reported stage and progress, or None."""
    try:
        rows = attempts(project)
    except (OSError, ValueError):
        return None
    if not rows:
        return None
    row = rows[0]
    percent = stage = None
    log = local_path(project / str(row.get("nativeLog") or f"runs/{row.get('runId')}/native.log"))
    try:
        progress = latest(tail(log)) if log.is_file() else None
    except OSError:
        progress = None
    if progress is not None:
        percent, stage = progress.percent, progress.label
    detail = str(row.get("detail") or "").strip().splitlines()
    return RunSummary(
        run_id=str(row.get("runId")),
        status=str(row.get("status", "unknown")),
        percent=percent,
        stage=stage,
        started_at=row.get("startedAt"),
        detail=detail[0][:300] if detail else None,
        settings=dict(row.get("settings") or {}),
    )
