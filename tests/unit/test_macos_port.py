"""Platform contract tests; these do not substitute for a physical Mac test."""

import importlib
import platform
import plistlib
import sys
from pathlib import Path
from types import ModuleType

import pytest

from splatvr_studio.checkpoints import durable_work_root
from splatvr_studio.progress import timing_history_path
from splatvr_studio.workspace import recent_path


@pytest.fixture
def recon(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    return importlib.import_module("reconstruct")


@pytest.mark.parametrize("arch", ["arm64", "x86_64"])
def test_mac_engine_layout_uses_native_payload(
    recon: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, arch: str
) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    root = tmp_path / "engine checkout"
    monkeypatch.setattr(platform, "machine", lambda: arch)
    payload = root / "engines/macos" / arch
    if arch == "x86_64":
        payload /= ".pixi/envs/default"
    expected = {
        "ooosplatCli": root / "src-tauri/target/debug/splatstudio",
        "colmap": payload / ("bin/colmap" if arch == "x86_64" else "colmap/bin/colmap"),
        "ffprobe": payload / "bin/ffprobe",
        "ffmpeg": payload / "bin/ffmpeg",
        "brush": payload / "bin/brush_app",
    }
    for path in expected.values():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        path.chmod(0o755)
    assert recon.engine_root(root) == payload
    assert recon.engine_tools(root) == expected
    expected["brush"].unlink()
    with pytest.raises(FileNotFoundError, match="brush_app"):
        recon.engine_tools(root)


@pytest.mark.parametrize("arch", ["arm64", "x86_64"])
def test_mac_lists_windows_backends_and_fails_closed_without_cuda(
    recon: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, arch: str
) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(platform, "machine", lambda: arch)
    assert recon.supported_backends() == tuple(recon.BACKENDS)
    request = recon.BackendRequest(tmp_path, tmp_path, 3.0, "fast")
    with pytest.raises(ValueError, match="NVIDIA CUDA GPU"):
        recon.run_backend("lingbot-map-v2", request)


def test_mac_paths_are_local_and_do_not_need_windows_appdata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.delenv("LOCALAPPDATA")
    prefs = tmp_path / "Library/Application Support/SplatVR"
    assert recent_path() == prefs / "recent-projects.json"
    assert timing_history_path() == prefs / "timing-history.json"
    project = tmp_path / ("Local case " * 7).strip()
    assert durable_work_root(project) == project / "cache/work"


@pytest.mark.parametrize("arch", ["arm64", "x86_64"])
def test_bundle_stages_finder_entry_point(recon: ModuleType, tmp_path: Path, arch: str) -> None:
    del recon  # fixture provides the scripts path
    builder = importlib.import_module("build-macos-app")
    bundle = tmp_path / builder.APP
    backend = tmp_path / "OOO local"
    builder.stage(bundle, Path(sys.executable), backend, arch)
    contents = bundle / "Contents"
    with (contents / "Info.plist").open("rb") as stream:
        info = plistlib.load(stream)
    assert info["CFBundlePackageType"] == "APPL"
    assert info["LSMinimumSystemVersion"] == "15.0"
    assert info["LSArchitecturePriority"] == [arch]
    engine_dir = backend / "engines" / "macos" / arch
    if arch == "x86_64":
        engine_dir /= ".pixi/envs/default"
    assert (contents / "Resources/ffprobe-path").read_text("utf-8").strip() == str(
        engine_dir / "bin/ffprobe"
    )
    assert (contents / "MacOS" / info["CFBundleExecutable"]).is_file()
    assert (contents / "Resources/scripts/desktop.py").is_file()
    assert (contents / "Resources/backend-path").read_text("utf-8").strip() == str(backend)
