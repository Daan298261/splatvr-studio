"""Scale a reconstructed scene so the recording camera sits at a known height.

The desktop preview rotates scene coordinates 180 degrees around Z, which makes Y up.
The floor is a low percentile of the point cloud in that frame. A uniform scale then
puts the median camera at the height entered in the UI. The original PLY is not modified.
"""

from __future__ import annotations

import math
import struct
import sys
from array import array
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from .local_files import local_path
from .preview_camera import Vector, _axes, colmap_camera_centers, lingbot_camera_centers

MIN_CM = 150.0
MAX_CM = 180.0
DEFAULT_CM = 165.0  # Median of 1.5 m and 1.8 m.
_FLOOR_FRACTION = 0.05
_SAMPLE_CAP = 20_000


@dataclass(frozen=True)
class RoomScale:
    capture_height_m: float
    camera_height_scene: float
    floor_y: float
    scale: float


def parse_capture_height_cm(text: object) -> float:
    """Accept centimetres from 150 to 180. ``165`` is the prefilled default."""
    raw = str(text).strip().replace(",", ".")
    try:
        value = float(raw)
    except ValueError as error:
        raise ValueError("Camera height must be between 150 and 180 cm.") from error
    if not math.isfinite(value) or value < MIN_CM or value > MAX_CM:
        raise ValueError("Camera height must be between 150 and 180 cm.")
    return value


def capture_height_m(centimetres: float) -> float:
    return centimetres / 100.0


def measure_room_scale(
    camera_ys: Sequence[float],
    point_ys: Sequence[float],
    capture_height_m: float,
) -> RoomScale:
    """``camera_ys`` and ``point_ys`` are already in the Y-up preview frame."""
    if not camera_ys or not point_ys:
        raise ValueError("Room scale needs camera poses and a point cloud.")
    if not math.isfinite(capture_height_m) or capture_height_m <= 0:
        raise ValueError("Camera height must be a positive number of metres.")
    ordered_cameras = sorted(float(value) for value in camera_ys)
    ordered_points = sorted(float(value) for value in point_ys)
    if not all(math.isfinite(value) for value in (*ordered_cameras, *ordered_points)):
        raise ValueError("Room scale received a non-finite coordinate.")
    median_camera = ordered_cameras[len(ordered_cameras) // 2]
    floor_index = int((len(ordered_points) - 1) * _FLOOR_FRACTION)
    floor_y = ordered_points[floor_index]
    height = median_camera - floor_y
    if height <= 1e-4:
        raise ValueError("Could not measure a camera height above the floor.")
    scale = capture_height_m / height
    if not 1e-4 < scale < 1e4:
        raise ValueError("Room scale is outside a usable range.")
    return RoomScale(capture_height_m, height, floor_y, scale)


def viewer_y(x: float, y: float, z: float) -> float:
    """Y after the preview's 180 degree rotation about Z."""
    del x, z
    return -y


def colmap_bin_camera_centers(path: Path) -> list[Vector]:
    """Read camera centres from a COLMAP ``images.bin`` into the preview frame."""
    data = local_path(path).read_bytes()
    if len(data) < 8:
        raise ValueError("COLMAP images.bin is too short.")
    offset = 0

    def take(fmt: str) -> tuple[float, ...]:
        nonlocal offset
        size = struct.calcsize(fmt)
        if offset + size > len(data):
            raise ValueError("COLMAP images.bin ended early.")
        values = struct.unpack_from(fmt, data, offset)
        offset += size
        return values

    (count,) = take("<Q")
    found: list[tuple[str, Vector]] = []
    for _ in range(int(count)):
        take("<i")
        qw, qx, qy, qz = take("<4d")
        tx, ty, tz = take("<3d")
        take("<i")
        end = data.find(b"\0", offset)
        if end < 0:
            raise ValueError("COLMAP images.bin has a name that is not terminated.")
        name = data[offset:end].decode("utf-8", errors="replace")
        offset = end + 1
        (points,) = take("<Q")
        skip = int(points) * 24
        if offset + skip > len(data):
            raise ValueError("COLMAP images.bin ended during its point list.")
        offset += skip
        center, _, _ = _axes(
            [str(qw), str(qx), str(qy), str(qz), str(tx), str(ty), str(tz)]
        )
        found.append((name, center))
    found.sort(key=lambda item: item[0])
    if not found:
        raise ValueError("COLMAP images.bin contains no cameras.")
    return [center for _, center in found]


def camera_centers(result: Path) -> list[Vector]:
    """Find LingBot or COLMAP cameras that belong to a published result."""
    result = local_path(result)
    transforms = (
        result / "transforms.json",
        result / "dataset" / "transforms.json",
        result.parent / "work" / "dataset" / "transforms.json",
    )
    for path in transforms:
        if path.is_file():
            centers = lingbot_camera_centers(path.parent)
            if centers:
                return centers
    models = (
        result,
        result / "sparse",
        result.parent / "work" / "colmap" / "authoritative",
        result.parent / "work" / "brush" / "dataset" / "sparse" / "0",
        result.parent / "work" / "authoritative",
    )
    for model in models:
        if (model / "images.txt").is_file():
            centers = colmap_camera_centers(model)
            if centers:
                return centers
        binary = model / "images.bin"
        if binary.is_file():
            return colmap_bin_camera_centers(binary)
    raise ValueError(
        "This result has no camera poses, so the recording height cannot set the room scale."
    )


def point_cloud_path(result: Path) -> Path:
    result = local_path(result)
    for name in ("points_sparse.ply", "points_predicted.ply", "points.ply", "scene.ply"):
        path = result / name
        if path.is_file():
            return path
    raise ValueError("Room scale needs a point cloud or a Gaussian PLY.")


def _ply_layout(path: Path) -> tuple[int, list[tuple[str, str]], int]:
    with local_path(path).open("rb") as stream:
        if stream.readline(256).rstrip() != b"ply":
            raise ValueError("Expected a binary PLY.")
        if stream.readline(256).rstrip() != b"format binary_little_endian 1.0":
            raise ValueError("Expected a binary little-endian PLY.")
        count: int | None = None
        props: list[tuple[str, str]] = []
        for _ in range(256):
            raw = stream.readline(256)
            if not raw:
                break
            line = raw.decode("ascii").strip()
            if line.startswith("element vertex "):
                count = int(line.removeprefix("element vertex "))
            elif line.startswith("property "):
                _, kind, name = line.split()
                props.append((kind, name))
            elif line == "end_header":
                if count is None or not props:
                    break
                return count, props, stream.tell()
    raise ValueError("Invalid PLY header.")


def _row_format(props: list[tuple[str, str]]) -> struct.Struct:
    codes = {"float": "f", "uchar": "B", "int": "i", "uint": "I", "double": "d"}
    try:
        pattern = "".join(codes[kind] for kind, _ in props)
    except KeyError as error:
        raise ValueError("Unsupported PLY property type.") from error
    return struct.Struct("<" + pattern)


def sample_viewer_ys(path: Path, *, limit: int = _SAMPLE_CAP) -> list[float]:
    count, props, header = _ply_layout(path)
    names = [name for _, name in props]
    if "y" not in names:
        raise ValueError("PLY has no y coordinate.")
    y_index = names.index("y")
    row = _row_format(props)
    stride = max(1, math.ceil(count / limit)) if count else 1
    values: list[float] = []
    with local_path(path).open("rb") as stream:
        stream.seek(header)
        for index in range(count):
            payload = stream.read(row.size)
            if len(payload) != row.size:
                raise ValueError("PLY payload is shorter than declared.")
            if index % stride == 0:
                y = float(row.unpack(payload)[y_index])
                if math.isfinite(y):
                    values.append(viewer_y(0.0, y, 0.0))
    if not values:
        raise ValueError("PLY contains no finite points.")
    return values


def scale_for_result(result: Path, capture_cm: float) -> RoomScale:
    centimetres = parse_capture_height_cm(capture_cm)
    centers = camera_centers(result)
    return measure_room_scale(
        [center[1] for center in centers],
        sample_viewer_ys(point_cloud_path(result)),
        capture_height_m(centimetres),
    )


def bake_gaussian_ply(source: Path, dest: Path, scale: RoomScale) -> None:
    """Write a Y-up metric copy. Gaussian ``scale_*`` values stay in log space."""
    count, props, header_end = _ply_layout(source)
    names = [name for _, name in props]
    required = ("x", "y", "z", "scale_0", "scale_1", "scale_2")
    if any(name not in names for name in required):
        raise ValueError("Expected a Gaussian splat PLY.")
    if any(kind != "float" for kind, _ in props):
        raise ValueError("Expected a Gaussian splat PLY.")
    indexes = {name: names.index(name) for name in required}
    row = _row_format(props)
    width = len(props)
    log_scale = math.log(scale.scale)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with local_path(source).open("rb") as incoming, dest.open("wb") as outgoing:
        incoming.seek(0)
        outgoing.write(incoming.read(header_end))
        remaining = count
        while remaining:
            batch = min(remaining, 65536)
            payload = incoming.read(batch * row.size)
            if len(payload) != batch * row.size:
                raise ValueError("PLY payload is shorter than declared.")
            values = array("f")
            values.frombytes(payload)
            if sys.byteorder != "little":
                values.byteswap()
            for base in range(0, len(values), width):
                raw_x = values[base + indexes["x"]]
                raw_y = values[base + indexes["y"]]
                raw_z = values[base + indexes["z"]]
                view_x, view_y, view_z = -raw_x, -raw_y, raw_z
                values[base + indexes["x"]] = scale.scale * view_x
                values[base + indexes["y"]] = scale.scale * (view_y - scale.floor_y)
                values[base + indexes["z"]] = scale.scale * view_z
                for axis in ("scale_0", "scale_1", "scale_2"):
                    values[base + indexes[axis]] += log_scale
            if sys.byteorder != "little":
                values.byteswap()
            outgoing.write(values.tobytes())
            remaining -= batch
