"""Unit tests for COLMAP cameras.bin scaling (Wave 6B)."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from splatvr_studio.colmap_cameras import (
    read_cameras_bin,
    scale_cameras,
    write_cameras_bin,
)


def _pinhole(width: int = 1920, height: int = 1080) -> bytes:
    chunks = [
        struct.pack("<Q", 1),
        struct.pack("<Ii", 1, 1),
        struct.pack("<QQ", width, height),
        struct.pack("<Q", 4),
        struct.pack("<4d", 900.0, 901.0, width / 2, height / 2),
    ]
    return b"".join(chunks)


def test_scale_cameras_doubles_intrinsics(tmp_path: Path) -> None:
    src = tmp_path / "cameras.bin"
    src.write_bytes(_pinhole())
    cameras = read_cameras_bin(src)
    scaled = scale_cameras(cameras, 2.0)
    assert scaled[0].width == 3840
    assert scaled[0].height == 2160
    assert scaled[0].params[0] == pytest.approx(1800.0)
    assert scaled[0].params[2] == pytest.approx(1920.0)
    assert scaled[0].params[3] == pytest.approx(1080.0)

    out = tmp_path / "scaled.bin"
    write_cameras_bin(out, scaled)
    reread = read_cameras_bin(out)
    assert reread[0].width == 3840
