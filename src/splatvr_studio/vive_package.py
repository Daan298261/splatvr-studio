"""Headset package: a metric Gaussian PLY and the recording height that produced it.

The COLMAP scene ZIP is unchanged. This archive is the file a Vive viewer opens.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, BinaryIO
from zipfile import ZIP_STORED, BadZipFile, ZipFile

from .local_files import local_path
from .ply import validate_ply
from .room_scale import RoomScale, bake_gaussian_ply, parse_capture_height_cm, scale_for_result
from .scene_package import (
    END,
    MAX_ASSET,
    MAX_MANIFEST,
    ZIP64_END,
    ZIP64_LOCATOR,
    read_manifest,
)

MANIFEST = "vive-scene.json"
SCENE = "scene.ply"
NAMES = {MANIFEST, SCENE}
TARGET = "vive-room-gaussian-ply"


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _directory(stream: BinaryIO, members: int) -> None:
    size = stream.seek(0, os.SEEK_END)
    window = min(size, END.size + ZIP64_LOCATOR.size + ZIP64_END.size)
    stream.seek(-window, os.SEEK_END)
    tail = stream.read(window)
    if len(tail) < END.size:
        raise ValueError("Invalid or corrupted Vive ZIP.")
    signature, disk, directory_disk, disk_count, count, length, offset, comment = END.unpack_from(
        tail, len(tail) - END.size
    )
    end = size - END.size
    if signature != b"PK\x05\x06" or disk or directory_disk or comment:
        raise ValueError("Unsupported Vive ZIP directory format.")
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
    if count != members or disk_count != count or length > MAX_MANIFEST or offset + length != end:
        raise ValueError("Unexpected archive entries or directory extent.")


def manifest_document(
    *,
    result: Path,
    scale: RoomScale,
    capture_cm: float,
    scene_sha: str,
    vertices: int,
) -> dict[str, object]:
    exports_path = result / "exports.json"
    backend = "unknown"
    source_world = "reconstruction"
    if exports_path.is_file():
        try:
            exports = json.loads(exports_path.read_text("utf-8"))
        except (OSError, ValueError):
            exports = {}
        if isinstance(exports, dict):
            backend = str(exports.get("backend", backend))
            frame = exports.get("coordinateFrame")
            if isinstance(frame, dict) and frame.get("world"):
                source_world = str(frame["world"])
    return {
        "schemaVersion": 1,
        "target": TARGET,
        "backend": backend,
        "captureHeightCm": capture_cm,
        "captureHeightM": scale.capture_height_m,
        "roomScale": scale.scale,
        "floorY": scale.floor_y,
        "cameraHeightScene": scale.camera_height_scene,
        "coordinateFrame": {
            "world": "vive-room-meters",
            "up": "y",
            "floor": 0,
            "scale": "meters",
            "source": source_world,
            "viewerRotationZ": 180,
        },
        "headset": {
            "runtime": "steamvr-openxr",
            "tracking": "lighthouse-two-base-stations",
            "panel": "1080x1200-per-eye-90hz",
        },
        "display": {
            "supersampling": 1.5,
            "refreshHz": 90,
            "eyeHeightM": scale.capture_height_m,
        },
        "gaussianScale": "log",
        "assets": {"scene": {"path": SCENE, "sha256": scene_sha, "vertices": vertices}},
    }


def stage_vive_scene(result: Path, directory: Path, capture_height_cm: object) -> Path:
    """Write the baked PLY and ``vive-scene.json`` into a new directory. The source PLY stays."""
    result, directory = local_path(result), local_path(directory)
    if directory.exists():
        raise FileExistsError(directory)
    capture_cm = parse_capture_height_cm(capture_height_cm)
    scene = result / "scene.ply"
    if not scene.is_file():
        raise ValueError("A Vive package needs a Gaussian scene.ply.")
    fitted = scale_for_result(result, capture_cm)
    directory.mkdir(parents=True)
    baked = directory / SCENE
    bake_gaussian_ply(scene, baked, fitted)
    info = validate_ply(baked, "gaussian")
    document = manifest_document(
        result=result,
        scale=fitted,
        capture_cm=capture_cm,
        scene_sha=info.sha256,
        vertices=info.vertices,
    )
    (directory / MANIFEST).write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    return directory


def export_vive_package(result: Path, output: Path, capture_height_cm: object) -> Path:
    """Bake a metric scene and publish ``vive-scene.json`` plus ``scene.ply``."""
    result, output = local_path(result), local_path(output)
    if output.exists():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".vive-package-", dir=output.parent) as directory:
        staged = stage_vive_scene(result, Path(directory) / "scene", capture_height_cm)
        archive = Path(directory) / "output.zip"
        with ZipFile(archive, "x", compression=ZIP_STORED) as package:
            package.write(staged / MANIFEST, MANIFEST)
            package.write(staged / SCENE, SCENE)
        if os.name == "nt":
            archive.rename(output)
        else:
            os.link(archive, output)
    return output


def unpack_vive_package(archive: Path, output: Path) -> Path:
    archive, output = local_path(archive), local_path(output)
    if output.exists():
        raise FileExistsError(output)
    with TemporaryDirectory(prefix=".vive-unpack-", dir=output.parent) as directory:
        stage = Path(directory) / "scene"
        stage.mkdir()
        try:
            with archive.open("rb") as stream:
                _directory(stream, len(NAMES))
                with ZipFile(stream) as package:
                    _extract(package, stage)
        except (BadZipFile, NotImplementedError) as error:
            raise ValueError("Invalid or corrupted Vive ZIP.") from error
        document = read_manifest((stage / MANIFEST).read_bytes())
        if document.get("target") != TARGET:
            raise ValueError("Unsupported Vive package.")
        _verify(stage, document)
        stage.rename(output)
    return output


def _extract(package: ZipFile, stage: Path) -> None:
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


def _verify(stage: Path, document: dict[str, Any]) -> None:
    assets = document.get("assets")
    if not isinstance(assets, dict):
        raise TypeError("Vive package assets are missing.")
    entry = assets.get("scene")
    if not isinstance(entry, dict) or entry.get("path") != SCENE:
        raise ValueError("Missing or invalid scene asset contract.")
    info = validate_ply(stage / SCENE, "gaussian")
    if entry.get("sha256") != info.sha256 or entry.get("vertices") != info.vertices:
        raise ValueError("scene.ply checksum or vertex count differs.")
    height = document.get("captureHeightM")
    if (
        not isinstance(height, int | float)
        or isinstance(height, bool)
        or not 1.5 <= height <= 1.8
    ):
        raise ValueError("Vive package camera height is outside 1.5 to 1.8 m.")
