import hashlib
import json
from pathlib import Path

import pytest

from splatvr_studio.projects import import_video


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
