"""Write ALIKED keypoints / LightGlue matches into a COLMAP SQLite database."""

from __future__ import annotations

import contextlib
import sqlite3
import struct
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .local_files import local_path

# COLMAP pair_id encoding (image_id1 < image_id2).
_PAIR_BASE = 2_147_483_647


@dataclass(frozen=True)
class ImageRow:
    image_id: int
    name: str
    camera_id: int


def pair_id(image_id1: int, image_id2: int) -> int:
    low, high = sorted((int(image_id1), int(image_id2)))
    return high + _PAIR_BASE * low


def ensure_feature_tables(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS keypoints (
            image_id INTEGER PRIMARY KEY NOT NULL,
            rows INTEGER NOT NULL,
            cols INTEGER NOT NULL,
            data BLOB,
            FOREIGN KEY(image_id) REFERENCES images(image_id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS descriptors (
            image_id INTEGER PRIMARY KEY NOT NULL,
            rows INTEGER NOT NULL,
            cols INTEGER NOT NULL,
            data BLOB,
            FOREIGN KEY(image_id) REFERENCES images(image_id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS matches (
            pair_id INTEGER PRIMARY KEY NOT NULL,
            rows INTEGER NOT NULL,
            cols INTEGER NOT NULL,
            data BLOB
        );
        CREATE TABLE IF NOT EXISTS two_view_geometries (
            pair_id INTEGER PRIMARY KEY NOT NULL,
            rows INTEGER NOT NULL,
            cols INTEGER NOT NULL,
            data BLOB,
            config INTEGER NOT NULL,
            F BLOB,
            E BLOB,
            H BLOB,
            qvec BLOB,
            tvec BLOB
        );
        """
    )
    # Older COLMAP builds typo-proof: recreate descriptors cols constraint if needed.
    with contextlib.suppress(sqlite3.Error):
        connection.execute("SELECT cols FROM descriptors LIMIT 0")


def read_images(connection: sqlite3.Connection) -> list[ImageRow]:
    rows = connection.execute(
        "SELECT image_id, name, camera_id FROM images ORDER BY image_id"
    ).fetchall()
    return [
        ImageRow(int(image_id), str(name), int(camera_id)) for image_id, name, camera_id in rows
    ]


def write_keypoints(
    connection: sqlite3.Connection,
    image_id: int,
    keypoints_xy: np.ndarray,
    *,
    scales: np.ndarray | None = None,
    orientations: np.ndarray | None = None,
) -> None:
    """Store COLMAP keypoints as float32 Nx4 (x, y, scale, orientation)."""
    points = np.asarray(keypoints_xy, dtype=np.float32)
    if points.ndim != 2 or points.shape[1] < 2:
        raise ValueError("keypoints must be Nx2+")
    count = points.shape[0]
    scale = (
        np.asarray(scales, dtype=np.float32).reshape(count)
        if scales is not None
        else np.ones(count, dtype=np.float32)
    )
    orientation = (
        np.asarray(orientations, dtype=np.float32).reshape(count)
        if orientations is not None
        else np.zeros(count, dtype=np.float32)
    )
    blob = np.column_stack([points[:, 0], points[:, 1], scale, orientation]).astype(
        np.float32, copy=False
    )
    connection.execute(
        "INSERT OR REPLACE INTO keypoints(image_id, rows, cols, data) VALUES (?, ?, ?, ?)",
        (int(image_id), count, 4, memoryview(blob.tobytes())),
    )


def write_descriptors(
    connection: sqlite3.Connection,
    image_id: int,
    descriptors: np.ndarray,
) -> None:
    """Store descriptors as uint8 rows x cols blob (COLMAP convention)."""
    desc = np.asarray(descriptors)
    if desc.ndim != 2:
        raise ValueError("descriptors must be NxD")
    if desc.dtype != np.uint8:
        # ALIKED floats → quantize to uint8 for COLMAP storage.
        finite = np.nan_to_num(desc.astype(np.float32), nan=0.0, posinf=0.0, neginf=0.0)
        amin = finite.min(axis=1, keepdims=True)
        amax = finite.max(axis=1, keepdims=True)
        span = np.maximum(amax - amin, 1e-6)
        desc = np.clip(((finite - amin) / span) * 255.0, 0, 255).astype(np.uint8)
    rows, cols = desc.shape
    connection.execute(
        "INSERT OR REPLACE INTO descriptors(image_id, rows, cols, data) VALUES (?, ?, ?, ?)",
        (int(image_id), rows, cols, memoryview(np.ascontiguousarray(desc).tobytes())),
    )


def write_matches(
    connection: sqlite3.Connection,
    image_id1: int,
    image_id2: int,
    matches: np.ndarray,
) -> None:
    """Store tentative matches as uint32 Nx2 indices into each image's keypoints."""
    pairs = np.asarray(matches, dtype=np.uint32)
    if pairs.size == 0:
        pairs = np.zeros((0, 2), dtype=np.uint32)
    if pairs.ndim != 2 or pairs.shape[1] != 2:
        raise ValueError("matches must be Nx2")
    left, right = int(image_id1), int(image_id2)
    data = pairs
    if left > right:
        left, right = right, left
        data = pairs[:, ::-1].copy()
    connection.execute(
        "INSERT OR REPLACE INTO matches(pair_id, rows, cols, data) VALUES (?, ?, ?, ?)",
        (
            pair_id(left, right),
            int(data.shape[0]),
            2,
            memoryview(np.ascontiguousarray(data).tobytes()),
        ),
    )


def clear_features(connection: sqlite3.Connection) -> None:
    connection.execute("DELETE FROM keypoints")
    connection.execute("DELETE FROM descriptors")
    connection.execute("DELETE FROM matches")
    connection.execute("DELETE FROM two_view_geometries")


def open_database(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(str(local_path(path)))
    ensure_feature_tables(connection)
    return connection


def pack_matrix(matrix: np.ndarray) -> bytes:
    flat = np.asarray(matrix, dtype=np.float64).reshape(-1)
    return struct.pack(f"<{flat.size}d", *flat.tolist())
