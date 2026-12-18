"""Contracts for project input and the pinned native reconstruction result."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

from .local_files import local_path

if TYPE_CHECKING:
    from .media import VideoMetadata

_NATIVE_SUMMARY_LIMIT = 256 * 1024
COVERAGE_REVIEW_RATIO = 0.8
_SHA256_CACHE_LIMIT = 2048
_SHA256_CACHE_LOCK = threading.Lock()
_SHA256_CACHE: dict[tuple[str, int, int], str] = {}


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


def clear_sha256_cache() -> None:
    with _SHA256_CACHE_LOCK:
        _SHA256_CACHE.clear()


def file_sha256(path: Path, *, check: Callable[[], None] | None = None) -> str:
    resolved = local_path(path)
    stat_info = resolved.stat()
    key = (str(resolved), stat_info.st_size, stat_info.st_mtime_ns)
    with _SHA256_CACHE_LOCK:
        cached = _SHA256_CACHE.get(key)
    if cached is not None:
        return cached
    from .sources import sha256

    digest = sha256(resolved, check=check)
    with _SHA256_CACHE_LOCK:
        if len(_SHA256_CACHE) >= _SHA256_CACHE_LIMIT:
            _SHA256_CACHE.clear()
        _SHA256_CACHE[key] = digest
    return digest


def project_source(project: Path) -> tuple[Path, str]:
    sources = project_sources(project)
    if len(sources) != 1:
        raise ValueError("This command expects a single-clip project.")
    return sources[0]


def project_sources(
    project: Path, *, check: Callable[[], None] | None = None
) -> list[tuple[Path, str]]:
    project = local_path(project)
    manifest = json.loads(local_path(project / "project.json").read_text("utf-8"))
    if not isinstance(manifest, dict) or manifest.get("schemaVersion") not in (1, 2, 3, 4):
        raise ValueError("Choose an imported SplatVR project with manifest version 1, 2, 3 or 4.")
    if manifest["schemaVersion"] == 1:
        return [_project_source(project, manifest.get("source"), ("source",), check=check)]
    if manifest["schemaVersion"] in (3, 4):
        if manifest["schemaVersion"] == 4 and "sources" not in manifest:
            raise ValueError(
                "Choose an imported SplatVR project with a version 1 to 4 source list."
            )
        return _mixed_sources(
            project,
            manifest.get("sources"),
            allow_references=manifest["schemaVersion"] == 4,
            check=check,
        )
    entries = manifest.get("sources")
    from .sources import MAX_SETS

    if not isinstance(entries, list) or not 2 <= len(entries) <= MAX_SETS:
        raise ValueError(f"A multi-clip project must contain 2 to {MAX_SETS} sources.")
    sources = [
        _project_source(project, entry, ("source", f"{index:04d}"), check=check)
        for index, entry in enumerate(entries, 1)
    ]
    if len({digest for _, digest in sources}) != len(sources):
        raise ValueError("A multi-clip project cannot contain duplicate sources.")
    return sources


def _mixed_sources(
    project: Path,
    entries: object,
    *,
    allow_references: bool = False,
    check: Callable[[], None] | None = None,
) -> list[tuple[Path, str]]:
    """Schema 3/4: videos and image sets (folders); image sets are returned as directories."""
    from .sources import MAX_SETS, verify_image_set

    if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_SETS:
        raise ValueError(f"A project must contain 1 to {MAX_SETS} sources.")
    sources = [
        verify_image_set(project, entry, index, allow_references=allow_references, check=check)
        if isinstance(entry, dict) and entry.get("type") == "images"
        else _project_source(
            project,
            entry,
            ("source", f"{index:04d}"),
            allow_references=allow_references,
            check=check,
        )
        for index, entry in enumerate(entries, 1)
    ]
    if len({digest for _, digest in sources}) != len(sources):
        raise ValueError("A project cannot contain duplicate sources.")
    return sources


def project_has_images(project: Path) -> bool:
    return any(path.is_dir() for path, _ in project_sources(project))


def _project_source(
    project: Path,
    entry: object,
    prefix: tuple[str, ...],
    *,
    allow_references: bool = False,
    check: Callable[[], None] | None = None,
) -> tuple[Path, str]:
    if check is not None:
        check()
    if not isinstance(entry, dict) or entry.get("type") != "video":
        raise ValueError("Reconstruction requires an imported local video.")
    name = entry.get("relativePath")
    if not isinstance(name, str):
        raise TypeError("Expected a relative source path in project.json.")
    parts = PurePosixPath(name).parts
    if (
        len(parts) != len(prefix) + 1
        or parts[:-1] != prefix
        or name != "/".join(parts)
        or parts[-1] in {".", ".."}
        or ":" in name
        or "\\" in name
    ):
        raise ValueError("Expected a relative video path inside the project source directory.")
    referenced = allow_references and entry.get("storage") == "reference"
    if referenced:
        from .sources import linked_media_path

        source = linked_media_path(project, entry.get("referencePath"))
        if source.name != parts[-1]:
            raise ValueError("Linked original filename differs from the project manifest.")
    else:
        source = local_path(project.joinpath(*parts))
    from .sources import is_video

    if not is_video(source) or not source.is_file():
        raise ValueError("The imported MP4/MOV source is missing.")
    if referenced:
        from .sources import sha256

        digest = sha256(source, check=check)
    else:
        digest = file_sha256(source, check=check)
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


def clips_support_erp(sources: list[Path], captures: list[dict[str, Any]]) -> bool:
    """True when every clip of a multi-clip project is a stitched 2:1 panorama."""
    return (
        len(sources) > 1
        and len(captures) == len(sources)
        and all(
            supports_erp(
                source,
                int(capture["width"]),
                int(capture["height"]),
                int(capture.get("rotationDegrees") or 0),
            )
            for source, capture in zip(sources, captures, strict=True)
        )
    )


def sources_support_erp(sources: list[Path], captures: list[dict[str, Any]]) -> bool:
    """True when every source (videos and/or photo sets) in a schema 2/3 project is 2:1 ERP."""
    if not sources or len(captures) != len(sources):
        return False
    for source, capture in zip(sources, captures, strict=True):
        if source.is_dir():
            resolutions = capture.get("resolutions")
            if not isinstance(resolutions, list) or not resolutions:
                return False
            for size in resolutions:
                if not isinstance(size, str) or "x" not in size:
                    return False
                w_text, _, h_text = size.partition("x")
                try:
                    width, height = int(w_text), int(h_text)
                except ValueError:
                    return False
                if width < 64 or width != 2 * height:
                    return False
        else:
            width_val = capture.get("width")
            height_val = capture.get("height")
            if width_val is None or height_val is None:
                return False
            if not supports_erp(
                source,
                int(width_val),
                int(height_val),
                int(capture.get("rotationDegrees") or 0),
            ):
                return False
    return True


def validate_clip_projection(clip_count: int, projection: str) -> None:
    """Multi-clip projects share one reconstruction: Perspective, or 360° for panoramas.

    Each 360° clip is still validated as a stitched 2:1 MP4 when it is staged.
    """
    if clip_count > 1 and projection not in {"perspective", "equirectangular"}:
        raise ValueError(
            "Multi-clip projects use Perspective, or 360° when every clip is a stitched "
            "2:1 panorama."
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
