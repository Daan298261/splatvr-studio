import sys
from pathlib import Path

import pytest

from splatvr_studio.__main__ import main
from splatvr_studio.projects import import_video


def test_doctor_invokes_real_ffprobe(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["splatvr-studio", "doctor"])
    assert main() == 0


def test_cli_import_dispatches_real_probe(
    monkeypatch: pytest.MonkeyPatch, video: Path, tmp_path: Path
) -> None:
    target = tmp_path / "project"
    monkeypatch.setattr(sys, "argv", ["splatvr-studio", "import", str(video), str(target)])
    assert main() == 0
    assert (target / "project.json").is_file()


def test_missing_probe_is_an_actionable_error(
    monkeypatch: pytest.MonkeyPatch, video: Path, tmp_path: Path
) -> None:
    monkeypatch.setenv("SPLATVR_FFPROBE", str(tmp_path / "missing-ffprobe.exe"))
    monkeypatch.setattr(
        sys, "argv", ["splatvr-studio", "import", str(video), str(tmp_path / "out")]
    )
    assert main() == 1
    assert not (tmp_path / "out").exists()


def test_rejects_missing_parent_and_unsupported_extension(video: Path, tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="parent"):
        import_video(video, tmp_path / "missing" / "project")
    with pytest.raises(ValueError, match="MP4 or MOV"):
        import_video(tmp_path / "clip.avi", tmp_path / "project")


@pytest.mark.skipif(sys.platform != "win32", reason="UNC paths are Windows-specific")
def test_rejects_unc_source(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="local drive"):
        import_video(Path(r"\\invalid.example\share\clip.mp4"), tmp_path / "project")
