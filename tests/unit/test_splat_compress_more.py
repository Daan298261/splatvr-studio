"""Exercise the local compressor boundary without requiring Node or a GPU."""

import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from splatvr_studio import splat_compress as sc
from tests.unit.test_splat_compress import _write_gaussian_ply

# venv Pythons on macOS are symlinks; local_path refuses those.
RUNTIME = Path(sys.executable).resolve()


@pytest.fixture
def canonical_scene(tmp_path: Path) -> Path:
    source = tmp_path / "canonical scene.ply"
    _write_gaussian_ply(source)
    return source


@pytest.mark.parametrize(
    ("target_format", "suffix"),
    [("sog", ".sog"), ("compressed-ply", ".compressed.ply"), ("spz", ".spz")],
)
def test_compressor_boundary_preserves_input_and_accepts_nonempty_output(
    canonical_scene: Path, tmp_path: Path, target_format: sc.CompactFormat, suffix: str
) -> None:
    script = tmp_path / "stand-in.py"
    script.write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "source, output = map(Path, sys.argv[-2:])\n"
        "assert source.read_bytes().startswith(b'ply\\n')\n"
        "assert '--no-tty' in sys.argv\n"
        f"assert ('--max-workers' in sys.argv) == {target_format == 'sog'}\n"
        "output.write_bytes(b'local derivative fixture')\n",
        encoding="utf-8",
    )
    target = tmp_path / ("preview with spaces" + suffix)
    canonical = canonical_scene.read_bytes()
    assert (
        sc.compress_splat(
            canonical_scene,
            target,
            target_format,
            node_exe=RUNTIME,
            splat_transform=script,
            timeout=10,
        )
        == target
    )
    assert target.read_bytes() == b"local derivative fixture"
    assert canonical_scene.read_bytes() == canonical


@pytest.mark.parametrize(
    ("program", "message"),
    [
        ("import sys; sys.exit(7)", r"\(spz\) failed with code 7$"),
        ("import sys; print('reader diagnostic'); sys.exit(7)", "7: reader diagnostic"),
        ("import sys; print('encoder diagnostic', file=sys.stderr); sys.exit(9)", "9: encoder"),
        ("pass", "produced an empty output"),
        (
            "from pathlib import Path; import sys; Path(sys.argv[-1]).touch()",
            "produced an empty output",
        ),
    ],
)
def test_failed_encoder_reports_process_status_or_missing_output(
    canonical_scene: Path, tmp_path: Path, program: str, message: str
) -> None:
    encoder = tmp_path / "encoder.py"
    encoder.write_text(program, encoding="utf-8")
    original = canonical_scene.read_bytes()
    with pytest.raises(RuntimeError, match=message):
        sc.compress_splat(
            canonical_scene,
            tmp_path / "preview.spz",
            "spz",
            node_exe=RUNTIME,
            splat_transform=encoder,
            timeout=10,
        )
    assert canonical_scene.read_bytes() == original


@pytest.mark.parametrize(("target_format", "seconds"), [("sog", 240), ("spz", 180)])
def test_compress_formats_have_bounded_default_execution(
    canonical_scene: Path, tmp_path: Path, target_format: sc.CompactFormat, seconds: int
) -> None:
    target, cli = tmp_path / "derivative", tmp_path / "encoder.mjs"
    cli.touch()
    with (
        patch("splatvr_studio.splat_compress.subprocess.run") as run,
        pytest.raises(subprocess.TimeoutExpired),
    ):
        run.side_effect = subprocess.TimeoutExpired("encoder", seconds)
        sc.compress_splat(
            canonical_scene,
            target,
            target_format,
            node_exe=RUNTIME,
            splat_transform=cli,
        )
    assert run.call_args.kwargs["timeout"] == seconds
    assert run.call_args.args[0][-2:] == [str(canonical_scene), str(target)]
    assert not target.exists()


def test_preview_cleans_failed_partial_and_works_without_vram_telemetry(
    canonical_scene: Path, tmp_path: Path
) -> None:
    cli = tmp_path / "encoder.mjs"
    cli.touch()
    attempted: list[sc.CompactFormat] = []
    original = canonical_scene.read_bytes()

    def partial(source: Path, target: Path, fmt: sc.CompactFormat, **_: object) -> Path:
        assert source == canonical_scene
        attempted.append(fmt)
        target.write_bytes(b"incomplete")
        raise subprocess.TimeoutExpired("encoder", 10)

    asset = sc.prepare_preview_asset(
        canonical_scene,
        tmp_path,
        node_exe=RUNTIME,
        splat_transform=cli,
        free_vram_probe=lambda: None,
        compressor=partial,
    )
    assert attempted == ["compressed-ply"]
    assert asset.path == canonical_scene
    assert asset.asset_format == "ply"
    assert asset.fallback_reason is not None and "timed out" in asset.fallback_reason
    assert not (tmp_path / "model.compressed.ply").exists()
    assert canonical_scene.read_bytes() == original


def test_local_runtime_overrides_and_missing_dependencies(
    canonical_scene: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime = RUNTIME
    cli = tmp_path / "encoder.mjs"
    cli.touch()
    missing = tmp_path / "missing"
    monkeypatch.setenv("SPLATVR_NODE", str(runtime))
    monkeypatch.setenv("SPLATVR_SPLAT_TRANSFORM", str(cli))

    assert sc.find_node() == runtime
    assert sc.find_splat_transform() == cli
    monkeypatch.setenv("SPLATVR_NODE", str(missing))
    monkeypatch.setenv("SPLATVR_SPLAT_TRANSFORM", str(missing))
    with patch("splatvr_studio.splat_compress.shutil.which", return_value=str(runtime)):
        assert sc.find_node() == runtime
    assert sc.find_splat_transform(tmp_path) is None

    with pytest.raises(FileNotFoundError, match=r"Node\.js"):
        sc.compress_splat(canonical_scene, tmp_path / "out.sog", "sog", node_exe=missing)
    with pytest.raises(FileNotFoundError, match="CLI not found"):
        sc.compress_splat(
            canonical_scene, tmp_path / "out.sog", "sog", node_exe=runtime, splat_transform=missing
        )
    for node, transform, reason in ((missing, cli, "node"), (runtime, missing, "splat-transform")):
        asset = sc.prepare_preview_asset(
            canonical_scene, tmp_path, node_exe=node, splat_transform=transform
        )
        assert asset.path == canonical_scene
        assert asset.fallback_reason == f"{reason} unavailable; embedded raw PLY"
