import subprocess
from pathlib import Path

import pytest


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
