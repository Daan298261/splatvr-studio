"""Read and scale COLMAP ``cameras.bin`` intrinsics (Wave 6B)."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

from .local_files import local_path

# COLMAP camera model IDs (subset used by SplatVR runs).
_MODEL_NAMES = {
    0: "SIMPLE_PINHOLE",
    1: "PINHOLE",
    2: "SIMPLE_RADIAL",
    3: "RADIAL",
    4: "OPENCV",
    5: "OPENCV_FISHEYE",
    6: "FULL_OPENCV",
    9: "SIMPLE_RADIAL_FISHEYE",
    11: "RADIAL_FISHEYE",
}

# Indices of focal / principal-point parameters within each model's ``params`` vector.
# Distortion terms are in normalized coordinates and stay unchanged when output size scales.
_SCALE_PARAM_IDX: dict[str, tuple[int, ...]] = {
    "SIMPLE_PINHOLE": (0, 1, 2),
    "PINHOLE": (0, 1, 2, 3),
    "SIMPLE_RADIAL": (0, 1, 2),
    "RADIAL": (0, 1, 2),
    "OPENCV": (0, 1, 2, 3),
    "OPENCV_FISHEYE": (0, 1, 2, 3),
    "FULL_OPENCV": (0, 1, 2, 3),
    "SIMPLE_RADIAL_FISHEYE": (0, 1, 2),
    "RADIAL_FISHEYE": (0, 1, 2),
}


@dataclass
class CameraRecord:
    camera_id: int
    model_id: int
    width: int
    height: int
    params: list[float]

    @property
    def model_name(self) -> str:
        return _MODEL_NAMES.get(self.model_id, f"UNKNOWN_{self.model_id}")


def read_cameras_bin(path: Path) -> list[CameraRecord]:
    data = local_path(path).read_bytes()
    offset = 0
    (count,) = struct.unpack_from("<Q", data, offset)
    offset += 8
    cameras: list[CameraRecord] = []
    for _ in range(count):
        camera_id, model_id = struct.unpack_from("<Ii", data, offset)
        offset += 8
        width, height = struct.unpack_from("<QQ", data, offset)
        offset += 16
        (param_count,) = struct.unpack_from("<Q", data, offset)
        offset += 8
        params = list(struct.unpack_from(f"<{param_count}d", data, offset))
        offset += 8 * param_count
        cameras.append(
            CameraRecord(
                camera_id=camera_id,
                model_id=model_id,
                width=int(width),
                height=int(height),
                params=params,
            )
        )
    return cameras


def write_cameras_bin(path: Path, cameras: list[CameraRecord]) -> None:
    target = local_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    chunks: list[bytes] = [struct.pack("<Q", len(cameras))]
    for cam in cameras:
        chunks.append(struct.pack("<Ii", cam.camera_id, cam.model_id))
        chunks.append(struct.pack("<QQ", cam.width, cam.height))
        chunks.append(struct.pack("<Q", len(cam.params)))
        chunks.append(struct.pack(f"<{len(cam.params)}d", *cam.params))
    target.write_bytes(b"".join(chunks))


def scale_cameras(cameras: list[CameraRecord], factor: float) -> list[CameraRecord]:
    if factor <= 0:
        raise ValueError("scale factor must be positive")
    if abs(factor - 1.0) < 1e-9:
        return [
            CameraRecord(
                c.camera_id,
                c.model_id,
                c.width,
                c.height,
                list(c.params),
            )
            for c in cameras
        ]
    scaled: list[CameraRecord] = []
    for cam in cameras:
        name = cam.model_name
        idxs = _SCALE_PARAM_IDX.get(name)
        if idxs is None:
            raise ValueError(f"Unsupported camera model for intrinsic scaling: {name}")
        params = list(cam.params)
        for idx in idxs:
            params[idx] *= factor
        scaled.append(
            CameraRecord(
                camera_id=cam.camera_id,
                model_id=cam.model_id,
                width=round(cam.width * factor),
                height=round(cam.height * factor),
                params=params,
            )
        )
    return scaled


def scale_cameras_bin(source: Path, destination: Path, factor: float) -> None:
    cameras = read_cameras_bin(source)
    write_cameras_bin(destination, scale_cameras(cameras, factor))
