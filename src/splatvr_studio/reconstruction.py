"""Contracts for project input and the pinned native reconstruction result."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from .local_files import local_path

if TYPE_CHECKING:
    from .media import VideoMetadata

_NATIVE_SUMMARY_LIMIT = 256 * 1024
COVERAGE_REVIEW_RATIO = 0.8


@dataclass(frozen=True)
class NativeResult:
    run: Path
    input_images: int
    registered_images: int
    splats: int
    sparse_points: int
    duration_ms: int

    @property
    def registered_ratio(self) -> float:
        return self.registered_images / self.input_images

    @property
    def limited_coverage(self) -> bool:
        return self.registered_ratio < COVERAGE_REVIEW_RATIO


def file_sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def project_source(project: Path) -> tuple[Path, str]:
    project = local_path(project)
    manifest = json.loads(local_path(project / "project.json").read_text("utf-8"))
    if not isinstance(manifest, dict) or manifest.get("schemaVersion") != 1:
        raise ValueError("Choose an imported SplatVR project with manifest version 1.")
    entry = manifest.get("source")
    if not isinstance(entry, dict) or entry.get("type") != "video":
        raise ValueError("Reconstruction requires an imported local video.")
    name = entry.get("relativePath")
    if not isinstance(name, str):
        raise TypeError("Expected a relative source path in project.json.")
    parts = PurePosixPath(name).parts
    if (
        len(parts) != 2
        or parts[0] != "source"
        or name != "/".join(parts)
        or parts[1] == ".."
        or ":" in name
        or "\\" in name
    ):
        raise ValueError("Expected a relative video path inside the project source directory.")
    source = local_path(project.joinpath(*parts))
    if source.suffix.lower() not in {".mp4", ".mov"} or not source.is_file():
        raise ValueError("The imported MP4/MOV source is missing.")
    digest = file_sha256(source)
    if entry.get("sha256") != digest:
        raise ValueError("Source checksum differs from the project. Import the current file again.")
    return source, digest


def supports_erp(source: Path, width: int, height: int, rotation: int) -> bool:
    return (
        source.suffix.lower() == ".mp4"
        and width >= 64
        and width == 2 * height
        and rotation % 180 == 0
    )


def validate_erp_video(source: Path, metadata: VideoMetadata) -> None:
    if not supports_erp(source, metadata.width, metadata.height, metadata.rotation):
        raise ValueError("360° mode requires a stitched, monoscopic 2:1 equirectangular MP4.")


def read_native_result(log: Path, native_root: Path) -> NativeResult:
    with log.open("rb") as file:
        size = file.seek(0, 2)
        file.seek(max(0, size - _NATIVE_SUMMARY_LIMIT))
        tail = file.read().decode("utf-8", errors="replace").strip()
    start = tail.rfind("\n{")
    payload = tail[start + 1 :] if start >= 0 else tail
    try:
        report = json.loads(payload)
    except json.JSONDecodeError as error:
        raise ValueError("OOOSplat did not return a successful reconstruction summary.") from error
    if not isinstance(report, dict) or not isinstance(report.get("projectPath"), str):
        raise TypeError("OOOSplat returned an invalid reconstruction summary.")
    path = Path(report["projectPath"])
    if not path.is_absolute():
        raise ValueError("OOOSplat returned a relative job path.")
    run = local_path(path)
    if run.parent != native_root or not run.is_dir():
        raise ValueError("OOOSplat returned a project outside this reconstruction job.")
    candidates, registered, splats, points, duration = (
        _positive_int(report.get(key))
        for key in ("inputImages", "registeredImages", "splatCount", "points3d", "durationMs")
    )
    if registered > candidates:
        raise ValueError("OOOSplat registered more views than it attempted.")
    return NativeResult(run, candidates, registered, splats, points, duration)


def _positive_int(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ValueError("OOOSplat returned invalid reconstruction counts or duration.")
    return value
