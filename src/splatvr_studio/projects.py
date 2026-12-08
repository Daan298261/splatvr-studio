"""Create self-contained, versioned Phase 0 projects from local video."""

import hashlib
import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from .local_files import local_path
from .media import probe_video
from .sources import MAX_SETS, import_sources, is_video


def import_video(
    source: Path, project: Path, *, executable: str | None = None, copy_sources: bool = True
) -> Path:
    return import_videos([source], project, executable=executable, copy_sources=copy_sources)


def import_videos(
    sources: list[Path], project: Path, *, executable: str | None = None, copy_sources: bool = True
) -> Path:
    if not sources or len(sources) > MAX_SETS:
        raise ValueError(f"Select 1 to {MAX_SETS} clips of the same scene.")
    files = [local_path(source) for source in sources]
    if len(set(files)) != len(files):
        raise ValueError("Select each clip only once.")
    project = local_path(project)
    if any(not is_video(file) or not file.is_file() for file in files):
        raise ValueError("Choose an existing local file with an MP4 or MOV extension.")
    if not copy_sources:
        return import_sources(files, project, executable=executable, copy_sources=False)
    if project.exists():
        raise FileExistsError(f"Choose a new project directory. Already exists: {project}")
    if not project.parent.is_dir():
        raise FileNotFoundError(f"Project parent directory does not exist: {project.parent}")

    with TemporaryDirectory(prefix=".splatvr-", dir=project.parent) as workspace:
        staged = Path(workspace) / "project"
        records = []
        captures = []
        versions = set()
        for index, source in enumerate(files, 1):
            folder = staged / "source"
            if len(files) > 1:
                folder /= f"{index:04d}"
            copied = folder / source.name
            copied.parent.mkdir(parents=True)
            shutil.copyfile(source, copied)
            metadata = probe_video(copied, executable=executable)
            with copied.open("rb") as file:
                checksum = hashlib.file_digest(file, "sha256").hexdigest()
            records.append(
                {
                    "relativePath": copied.relative_to(staged).as_posix(),
                    "sha256": checksum,
                    "type": "video",
                }
            )
            captures.append(
                {
                    "projection": "unclassified",
                    "rig": None,
                    "scaleReference": None,
                    "codec": metadata.codec,
                    "width": metadata.width,
                    "height": metadata.height,
                    "durationSeconds": metadata.duration,
                    "frameRate": metadata.frame_rate,
                    "rotationDegrees": metadata.rotation,
                }
            )
            versions.add(metadata.probe_version)
        if len({record["sha256"] for record in records}) != len(records):
            raise ValueError("Two selected clips contain identical source bytes.")
        manifest = {
            "schemaVersion": 1 if len(files) == 1 else 2,
            **(
                {"source": records[0], "capture": captures[0]}
                if len(files) == 1
                else {"sources": records, "captures": captures}
            ),
            "preset": "balanced",
            "pipeline": {
                "adapter": "ffprobe",
                "version": ", ".join(sorted(versions)),
                "parameters": {},
            },
            "stages": [],
            "outputs": [],
            "history": [{"event": "source-imported", "timestamp": datetime.now(UTC).isoformat()}],
        }
        (staged / "project.json").write_text(
            json.dumps(manifest, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
        staged.rename(project)
    return project / "project.json"
