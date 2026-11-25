"""Derive an offline OOOSplat preview camera from a COLMAP text model."""

import math
from collections.abc import Iterator, Sequence
from pathlib import Path
from statistics import median

from .local_files import local_path

Vector = tuple[float, float, float]

_SINGLE_FOCAL = {"SIMPLE_PINHOLE", "SIMPLE_RADIAL", "RADIAL"}
_DUAL_FOCAL = {"PINHOLE", "OPENCV", "FULL_OPENCV"}


def _records(path: Path) -> Iterator[list[str]]:
    with local_path(path).open(encoding="utf-8") as file:
        for line in file:
            if not line.lstrip().startswith("#"):
                yield line.split()


def _vertical_fov(model: Path, camera_id: str) -> float:
    for row in _records(model / "cameras.txt"):
        if row and row[0] == camera_id:
            model_name, height = row[1], float(row[3])
            if model_name in _SINGLE_FOCAL:
                fy = float(row[4])
            elif model_name in _DUAL_FOCAL:
                fy = float(row[5])
            else:
                raise ValueError(f"Unsupported perspective preview camera: {model_name}.")
            if all(math.isfinite(v) and v > 0 for v in (height, fy)):
                return math.degrees(2 * math.atan2(height, 2 * fy))
            break
    raise ValueError("Missing or invalid intrinsics for the registered preview camera.")


def _dot(first: Sequence[float], second: Sequence[float]) -> float:
    return sum(a * b for a, b in zip(first, second, strict=True))


def _axes(pose: list[str]) -> tuple[Vector, Vector, Vector]:
    """Return camera center, forward and up in the viewer's 180° Z rotation."""
    w, x, y, z, tx, ty, tz = map(float, pose)
    norm = math.hypot(w, x, y, z)
    if not all(map(math.isfinite, (norm, tx, ty, tz))) or norm == 0:
        raise ValueError("Invalid registered preview pose.")
    w, x, y, z = w / norm, x / norm, y / norm, z / norm
    first = (1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y))
    second = (2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x))
    third = (2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y))
    cx, cy, cz = (-_dot(column, (tx, ty, tz)) for column in zip(first, second, third, strict=True))
    return (-cx, -cy, cz), (-third[0], -third[1], third[2]), (second[0], second[1], -second[2])


def _depth(model: Path, center: Vector, forward: Vector) -> float | None:
    depths = []
    for row in _records(model / "points3D.txt"):
        if row:
            x, y, z = map(float, row[1:4])
            delta = (-x - center[0], -y - center[1], z - center[2])
            depth = _dot(delta, forward)
            if math.isfinite(depth) and depth > 0:
                depths.append(depth)
    return median(depths) if depths else None


def camera_view(model: Path, *, panorama: bool = False) -> dict[str, object]:
    frames = _records(model / "images.txt")
    views = (
        (pose, observations)
        for pose, observations in zip(frames, frames, strict=True)
        if len(pose) >= 10
    )
    if panorama:
        candidates = sorted(
            (pose for pose, _ in views),
            key=lambda pose: (
                pose[9].partition("/")[0],
                not pose[9].endswith("/front.png"),
                pose[9],
            ),
        )
        if not any(pose[9].endswith("/front.png") for pose in candidates):
            raise ValueError("No registered front cube face for preview.")
    else:
        view, tracks = max(
            (
                (pose, sum(int(point) >= 0 for point in observations[2::3]))
                for pose, observations in views
            ),
            key=lambda item: item[1],
            default=([], 0),
        )
        if not tracks:
            raise ValueError("No registered camera with sparse tracks for preview.")
        candidates = [view]
    for view in candidates:
        center, forward, up = _axes(view[1:8])
        distance = _depth(model, center, forward)
        if distance is not None:
            break
    else:
        raise ValueError("No visible sparse geometry for the registered preview camera.")
    yaw = math.atan2(-forward[0], -forward[2])
    pitch = math.asin(max(-1, min(1, -forward[1])))
    cos_yaw, sin_yaw = math.cos(yaw), math.sin(yaw)
    right = (cos_yaw, 0, -sin_yaw)
    fx, fy, fz = forward
    vertical = (sin_yaw * fy, -sin_yaw * fx - cos_yaw * fz, cos_yaw * fy)
    return {
        "target": [c + distance * f for c, f in zip(center, forward, strict=True)],
        "yaw": math.degrees(yaw),
        "pitch": math.degrees(pitch),
        "roll": math.degrees(math.atan2(_dot(up, right), _dot(up, vertical))),
        "distance": distance,
        "horizontalFrameOffset": 0,
        "projection": 0,
        "orthoHeight": 1,
        "orthographicView": None,
        "fov": _vertical_fov(model, view[8]),
        "nearClip": distance / 1000,
        "farClip": distance * 100,
    }
