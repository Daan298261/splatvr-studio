"""Strict validation for the pinned OOOSplat and COLMAP PLY exports."""

from __future__ import annotations

import array
import hashlib
import math
import struct
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from .local_files import local_path

if TYPE_CHECKING:
    from typing import BinaryIO

PlyKind = Literal["gaussian", "sparse"]
_GAUSSIAN_CHUNK_ROWS = 65536
_SPARSE_CHUNK_ROWS = 16384

_SPARSE = (
    "property float x",
    "property float y",
    "property float z",
    "property uchar red",
    "property uchar green",
    "property uchar blue",
)
_GAUSSIAN = {
    "x",
    "y",
    "z",
    "opacity",
    *(f"scale_{index}" for index in range(3)),
    *(f"rot_{index}" for index in range(4)),
    *(f"f_dc_{index}" for index in range(3)),
}


@dataclass(frozen=True)
class PlyInfo:
    vertices: int
    sha256: str
    minimum: tuple[float, ...]
    maximum: tuple[float, ...]


def _read_header(file: BinaryIO, hasher: Any | None = None) -> tuple[int, tuple[str, ...]]:
    first = file.readline(256)
    second = file.readline(256)
    if hasher is not None:
        hasher.update(first)
        hasher.update(second)
    if first.rstrip() != b"ply" or second.rstrip() != b"format binary_little_endian 1.0":
        raise ValueError("Expected a binary little-endian PLY.")
    fields: list[str] = []
    for _ in range(128):
        raw = file.readline(256)
        if hasher is not None:
            hasher.update(raw)
        line = raw.decode("ascii").strip()
        if not line:
            break
        if line == "end_header":
            if not fields or not fields[0].startswith("element vertex "):
                break
            count = int(fields[0].removeprefix("element vertex "))
            if count > 0:
                return count, tuple(fields[1:])
            break
        if not line.startswith(("comment ", "obj_info ")):
            fields.append(line)
    raise ValueError("Invalid or unsupported PLY header.")


def _schema(fields: tuple[str, ...], kind: PlyKind) -> tuple[struct.Struct, tuple[int, int, int]]:
    if kind == "sparse":
        if fields != _SPARSE:
            raise ValueError("Expected a conventional XYZ/RGB COLMAP cloud.")
        return struct.Struct("<3f3B"), (0, 1, 2)
    names = tuple(field.removeprefix("property float ") for field in fields)
    normals = set(names) & {"nx", "ny", "nz"}
    harmonics = set(names) - _GAUSSIAN - normals
    valid_harmonics = {f"f_rest_{index}" for index in range(len(harmonics))}
    if (
        len(set(names)) != len(names)
        or not _GAUSSIAN.issubset(names)
        or len(normals) not in (0, 3)
        or len(harmonics) not in (0, 9, 24, 45)
        or harmonics != valid_harmonics
        or any(not field.startswith("property float ") for field in fields)
    ):
        raise ValueError("Expected conventional Gaussian splat fields.")
    return struct.Struct(f"<{len(fields)}f"), (names.index("x"), names.index("y"), names.index("z"))


def _check_f32_finite(payload: bytes) -> None:
    # Little-endian IEEE-754 binary32 is NaN/Inf iff all 8 exponent bits are 1:
    # byte 3 is 0x7F or 0xFF (top 7 exponent bits) AND byte 2 has bit 7 set (>= 0x80).
    high_bytes = payload[3::4]
    for marker in (0x7F, 0xFF):
        pos = high_bytes.find(marker)
        while pos != -1:
            if payload[pos * 4 + 2] >= 0x80:
                raise ValueError("PLY contains a non-finite value.")
            pos = high_bytes.find(marker, pos + 1)


def validate_ply_header(path: Path, kind: PlyKind) -> int:
    """Validate the PLY header, schema and exact payload byte length without scanning vertices."""
    resolved = local_path(path)
    with resolved.open("rb") as file:
        count, fields = _read_header(file)
        row_type, _ = _schema(fields, kind)
        header_size = file.tell()
    actual_size = resolved.stat().st_size
    expected_size = header_size + count * row_type.size
    if actual_size < expected_size:
        raise ValueError("PLY payload is shorter than declared.")
    if actual_size > expected_size:
        raise ValueError("PLY payload is longer than declared.")
    return count


def validate_ply(path: Path, kind: PlyKind) -> PlyInfo:
    hasher = hashlib.sha256()
    with local_path(path).open("rb") as file:
        count, fields = _read_header(file, hasher)
        row_type, (x, y, z) = _schema(fields, kind)
        min_x = min_y = min_z = math.inf
        max_x = max_y = max_z = -math.inf
        remaining = count
        if kind == "gaussian":
            stride = len(fields)
            while remaining:
                batch = min(remaining, _GAUSSIAN_CHUNK_ROWS)
                payload = file.read(batch * row_type.size)
                if len(payload) != batch * row_type.size:
                    raise ValueError("PLY payload is shorter than declared.")
                hasher.update(payload)
                _check_f32_finite(payload)
                values = array.array("f")
                values.frombytes(payload)
                if sys.byteorder != "little":
                    values.byteswap()
                xs, ys, zs = values[x::stride], values[y::stride], values[z::stride]
                batch_min_x, batch_max_x = min(xs), max(xs)
                batch_min_y, batch_max_y = min(ys), max(ys)
                batch_min_z, batch_max_z = min(zs), max(zs)
                min_x = min(min_x, batch_min_x)
                max_x = max(max_x, batch_max_x)
                min_y = min(min_y, batch_min_y)
                max_y = max(max_y, batch_max_y)
                min_z = min(min_z, batch_min_z)
                max_z = max(max_z, batch_max_z)
                remaining -= batch
        else:
            while remaining:
                batch = min(remaining, _SPARSE_CHUNK_ROWS)
                payload = file.read(batch * row_type.size)
                if len(payload) != batch * row_type.size:
                    raise ValueError("PLY payload is shorter than declared.")
                hasher.update(payload)
                for row in row_type.iter_unpack(payload):
                    rx, ry, rz = row[x], row[y], row[z]
                    if not (math.isfinite(rx) and math.isfinite(ry) and math.isfinite(rz)):
                        raise ValueError("PLY contains a non-finite value.")
                    if rx < min_x:
                        min_x = rx
                    if rx > max_x:
                        max_x = rx
                    if ry < min_y:
                        min_y = ry
                    if ry > max_y:
                        max_y = ry
                    if rz < min_z:
                        min_z = rz
                    if rz > max_z:
                        max_z = rz
                remaining -= batch
        if file.read(1):
            raise ValueError("PLY payload is longer than declared.")
    return PlyInfo(count, hasher.hexdigest(), (min_x, min_y, min_z), (max_x, max_y, max_z))
