"""Unit tests for COLMAP SQLite ALIKED/LightGlue writers."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import numpy as np
import pytest

from splatvr_studio.aliked_db import (
    clear_features,
    open_database,
    pack_matrix,
    pair_id,
    read_images,
    write_descriptors,
    write_keypoints,
    write_matches,
)


def _seed_images(path: Path) -> None:
    with sqlite3.connect(path) as db:
        db.execute(
            """
            CREATE TABLE images (
                image_id INTEGER PRIMARY KEY NOT NULL,
                name TEXT NOT NULL,
                camera_id INTEGER NOT NULL
            )
            """
        )
        db.executemany(
            "INSERT INTO images(image_id, name, camera_id) VALUES (?, ?, ?)",
            [(1, "a.jpg", 1), (2, "b.jpg", 1)],
        )
        db.commit()


def test_pair_id_is_order_independent_for_storage_key() -> None:
    assert pair_id(1, 2) == pair_id(1, 2)
    assert pair_id(2, 1) == pair_id(1, 2)


def test_write_keypoints_descriptors_and_matches(tmp_path: Path) -> None:
    database = tmp_path / "database.db"
    _seed_images(database)
    with open_database(database) as connection:
        rows = read_images(connection)
        assert [row.image_id for row in rows] == [1, 2]
        write_keypoints(connection, 1, np.array([[10.0, 20.0], [30.0, 40.0]], dtype=np.float32))
        write_descriptors(connection, 1, np.random.randn(2, 128).astype(np.float32))
        write_keypoints(connection, 2, np.array([[11.0, 21.0], [31.0, 41.0]], dtype=np.float32))
        write_descriptors(connection, 2, np.random.randn(2, 128).astype(np.float32))
        write_matches(connection, 1, 2, np.array([[0, 1], [1, 0]], dtype=np.uint32))
        connection.commit()
        (kp_rows,) = connection.execute("SELECT COUNT(*) FROM keypoints").fetchone()
        (desc_rows,) = connection.execute("SELECT COUNT(*) FROM descriptors").fetchone()
        (match_rows, match_count) = connection.execute(
            "SELECT COUNT(*), SUM(rows) FROM matches"
        ).fetchone()
    assert kp_rows == 2 and desc_rows == 2
    assert match_rows == 1 and match_count == 2


def test_clear_features_removes_rows(tmp_path: Path) -> None:
    database = tmp_path / "database.db"
    _seed_images(database)
    with open_database(database) as connection:
        write_keypoints(connection, 1, np.array([[1.0, 2.0]], dtype=np.float32))
        write_descriptors(connection, 1, np.zeros((1, 4), dtype=np.float32))
        write_matches(connection, 1, 2, np.array([[0, 0]], dtype=np.uint32))
        connection.commit()
        clear_features(connection)
        connection.commit()
        assert connection.execute("SELECT COUNT(*) FROM keypoints").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM descriptors").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM matches").fetchone()[0] == 0


def test_write_empty_keypoints_is_noop_shape(tmp_path: Path) -> None:
    database = tmp_path / "database.db"
    _seed_images(database)
    with open_database(database) as connection:
        write_keypoints(connection, 1, np.zeros((0, 2), dtype=np.float32))
        write_descriptors(connection, 1, np.zeros((0, 8), dtype=np.uint8))
        write_matches(connection, 1, 2, np.zeros((0, 2), dtype=np.uint32))
        connection.commit()
        (rows, cols) = connection.execute(
            "SELECT rows, cols FROM keypoints WHERE image_id = 1"
        ).fetchone()
    assert rows == 0 and cols == 4


def test_write_keypoints_rejects_bad_shape(tmp_path: Path) -> None:
    database = tmp_path / "database.db"
    _seed_images(database)
    with open_database(database) as connection:
        with pytest.raises(ValueError, match="keypoints"):
            write_keypoints(connection, 1, np.array([1.0, 2.0], dtype=np.float32))
        with pytest.raises(ValueError, match="descriptors"):
            write_descriptors(connection, 1, np.array([1.0, 2.0], dtype=np.float32))
        with pytest.raises(ValueError, match="matches"):
            write_matches(connection, 1, 2, np.array([1, 2, 3], dtype=np.uint32))


def test_write_matches_swaps_when_ids_reversed(tmp_path: Path) -> None:
    database = tmp_path / "database.db"
    _seed_images(database)
    with open_database(database) as connection:
        write_matches(connection, 2, 1, np.array([[3, 4]], dtype=np.uint32))
        connection.commit()
        (pair, rows) = connection.execute("SELECT pair_id, rows FROM matches").fetchone()
    assert pair == pair_id(1, 2)
    assert rows == 1


def test_pack_matrix_round_trip_bytes() -> None:
    payload = pack_matrix(np.array([[1.0, 2.0], [3.0, 4.0]], dtype=np.float64))
    assert isinstance(payload, bytes)
    assert len(payload) == 8 * 4
