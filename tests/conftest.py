import subprocess
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def isolated_local_app_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep recent projects, timing history and work roots out of the real profile."""
    path = tmp_path / "localappdata"
    monkeypatch.setenv("LOCALAPPDATA", str(path))
    return path


@pytest.fixture
def video(tmp_path: Path) -> Path:
    path = tmp_path / "sample with spaces.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=160x96:rate=12",
            "-t",
            "1",
            "-c:v",
            "mpeg4",
            str(path),
        ],
        check=True,
        timeout=30,
    )
    return path
