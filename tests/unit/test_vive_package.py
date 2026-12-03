import json
import struct
from pathlib import Path

import pytest

from splatvr_studio.ply import validate_ply
from splatvr_studio.vive_package import export_vive_package, unpack_vive_package
from tests.unit.test_room_scale import write_gaussian


def _result(root: Path, *, gaussian: bool) -> Path:
    result = root / "result"
    result.mkdir()
    if gaussian:
        write_gaussian(result / "scene.ply", (0, 0, 0, 0.1, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0))
    else:
        header = (
            "ply\nformat binary_little_endian 1.0\nelement vertex 1\n"
            "property float x\nproperty float y\nproperty float z\n"
            "property uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n"
        )
        payload = struct.pack("<3f3B", 0, 0, 0, 1, 2, 3)
        (result / "scene.ply").write_bytes(header.encode("ascii") + payload)
    camera = [[1, 0, 0, 0], [0, 1, 0, -2], [0, 0, -1, 0], [0, 0, 0, 1]]
    (result / "transforms.json").write_text(
        json.dumps({"frames": [{"transform_matrix": camera}]}),
        encoding="utf-8",
    )
    (result / "exports.json").write_text(
        json.dumps(
            {
                "backend": "lingbot-map",
                "coordinateFrame": {"world": "lingbot-map-prediction"},
            }
        ),
        encoding="utf-8",
    )
    return result


def test_vive_zip_round_trips_the_baked_hash(tmp_path: Path) -> None:
    result = _result(tmp_path, gaussian=True)
    original = (result / "scene.ply").read_bytes()
    archive = export_vive_package(result, tmp_path / "vive.zip", "165")
    assert (result / "scene.ply").read_bytes() == original
    unpacked = unpack_vive_package(archive, tmp_path / "unpacked")
    document = json.loads((unpacked / "vive-scene.json").read_text("utf-8"))
    assert document["captureHeightM"] == pytest.approx(1.65)
    assert document["roomScale"] == pytest.approx(1.65 / 2)
    assert document["headset"]["tracking"] == "lighthouse-two-base-stations"
    assert document["headset"]["runtime"] == "steamvr-openxr"
    assert document["display"]["supersampling"] == 1.5
    assert document["backend"] == "lingbot-map"
    baked = validate_ply(unpacked / "scene.ply", "gaussian")
    assert document["assets"]["scene"]["sha256"] == baked.sha256


def test_vive_package_rejects_a_sparse_only_directory(tmp_path: Path) -> None:
    result = _result(tmp_path, gaussian=False)
    with pytest.raises(ValueError, match="Gaussian"):
        export_vive_package(result, tmp_path / "vive.zip", 165)
