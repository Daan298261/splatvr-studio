"""Read-only proof of a historical COLMAP camera cache belonging to one result."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from .local_files import local_path

_NATIVE_RELATIVE = Path("work/colmap/authoritative/images.bin")
_MAX_JSON_BYTES = 16 * 1024**2


def _document(path: Path) -> dict[str, Any]:
    with local_path(path).open("rb") as stream:
        raw = stream.read(_MAX_JSON_BYTES + 1)
    if len(raw) > _MAX_JSON_BYTES:
        raise ValueError("SplatVR legacy pose metadata is too large.")
    decoded = json.loads(raw)
    if not isinstance(decoded, dict):
        raise TypeError("SplatVR legacy pose metadata must be an object.")
    return decoded


def _sha256(path: Path) -> str:
    with local_path(path).open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _checked_work_root(project: Path, record: dict[str, Any]) -> Path | None:
    if (
        record.get("schemaVersion") != 1
        or record.get("project") != str(project)
        or not isinstance(record.get("path"), str)
    ):
        return None
    recorded = Path(record["path"])
    expected = [project / "cache" / "work"]
    token = hashlib.sha256(str(project.resolve()).lower().encode()).hexdigest()[:16]
    if base := os.environ.get("LOCALAPPDATA"):
        expected.append(Path(base) / "SplatVR" / "work" / token)
    elif sys.platform == "darwin":
        from splatvr_studio.app_paths import data_directory

        expected.append(data_directory() / "work" / token)
    if not recorded.is_absolute() or recorded not in expected:
        return None
    return local_path(recorded)


def _select_task(native: Path, task_id: str) -> Path | None:
    registry = _document(native / ".cli-task-records" / "tasks.json")
    rows = registry.get("tasks")
    if isinstance(rows, dict):
        rows = list(rows.values())
    if not isinstance(rows, list):
        return None
    # External training stops the native task after sparse; the app marks completion.
    matches = [task for task in rows if isinstance(task, dict) and task.get("task_id") == task_id]
    if len(matches) != 1 or not isinstance(matches[0].get("project_path"), str):
        return None
    project_path = Path(matches[0]["project_path"])
    if not project_path.is_absolute() or project_path.parent != native:
        return None
    return local_path(project_path)


def _lineage_work_root(
    root: Path, attempt: dict[str, Any], rows: list[object], task_id: str
) -> Path | None:
    """Follow explicit resume links to the original run; reject ambiguity and cycles."""
    seen: set[str] = set()
    original = attempt
    while True:
        run_id = original.get("runId")
        if (
            not isinstance(run_id, str)
            or re.fullmatch(r"[a-f0-9]{12}", run_id) is None
            or run_id in seen
            or original.get("nativeTaskId") != task_id
            or original.get("workRoot") != attempt.get("workRoot")
        ):
            return None
        seen.add(run_id)
        predecessor = original.get("resumedFrom")
        if predecessor is None:
            owned = root / run_id
            return owned if original.get("workRoot") == str(owned) else None
        links = [
            row
            for row in rows
            if isinstance(row, dict)
            and row.get("runId") == predecessor
            and row.get("resumedBy") == run_id
            and row.get("status") == "resumed"
        ]
        if len(links) != 1:
            return None
        original = links[0]


def legacy_colmap_poses(result: Path, expected_digest: object) -> Path | None:
    """Find a hashed native pose file without discovering other projects or mutating caches."""
    if (
        not isinstance(expected_digest, str)
        or re.fullmatch(r"[a-f0-9]{64}", expected_digest) is None
        or result.name != "result"
        or result.parent.parent.name != "runs"
        or re.fullmatch(r"[a-f0-9]{12}", result.parent.name) is None
    ):
        return None
    project, run_id = result.parents[2], result.parent.name
    checkpoints = project / "checkpoints"
    try:
        root = _checked_work_root(project, _document(checkpoints / "work-root.json"))
        if root is None:
            return None
        manifest = _document(checkpoints / "manifest.json")
        attempts = manifest.get("attempts")
        if manifest.get("schemaVersion") != 1 or not isinstance(attempts, list):
            return None
        matched = [row for row in attempts if isinstance(row, dict) and row.get("runId") == run_id]
        if len(matched) != 1:
            return None
        attempt = matched[0]
        task_id = attempt.get("nativeTaskId")
        if attempt.get("status") != "completed" or not isinstance(task_id, str) or not task_id:
            return None
        work = _lineage_work_root(root, attempt, attempts, task_id)
        if work is None:
            return None
        native_project = _select_task(local_path(work / "native"), task_id)
        if native_project is not None:
            candidate = local_path(native_project / _NATIVE_RELATIVE)
            if _sha256(candidate) == expected_digest:
                return candidate
    except (OSError, TypeError, ValueError):
        return None
    return None
