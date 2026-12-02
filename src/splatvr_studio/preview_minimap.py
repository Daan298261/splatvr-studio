"""Build an offline top-down 2D minimap from LingBot-Map or COLMAP geometry.

Both LingBot-Map (points.ply + transforms.json) and COLMAP (points3D.txt + images.txt)
use OpenCV world axes (+Y down). The OOOSplat offline viewer renders scene.ply with a
180-degree rotation around Z, mapping world (x, y, z) to PlayCanvas viewer world
(-x, -y, z) where +Y is up and X-Z is the horizontal floor plane.

Looking straight down from +Y with -Z at the top and +X to the right maps viewer
horizontal coordinates (vx, vz) directly to minimap pixels (u, v) without mirroring.
"""

from __future__ import annotations

import base64
import json
import math
import struct
import zlib
from collections.abc import Iterable, Sequence
from pathlib import Path

from .local_files import local_path
from .ply import validate_ply_header
from .preview_camera import colmap_camera_centers, colmap_points_rgb, lingbot_camera_centers

DEFAULT_MAP_SIZE = 180
MAX_CAMERA_PATH = 200
_SPARSE_ROW = struct.Struct("<3f3B")
_MIN_SPAN = 1e-3
_BOUNDS_PAD_RATIO = 0.10


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(kind + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)


def encode_rgba_png(width: int, height: int, rgba: bytes) -> bytes:
    """Encode an RGBA8 buffer into a standard PNG using only the Python stdlib."""
    if width <= 0 or height <= 0:
        raise ValueError("Minimap dimensions must be positive.")
    stride = width * 4
    if len(rgba) != stride * height:
        raise ValueError("RGBA buffer length does not match image dimensions.")
    raw = bytearray((stride + 1) * height)
    for row in range(height):
        src = row * stride
        dst = row * (stride + 1)
        raw[dst] = 0  # Filter type 0 (None)
        raw[dst + 1 : dst + 1 + stride] = rgba[src : src + stride]
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    compressed = zlib.compress(bytes(raw), level=6)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", compressed)
        + _png_chunk(b"IEND", b"")
    )


def _quantile(sorted_values: Sequence[float], fraction: float) -> float:
    if not sorted_values:
        raise ValueError("Cannot compute quantile of empty sequence.")
    index = max(0, min(len(sorted_values) - 1, round(fraction * (len(sorted_values) - 1))))
    return sorted_values[index]


def _square_bounds(
    points: Sequence[tuple[float, float, float, int, int, int]],
    cameras: Sequence[tuple[float, float, float]],
) -> tuple[float, float, float, float]:
    xs = sorted(point[0] for point in points)
    zs = sorted(point[2] for point in points)
    if len(xs) >= 20:
        min_x, max_x = _quantile(xs, 0.02), _quantile(xs, 0.98)
        min_z, max_z = _quantile(zs, 0.02), _quantile(zs, 0.98)
    elif xs:
        min_x, max_x = xs[0], xs[-1]
        min_z, max_z = zs[0], zs[-1]
    elif cameras:
        cam_xs = [camera[0] for camera in cameras]
        cam_zs = [camera[2] for camera in cameras]
        min_x, max_x = min(cam_xs), max(cam_xs)
        min_z, max_z = min(cam_zs), max(cam_zs)
    else:
        raise ValueError("Minimap requires at least one finite point or camera position.")

    for cx, _, cz in cameras:
        min_x = min(min_x, cx)
        max_x = max(max_x, cx)
        min_z = min(min_z, cz)
        max_z = max(max_z, cz)

    span = max(max_x - min_x, max_z - min_z, _MIN_SPAN)
    padded_span = span * (1.0 + 2.0 * _BOUNDS_PAD_RATIO)
    mid_x = 0.5 * (min_x + max_x)
    mid_z = 0.5 * (min_z + max_z)
    half = 0.5 * padded_span
    return mid_x - half, mid_x + half, mid_z - half, mid_z + half


def _downsample_path(
    cameras: Sequence[tuple[float, float, float]], limit: int = MAX_CAMERA_PATH
) -> list[list[float]]:
    if not cameras:
        return []
    if len(cameras) <= limit:
        selected = cameras
    else:
        step = (len(cameras) - 1) / (limit - 1)
        selected = [cameras[round(index * step)] for index in range(limit)]
    return [[round(camera[0], 4), round(camera[2], 4)] for camera in selected]


def _rasterize_top_down(
    points: Sequence[tuple[float, float, float, int, int, int]],
    bounds: tuple[float, float, float, float],
    size: int,
    *,
    splat_radius: int,
) -> bytes:
    min_x, max_x, min_z, max_z = bounds
    span_x = max(max_x - min_x, _MIN_SPAN)
    span_z = max(max_z - min_z, _MIN_SPAN)
    cell_count = size * size
    r_sum = [0.0] * cell_count
    g_sum = [0.0] * cell_count
    b_sum = [0.0] * cell_count
    counts = [0] * cell_count
    scale = size - 1

    for vx, _, vz, red, green, blue in points:
        u = round(((vx - min_x) / span_x) * scale)
        v = round(((vz - min_z) / span_z) * scale)
        if not (0 <= u < size and 0 <= v < size):
            continue
        index = v * size + u
        r_sum[index] += red
        g_sum[index] += green
        b_sum[index] += blue
        counts[index] += 1

    rgba = bytearray(cell_count * 4)
    for index, count in enumerate(counts):
        if count == 0:
            continue
        base = index * 4
        # Slight brightness lift keeps indoor dark floors legible on the dark minimap card.
        red_val = min(255, round(r_sum[index] / count * 1.12 + 12))
        green_val = min(255, round(g_sum[index] / count * 1.12 + 12))
        blue_val = min(255, round(b_sum[index] / count * 1.12 + 12))
        alpha_val = min(240, 140 + min(count, 5) * 20)
        rgba[base] = red_val
        rgba[base + 1] = green_val
        rgba[base + 2] = blue_val
        rgba[base + 3] = alpha_val

    if splat_radius > 0:
        dilated = bytearray(rgba)
        for row in range(size):
            for col in range(size):
                base = (row * size + col) * 4
                if rgba[base + 3] > 0:
                    continue
                acc_r = acc_g = acc_b = acc_a = neighbors = 0
                for dr in range(-splat_radius, splat_radius + 1):
                    nr = row + dr
                    if not (0 <= nr < size):
                        continue
                    for dc in range(-splat_radius, splat_radius + 1):
                        nc = col + dc
                        if not (0 <= nc < size):
                            continue
                        nbase = (nr * size + nc) * 4
                        na = rgba[nbase + 3]
                        if na > 0:
                            acc_r += rgba[nbase]
                            acc_g += rgba[nbase + 1]
                            acc_b += rgba[nbase + 2]
                            acc_a += na
                            neighbors += 1
                if neighbors > 0:
                    dilated[base] = acc_r // neighbors
                    dilated[base + 1] = acc_g // neighbors
                    dilated[base + 2] = acc_b // neighbors
                    dilated[base + 3] = max(64, (acc_a // neighbors) // 2)
        rgba = dilated

    return encode_rgba_png(size, size, bytes(rgba))


def _read_sparse_ply_viewer_points(
    path: Path,
) -> list[tuple[float, float, float, int, int, int]]:
    count = validate_ply_header(path, "sparse")
    resolved = local_path(path)
    points: list[tuple[float, float, float, int, int, int]] = []
    with resolved.open("rb") as file:
        for _ in range(128):
            if file.readline(256).decode("ascii").strip() == "end_header":
                break
        payload = file.read(count * _SPARSE_ROW.size)
    if len(payload) != count * _SPARSE_ROW.size:
        raise ValueError("PLY payload is shorter than declared.")
    for x, y, z, red, green, blue in _SPARSE_ROW.iter_unpack(payload):
        if math.isfinite(x) and math.isfinite(y) and math.isfinite(z):
            # Viewer applies 180 deg Z rotation: (x, y, z) -> (-x, -y, z).
            points.append((-x, -y, z, red, green, blue))
    return points


def _build_minimap(
    points: Iterable[tuple[float, float, float, int, int, int]],
    cameras: Sequence[tuple[float, float, float]],
    *,
    source: str,
    label: str,
    size: int = DEFAULT_MAP_SIZE,
) -> dict[str, object]:
    if not 64 <= size <= 512:
        raise ValueError("Minimap size must be between 64 and 512 pixels.")
    point_list = [
        point
        for point in points
        if math.isfinite(point[0]) and math.isfinite(point[1]) and math.isfinite(point[2])
    ]
    camera_list = [
        camera
        for camera in cameras
        if math.isfinite(camera[0]) and math.isfinite(camera[1]) and math.isfinite(camera[2])
    ]
    bounds = _square_bounds(point_list, camera_list)
    # Dilate slightly when geometry is sparse so the top-down silhouette stays readable.
    splat_radius = 1 if len(point_list) < 25_000 else 0
    png_bytes = _rasterize_top_down(point_list, bounds, size, splat_radius=splat_radius)
    encoded = base64.b64encode(png_bytes).decode("ascii")
    min_x, max_x, min_z, max_z = bounds
    return {
        "schemaVersion": 1,
        "source": source,
        "label": label,
        "width": size,
        "height": size,
        "bounds": {
            "minX": round(min_x, 6),
            "maxX": round(max_x, 6),
            "minZ": round(min_z, 6),
            "maxZ": round(max_z, 6),
        },
        "imageDataUrl": f"data:image/png;base64,{encoded}",
        "cameraPath": _downsample_path(camera_list),
        "pointCount": len(point_list),
        "cameraCount": len(camera_list),
    }


def _resolve_lingbot_points(dataset: Path) -> Path:
    transforms_path = local_path(dataset / "transforms.json")
    seed_name = "points.ply"
    if transforms_path.is_file():
        document = json.loads(transforms_path.read_text("utf-8"))
        if isinstance(document, dict) and isinstance(document.get("ply_file_path"), str):
            candidate = Path(document["ply_file_path"])
            if not candidate.is_absolute() and ".." not in candidate.parts:
                seed_name = document["ply_file_path"]
    points_path = local_path(dataset / seed_name)
    if not points_path.is_file():
        fallback = local_path(dataset / "points_predicted.ply")
        if fallback.is_file():
            return fallback
        raise FileNotFoundError(f"LingBot-Map predicted points file not found: {points_path}")
    return points_path


def minimap_from_lingbot(dataset: Path, *, size: int = DEFAULT_MAP_SIZE) -> dict[str, object]:
    """Build a top-down minimap payload from a LingBot-Map dataset."""
    dataset = local_path(dataset)
    points_path = _resolve_lingbot_points(dataset)
    points = _read_sparse_ply_viewer_points(points_path)
    transforms_path = local_path(dataset / "transforms.json")
    cameras = lingbot_camera_centers(dataset) if transforms_path.is_file() else []
    return _build_minimap(
        points,
        cameras,
        source="lingbot-map",
        label="LingBot-Map",
        size=size,
    )


def minimap_from_colmap(model: Path, *, size: int = DEFAULT_MAP_SIZE) -> dict[str, object]:
    """Build a top-down minimap payload from a COLMAP text model (points3D.txt + images.txt)."""
    model = local_path(model)
    points = colmap_points_rgb(model)
    cameras = colmap_camera_centers(model)
    return _build_minimap(
        points,
        cameras,
        source="colmap",
        label="Map",
        size=size,
    )
