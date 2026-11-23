import json
import subprocess
import sys
from pathlib import Path


def test_imports_mov_via_cli(video: Path, tmp_path: Path) -> None:
    mov = tmp_path / "sample.mov"
    subprocess.run(
        ["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(video), "-c", "copy", str(mov)],
        check=True,
        timeout=30,
    )
    project = tmp_path / "import"
    result = subprocess.run(
        [sys.executable, "-m", "splatvr_studio", "import", str(mov), str(project)],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    manifest_path = project / "project.json"
    assert Path(result.stdout.strip()) == manifest_path
    project_data = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert project_data["source"]["relativePath"] == "source/sample.mov"
    assert (project / "source" / mov.name).read_bytes() == mov.read_bytes()


def test_fails_missing_input(tmp_path: Path) -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "splatvr_studio",
            "import",
            str(tmp_path / "missing.mp4"),
            str(tmp_path / "project"),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == 1
    assert "local file" in result.stderr
    assert not (tmp_path / "project").exists()
