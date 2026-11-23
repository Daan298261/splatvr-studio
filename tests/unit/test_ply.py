import struct
from pathlib import Path

import pytest

from splatvr_studio.ply import validate_ply

SPARSE = [("float", name) for name in ("x", "y", "z")] + [
    ("uchar", name) for name in ("red", "green", "blue")
]
GAUSSIAN = [
    ("float", name)
    for name in (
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
]


def write_fixture(path: Path, properties: list[tuple[str, str]], payload: bytes) -> None:
    lines = ["ply", "format binary_little_endian 1.0", "element vertex 1"]
    lines.extend(f"property {kind} {name}" for kind, name in properties)
    path.write_bytes(("\n".join([*lines, "end_header", ""])).encode("ascii") + payload)


def test_distinguishes_exports_and_reports_bounds(tmp_path: Path) -> None:
    sparse = tmp_path / "points.ply"
    gaussian = tmp_path / "scene.ply"
    write_fixture(sparse, SPARSE, struct.pack("<3f3B", 1, -2, 3, 0, 128, 255))
    write_fixture(gaussian, GAUSSIAN, struct.pack("<14f", *range(14)))
    info = validate_ply(sparse, "sparse")
    assert info.vertices == 1
    assert info.minimum == info.maximum == (1, -2, 3)
    assert validate_ply(gaussian, "gaussian").vertices == 1
    with pytest.raises(ValueError, match="Gaussian"):
        validate_ply(sparse, "gaussian")
    with pytest.raises(ValueError, match="RGB"):
        validate_ply(gaussian, "sparse")


def test_rejects_invalid_payloads(tmp_path: Path) -> None:
    path = tmp_path / "bad.ply"
    write_fixture(path, SPARSE, b"")
    with pytest.raises(ValueError, match="payload"):
        validate_ply(path, "sparse")
    write_fixture(path, SPARSE, struct.pack("<3f3B", float("nan"), 0, 0, 0, 0, 0))
    with pytest.raises(ValueError, match="non-finite"):
        validate_ply(path, "sparse")


def test_rejects_unsupported_and_incomplete_header(tmp_path: Path) -> None:
    path = tmp_path / "bad.ply"
    path.write_bytes(b"ply\nformat ascii 1.0\n")
    with pytest.raises(ValueError, match="binary"):
        validate_ply(path, "sparse")
    path.write_bytes(b"ply\nformat binary_little_endian 1.0\n")
    with pytest.raises(ValueError, match="header"):
        validate_ply(path, "sparse")


@pytest.mark.parametrize("extra", [("float", "f_rest_17"), ("float", "invalid name")])
def test_rejects_malformed_gaussian_properties(tmp_path: Path, extra: tuple[str, str]) -> None:
    path = tmp_path / "bad.ply"
    write_fixture(path, [*GAUSSIAN, extra], struct.pack("<15f", *range(15)))
    with pytest.raises(ValueError, match="Gaussian"):
        validate_ply(path, "gaussian")


def test_rejects_trailing_payload(tmp_path: Path) -> None:
    path = tmp_path / "bad.ply"
    write_fixture(path, SPARSE, struct.pack("<3f3B", 0, 0, 0, 0, 0, 0) + b"extra")
    with pytest.raises(ValueError, match="longer"):
        validate_ply(path, "sparse")
