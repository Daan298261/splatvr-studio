import json
from pathlib import Path, PurePosixPath

from splatvr_studio.projects import import_video


def test_real_import_writes_portable_project_contract(video: Path, tmp_path: Path) -> None:
    manifest = import_video(video, tmp_path / "project")
    data = json.loads(manifest.read_text(encoding="utf-8"))
    assert set(data) == {
        "schemaVersion",
        "source",
        "capture",
        "preset",
        "pipeline",
        "stages",
        "outputs",
        "history",
    }
    path = PurePosixPath(data["source"]["relativePath"])
    assert path.parts == ("source", video.name)
    assert len(bytes.fromhex(data["source"]["sha256"])) == 32
    assert data["capture"]["projection"] == "unclassified"
    assert data["pipeline"]["adapter"] == "ffprobe"
    assert data["stages"] == data["outputs"] == []
