"""Create self-contained, versioned Phase 0 projects from local video."""

import hashlib
import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from .local_files import local_path
from .media import probe_video


def import_video(source: Path, project: Path, *, executable: str | None = None) -> Path:
    source = local_path(source)
    project = local_path(project)
    if source.suffix.lower() not in {".mp4", ".mov"} or not source.is_file():
        raise ValueError("Choose an existing local file with an MP4 or MOV extension.")
    if project.exists():
        raise FileExistsError(f"Choose a new project directory. Already exists: {project}")
    if not project.parent.is_dir():
        raise FileNotFoundError(f"Project parent directory does not exist: {project.parent}")

    with TemporaryDirectory(prefix=".splatvr-", dir=project.parent) as workspace:
        staged = Path(workspace) / "project"
        copied = staged / "source" / source.name
        copied.parent.mkdir(parents=True)
        shutil.copyfile(source, copied)
        metadata = probe_video(copied, executable=executable)
        with copied.open("rb") as file:
            checksum = hashlib.file_digest(file, "sha256").hexdigest()
        manifest = {
            "schemaVersion": 1,
            "source": {
                "relativePath": copied.relative_to(staged).as_posix(),
                "sha256": checksum,
                "type": "video",
            },
            "capture": {
                "projection": "unclassified",
                "rig": None,
                "scaleReference": None,
                "codec": metadata.codec,
                "width": metadata.width,
                "height": metadata.height,
                "durationSeconds": metadata.duration,
                "frameRate": metadata.frame_rate,
                "rotationDegrees": metadata.rotation,
            },
            "preset": "balanced",
            "pipeline": {"adapter": "ffprobe", "version": metadata.probe_version, "parameters": {}},
            "stages": [],
            "outputs": [],
            "history": [{"event": "source-imported", "timestamp": datetime.now(UTC).isoformat()}],
        }
        (staged / "project.json").write_text(
            json.dumps(manifest, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
        staged.rename(project)
    return project / "project.json"
