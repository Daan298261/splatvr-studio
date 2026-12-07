"""Unit tests for @playcanvas/splat-transform preview compression and fallback."""

from __future__ import annotations

import json
import re
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from splatvr_studio import scene_package, splat_compress


def test_detail_preview_keeps_original_for_bounded_scene() -> None:
    limit = splat_compress.DETAIL_RAW_PREVIEW_LIMIT_BYTES
    assert splat_compress.detail_preview_format(0) == "auto"
    assert splat_compress.detail_preview_format(limit) == "ply"
    assert splat_compress.detail_preview_format(limit + 1) == "auto"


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


def _write_fake_upstream(root: Path, *, with_cli: bool = False) -> Path | None:
    (root / "html-viewer").mkdir(parents=True)
    (root / "html-viewer/style.css").write_text("body{margin:0}", encoding="utf-8")
    (root / "html-viewer/body.html").write_text('<canvas id="scene"></canvas>', encoding="utf-8")
    (root / ".cache/html-viewer").mkdir(parents=True)
    (root / ".cache/html-viewer/runtime.js").write_text("console.log('ok');", encoding="utf-8")
    (root / "licenses").mkdir(parents=True)
    (root / "licenses/PlayCanvas-MIT.txt").write_text("MIT", encoding="utf-8")
    (root / "LICENSE").write_text("Apache-2.0", encoding="utf-8")
    (root / "NOTICE").write_text("Notice", encoding="utf-8")
    if with_cli:
        cli = root / "node_modules/@playcanvas/splat-transform/bin/cli.mjs"
        cli.parent.mkdir(parents=True)
        cli.write_text("// stub", encoding="utf-8")
        return cli
    return None


def test_compress_command_uses_d3d12_default_gpu_for_sog_and_cpu_for_compressed_ply() -> None:
    sog_cmd = splat_compress.compress_command(
        Path("node.exe"), Path("cli.mjs"), Path("scene.ply"), Path("out.sog"), "sog"
    )
    assert "-g" in sog_cmd and sog_cmd[sog_cmd.index("-g") + 1] == "0"
    assert "--gpu-backend" not in sog_cmd
    assert "--max-workers" in sog_cmd
    assert sog_cmd[-2:] == ["scene.ply", "out.sog"]

    cply_cmd = splat_compress.compress_command(
        Path("node.exe"),
        Path("cli.mjs"),
        Path("scene.ply"),
        Path("out.compressed.ply"),
        "compressed-ply",
    )
    assert "-g" not in cply_cmd
    assert "--gpu-backend" not in cply_cmd
    assert cply_cmd[-2:] == ["scene.ply", "out.compressed.ply"]


def test_prepare_preview_asset_auto_vram_gate_and_fallback_chain(tmp_path: Path) -> None:
    scene = tmp_path / "scene.ply"
    _write_gaussian_ply(scene)
    upstream = tmp_path / "upstream"
    cli = _write_fake_upstream(upstream, with_cli=True)
    assert cli is not None
    fake_node = tmp_path / "node.exe"
    fake_node.write_bytes(b"stub")

    # 1. Explicit ply skips compression completely.
    raw = splat_compress.prepare_preview_asset(
        scene, tmp_path / "w0", upstream=upstream, preview_format="ply", node_exe=fake_node
    )
    assert (raw.path, raw.filename, raw.asset_format) == (scene, "model.ply", "ply")

    # 2. Auto with ample VRAM chooses SOG first.
    attempted: list[str] = []

    def ok_compressor(
        source: Path, target: Path, fmt: splat_compress.CompactFormat, **_: object
    ) -> Path:
        attempted.append(fmt)
        target.write_bytes(b"compressed-" + fmt.encode("ascii"))
        return target

    w1 = tmp_path / "w1"
    w1.mkdir()
    sog = splat_compress.prepare_preview_asset(
        scene,
        w1,
        upstream=upstream,
        preview_format="auto",
        node_exe=fake_node,
        free_vram_probe=lambda: 6000,
        compressor=ok_compressor,
    )
    assert (sog.filename, sog.asset_format) == ("model.sog", "sog")
    assert attempted == ["sog"]

    # 3. Auto with low VRAM skips GPU SOG and uses CPU compressed-ply.
    attempted.clear()
    w2 = tmp_path / "w2"
    w2.mkdir()
    cply = splat_compress.prepare_preview_asset(
        scene,
        w2,
        upstream=upstream,
        preview_format="auto",
        node_exe=fake_node,
        free_vram_probe=lambda: 1800,
        compressor=ok_compressor,
    )
    assert (cply.filename, cply.asset_format) == ("model.compressed.ply", "compressed-ply")
    assert attempted == ["compressed-ply"]
    assert cply.fallback_reason is not None and "VRAM" in cply.fallback_reason

    # 4. SOG failure falls back to compressed-ply; total failure falls back to raw ply.
    attempted.clear()

    def sog_fails(
        source: Path, target: Path, fmt: splat_compress.CompactFormat, **_: object
    ) -> Path:
        attempted.append(fmt)
        if fmt == "sog":
            raise RuntimeError("d3d12 init failed")
        target.write_bytes(b"cply-ok")
        return target

    w3 = tmp_path / "w3"
    w3.mkdir()
    fallback_cply = splat_compress.prepare_preview_asset(
        scene,
        w3,
        upstream=upstream,
        preview_format="sog",
        node_exe=fake_node,
        compressor=sog_fails,
    )
    assert (fallback_cply.filename, fallback_cply.asset_format) == (
        "model.compressed.ply",
        "compressed-ply",
    )
    assert attempted == ["sog", "compressed-ply"]

    def all_fail(
        source: Path, target: Path, fmt: splat_compress.CompactFormat, **_: object
    ) -> Path:
        raise RuntimeError(f"{fmt} failed")

    w4 = tmp_path / "w4"
    w4.mkdir()
    fallback_ply = splat_compress.prepare_preview_asset(
        scene,
        w4,
        upstream=upstream,
        preview_format="sog",
        node_exe=fake_node,
        compressor=all_fail,
    )
    assert (fallback_ply.path, fallback_ply.filename, fallback_ply.asset_format) == (
        scene,
        "model.ply",
        "ply",
    )


@pytest.mark.parametrize("preview_format", ["auto", "detail"])
def test_build_poc_preview_records_asset_filename_and_preserves_scene_ply(
    tmp_path: Path, preview_format: str
) -> None:
    upstream = tmp_path / "upstream"
    _write_fake_upstream(upstream, with_cli=False)
    scene = tmp_path / "scene.ply"
    _write_gaussian_ply(scene)
    original_bytes = scene.read_bytes()
    view = tmp_path / "view.json"
    view.write_text(
        json.dumps(
            {
                "target": [0, 0, 0],
                "yaw": 0,
                "pitch": 0,
                "distance": 3.0,
                "fov": 60,
                "nearClip": 0.05,
                "farClip": 200,
            }
        ),
        encoding="utf-8",
    )
    out = tmp_path / "preview.html"
    subprocess.run(
        [
            sys.executable,
            "-B",
            str(REPO / "scripts/build-poc-preview.py"),
            str(upstream),
            str(scene),
            str(view),
            str(out),
            "--splat-count",
            "1",
            "--preview-format",
            preview_format,
        ],
        check=True,
        timeout=30,
    )
    assert scene.read_bytes() == original_bytes
    text = out.read_text("utf-8")
    match = re.search(
        r'<script type="application/json" id="viewer-config">(.*?)</script>', text, re.DOTALL
    )
    assert match is not None
    cfg = json.loads(match.group(1))
    assert cfg["assetFilename"] == "model.ply"
    assert cfg["assetFormat"] == "ply"
    assert "Uint8Array.fromBase64" in text


def test_export_compact_scene_validates_and_writes_atomically(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result_dir = tmp_path / "result"
    result_dir.mkdir()
    _write_gaussian_ply(result_dir / "scene.ply")

    def fake_compress(source: Path, target: Path, fmt: str, **_: object) -> Path:
        assert source == result_dir / "scene.ply"
        assert fmt == "spz"
        target.write_bytes(b"SPZ!")
        return target

    monkeypatch.setattr(scene_package, "compress_splat", fake_compress)
    out = tmp_path / "share.spz"
    produced = scene_package.export_compact_scene(result_dir, out, "spz")
    assert produced == out
    assert out.read_bytes() == b"SPZ!"
    with pytest.raises(FileExistsError):
        scene_package.export_compact_scene(result_dir, out, "spz")
