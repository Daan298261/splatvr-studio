import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from splatvr_studio.projects import import_video, import_videos
from splatvr_studio.reconstruction import project_source, project_sources


def test_copies_source_and_writes_relative_manifest(video: Path, tmp_path: Path) -> None:
    path = import_video(video, tmp_path / "My project")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    stored = path.parent / manifest["source"]["relativePath"]

    assert stored.read_bytes() == video.read_bytes()
    assert manifest["schemaVersion"] == 1
    assert manifest["source"]["sha256"] == hashlib.sha256(video.read_bytes()).hexdigest()
    assert manifest["source"]["relativePath"] == f"source/{video.name}"
    assert manifest["capture"]["width"] == 160
    assert manifest["capture"]["height"] == 96
    assert manifest["capture"]["frameRate"] == "12/1"
    assert manifest["capture"]["durationSeconds"] == 1
    assert manifest["capture"]["codec"] == "mpeg4"
    assert manifest["pipeline"]["version"]
    assert manifest["history"][0]["event"] == "source-imported"
    with pytest.raises(FileExistsError):
        import_video(video, path.parent)
    assert stored.read_bytes() == video.read_bytes()


def test_rejects_invalid_media_without_publishing_project(tmp_path: Path) -> None:
    invalid = tmp_path / "corrupt.mov"
    invalid.write_bytes(b"bad input")
    target = tmp_path / "failed"
    with pytest.raises(ValueError, match="FFprobe"):
        import_video(invalid, target)
    assert not target.exists()
    assert sorted(tmp_path.iterdir()) == [invalid]


def test_imports_ordered_clips_and_rejects_duplicate_sources(video: Path, tmp_path: Path) -> None:
    second = tmp_path / "second clip.mov"
    subprocess.run(
        ["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(video), "-c", "copy", str(second)],
        check=True,
        timeout=30,
    )
    project = tmp_path / "Static case"
    manifest = import_videos([second, video], project)
    reopened = project_sources(project)
    assert [path for path, _ in reopened] == [
        project / "source/0001" / second.name,
        project / "source/0002" / video.name,
    ]
    assert [path.read_bytes() for path, _ in reopened] == [second.read_bytes(), video.read_bytes()]
    assert json.loads(manifest.read_text("utf-8"))["schemaVersion"] == 2
    with pytest.raises(ValueError, match="single-clip"):
        project_source(project)
    duplicate = tmp_path / "copied.mp4"
    duplicate.write_bytes(video.read_bytes())
    rejected = tmp_path / "Rejected"
    with pytest.raises(ValueError, match="identical source bytes"):
        import_videos([video, duplicate], rejected)
    assert not rejected.exists()
