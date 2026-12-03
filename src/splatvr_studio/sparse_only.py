"""Point-cloud-only planning: stop the native engine once validated COLMAP geometry exists.

The pinned engine always continues into Gaussian training. When only the COLMAP
sparse RGB cloud is requested, SplatVR waits until the engine has published its
authoritative sparse model and moved on to training-image preparation, then
stops the owned process tree. Training never starts, and because the native task
is left resumable, splats can still be produced later from the same checkpoints.
"""

from __future__ import annotations

import json
import sqlite3
import struct
from collections.abc import Callable
from pathlib import Path

from .local_files import local_path
from .reconstruction import NativeResult

MODEL_FILES = ("cameras.bin", "images.bin", "points3D.bin")
TRAINING_STAGE = b"% TrainingSplats:"
STABLE_POLLS = 2


def native_project(native_root: Path) -> Path | None:
    registry = local_path(native_root / ".cli-task-records" / "tasks.json")
    try:
        tasks = json.loads(registry.read_text("utf-8")).get("tasks", {})
    except (OSError, ValueError, AttributeError):
        return None
    rows = [
        row
        for row in (tasks.values() if isinstance(tasks, dict) else tasks)
        if isinstance(row, dict)
    ]
    rows.sort(key=lambda row: str(row.get("created_at", "")))
    for row in reversed(rows):
        path = row.get("project_path")
        if isinstance(path, str) and local_path(Path(path)).parent == local_path(native_root):
            return local_path(Path(path))
    return None


def authoritative_model(project: Path) -> Path:
    return project / "work" / "colmap" / "authoritative"


def sparse_model_ready(native_root: Path, log: Path, offset: int) -> Callable[[], bool]:
    """A poll predicate: training preparation started and the sparse model is stable."""
    seen: list[tuple[int, ...]] = []
    cursor = offset
    training_started = False
    overlap = len(TRAINING_STAGE) - 1

    def ready() -> bool:
        nonlocal cursor, training_started
        if not training_started:
            try:
                with log.open("rb") as stream:
                    stream.seek(cursor)
                    chunk = stream.read()
            except OSError:
                return False
            if TRAINING_STAGE in chunk:
                training_started = True
            elif len(chunk) > overlap:
                cursor += len(chunk) - overlap
            if not training_started:
                return False
        project = native_project(native_root)
        if project is None:
            return False
        model = authoritative_model(project)
        try:
            stats = [(model / name).stat() for name in MODEL_FILES]
            signature = tuple(v for st in stats for v in (st.st_size, st.st_mtime_ns))
        except OSError:
            return False
        seen.append(signature)
        del seen[:-STABLE_POLLS]
        return len(seen) == STABLE_POLLS and len(set(seen)) == 1

    return ready


def _count(path: Path) -> int:
    with path.open("rb") as stream:
        header = stream.read(8)
    if len(header) != 8:
        raise ValueError(f"Truncated COLMAP model file: {path.name}")
    return int(struct.unpack("<Q", header)[0])


def sparse_result(native_root: Path, duration_ms: int) -> NativeResult:
    """Counts for a stopped-before-training run, read from the engine's own COLMAP files."""
    project = native_project(native_root)
    if project is None or not project.is_dir():
        raise ValueError("The engine did not record a reconstruction project for this run.")
    model = authoritative_model(project)
    registered, points = _count(model / "images.bin"), _count(model / "points3D.bin")
    database = project / "work" / "colmap" / "database.db"
    connection = sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True)
    try:
        candidates = int(connection.execute("SELECT COUNT(*) FROM images").fetchone()[0])
    finally:
        connection.close()
    if not 0 < registered <= candidates or points <= 0:
        raise ValueError("The sparse reconstruction has no registered views or 3D points.")
    return NativeResult(project, candidates, registered, 0, points, max(1, duration_ms))
