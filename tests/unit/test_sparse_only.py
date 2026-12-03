"""Point-cloud-only runs stop after validated COLMAP geometry and never train splats."""

from __future__ import annotations

import json
import sqlite3
import struct
import sys
from pathlib import Path

import pytest

from splatvr_studio.native_process import run_supervised
from splatvr_studio.sparse_only import native_project, sparse_model_ready, sparse_result


def fake_native(root: Path, *, registered: int = 19, points: int = 2870, images: int = 46) -> Path:
    project = root / "20261126-000000_clip_x"
    model = project / "work" / "colmap" / "authoritative"
    model.mkdir(parents=True)
    (model / "cameras.bin").write_bytes(struct.pack("<Q", 1))
    (model / "images.bin").write_bytes(struct.pack("<Q", registered) + b"\0" * 16)
    (model / "points3D.bin").write_bytes(struct.pack("<Q", points) + b"\0" * 16)
    with sqlite3.connect(project / "work" / "colmap" / "database.db") as db:
        db.execute("CREATE TABLE images (image_id INTEGER)")
        db.executemany("INSERT INTO images VALUES (?)", [(i,) for i in range(images)])
    db.close()
    records = root / ".cli-task-records"
    records.mkdir()
    (records / "tasks.json").write_text(
        json.dumps(
            {"tasks": {"t": {"task_id": "t", "project_path": str(project), "created_at": "1"}}}
        ),
        "utf-8",
    )
    return project


def test_counts_come_from_the_engine_colmap_files(tmp_path: Path) -> None:
    project = fake_native(tmp_path)
    assert native_project(tmp_path) == project
    result = sparse_result(tmp_path, 5000)
    assert (result.input_images, result.registered_images, result.sparse_points, result.splats) == (
        46,
        19,
        2870,
        0,
    )


def test_empty_sparse_model_is_rejected(tmp_path: Path) -> None:
    fake_native(tmp_path, points=0)
    with pytest.raises(ValueError, match="no registered views"):
        sparse_result(tmp_path, 1)


def test_waits_for_training_stage_and_a_stable_model(tmp_path: Path) -> None:
    fake_native(tmp_path)
    log = tmp_path / "native.log"
    log.write_text(" 50.40% Reconstructing: x\n", "utf-8")
    ready = sparse_model_ready(tmp_path, log, 0)
    assert not ready()
    # Split the marker across two writes to verify incremental cursor overlap.
    with log.open("a", encoding="utf-8") as stream:
        stream.write(" 60.00% Train")
    assert not ready()
    with log.open("a", encoding="utf-8") as stream:
        stream.write("ingSplats: y\n")
    assert not ready()  # first stable sample
    assert ready()


def test_supervisor_stops_engine_once_outputs_are_ready(tmp_path: Path) -> None:
    log = tmp_path / "native.log"
    calls = iter([False, False, True])
    report = run_supervised(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        cwd=tmp_path,
        env=None,  # type: ignore[arg-type]
        log=log,
        poll_s=0.05,
        finish_when=lambda: next(calls),
    )
    assert (report.exit_code, report.outcome) == (0, "finished-early")
    assert report.elapsed_s < 30
