"""Optional LingBot-Map v2 backend beside the pinned v1 install.

v2 is a different package, checkpoint and input size. It is installed only on request, for
internal educational use, and then runs offline. CC BY-NC 4.0 covers the v2 code. DINOv3
layers are under the FAIR Noncommercial Research License. Weights are not bundled.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import TYPE_CHECKING

from . import lingbot
from .local_files import local_path

if TYPE_CHECKING:
    from collections.abc import Sequence

SOURCE_COMMIT = "6d38be3d17a5ed926d6e1f9edc2eb23e9e7d94cf"
SOURCE_SHA256 = "57c1992d70edf1c8e56564d112031181f91b163d3b967e8d5520b318758c2532"
SOURCE_URL = f"https://codeload.github.com/Robbyant/lingbot-map-v2/zip/{SOURCE_COMMIT}"
# Digest of configs/base-streaming.json at that commit. The file's own "sha256" field is the
# published weights digest below, not the digest of the JSON bytes.
CONFIG_FILE = "configs/base-streaming.json"
CONFIG_SHA256 = "e42d91271d05bf28e87f224713f2848af6d6b23ce70f94e06117c216b6e8f491"
TORCH_WEIGHTS_SHA256 = "d3ae62a09d3caaeb0947c4372f6fb23a4c0e85304867fa9702948ba030310e27"
WEIGHTS_SHA256 = "9dcd47971f8915e731f19ff50cc42bbdbca97ffd50e3fa138d1e98f707732aeb"
MODEL_REVISION = "b089a8a9a0899aadfcff2a632effd4abe78913aa"
CHECKPOINT_BYTES = 4_627_343_400
ATTENTION_NAME = "torch-sdpa-cpu-kv"
CHECKPOINT = "model.safetensors"
CHECKPOINT_URL = (
    "https://huggingface.co/robbyant/lingbot-map-v2-base-streaming"
    f"/resolve/{MODEL_REVISION}/{CHECKPOINT}"
)
MODEL_WIDTH = 512
MODEL_HEIGHT = 288
PREFIX_FRAMES = 8
WINDOW = 64
MAX_FRAMES = 1024
MARKER_SCHEMA = 2
BACKEND = "lingbot-map-v2"
COORDINATES = "lingbot-map-v2-prediction"
LICENSE_NOTICE = (
    "LingBot-Map v2 code and model weights are CC BY-NC 4.0. Its DINOv3 layers are under the FAIR"
    " Noncommercial Research License. This install is for internal research, not commercial use."
    " The weights download once, stay on this machine, and then run offline."
)
NOT_INSTALLED = (
    "LingBot-Map v2 is not installed. Choose it again to download it once into local app data."
    " " + LICENSE_NOTICE
)
TORCH_REQUIREMENT = "torch==2.11.0+cu128"
REQUIREMENTS = (
    "numpy==2.4.6",
    "pillow==13.0.0",
    "filelock==4.3.3",
    "einops==0.8.2",
    "safetensors==0.8.0",
    "huggingface-hub==0.36.2",
    "opencv-python-headless==4.11.0.86",
)


def checkpoint_manifest() -> str:
    """The two independent hashes from the upstream checkpoint's pinned SHA256SUMS."""
    return f"{TORCH_WEIGHTS_SHA256}  model_weights.pt\n{WEIGHTS_SHA256}  {CHECKPOINT}\n"


def cache_patch_indices(index: int, prefix: int, window: int) -> tuple[int, ...]:
    """The model retains prefix patches plus its newest window, including this frame."""
    return tuple(range(min(index + 1, prefix))) + tuple(
        range(max(prefix, index + 1 - window), index + 1)
    )


def home() -> Path:
    override = os.environ.get("SPLATVR_LINGBOT_V2_HOME")
    if override:
        return Path(override)
    from .app_paths import studio_directory

    return studio_directory("lingbot-map-v2")


def platform_limit() -> str:
    """Empty when this OS can host the CUDA LingBot v2 runtime."""
    if lingbot.platform_limit():
        return (
            "LingBot-Map v2 needs an NVIDIA CUDA GPU. This Mac uses OOOSplat"
            " (CPU COLMAP + Brush Metal)."
        )
    return ""


def installation(root: Path | None = None) -> lingbot.Installation:
    return lingbot.Installation(root or home(), checkpoint_name=CHECKPOINT)


def status(installed: lingbot.Installation | None = None) -> str:
    """Empty when the installed v2 runtime can run offline."""
    inst = installed or installation()
    try:
        marker = json.loads(local_path(inst.marker).read_text("utf-8"))
    except (OSError, ValueError):
        return NOT_INSTALLED
    if not isinstance(marker, dict) or (
        marker.get("schemaVersion"),
        marker.get("sourceCommit"),
        marker.get("checkpointSha256"),
        marker.get("configSha256"),
        marker.get("attention"),
    ) != (MARKER_SCHEMA, SOURCE_COMMIT, WEIGHTS_SHA256, CONFIG_SHA256, ATTENTION_NAME):
        return "The LingBot-Map v2 installation is from another version. Choose it to reinstall."
    config = local_path(inst.source / CONFIG_FILE)
    package = local_path(inst.source / "lingbot_map2/__init__.py")
    if not local_path(inst.python).is_file() or not package.is_file() or not config.is_file():
        return "The LingBot-Map v2 installation is incomplete. Choose it to reinstall."
    try:
        size = local_path(inst.checkpoint).stat().st_size
    except OSError:
        size = -1
    if size != CHECKPOINT_BYTES or size != marker.get("checkpointBytes"):
        return "The LingBot-Map v2 checkpoint is missing or incomplete. Choose it to reinstall."
    try:
        manifest = local_path(inst.checkpoint.with_name("SHA256SUMS")).read_text("utf-8")
    except (OSError, ValueError):
        return "LingBot-Map v2 is missing the checkpoint manifest. Choose it to reinstall."
    if manifest != checkpoint_manifest():
        return "The LingBot-Map v2 checkpoint manifest is invalid. Choose it to reinstall."
    return ""


def opencv_c2w_to_w2c(c2w: Sequence[Sequence[float]]) -> list[list[float]]:
    """Invert an OpenCV camera-to-world matrix to the world-to-camera matrix v1 already converts."""
    rotation = [[float(c2w[row][column]) for column in range(3)] for row in range(3)]
    translation = [float(c2w[row][3]) for row in range(3)]
    inverse = [[rotation[column][row] for column in range(3)] for row in range(3)]
    shifted = [
        -sum(inverse[row][axis] * translation[axis] for axis in range(3)) for row in range(3)
    ]
    matrix = [inverse[row] + [shifted[row]] for row in range(3)]
    if not all(math.isfinite(value) for line in matrix for value in line):
        raise ValueError("LingBot-Map v2 returned a non-finite camera pose.")
    return matrix


def cover_geometry(original: tuple[int, int]) -> tuple[float, float, int, int]:
    """Scale and crop offset for a 512x288 cover resize, matching the v2 loader."""
    width, height = original
    if width <= 0 or height <= 0:
        raise ValueError("Original image dimensions must be positive.")
    scale = max(MODEL_WIDTH / width, MODEL_HEIGHT / height)
    resized_w = round(width * scale)
    resized_h = round(height * scale)
    if resized_w < MODEL_WIDTH or resized_h < MODEL_HEIGHT:
        raise ValueError("Cover resize did not fill 512x288.")
    scale_x = resized_w / width
    scale_y = resized_h / height
    crop_x = (resized_w - MODEL_WIDTH) // 2
    crop_y = (resized_h - MODEL_HEIGHT) // 2
    return scale_x, scale_y, crop_x, crop_y


def cover_intrinsics(
    intrinsic: Sequence[Sequence[float]], original: tuple[int, int]
) -> list[list[float]]:
    """Map 512x288 intrinsics onto the saved full-resolution crop.

    Undo the network crop offset before applying the rounded full-resolution crop origin.
    Focal lengths scale independently along each image axis.
    """
    scale_x, scale_y, crop_x, crop_y = cover_geometry(original)
    left, top, _, _ = cover_crop_box(original)
    fx = float(intrinsic[0][0]) / scale_x
    fy = float(intrinsic[1][1]) / scale_y
    cx = (float(intrinsic[0][2]) + crop_x) / scale_x - left
    cy = (float(intrinsic[1][2]) + crop_y) / scale_y - top
    if not (fx > 0 and fy > 0 and all(math.isfinite(x) for x in (fx, fy, cx, cy))):
        raise ValueError("Cover-crop intrinsics are invalid.")
    return [[fx, 0.0, cx], [0.0, fy, cy], [0.0, 0.0, 1.0]]


def cover_crop_box(original: tuple[int, int]) -> tuple[int, int, int, int]:
    """Full-resolution box the 512x288 cover crop observed, as left, top, right, bottom."""
    scale_x, scale_y, crop_x, crop_y = cover_geometry(original)
    left = round(crop_x / scale_x)
    top = round(crop_y / scale_y)
    right = round((crop_x + MODEL_WIDTH) / scale_x)
    bottom = round((crop_y + MODEL_HEIGHT) / scale_y)
    right = min(original[0], max(left + 1, right))
    bottom = min(original[1], max(top + 1, bottom))
    return left, top, right, bottom
