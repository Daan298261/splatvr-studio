"""Unit and integration tests for offline previewer minimap generation."""

from __future__ import annotations

import base64
import json
import re
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from splatvr_studio.preview_minimap import (
    encode_rgba_png,
    minimap_from_colmap,
    minimap_from_lingbot,
)

REPO = Path(__file__).resolve().parents[2]
GAUSSIAN_FIELDS = (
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


def _write_sparse_ply(path: Path, rows: list[tuple[float, float, float, int, int, int]]) -> None:
    header = (
        "ply\n"
        "format binary_little_endian 1.0\n"
        f"element vertex {len(rows)}\n"
        "property float x\nproperty float y\nproperty float z\n"
        "property uchar red\nproperty uchar green\nproperty uchar blue\n"
        "end_header\n"
    ).encode("ascii")
    payload = b"".join(struct.pack("<3f3B", *row) for row in rows)
    path.write_bytes(header + payload)


def _write_gaussian_ply(path: Path) -> None:
    header = "\n".join(
        [
            "ply",
            "format binary_little_endian 1.0",
            "element vertex 1",
            *(f"property float {name}" for name in GAUSSIAN_FIELDS),
            "end_header",
            "",
        ]
    ).encode("ascii")
    path.write_bytes(header + struct.pack("<14f", *range(14)))


def _write_fake_upstream(root: Path) -> None:
    (root / "html-viewer").mkdir(parents=True)
    (root / "html-viewer/style.css").write_text("body{margin:0}", encoding="utf-8")
    (root / "html-viewer/body.html").write_text('<canvas id="scene"></canvas>', encoding="utf-8")
    (root / ".cache/html-viewer").mkdir(parents=True)
    (root / ".cache/html-viewer/runtime.js").write_text("console.log('ok');", encoding="utf-8")
    (root / "licenses").mkdir(parents=True)
    (root / "licenses/PlayCanvas-MIT.txt").write_text("MIT", encoding="utf-8")
    (root / "LICENSE").write_text("Apache-2.0", encoding="utf-8")
    (root / "NOTICE").write_text("Notice", encoding="utf-8")


def _extract_viewer_config(html_path: Path) -> dict[str, object]:
    text = html_path.read_text("utf-8")
    match = re.search(
        r'<script type="application/json" id="viewer-config">(.*?)</script>',
        text,
        re.DOTALL,
    )
    assert match is not None
    parsed = json.loads(match.group(1))
    assert isinstance(parsed, dict)
    return parsed


def test_encode_rgba_png_writes_valid_png_signature_and_dimensions() -> None:
    data = bytes([255, 0, 0, 255] * 4)
    png = encode_rgba_png(2, 2, data)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    width, height, bit_depth, color_type = struct.unpack(">IIBB", png[16:26])
    assert (width, height, bit_depth, color_type) == (2, 2, 8, 6)
    assert png.endswith(b"IEND\xaeB`\x82")
    with pytest.raises(ValueError, match="dimensions"):
        encode_rgba_png(0, 2, b"")


def test_minimap_from_lingbot_maps_coordinates_and_camera_path(tmp_path: Path) -> None:
    dataset = tmp_path / "dataset"
    dataset.mkdir()
    _write_sparse_ply(
        dataset / "points.ply",
        [
            (-1.0, 0.0, 2.0, 200, 50, 40),
            (1.0, -0.5, 4.0, 40, 200, 60),
            (0.0, 0.2, 3.0, 60, 80, 220),
        ],
    )
    transforms = {
        "ply_file_path": "points.ply",
        "frames": [
            {
                "file_path": "images/000000.png",
                "transform_matrix": [
                    [1.0, 0.0, 0.0, 0.5],
                    [0.0, -1.0, 0.0, 0.0],
                    [0.0, 0.0, -1.0, 0.2],
                    [0.0, 0.0, 0.0, 1.0],
                ],
                "fl_x": 400.0,
                "fl_y": 400.0,
                "cx": 259.0,
                "cy": 259.0,
                "w": 518,
                "h": 518,
            },
            {
                "file_path": "images/000001.png",
                "transform_matrix": [
                    [1.0, 0.0, 0.0, -0.5],
                    [0.0, -1.0, 0.0, 0.0],
                    [0.0, 0.0, -1.0, 1.2],
                    [0.0, 0.0, 0.0, 1.0],
                ],
                "fl_x": 400.0,
                "fl_y": 400.0,
                "cx": 259.0,
                "cy": 259.0,
                "w": 518,
                "h": 518,
            },
        ],
    }
    (dataset / "transforms.json").write_text(json.dumps(transforms), encoding="utf-8")

    payload = minimap_from_lingbot(dataset, size=128)
    assert payload["schemaVersion"] == 1
    assert payload["source"] == "lingbot-map"
    assert payload["label"] == "LingBot-Map"
    assert payload["width"] == 128 and payload["height"] == 128
    assert payload["pointCount"] == 3 and payload["cameraCount"] == 2
    # Viewer applies (-x, -y, z), so camera centers (0.5, 0, 0.2) and (-0.5, 0, 1.2)
    # map to (-0.5, 0.2) and (0.5, 1.2) on the X-Z minimap.
    assert payload["cameraPath"] == [[-0.5, 0.2], [0.5, 1.2]]
    bounds = payload["bounds"]
    assert isinstance(bounds, dict)
    span_x = float(bounds["maxX"]) - float(bounds["minX"])
    span_z = float(bounds["maxZ"]) - float(bounds["minZ"])
    assert span_x == pytest.approx(span_z, abs=1e-4)
    assert float(bounds["minX"]) < -1.0 and float(bounds["maxX"]) > 1.0
    assert float(bounds["minZ"]) < 0.2 and float(bounds["maxZ"]) > 4.0
    image_url = payload["imageDataUrl"]
    assert isinstance(image_url, str) and image_url.startswith("data:image/png;base64,")
    raw_png = base64.b64decode(image_url.split(",", 1)[1])
    assert raw_png.startswith(b"\x89PNG\r\n\x1a\n")


def test_minimap_from_colmap_orders_cameras_and_encodes_png(tmp_path: Path) -> None:
    model = tmp_path / "colmap"
    model.mkdir()
    (model / "images.txt").write_text(
        "# Images\n2 1 0 0 0 -2 0 0 1 b.jpg\n0 0 1\n1 1 0 0 0 -1 0 0 1 a.jpg\n0 0 1\n",
        encoding="utf-8",
    )
    (model / "points3D.txt").write_text(
        "1 0 0 3 255 100 50 0\n2 1 0 5 50 200 100 0\n",
        encoding="utf-8",
    )
    payload = minimap_from_colmap(model, size=96)
    assert payload["source"] == "colmap"
    assert payload["label"] == "Map"
    assert payload["pointCount"] == 2
    assert payload["cameraCount"] == 2
    # a.jpg has t=(-1,0,0) -> c=(1,0,0) -> viewer (-1,0,0); b.jpg -> viewer (-2,0,0)
    assert payload["cameraPath"] == [[-1.0, 0.0], [-2.0, 0.0]]


def test_build_poc_preview_embeds_lingbot_minimap_and_honors_no_minimap(tmp_path: Path) -> None:
    upstream = tmp_path / "upstream"
    _write_fake_upstream(upstream)
    scene = tmp_path / "scene.ply"
    _write_gaussian_ply(scene)
    dataset = tmp_path / "lingbot-dataset"
    dataset.mkdir()
    _write_sparse_ply(dataset / "points.ply", [(0.0, 0.0, 3.0, 120, 180, 240)])
    (dataset / "transforms.json").write_text(
        json.dumps(
            {
                "ply_file_path": "points.ply",
                "frames": [
                    {
                        "file_path": "images/000000.png",
                        "transform_matrix": [
                            [1.0, 0.0, 0.0, 0.0],
                            [0.0, -1.0, 0.0, 0.0],
                            [0.0, 0.0, -1.0, 0.0],
                            [0.0, 0.0, 0.0, 1.0],
                        ],
                        "fl_x": 300.0,
                        "fl_y": 300.0,
                        "cx": 300.0,
                        "cy": 300.0,
                        "w": 600,
                        "h": 600,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    builder = REPO / "scripts/build-poc-preview.py"
    out_with_map = tmp_path / "preview.html"
    subprocess.run(
        [
            sys.executable,
            "-B",
            str(builder),
            str(upstream),
            str(scene),
            str(dataset),
            str(out_with_map),
            "--lingbot-dataset",
            "--splat-count",
            "1",
        ],
        check=True,
        timeout=30,
    )
    config = _extract_viewer_config(out_with_map)
    assert config["splatCount"] == 1
    assert isinstance(config["view"], dict)
    assert config["view"]["distance"] == pytest.approx(3.0)
    assert config["view"]["fov"] == pytest.approx(90.0)
    minimap = config["minimap"]
    assert isinstance(minimap, dict)
    assert minimap["source"] == "lingbot-map"
    assert minimap["pointCount"] == 1

    out_no_map = tmp_path / "preview-nomap.html"
    subprocess.run(
        [
            sys.executable,
            "-B",
            str(builder),
            str(upstream),
            str(scene),
            str(dataset),
            str(out_no_map),
            "--lingbot-dataset",
            "--no-minimap",
            "--splat-count",
            "1",
        ],
        check=True,
        timeout=30,
    )
    config_no_map = _extract_viewer_config(out_no_map)
    assert "minimap" not in config_no_map


def test_minimap_from_colmap_emits_color_coded_clip_trajectories(tmp_path: Path) -> None:
    model = tmp_path / "colmap"
    model.mkdir()
    (model / "cameras.txt").write_text("1 PINHOLE 640 480 500 500 320 240\n", encoding="utf-8")
    prefix = "b" + "0" * 32
    (model / "images.txt").write_text(
        f"1 1 0 0 0 0 0 0 1 {prefix}_s0000_frame_000001.jpg\n\n"
        f"2 1 0 0 0 1 0 0 1 {prefix}_s0000_frame_000002.jpg\n\n"
        f"3 1 0 0 0 0 0 1 1 {prefix}_s0001_frame_000001.jpg\n\n"
        f"4 1 0 0 0 1 0 2 1 {prefix}_s0001_frame_000002.jpg\n\n",
        encoding="utf-8",
    )
    (model / "points3D.txt").write_text("1 0 0 3 200 180 160 0.5\n", encoding="utf-8")

    payload = minimap_from_colmap(model, clip_names=["clip-a.mp4", "clip-b.mp4"])
    tracks = payload.get("clipTrajectories")
    assert isinstance(tracks, list) and len(tracks) == 2
    assert [t["label"] for t in tracks] == ["clip-a.mp4", "clip-b.mp4"]
    assert tracks[0]["color"] != tracks[1]["color"]
    assert tracks[0]["cameraCount"] == 2
    assert tracks[1]["cameraCount"] == 2


def test_minimap_from_lingbot_emits_color_coded_clip_trajectories(tmp_path: Path) -> None:
    dataset = tmp_path / "lb"
    dataset.mkdir()
    _write_sparse_ply(dataset / "points.ply", [(0.0, 0.0, 3.0, 200, 150, 100)])
    eye = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
    moved = [[1, 0, 0, 1], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
    doc = {
        "ply_file_path": "points.ply",
        "clipRanges": [
            {"clip": "north.mp4", "clipIndex": 0, "start": 0, "count": 2},
            {"clip": "south.mp4", "clipIndex": 1, "start": 2, "count": 2},
        ],
        "frames": [
            {
                "file_path": "images/c000_000001.jpg",
                "transform_matrix": eye,
                "fl_x": 500,
                "fl_y": 500,
                "cx": 250,
                "cy": 250,
                "w": 500,
                "h": 500,
            },
            {
                "file_path": "images/c000_000002.jpg",
                "transform_matrix": moved,
                "fl_x": 500,
                "fl_y": 500,
                "cx": 250,
                "cy": 250,
                "w": 500,
                "h": 500,
            },
            {
                "file_path": "images/c001_000001.jpg",
                "transform_matrix": eye,
                "fl_x": 500,
                "fl_y": 500,
                "cx": 250,
                "cy": 250,
                "w": 500,
                "h": 500,
            },
            {
                "file_path": "images/c001_000002.jpg",
                "transform_matrix": moved,
                "fl_x": 500,
                "fl_y": 500,
                "cx": 250,
                "cy": 250,
                "w": 500,
                "h": 500,
            },
        ],
    }
    (dataset / "transforms.json").write_text(json.dumps(doc), encoding="utf-8")
    payload = minimap_from_lingbot(dataset)
    tracks = payload.get("clipTrajectories")
    assert isinstance(tracks, list) and len(tracks) == 2
    assert [t["label"] for t in tracks] == ["north.mp4", "south.mp4"]
    assert tracks[0]["color"] != tracks[1]["color"]


def test_minimap_ignores_extreme_outlier_camera_poses(tmp_path: Path) -> None:
    model = tmp_path / "colmap"
    model.mkdir()
    (model / "cameras.txt").write_text("1 PINHOLE 640 480 500 500 320 240\n", encoding="utf-8")
    lines: list[str] = []
    for idx in range(1, 26):
        tx = float(idx) * 0.2
        lines.append(f"{idx} 1 0 0 0 {-tx} 0 0 1 frame_{idx:04d}.jpg\n\n")
    # Single wild outlier pose far away from the scene
    lines.append("26 1 0 0 0 -9000 0 30000 1 frame_0026.jpg\n\n")
    (model / "images.txt").write_text("".join(lines), encoding="utf-8")
    (model / "points3D.txt").write_text(
        "".join(f"{i} {i * 0.1} 0 3 200 180 160 0.5\n" for i in range(1, 30)),
        encoding="utf-8",
    )
    payload = minimap_from_colmap(model)
    bounds = payload["bounds"]
    assert isinstance(bounds, dict)
    span = float(bounds["maxX"]) - float(bounds["minX"])
    assert span < 50.0
    path = payload["cameraPath"]
    assert isinstance(path, list) and len(path) == 25
