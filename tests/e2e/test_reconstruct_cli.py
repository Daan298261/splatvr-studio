import subprocess
import sys
from pathlib import Path

from splatvr_studio.projects import import_video


def test_reconstruction_cli_rejects_changed_source_without_creating_run(
    tmp_path: Path, video: Path
) -> None:
    project = tmp_path / "project"
    import_video(video, project)
    with (project / "source" / video.name).open("ab") as imported:
        imported.write(b"changed")
    script = Path(__file__).resolve().parents[2] / "scripts" / "reconstruct.py"
    result = subprocess.run(
        [sys.executable, str(script), str(project), "--upstream", str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert result.returncode == 1
    assert "checksum differs" in result.stderr
    assert not (project / "runs").exists()
