"""Unit tests for COLMAP SQLite ALIKED/LightGlue writers."""

from __future__ import annotations

import sqlite3

import numpy as np

from splatvr_studio.aliked_db import (
    open_database,
    pair_id,
    read_images,
    write_descriptors,
    write_keypoints,
    write_matches,
)


def _seed_images(path) -> None:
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


def test_write_keypoints_descriptors_and_matches(tmp_path) -> None:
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
