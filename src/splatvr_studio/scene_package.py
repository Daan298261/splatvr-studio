"""Portable, inert interchange for a validated SplatVR scene and sparse cloud."""

import hashlib
import json
import os
import shutil
import stat
import struct
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, BinaryIO
from zipfile import ZIP_STORED, BadZipFile, ZipFile

from .local_files import local_path
from .ply import PlyKind, validate_ply, validate_ply_header
from .splat_compress import CompactFormat, compress_splat

MANIFEST = "scene-package.json"
ASSETS: tuple[tuple[str, str, PlyKind], ...] = (
    ("scene", "scene.ply", "gaussian"),
    ("points", "points_sparse.ply", "sparse"),
)
NAMES = {MANIFEST, *(name for _, name, _ in ASSETS)}
MAX_MANIFEST = 64 * 1024
MAX_ASSET = 8 * 1024**3
END = struct.Struct("<4s4H2IH")
ZIP64_LOCATOR = struct.Struct("<4sIQI")
ZIP64_END = struct.Struct("<4sQ2H2I4Q")
COORDINATES = {
    "world": "colmap-reconstruction",
    "scale": "arbitrary",
    "pointsToScene": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
}


def _reject_deep_nesting(data: bytes, limit: int = 64) -> None:
    """Reject a manifest before the parser recurses. Python 3.14 no longer raises."""
    depth = 0
    in_string = False
    escape = False
    for byte in data:
        if in_string:
            if escape:
                escape = False
            elif byte == 0x5C:
                escape = True
            elif byte == 0x22:
                in_string = False
            continue
        if byte == 0x22:
            in_string = True
        elif byte in (0x5B, 0x7B):
            depth += 1
            if depth > limit:
                raise ValueError("Manifest is nested too deeply.")
        elif byte in (0x5D, 0x7D) and depth:
            depth -= 1


def read_manifest(data: bytes) -> dict[str, Any]:
    if len(data) > MAX_MANIFEST:
        raise ValueError("Manifest exceeds 64 KiB.")
    _reject_deep_nesting(data)
    try:
        document = json.loads(data, object_pairs_hook=unique_object)
    except RecursionError as error:
        raise ValueError("Manifest is nested too deeply.") from error
    if not isinstance(document, dict) or type(document.get("schemaVersion")) is not int:
        raise ValueError("Expected a versioned manifest.")
    if document["schemaVersion"] != 1:
        raise ValueError("Unsupported manifest version.")
    return document


def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Manifest contains duplicate keys.")
    return result


def check_archive_directory(stream: BinaryIO) -> None:
    # ZipFile loads the entire central directory eagerly, before it can expose infolist().
    # Our writer emits no comment and writes a fixed-format ZIP64 record only when needed.
    size = stream.seek(0, os.SEEK_END)
    window = min(size, END.size + ZIP64_LOCATOR.size + ZIP64_END.size)
    stream.seek(-window, os.SEEK_END)
    tail = stream.read(window)
    if len(tail) < END.size:
        raise ValueError("Invalid or corrupted scene ZIP.")
    signature, disk, directory_disk, disk_count, count, length, offset, comment = END.unpack_from(
        tail, len(tail) - END.size
    )
    end = size - END.size
    if signature != b"PK\x05\x06" or disk or directory_disk or comment:
        raise ValueError("Unsupported scene ZIP directory format.")
    locator = len(tail) - END.size - ZIP64_LOCATOR.size
    if locator >= 0 and tail[locator : locator + 4] == b"PK\x06\x07":
        _, volume, position, volumes = ZIP64_LOCATOR.unpack_from(tail, locator)
        end -= ZIP64_LOCATOR.size + ZIP64_END.size
        if (
            volume
            or volumes != 1
            or position != end
            or len(tail) != window
            or locator != ZIP64_END.size
        ):
            raise ValueError("Unsupported ZIP64 directory location.")
        values = ZIP64_END.unpack_from(tail)
        signature, record_length, _, _, disk, directory_disk, disk_count, count, length, offset = (
            values
        )
        if signature != b"PK\x06\x06" or record_length != 44 or disk or directory_disk:
            raise ValueError("Unsupported ZIP64 directory format.")
    if (
        count != len(NAMES)
        or disk_count != count
        or length > MAX_MANIFEST
        or offset + length != end
    ):
        raise ValueError("Unexpected archive entries or directory extent.")


def _file_sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_assets(
    directory: Path, entries: object, *, trusted_manifest: bool = False
) -> dict[str, object]:
    if not isinstance(entries, dict):
        raise TypeError("Package assets are missing.")
    verified: dict[str, object] = {}
    for role, name, kind in ASSETS:
        entry = entries.get(role)
        if not isinstance(entry, dict) or entry.get("path") != name:
            raise ValueError(f"Missing or invalid {role} asset contract.")
        path = local_path(directory / name)
        if path.stat().st_size > MAX_ASSET:
            raise ValueError(f"{name} exceeds the 8 GiB package limit.")
        if trusted_manifest:
            vertices = validate_ply_header(path, kind)
            sha = _file_sha256(path)
        else:
            info = validate_ply(path, kind)
            vertices, sha = info.vertices, info.sha256
        if (
            entry.get("sha256") != sha
            or type(entry.get("vertices")) is not int
            or entry["vertices"] != vertices
        ):
            raise ValueError(f"{name} checksum or vertex count differs.")
        verified[role] = {"path": name, "sha256": sha, "vertices": vertices}
    return verified


def export_package(result: Path, output: Path) -> Path:
    result, output = local_path(result), local_path(output)
    if output.exists():
        raise FileExistsError(output)
    with local_path(result / "exports.json").open("rb") as stream:
        manifest = read_manifest(stream.read(MAX_MANIFEST + 1))
    if manifest.get("coordinateFrame", COORDINATES) != COORDINATES:
        raise ValueError("Unsupported source coordinate frame.")
    receipt = {
        "schemaVersion": 1,
        "target": "colmap-aligned-gaussian-ply",
        "coordinateFrame": COORDINATES,
        "assets": verify_assets(result, manifest, trusted_manifest=True),
    }
    with TemporaryDirectory(prefix=".scene-package-", dir=output.parent) as directory:
        archive = Path(directory) / "output.zip"
        with ZipFile(archive, "x", compression=ZIP_STORED) as package:
            package.writestr(MANIFEST, json.dumps(receipt, indent=2) + "\n")
            for _, name, _ in ASSETS:
                package.write(local_path(result / name), name)
        if os.name == "nt":
            archive.rename(output)
        else:
            os.link(archive, output)
    return output


def unpack_package(archive: Path, output: Path) -> Path:
    archive, output = local_path(archive), local_path(output)
    if output.exists():
        raise FileExistsError(output)
    with TemporaryDirectory(prefix=".scene-unpack-", dir=output.parent) as directory:
        stage = Path(directory) / "scene"
        stage.mkdir()
        try:
            with archive.open("rb") as stream:
                check_archive_directory(stream)
                with ZipFile(stream) as package:
                    extract_members(package, stage)
        except (BadZipFile, NotImplementedError) as error:
            raise ValueError("Invalid or corrupted scene ZIP.") from error
        manifest = read_manifest((stage / MANIFEST).read_bytes())
        if (
            manifest.get("target") != "colmap-aligned-gaussian-ply"
            or manifest.get("coordinateFrame") != COORDINATES
        ):
            raise ValueError("Unsupported package reader or coordinate frame.")
        verify_assets(stage, manifest.get("assets"))
        stage.rename(output)
    return output


def extract_members(package: ZipFile, stage: Path) -> None:
    entries = package.infolist()
    if len(entries) != len(NAMES) or {item.filename for item in entries} != NAMES:
        raise ValueError("Unexpected, duplicate or missing archive entries.")
    for item in entries:
        maximum = MAX_MANIFEST if item.filename == MANIFEST else MAX_ASSET
        if (
            item.orig_filename != item.filename
            or item.file_size > maximum
            or item.compress_size != item.file_size
            or item.compress_type != ZIP_STORED
            or item.flag_bits
            or stat.S_IFMT(item.external_attr >> 16) not in {0, stat.S_IFREG}
        ):
            raise ValueError("Unsupported archive member type, encoding or size.")
        with package.open(item) as source, (stage / item.filename).open("xb") as sink:
            shutil.copyfileobj(source, sink)


def export_compact_scene(
    result: Path,
    output: Path,
    target_format: CompactFormat = "sog",
    *,
    upstream: Path | None = None,
    splat_transform: Path | None = None,
    node_exe: Path | None = None,
) -> Path:
    """Export a validated scene.ply as a compact `.sog`, `.compressed.ply`, or `.spz` file.

    Leaves the canonical lossless `scene.ply` untouched and stages atomically beside `output`.
    """
    result_dir, output_path = local_path(result), local_path(output)
    if output_path.exists():
        raise FileExistsError(output_path)
    scene_path = local_path(result_dir / "scene.ply")
    validate_ply_header(scene_path, "gaussian")
    suffix_map: dict[CompactFormat, str] = {
        "sog": ".sog",
        "compressed-ply": ".compressed.ply",
        "spz": ".spz",
    }
    expected_suffix = suffix_map[target_format]
    with TemporaryDirectory(prefix=".compact-export-", dir=output_path.parent) as directory:
        staged = Path(directory) / f"scene{expected_suffix}"
        compress_splat(
            scene_path,
            staged,
            target_format,
            upstream=upstream,
            splat_transform=splat_transform,
            node_exe=node_exe,
        )
        if output_path.exists():
            raise FileExistsError(output_path)
        staged.rename(output_path)
    return output_path
