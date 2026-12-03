"""Mixed source collections: videos, individual photos and image folders.

Video-only selections keep the existing schema 1/2 project format. Any selection
with photos or folders creates a schema 3 project whose ``sources`` list holds
video entries and image-set entries. Every image is copied (originals are never
touched), hashed with SHA-256 and deduplicated by content across the project.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import struct
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from typing import BinaryIO

from .local_files import local_path
from .media import probe_video

VIDEO_SUFFIXES = frozenset({".mp4", ".mov"})
IMAGE_SUFFIXES = frozenset({".jpg", ".jpeg", ".png"})
IGNORED_FILENAMES = frozenset({".ds_store", "thumbs.db", "desktop.ini"})
MAX_SETS = 128
MAX_IMAGES = 5000
MIN_SET_IMAGES = 2
SCHEMA_VERSION = 3
_SAFE = re.compile(r"[^A-Za-z0-9._ -]+")
_NATURAL_TOKEN = re.compile(r"(\d+)")


@dataclass(frozen=True)
class FolderScan:
    """Supported videos, photos and ignored non-media files discovered in a folder."""

    folder: Path
    videos: tuple[Path, ...]
    images: tuple[Path, ...]
    ignored: tuple[Path, ...]


def natural_sort_key(text: str) -> tuple[tuple[int, int | str], ...]:
    """Natural human sort key so clip2.mp4 precedes clip10.mp4."""
    parts = _NATURAL_TOKEN.split(text.lower())
    return tuple((1, int(part)) if part.isdigit() else (0, part) for part in parts if part)


def is_video(path: Path) -> bool:
    return path.suffix.lower() in VIDEO_SUFFIXES


def is_image(path: Path) -> bool:
    return path.suffix.lower() in IMAGE_SUFFIXES


def _is_ignored_file(path: Path, root: Path) -> bool:
    rel_parts = path.relative_to(root).parts
    if any(part.startswith(".") for part in rel_parts):
        return True
    return path.name.lower() in IGNORED_FILENAMES


def image_size(path: Path) -> tuple[int, int]:
    """Width and height from a JPEG or PNG header; raises ValueError for anything else."""
    with path.open("rb") as stream:
        head = stream.read(32)
        if head.startswith(b"\x89PNG\r\n\x1a\n") and head[12:16] == b"IHDR":
            width, height = struct.unpack(">II", head[16:24])
        elif head.startswith(b"\xff\xd8"):
            width, height = _jpeg_size(stream)
        else:
            raise ValueError(f"Not a readable JPEG or PNG image: {path.name}")
    if width < 1 or height < 1:
        raise ValueError(f"Image has no pixels: {path.name}")
    return int(width), int(height)


def _jpeg_size(stream: BinaryIO) -> tuple[int, int]:
    read, seek = stream.read, stream.seek
    seek(2)
    while True:
        marker = read(2)
        if len(marker) != 2 or marker[0] != 0xFF:
            raise ValueError("Corrupt JPEG header.")
        code = marker[1]
        if code in (0xD8, 0x01) or 0xD0 <= code <= 0xD7:
            continue
        length_bytes = read(2)
        if len(length_bytes) != 2:
            raise ValueError("Truncated JPEG header.")
        length = struct.unpack(">H", length_bytes)[0]
        if code in {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}:
            data = read(5)
            if len(data) != 5:
                raise ValueError("Truncated JPEG frame header.")
            height, width = struct.unpack(">HH", data[1:5])
            return width, height
        if length < 2:
            raise ValueError("Corrupt JPEG segment.")
        seek(length - 2, 1)


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _copy_and_sha256(source: Path, target: Path) -> str:
    hasher = hashlib.sha256()
    with source.open("rb") as src, target.open("wb") as dst:
        while chunk := src.read(1024 * 1024):
            hasher.update(chunk)
            dst.write(chunk)
    return hasher.hexdigest()


def set_digest(images: list[dict[str, object]]) -> str:
    """Identity of an image set: its ordered names and content hashes."""
    text = "\n".join(f"{row['name']}\t{row['sha256']}" for row in images)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def folder_videos(folder: Path, *, recursive: bool) -> list[Path]:
    pattern = folder.rglob("*") if recursive else folder.glob("*")
    found = [
        path
        for path in pattern
        if path.is_file() and not _is_ignored_file(path, folder) and is_video(path)
    ]
    return sorted(found, key=lambda path: natural_sort_key(path.relative_to(folder).as_posix()))


def folder_images(folder: Path, *, recursive: bool) -> list[Path]:
    pattern = folder.rglob("*") if recursive else folder.glob("*")
    found = [
        path
        for path in pattern
        if path.is_file() and not _is_ignored_file(path, folder) and is_image(path)
    ]
    return sorted(found, key=lambda path: natural_sort_key(path.relative_to(folder).as_posix()))


def scan_folder(folder: Path, *, recursive: bool = True) -> FolderScan:
    """Discover supported videos, photos and ignored non-media files inside a folder.

    Entries are sorted naturally (so ``clip2.mp4`` precedes ``clip10.mp4``), hidden/OS
    metadata files (``.DS_Store``, ``Thumbs.db``, dotfiles) and other non-media files
    (e.g. ``notes.txt``) are collected under ``ignored`` without raising errors.
    """
    resolved = local_path(folder)
    if not resolved.is_dir():
        raise ValueError(f"Folder does not exist: {folder}")
    pattern = resolved.rglob("*") if recursive else resolved.glob("*")
    videos: list[Path] = []
    images: list[Path] = []
    ignored: list[Path] = []
    seen_paths: set[Path] = set()
    for path in pattern:
        if not path.is_file():
            continue
        key = local_path(path)
        if key in seen_paths:
            continue
        seen_paths.add(key)
        if _is_ignored_file(path, resolved):
            ignored.append(key)
        elif is_video(key):
            videos.append(key)
        elif is_image(key):
            images.append(key)
        else:
            ignored.append(key)

    def _sort_key(item: Path) -> tuple[tuple[int, int | str], ...]:
        return natural_sort_key(item.relative_to(resolved).as_posix())

    return FolderScan(
        folder=resolved,
        videos=tuple(sorted(videos, key=_sort_key)),
        images=tuple(sorted(images, key=_sort_key)),
        ignored=tuple(sorted(ignored, key=_sort_key)),
    )


def _label(text: str, used: set[str]) -> str:
    base = _SAFE.sub("_", text).strip(" ._") or "photos"
    base = base[:40]
    label, index = base, 2
    while label.lower() in used:
        label, index = f"{base}-{index}", index + 1
    used.add(label.lower())
    return label


def plan_sets(paths: list[Path], *, recursive: bool) -> list[tuple[str, str, list[Path]]]:
    """Ordered (kind, label, files) sets; loose photos form one set at their first position.

    Dropped or selected folders may contain multiple videos, photos, or both (including
    subfolders when ``recursive=True``). Non-media files inside folders are safely ignored
    and duplicate file paths across overlapping folder/file selections are deduplicated.
    """
    sets: list[tuple[str, str, list[Path]]] = []
    loose: list[Path] = []
    loose_at: int | None = None
    used: set[str] = set()
    seen_videos: set[Path] = set()
    seen_images: set[Path] = set()
    for path in paths:
        if path.is_dir():
            scan = scan_folder(path, recursive=recursive)
            folder_videos_new = [v for v in scan.videos if v not in seen_videos]
            folder_images_new = [img for img in scan.images if img not in seen_images]
            for video in folder_videos_new:
                seen_videos.add(video)
                sets.append(("video", video.name, [video]))
            if folder_images_new:
                if folder_videos_new and len(folder_images_new) < MIN_SET_IMAGES:
                    # Ignore a lone stray photo (e.g. cover thumbnail) inside a video folder.
                    pass
                else:
                    seen_images.update(folder_images_new)
                    sets.append(("images", _label(path.name, used), folder_images_new))
            elif not folder_videos_new and not scan.videos and not scan.images:
                # Preserve existing single-empty-folder behavior (raises needs 2+ photos
                # or no supported sources).
                sets.append(("images", _label(path.name, used), []))
        elif path.is_file() and is_video(path):
            resolved = local_path(path)
            if resolved not in seen_videos:
                seen_videos.add(resolved)
                sets.append(("video", path.name, [resolved]))
        elif path.is_file() and is_image(path):
            resolved = local_path(path)
            if resolved not in seen_images:
                seen_images.add(resolved)
                if loose_at is None:
                    loose_at = len(sets)
                loose.append(resolved)
        else:
            raise ValueError(
                f"Unsupported or missing source: {path.name}. Use MP4, MOV, JPEG, PNG or a folder."
            )
    if loose:
        sets.insert(loose_at or 0, ("images", _label("photos", used), loose))
    return sets


def split_by_resolution(
    sets: list[tuple[str, str, list[Path]]],
) -> tuple[list[tuple[str, str, list[Path]]], list[dict[str, str]]]:
    """The engine needs one resolution per image set: split sets, set lone photos aside."""
    result: list[tuple[str, str, list[Path]]] = []
    skipped: list[dict[str, str]] = []
    for kind, label, members in sets:
        if kind != "images":
            result.append((kind, label, members))
            continue
        groups: dict[tuple[int, int], list[Path]] = {}
        for member in members:
            groups.setdefault(image_size(member), []).append(member)
        if len(groups) <= 1:
            result.append((kind, label, members))
            continue
        for (width, height), group in sorted(groups.items(), key=lambda row: -len(row[1])):
            if len(group) < MIN_SET_IMAGES:
                skipped.extend(
                    {"name": path.name, "reason": f"only photo at {width}x{height} in {label}"}
                    for path in group
                )
                continue
            result.append((kind, f"{label}-{width}x{height}"[:48], group))
    return result, skipped


def import_sources(
    sources: list[Path], project: Path, *, recursive: bool = False, executable: str | None = None
) -> Path:
    files = [local_path(source) for source in sources]
    if not files:
        raise ValueError("Select at least one video, photo or image folder.")
    if len(set(files)) != len(files):
        raise ValueError("Select each source only once.")
    project = local_path(project)
    if project.exists():
        raise FileExistsError(f"Choose a new project directory. Already exists: {project}")
    if not project.parent.is_dir():
        raise FileNotFoundError(f"Project parent directory does not exist: {project.parent}")
    sets, size_skipped = split_by_resolution(plan_sets(files, recursive=recursive))
    if not 1 <= len(sets) <= MAX_SETS:
        raise ValueError(f"Select 1 to {MAX_SETS} videos or image sets of the same scene.")
    if sum(len(members) for kind, _, members in sets if kind == "images") > MAX_IMAGES:
        raise ValueError(f"Select at most {MAX_IMAGES} photos per project.")

    with TemporaryDirectory(prefix=".splatvr-", dir=project.parent) as workspace:
        staged = Path(workspace) / "project"
        records: list[dict[str, object]] = []
        captures: list[dict[str, object]] = []
        skipped: list[dict[str, str]] = []
        skipped_other: list[dict[str, str]] = size_skipped
        seen: dict[str, str] = {}
        versions: set[str] = set()
        for kind, label, members in sets:
            next_index = len(records) + 1
            folder = staged / "source" / f"{next_index:04d}"
            if kind == "video":
                source = members[0]
                copied = folder / source.name
                copied.parent.mkdir(parents=True)
                digest = _copy_and_sha256(source, copied)
                if digest in seen:
                    shutil.rmtree(folder)
                    skipped.append({"name": source.name, "duplicateOf": seen[digest]})
                    continue
                metadata = probe_video(copied, executable=executable)
                seen[digest] = source.name
                records.append(
                    {
                        "type": "video",
                        "relativePath": copied.relative_to(staged).as_posix(),
                        "sha256": digest,
                    }
                )
                captures.append(
                    {
                        "projection": "unclassified",
                        "codec": metadata.codec,
                        "width": metadata.width,
                        "height": metadata.height,
                        "durationSeconds": metadata.duration,
                        "frameRate": metadata.frame_rate,
                        "rotationDegrees": metadata.rotation,
                    }
                )
                versions.add(metadata.probe_version)
                continue
            target = folder / label
            target.mkdir(parents=True)
            images: list[dict[str, object]] = []
            names: set[str] = set()
            dims: set[tuple[int, int]] = set()
            for member in members:
                width, height = image_size(member)
                name = member.name
                if name.lower() in names:
                    name = f"{len(images) + 1:05d}_{name}"
                copied = target / name
                digest = _copy_and_sha256(member, copied)
                if digest in seen:
                    copied.unlink()
                    skipped.append({"name": member.name, "duplicateOf": seen[digest]})
                    continue
                dims.add((width, height))
                names.add(name.lower())
                seen[digest] = f"{label}/{name}"
                images.append(
                    {
                        "name": name,
                        "sha256": digest,
                        "width": width,
                        "height": height,
                        "original": member.name,
                    }
                )
            if len(images) < MIN_SET_IMAGES:
                raise ValueError(
                    f"Image set {label!r} needs {MIN_SET_IMAGES}+ distinct JPEG or PNG photos."
                )
            records.append(
                {
                    "type": "images",
                    "label": label,
                    "relativePath": target.relative_to(staged).as_posix(),
                    "images": images,
                    "sha256": set_digest(images),
                    "recursive": recursive,
                }
            )
            captures.append(
                {
                    "projection": "unclassified",
                    "imageCount": len(images),
                    "resolutions": [f"{w}x{h}" for w, h in sorted(dims)],
                }
            )
        manifest = {
            "schemaVersion": SCHEMA_VERSION,
            "sources": records,
            "captures": captures,
            "skippedDuplicates": skipped,
            "skippedImages": skipped_other,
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


def verify_image_set(project: Path, entry: dict[str, object], index: int) -> tuple[Path, str]:
    """Re-hash every photo of a schema 3 image set before it is used."""
    name = entry.get("relativePath")
    images = entry.get("images")
    if not isinstance(name, str) or not isinstance(images, list) or len(images) < MIN_SET_IMAGES:
        raise ValueError("Image set entry in project.json is incomplete.")
    parts = PurePosixPath(name).parts
    if (
        len(parts) != 3
        or parts[:2] != ("source", f"{index:04d}")
        or name != "/".join(parts)
        or parts[-1] in {".", ".."}
        or ":" in name
        or "\\" in name
    ):
        raise ValueError("Expected an image folder inside the project source directory.")
    folder = local_path(project.joinpath(*parts))
    for row in images:
        if not isinstance(row, dict) or not isinstance(row.get("name"), str):
            raise TypeError("Image set entry in project.json is incomplete.")
        image = folder / row["name"]
        if PurePosixPath(row["name"]).name != row["name"] or not image.is_file():
            raise ValueError(f"Imported photo is missing: {row['name']}")
        if sha256(image) != row.get("sha256"):
            raise ValueError(f"Photo checksum differs from the project: {row['name']}")
    digest = set_digest(images)
    if digest != entry.get("sha256"):
        raise ValueError("Image set identity differs from the project.")
    return folder, digest


def import_collection(
    sources: list[Path], project: Path, *, recursive: bool = False, executable: str | None = None
) -> Path:
    """Video-only selections keep the Preview18 format; photos or folders use schema 3."""
    from .projects import import_videos

    files = [local_path(source) for source in sources]
    if files and all(path.is_file() and path.suffix.lower() in VIDEO_SUFFIXES for path in files):
        return import_videos(files, project, executable=executable)
    return import_sources(files, project, recursive=recursive, executable=executable)


def source_inventory(project: Path) -> list[dict[str, object]]:
    """One verified row per source, in project order, for the desktop inventory."""
    from .reconstruction import project_sources

    rows: list[dict[str, object]] = []
    for index, (path, digest) in enumerate(project_sources(project), 1):
        if path.is_dir():
            photos = [item for item in path.iterdir() if item.is_file() and is_image(item)]
            sizes = sorted({image_size(item) for item in photos})
            detail = f"{len(photos)} photos \u00b7 " + ", ".join(f"{w}x{h}" for w, h in sizes)
            rows.append(
                {
                    "index": index,
                    "kind": "Photos",
                    "name": path.name,
                    "detail": detail,
                    "sha256": digest,
                    "path": path,
                }
            )
        else:
            size = path.stat().st_size / 1024**2
            rows.append(
                {
                    "index": index,
                    "kind": "Video",
                    "name": path.name,
                    "detail": f"{size:.0f} MB",
                    "sha256": digest,
                    "path": path,
                }
            )
    return rows


def revise_sources(
    project: Path,
    *,
    add: list[Path] | tuple[Path, ...] = (),
    remove: set[int] | frozenset[int] = frozenset(),
    recursive: bool = False,
    executable: str | None = None,
) -> Path:
    """Add or remove sources of an existing project (1-based ``remove`` indices).

    The kept sources and the additions go through the normal verified import into a staging
    folder inside the project (checksums, duplicate skipping, resolution splits). Only then
    are ``source`` and ``project.json`` swapped. The previous ones move to
    ``previous-sources/<time>`` and are never deleted. Runs, checkpoints and caches stay;
    a run made with the old sources can no longer be continued.
    """
    from .reconstruction import project_sources

    project = local_path(project)
    current = [path for path, _ in project_sources(project)]
    unknown = sorted(index for index in remove if not 1 <= index <= len(current))
    if unknown:
        raise ValueError(f"No source number {unknown[0]} in this project.")
    if not add and not remove:
        raise ValueError("Choose sources to add or remove.")
    keep = [path for index, path in enumerate(current, 1) if index not in remove]
    additions = [local_path(path) for path in add]
    if not keep and not additions:
        raise ValueError("A project needs at least one source.")
    inside = [path for path in additions if path.is_relative_to(project)]
    if inside:
        raise ValueError(f"Choose sources outside the project folder: {inside[0].name}")
    old = json.loads((project / "project.json").read_text("utf-8"))
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    staging = project / f".revise-{stamp}"
    staging.mkdir()
    staged = staging / "project"
    try:
        import_collection(keep + additions, staged, recursive=recursive, executable=executable)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)  # Only our own staging copy.
        raise
    manifest = json.loads((staged / "project.json").read_text("utf-8"))
    history = old.get("history") if isinstance(old.get("history"), list) else []
    manifest["history"] = [
        *history,
        {
            "event": "sources-revised",
            "timestamp": datetime.now(UTC).isoformat(),
            "added": [path.name for path in additions],
            "removed": sorted(remove),
            "previous": f"previous-sources/{stamp}",
        },
    ]
    for key in ("preset",):
        if key in old:
            manifest[key] = old[key]
    (staged / "project.json").write_text(
        json.dumps(manifest, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    previous = project / "previous-sources" / stamp
    previous.mkdir(parents=True)
    (project / "source").rename(previous / "source")
    (project / "project.json").rename(previous / "project.json")
    (staged / "source").rename(project / "source")
    (staged / "project.json").rename(project / "project.json")
    staged.rmdir()
    staging.rmdir()
    return project / "project.json"
