"""Durable native work locations and the versioned run/checkpoint manifest.

Native reconstruction work used to live in a Windows Temp directory that was
deleted on every exit path, so a failure destroyed all completed stages. Work
now lives in a durable location owned by the project and every attempt is
recorded in ``checkpoints/manifest.json`` so an interrupted, stopped, paused,
failed or hung run can be continued from the native checkpoints.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from splatvr_studio.local_files import local_path

SCHEMA_VERSION = 1
# Measured on Windows 11 with LongPathsEnabled=0: the native chain appends up to
# ~150 characters below its projects root and COLMAP fails beyond ~255 in total.
MAX_PROJECT_LOCAL_ROOT = 80  # cache\\work plus <run>\\native stays below ~105.
RESUMABLE = frozenset({"stopped", "paused", "failed", "hung", "interrupted"})


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def checkpoints_dir(project: Path) -> Path:
    return local_path(project / "checkpoints")


def manifest_path(project: Path) -> Path:
    return checkpoints_dir(project) / "manifest.json"


def write_json_atomic(path: Path, value: object) -> None:
    """Write JSON so an interruption leaves either the old or the new file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f".{path.name}.{os.getpid()}.partial")
    with partial.open("w", encoding="utf-8") as stream:
        stream.write(json.dumps(value, indent=2, allow_nan=False) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(partial, path)


def _mac_internal_work_root(project: Path) -> Path | None:
    """Keep tools that scan image directories away from macOS external sidecars."""
    if sys.platform != "darwin" or not project.is_dir():
        return None
    home = local_path(Path.home())
    if project.stat().st_dev == home.stat().st_dev:
        return None
    key = hashlib.sha256(os.fsencode(project)).hexdigest()[:16]
    return local_path(home / "Library" / "Application Support" / "SplatVR" / "work" / key)


def durable_work_root(project: Path, *, local_app_data: str | None = None) -> Path:
    """Return a stable location for new runs. Prior attempts keep their own workRoot."""
    project = local_path(project)
    record = checkpoints_dir(project) / "work-root.json"
    prefer_local = _mac_internal_work_root(project)
    if record.is_file():
        try:
            saved = json.loads(record.read_text("utf-8"))
            root = Path(saved["path"])
            if (
                saved.get("schemaVersion") == SCHEMA_VERSION
                and root.is_absolute()
                and (prefer_local is None or root == prefer_local)
            ):
                checked = local_path(root)
                if prefer_local is not None:
                    checked.mkdir(parents=True, exist_ok=True)
                return checked
        except (OSError, ValueError, KeyError, TypeError):
            pass  # Fall through to the normal guarded setup.
    candidate = project / "cache" / "work"
    if prefer_local is not None:
        root = prefer_local
        root.mkdir(parents=True, exist_ok=True)
        reason = "macOS external project; internal engine cache avoids filesystem metadata"
    elif sys.platform == "darwin" or len(str(candidate)) <= MAX_PROJECT_LOCAL_ROOT:
        root, reason = candidate, "project-local"
    else:
        base = local_app_data or os.environ.get("LOCALAPPDATA")
        if not base:
            raise OSError("A durable local work directory requires LOCALAPPDATA.")
        key = hashlib.sha256(str(project.resolve()).lower().encode("utf-8")).hexdigest()[:16]
        root = Path(base) / "SplatVR" / "work" / key
        reason = (
            f"project path too long for the native engine ({len(str(candidate))} > "
            f"{MAX_PROJECT_LOCAL_ROOT} characters)"
        )
    write_json_atomic(
        record,
        {
            "schemaVersion": SCHEMA_VERSION,
            "path": str(root),
            "reason": reason,
            "project": str(project),
            "createdAt": utc_now(),
        },
    )
    return local_path(root)


def load_manifest(project: Path) -> dict[str, Any]:
    """Load the manifest; a corrupt file is set aside (never deleted) and reported."""
    path = manifest_path(project)
    empty: dict[str, Any] = {"schemaVersion": SCHEMA_VERSION, "attempts": []}
    if not path.is_file():
        return empty
    try:
        value = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        value = None
    if (
        isinstance(value, dict)
        and value.get("schemaVersion") == SCHEMA_VERSION
        and isinstance(value.get("attempts"), list)
    ):
        return value
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    aside = path.with_name(f"manifest.corrupt-{stamp}.json")
    os.replace(path, aside)
    empty["recoveredFromCorrupt"] = aside.name
    return empty


def save_attempt(project: Path, attempt: dict[str, Any]) -> None:
    manifest = load_manifest(project)
    attempts = [row for row in manifest["attempts"] if row.get("runId") != attempt["runId"]]
    attempts.append(attempt)
    manifest["attempts"] = attempts
    manifest.pop("recoveredFromCorrupt", None)
    write_json_atomic(manifest_path(project), manifest)


def _pid_alive(pid: object) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        kernel32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
        kernel32.CloseHandle(ctypes.c_void_p(handle))
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def attempts(project: Path) -> list[dict[str, Any]]:
    """All attempts, newest first; a 'running' attempt without a live owner is interrupted."""
    rows = list(load_manifest(project)["attempts"])
    for row in rows:
        if row.get("status") == "running" and not _pid_alive(row.get("ownerPid")):
            row["status"] = "interrupted"
    return sorted(rows, key=lambda row: str(row.get("startedAt", "")), reverse=True)


def native_task(work_root: Path) -> dict[str, Any] | None:
    """Newest native CLI task recorded under the durable native projects root."""
    registry = local_path(work_root / "native" / ".cli-task-records" / "tasks.json")
    try:
        tasks = json.loads(registry.read_text("utf-8")).get("tasks", {})
    except (OSError, ValueError, AttributeError):
        return None
    rows = list(tasks.values()) if isinstance(tasks, dict) else list(tasks)
    rows = [row for row in rows if isinstance(row, dict) and row.get("task_id")]
    if not rows:
        return None
    newest: dict[str, Any] = max(
        rows, key=lambda row: str(row.get("created_at", row.get("updated_at", "")))
    )
    return newest


def native_task_count(work_root: Path) -> int:
    registry = local_path(work_root / "native" / ".cli-task-records" / "tasks.json")
    try:
        tasks = json.loads(registry.read_text("utf-8")).get("tasks", {})
    except (OSError, ValueError, AttributeError):
        return 0
    return len(tasks) if isinstance(tasks, dict | list) else 0


def training_checkpoint(attempt: dict[str, Any]) -> tuple[int, int] | None:
    """Newest Brush training checkpoint ``(step, total)`` the engine kept for an attempt.

    Engine patch 0003 (ADR 0007) writes ``checkpoints/checkpoint.json`` next to
    the training output. The engine re-verifies the plan before using it; this
    only tells the user how far training will resume.
    """
    work = Path(str(attempt.get("workRoot", "")))
    task = native_task(work) if work.is_absolute() else None
    native = Path(str((task or {}).get("project_path") or ""))
    if task is None or not native.is_absolute():
        return None
    brush = local_path(native / "work" / "brush")
    manifests = [brush / "checkpoints" / "checkpoint.json"]
    manifests += sorted(brush.glob("*/checkpoints/checkpoint.json")) if brush.is_dir() else []
    best: tuple[int, int] | None = None
    for manifest in manifests:
        try:
            data = json.loads(manifest.read_text("utf-8"))
            step, total, name = int(data["iteration"]), int(data["total"]), str(data["file"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if Path(name).name != name or not 0 < step < total:
            continue
        if (manifest.parent / name).is_file() and (best is None or step > best[0]):
            best = (step, total)
    return best


@dataclass(frozen=True)
class ResumeCandidate:
    attempt: dict[str, Any]
    problems: tuple[str, ...]

    @property
    def compatible(self) -> bool:
        return not self.problems


def resume_candidate(
    project: Path, *, sources: list[tuple[str, str]], engines: dict[str, str]
) -> ResumeCandidate | None:
    """Return the newest resumable attempt with every compatibility problem listed.

    Artifacts are validated, not trusted from a status flag: the native task
    record and native project directory must exist, and the sources and engine
    binaries must hash to the recorded values. The native engine re-verifies its
    own stage artifacts (file identities) before reusing them.
    """
    rows = attempts(project)
    if not rows or rows[0].get("status") not in RESUMABLE:
        return None  # Only the newest attempt can be continued.
    for row in rows[:1]:
        problems = []
        if row.get("schemaVersion") != SCHEMA_VERSION:
            problems.append("The checkpoint was written by an unsupported version.")
        if [tuple(item) for item in row.get("sources", [])] != [tuple(s) for s in sources]:
            problems.append("Source files changed since the checkpoint was saved.")
        if row.get("engineBinarySha256") != engines:
            problems.append("The reconstruction engine changed since the checkpoint was saved.")
        work = Path(str(row.get("workRoot", "")))
        task_id = row.get("nativeTaskId")
        task = native_task(work) if work.is_absolute() else None
        if not task_id and task is not None and native_task_count(work) == 1:
            # The owner crashed before recording the task id; this per-run root holds one task.
            task_id = row["nativeTaskId"] = task.get("task_id")
        if not task_id or task is None or task.get("task_id") != task_id:
            problems.append("The native checkpoint record is missing.")
        elif not Path(str(task.get("project_path") or "")).is_dir():
            problems.append("The native checkpoint folder is missing.")
        return ResumeCandidate(row, tuple(problems))
    return None


def set_aside_work(project: Path, run_id: str) -> Path:
    """Move one attempt's intermediate cache to the project's 'delete this' folder.

    Nothing is deleted; the owner removes the folder when they are sure.
    """
    row = next((r for r in attempts(project) if r.get("runId") == run_id), None)
    if row is None:
        raise ValueError("Unknown run.")
    if row.get("status") == "running":
        raise ValueError("Stop the run before clearing its cache.")
    work = Path(str(row.get("workRoot", "")))
    if not work.is_absolute() or not work.is_dir():
        raise ValueError("This run has no intermediate cache.")
    target = local_path(project / "delete this" / f"cache-{run_id}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(work), str(target))
    row["status"] = "cache-cleared" if row.get("status") != "completed" else "completed"
    row["cacheSetAside"] = str(target)
    save_attempt(project, row)
    return target
