"""Strict validation for the pinned OOOSplat and COLMAP PLY exports."""

from __future__ import annotations

import hashlib
import math
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from .local_files import local_path

if TYPE_CHECKING:
    from typing import BinaryIO

PlyKind = Literal["gaussian", "sparse"]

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


def _read_header(file: BinaryIO) -> tuple[int, tuple[str, ...]]:
    if file.readline(256).rstrip() != b"ply" or (
        file.readline(256).rstrip() != b"format binary_little_endian 1.0"
    ):
        raise ValueError("Expected a binary little-endian PLY.")
    fields: list[str] = []
    for _ in range(128):
        line = file.readline(256).decode("ascii").strip()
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
    harmonics = set(names) - _GAUSSIAN
    valid_harmonics = {f"f_rest_{index}" for index in range(len(harmonics))}
    if (
        len(set(names)) != len(names)
        or not _GAUSSIAN.issubset(names)
        or len(harmonics) not in (0, 9, 24, 45)
        or harmonics != valid_harmonics
        or any(not field.startswith("property float ") for field in fields)
    ):
        raise ValueError("Expected the Gaussian splat fields used by OOOBrush.")
    return struct.Struct(f"<{len(fields)}f"), (names.index("x"), names.index("y"), names.index("z"))


def validate_ply(path: Path, kind: PlyKind) -> PlyInfo:
    with local_path(path).open("rb") as file:
        count, fields = _read_header(file)
        row_type, (x, y, z) = _schema(fields, kind)
        minimum = (math.inf, math.inf, math.inf)
        maximum = (-math.inf, -math.inf, -math.inf)
        remaining = count
        while remaining:
            batch = min(remaining, 4096)
            payload = file.read(batch * row_type.size)
            if len(payload) != batch * row_type.size:
                raise ValueError("PLY payload is shorter than declared.")
            for row in row_type.iter_unpack(payload):
                if not all(map(math.isfinite, row)):
                    raise ValueError("PLY contains a non-finite value.")
                xyz = (row[x], row[y], row[z])
                minimum = tuple(map(min, minimum, xyz))
                maximum = tuple(map(max, maximum, xyz))
            remaining -= batch
        if file.read(1):
            raise ValueError("PLY payload is longer than declared.")
        file.seek(0)
        sha = hashlib.file_digest(file, "sha256").hexdigest()
    return PlyInfo(count, sha, minimum, maximum)
