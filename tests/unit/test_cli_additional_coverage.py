import json
import sys
from pathlib import Path

import pytest

from splatvr_studio.__main__ import main
from splatvr_studio.ply import validate_ply
from splatvr_studio.vive_package import unpack_vive_package
from tests.unit.test_vive_package import _result


def run_cli(monkeypatch: pytest.MonkeyPatch, *args: Path | str) -> int:
    monkeypatch.setattr(sys, "argv", ["splatvr-studio", *map(str, args)])
    return main()


def test_doctor_runs_local_probe(
    monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    assert run_cli(monkeypatch, "doctor") == 0
    assert "ffprobe version" in capfd.readouterr().out


@pytest.mark.parametrize("command", ["import", "import-sources"])
def test_import_dispatch_persists_source(
    tmp_path: Path,
    video: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: str,
) -> None:
    output = tmp_path / "Imported project"
    args = (video, output) if command == "import" else (output, video, "--recursive")

    assert run_cli(monkeypatch, command, *args) == 0
    manifest = Path(capsys.readouterr().out.strip())
    assert manifest.parent == output
    assert manifest.is_file()
    copies = list(output.rglob(video.name))
    assert len(copies) == 1
    assert copies[0].read_bytes() == video.read_bytes()

    assert run_cli(monkeypatch, command, *args) == 1
    failed = capsys.readouterr()
    assert failed.out == ""
    assert str(output) in failed.err
    assert copies[0].read_bytes() == video.read_bytes()


def test_vive_zip_and_dropin_deploy_same_metric_scene(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    result = _result(tmp_path, gaussian=True)
    source = (result / "scene.ply").read_bytes()
    zip_path = tmp_path / "Vive room.zip"
    dropin = tmp_path / "SteamVR room"

    assert run_cli(monkeypatch, "pack-vive", result, zip_path, "--height-cm", "172") == 0
    assert Path(capsys.readouterr().out.strip()) == zip_path
    assert run_cli(monkeypatch, "pack-vive-folder", result, dropin, "--height-cm", "172") == 0
    assert Path(capsys.readouterr().out.strip()) == dropin

    unpacked = unpack_vive_package(zip_path, tmp_path / "restored")
    manifest = json.loads((unpacked / "vive-scene.json").read_text(encoding="utf-8"))
    assert manifest["captureHeightM"] == pytest.approx(1.72)
    assert (
        validate_ply(dropin / "scene" / "scene.ply", "gaussian").sha256
        == manifest["assets"]["scene"]["sha256"]
    )
    assert (dropin / "viewer" / "scene.ply").read_bytes() == (unpacked / "scene.ply").read_bytes()
    assert not dropin.with_name(dropin.name + "-scene-tmp").exists()
    assert (result / "scene.ply").read_bytes() == source


def test_vive_cli_refuses_conflicting_folder_and_leaves_existing_scene(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    result = _result(tmp_path, gaussian=True)
    dropin = tmp_path / "room"
    staging = tmp_path / "room-scene-tmp"
    staging.mkdir()
    original = staging / "prior.txt"
    original.write_text("owner data", encoding="utf-8")

    assert run_cli(monkeypatch, "pack-vive-folder", result, dropin) == 1
    assert str(staging) in capsys.readouterr().err
    assert not dropin.exists()
    assert original.read_text(encoding="utf-8") == "owner data"
