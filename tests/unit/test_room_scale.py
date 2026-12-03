import math
import struct
from pathlib import Path

import pytest

from splatvr_studio.ply import validate_ply
from splatvr_studio.room_scale import (
    RoomScale,
    bake_gaussian_ply,
    colmap_bin_camera_centers,
    measure_room_scale,
    parse_capture_height_cm,
)

GAUSSIAN = (
    "x",
    "y",
    "z",
    "opacity",
    "scale_0",
    "scale_1",
    "scale_2",
    "rot_0",
    "rot_1",
    "rot_2",
    "rot_3",
    "f_dc_0",
    "f_dc_1",
    "f_dc_2",
)


def write_gaussian(path: Path, values: tuple[float, ...]) -> None:
    lines = ["ply", "format binary_little_endian 1.0", "element vertex 1"]
    lines.extend(f"property float {name}" for name in GAUSSIAN)
    header = ("\n".join([*lines, "end_header", ""])).encode("ascii")
    path.write_bytes(header + struct.pack("<14f", *values))


def test_capture_height_accepts_165_and_rejects_the_edges() -> None:
    assert parse_capture_height_cm("165") == 165
    assert parse_capture_height_cm("165,5") == 165.5
    assert parse_capture_height_cm(150) == 150
    assert parse_capture_height_cm("180") == 180
    with pytest.raises(ValueError, match="150 and 180"):
        parse_capture_height_cm("149.9")
    with pytest.raises(ValueError, match="150 and 180"):
        parse_capture_height_cm("181")
    with pytest.raises(ValueError, match="150 and 180"):
        parse_capture_height_cm("tall")


def test_scale_puts_the_median_camera_at_the_recording_height() -> None:
    fitted = measure_room_scale([2.0, 4.0], [0.0, 9.0], 1.65)
    assert fitted.scale == pytest.approx(1.65 / fitted.camera_height_scene)
    assert fitted.camera_height_scene == pytest.approx(4.0)
    assert fitted.floor_y == pytest.approx(0.0)


def test_bake_is_y_up_metres_and_adds_the_log_scale(tmp_path: Path) -> None:
    source = tmp_path / "scene.ply"
    original = (1.0, -2.0, 3.0, 0.2, 0.5, 0.5, 0.5, 1.0, 0.0, 0.0, 0.0, 0.1, 0.1, 0.1)
    write_gaussian(source, original)
    before = source.read_bytes()
    fitted = RoomScale(1.65, 1.0, 0.0, 2.0)
    baked = tmp_path / "vive" / "scene.ply"
    bake_gaussian_ply(source, baked, fitted)
    assert source.read_bytes() == before
    info = validate_ply(baked, "gaussian")
    assert info.vertices == 1
    payload = baked.read_bytes().split(b"end_header\n", 1)[1]
    values = struct.unpack("<14f", payload)
    assert values[0:3] == pytest.approx((-2.0, 4.0, 6.0))
    assert values[4] == pytest.approx(0.5 + math.log(2.0))
    assert values[5] == pytest.approx(0.5 + math.log(2.0))
    assert values[6] == pytest.approx(0.5 + math.log(2.0))


def test_images_bin_center_uses_the_preview_frame(tmp_path: Path) -> None:
    path = tmp_path / "images.bin"
    payload = struct.pack("<Q", 1)
    payload += struct.pack("<i", 1)
    payload += struct.pack("<4d", 1.0, 0.0, 0.0, 0.0)
    payload += struct.pack("<3d", 0.0, 0.0, 0.0)
    payload += struct.pack("<i", 1)
    payload += b"a.jpg\0"
    payload += struct.pack("<Q", 0)
    path.write_bytes(payload)
    assert colmap_bin_camera_centers(path) == [(0.0, 0.0, 0.0)]
