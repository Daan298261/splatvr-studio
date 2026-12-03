"""Derive an offline OOOSplat preview camera from a COLMAP text model or LingBot-Map dataset."""

import json
import math
import re
import struct
from collections.abc import Iterator, Sequence
from pathlib import Path
from statistics import median

from .local_files import local_path
from .ply import validate_ply_header

Vector = tuple[float, float, float]

_SINGLE_FOCAL = {"SIMPLE_PINHOLE", "SIMPLE_RADIAL", "RADIAL"}
_DUAL_FOCAL = {"PINHOLE", "OPENCV", "FULL_OPENCV"}
_SPARSE_ROW = struct.Struct("<3f3B")
_COLMAP_CLIP_PREFIX = re.compile(r"^b[0-9a-f]{32}_s(\d{4})_")
_LINGBOT_CLIP_PREFIX = re.compile(r"^c(\d{3})_")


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


def _view_from_axes(
    center: Vector, forward: Vector, up: Vector, distance: float, fov: float
) -> dict[str, object]:
    yaw = math.atan2(-forward[0], -forward[2])
    pitch = math.asin(max(-1.0, min(1.0, -forward[1])))
    cos_yaw, sin_yaw = math.cos(yaw), math.sin(yaw)
    right = (cos_yaw, 0.0, -sin_yaw)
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
        "fov": fov,
        "nearClip": distance / 1000,
        "farClip": distance * 100,
    }


def _normalize(vector: Vector, message: str) -> Vector:
    length = math.hypot(*vector)
    if not math.isfinite(length) or length == 0.0:
        raise ValueError(message)
    return (vector[0] / length, vector[1] / length, vector[2] / length)


def colmap_camera_centers(model: Path) -> list[Vector]:
    """Return COLMAP camera centers in viewer world coordinates, ordered by image name."""
    frames = _records(model / "images.txt")
    ordered: list[tuple[str, Vector]] = []
    for pose, _ in zip(frames, frames, strict=True):
        if len(pose) < 10:
            continue
        center, _, _ = _axes(pose[1:8])
        ordered.append((pose[9], center))
    ordered.sort(key=lambda item: item[0])
    return [center for _, center in ordered]


def colmap_clip_camera_centers(
    model: Path, clip_names: Sequence[str] | None = None
) -> list[tuple[int, str, list[Vector]]]:
    """Group COLMAP camera centers by OOOSplat multi-clip prefix ``b<hex32>_sNNNN_``."""
    frames = _records(model / "images.txt")
    grouped: dict[int, list[tuple[str, Vector]]] = {}
    for pose, _ in zip(frames, frames, strict=True):
        if len(pose) < 10:
            continue
        match = _COLMAP_CLIP_PREFIX.match(pose[9])
        if not match:
            continue
        clip_idx = int(match.group(1))
        center, _, _ = _axes(pose[1:8])
        grouped.setdefault(clip_idx, []).append((pose[9], center))
    result: list[tuple[int, str, list[Vector]]] = []
    for clip_idx in sorted(grouped):
        entries = sorted(grouped[clip_idx], key=lambda item: item[0])
        label = (
            clip_names[clip_idx]
            if clip_names is not None and 0 <= clip_idx < len(clip_names)
            else f"Clip {clip_idx + 1}"
        )
        result.append((clip_idx, label, [center for _, center in entries]))
    return result


def colmap_points_rgb(model: Path) -> list[tuple[float, float, float, int, int, int]]:
    """Return COLMAP points3D.txt XYZ/RGB transformed into viewer world coordinates."""
    points: list[tuple[float, float, float, int, int, int]] = []
    for row in _records(model / "points3D.txt"):
        if len(row) < 7:
            continue
        x, y, z = map(float, row[1:4])
        if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
            continue
        red = max(0, min(255, int(row[4])))
        green = max(0, min(255, int(row[5])))
        blue = max(0, min(255, int(row[6])))
        points.append((-x, -y, z, red, green, blue))
    return points


def _lingbot_axes(matrix: object) -> tuple[Vector, Vector, Vector]:
    """Return viewer-world camera center, forward and up from a LingBot OpenGL C2W 4x4 matrix."""
    if not isinstance(matrix, list) or len(matrix) < 3:
        raise ValueError("Invalid LingBot-Map transform_matrix.")
    rows: list[list[float]] = []
    for row in matrix[:3]:
        if not isinstance(row, list) or len(row) < 4:
            raise ValueError("Invalid LingBot-Map transform_matrix row.")
        values = [float(v) for v in row[:4]]
        if not all(math.isfinite(v) for v in values):
            raise ValueError("Non-finite LingBot-Map camera pose.")
        rows.append(values)
    # OpenGL C2W has center in col 3, camera up in col 1, camera -forward in col 2.
    # Viewer rotates scene.ply 180 deg around Z: (x, y, z) -> (-x, -y, z).
    center = (-rows[0][3], -rows[1][3], rows[2][3])
    forward = _normalize(
        (rows[0][2], rows[1][2], -rows[2][2]),
        "Degenerate LingBot-Map camera forward axis.",
    )
    up = _normalize(
        (-rows[0][1], -rows[1][1], rows[2][1]),
        "Degenerate LingBot-Map camera up axis.",
    )
    return center, forward, up


def _load_lingbot_transforms(dataset: Path) -> tuple[dict[str, object], list[object]]:
    document = json.loads(local_path(dataset / "transforms.json").read_text("utf-8"))
    if not isinstance(document, dict):
        raise TypeError("Invalid LingBot-Map transforms.json.")
    frames = document.get("frames")
    if not isinstance(frames, list):
        raise TypeError("Invalid LingBot-Map transforms.json frames.")
    return document, frames


def lingbot_camera_centers(dataset: Path) -> list[Vector]:
    """Return LingBot-Map camera centers in viewer world coordinates, in frame order."""
    _, frames = _load_lingbot_transforms(dataset)
    centers: list[Vector] = []
    for frame in frames:
        if not isinstance(frame, dict) or "transform_matrix" not in frame:
            continue
        center, _, _ = _lingbot_axes(frame["transform_matrix"])
        centers.append(center)
    return centers


def lingbot_clip_camera_centers(
    dataset: Path, clip_names: Sequence[str] | None = None
) -> list[tuple[int, str, list[Vector]]]:
    """Group LingBot-Map camera centers by ``clipRanges`` or ``cNNN_`` frame prefix."""
    document, frames = _load_lingbot_transforms(dataset)
    centers: list[tuple[str, Vector]] = []
    for frame in frames:
        if not isinstance(frame, dict) or "transform_matrix" not in frame:
            continue
        center, _, _ = _lingbot_axes(frame["transform_matrix"])
        name = Path(str(frame.get("file_path", ""))).name
        centers.append((name, center))

    ranges = document.get("clipRanges")
    if isinstance(ranges, list) and len(ranges) > 1:
        tracks: list[tuple[int, str, list[Vector]]] = []
        for idx, row in enumerate(ranges):
            if not isinstance(row, dict):
                continue
            start = int(row.get("start", 0))
            count = int(row.get("count", 0))
            clip_idx = int(row.get("clipIndex", idx))
            label = str(
                row.get("clip")
                or (
                    clip_names[clip_idx]
                    if clip_names is not None and 0 <= clip_idx < len(clip_names)
                    else f"Clip {clip_idx + 1}"
                )
            )
            seg = [center for _, center in centers[start : start + count]]
            if seg:
                tracks.append((clip_idx, label, seg))
        if len(tracks) > 1:
            return tracks

    grouped: dict[int, list[Vector]] = {}
    for name, center in centers:
        match = _LINGBOT_CLIP_PREFIX.match(name)
        if not match:
            continue
        grouped.setdefault(int(match.group(1)), []).append(center)
    if len(grouped) <= 1:
        return []
    result: list[tuple[int, str, list[Vector]]] = []
    for clip_idx in sorted(grouped):
        label = (
            clip_names[clip_idx]
            if clip_names is not None and 0 <= clip_idx < len(clip_names)
            else f"Clip {clip_idx + 1}"
        )
        result.append((clip_idx, label, grouped[clip_idx]))
    return result


def _read_ply_viewer_xyz(path: Path) -> list[Vector]:
    count = validate_ply_header(path, "sparse")
    resolved = local_path(path)
    with resolved.open("rb") as file:
        for _ in range(128):
            if file.readline(256).decode("ascii").strip() == "end_header":
                break
        payload = file.read(count * _SPARSE_ROW.size)
    if len(payload) != count * _SPARSE_ROW.size:
        raise ValueError("PLY payload is shorter than declared.")
    points: list[Vector] = []
    for x, y, z, _, _, _ in _SPARSE_ROW.iter_unpack(payload):
        if math.isfinite(x) and math.isfinite(y) and math.isfinite(z):
            points.append((-x, -y, z))
    return points


def lingbot_camera_view(dataset: Path) -> dict[str, object]:
    """Derive an offline preview camera from a LingBot-Map dataset."""
    dataset = local_path(dataset)
    document, frames = _load_lingbot_transforms(dataset)
    if not frames:
        raise ValueError("LingBot-Map transforms.json contains no frames.")
    seed_name = document.get("ply_file_path")
    if (
        not isinstance(seed_name, str)
        or Path(seed_name).is_absolute()
        or ".." in Path(seed_name).parts
    ):
        seed_name = "points.ply"
    points_path = local_path(dataset / seed_name)
    if not points_path.is_file():
        points_path = local_path(dataset / "points_predicted.ply")
    points = _read_ply_viewer_xyz(points_path)
    for frame in frames:
        if not isinstance(frame, dict):
            continue
        fy = float(frame.get("fl_y", 0.0))
        height = float(frame.get("h", 0.0))
        if not (math.isfinite(fy) and fy > 0 and math.isfinite(height) and height > 0):
            raise ValueError("Missing or invalid intrinsics in LingBot-Map transforms.json.")
        center, forward, up = _lingbot_axes(frame.get("transform_matrix"))
        depths = [
            depth
            for px, py, pz in points
            if (
                depth := _dot(
                    (px - center[0], py - center[1], pz - center[2]),
                    forward,
                )
            )
            > 0
            and math.isfinite(depth)
        ]
        if depths:
            fov = math.degrees(2 * math.atan2(height, 2 * fy))
            return _view_from_axes(center, forward, up, median(depths), fov)
    raise ValueError("No visible predicted geometry for any LingBot-Map preview camera.")


def camera_view(model: Path, *, panorama: bool = False) -> dict[str, object]:
    frames = _records(model / "images.txt")
    views = (
        (pose, observations)
        for pose, observations in zip(frames, frames, strict=True)
        if len(pose) >= 10
    )
    if panorama:
        front_suffixes = ("/front.png", "/front.jpg")
        candidates = sorted(
            (pose for pose, _ in views),
            key=lambda pose: (
                pose[9].partition("/")[0],
                not pose[9].endswith(front_suffixes),
                pose[9],
            ),
        )
        if not any(pose[9].endswith(front_suffixes) for pose in candidates):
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
    return _view_from_axes(center, forward, up, distance, _vertical_fov(model, view[8]))
