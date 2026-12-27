"""Optional LingBot-Map backend: learned camera poses and a point seed, then Brush splats.

Apache-2.0 code and publisher checkpoint are installed once on request (never bundled) and run
fully offline afterwards. See ADR 0008; the evaluation gates in ADR 0003 still apply.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import sys
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any

from . import brush_checkpoints
from .checkpoints import RESUMABLE as RESUMABLE_STATUSES
from .checkpoints import SCHEMA_VERSION, attempts, save_attempt, utc_now
from .local_files import local_path
from .native_process import (
    DEFAULT_IDLE_LIMIT_S,
    NativeHung,
    NativeStopped,
    RunControl,
    run_supervised,
)
from .ply import PlyInfo, validate_ply
from .preview_camera import lingbot_camera_centers
from .reconstruction import file_sha256
from .resources import free_vram_mib, vram_preflight_warning
from .sharpness import keep_sharpest
from .sources import (
    image_set_members,
    is_image,
    is_referenced_image_set,
    project_uses_references,
    remove_appledouble_cache,
    sha256,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

SOURCE_COMMIT = "b9dd1b1de535e6d36e777fb42b8433c781bfd783"
SOURCE_URL = f"https://codeload.github.com/Robbyant/lingbot-map/zip/{SOURCE_COMMIT}"
SOURCE_SHA256 = "2192df500209e51dd0a6364e1aef4109f299de8df3f5713f2b548d22de181fc7"
MODEL_REVISION = "e8984048a940fbdfa19909f8cc0c0ad834c1ee5a"
CHECKPOINT = "lingbot-map.pt"
CHECKPOINT_URL = (
    f"https://huggingface.co/robbyant/lingbot-map/resolve/{MODEL_REVISION}/{CHECKPOINT}"
)
CHECKPOINT_BYTES = 4_632_303_465
CHECKPOINT_SHA256 = "ee665103348e07e6b826d529b8e61de8f413d5432a4f2e84970d6c8fd2e1cd72"
TORCH_INDEX = "https://download.pytorch.org/whl/cu128"
# The measured LING-01 environment (docs/LINGBOT-MAP-EVIDENCE.md); no viewer, sky masking or
# FlashInfer (ADR 0003 offline gates). OpenCV is only used by the upstream viewer code, and its
# 4.12 wheel conflicts with numpy 2.4, so it is not installed.
REQUIREMENTS = (
    "torch==2.11.0+cu128",
    "torchvision==0.26.0+cu128",
    "numpy==2.4.6",
    "pillow==13.0.0",
    "filelock==4.3.3",
    "einops==0.8.2",
    "safetensors==0.8.0",
    "scipy==1.17.1",
    "tqdm==4.70.0",
    "huggingface-hub==0.36.2",
)
MARKER_SCHEMA = 1
# Brush steps and maximum resolution per preset, as in the native OOOSplat recipe.
QUALITY = {
    "fast": (8000, 1200),
    "balanced": (15000, 1600),
    "high": (30000, 2000),
    "ultra": (40000, 2560),
}


@dataclass(frozen=True)
class BrushPreset:
    total_steps: int
    max_resolution: int
    max_splats: int
    refine_every: int
    growth_grad_threshold: float
    growth_select_fraction: float
    growth_stop_iter: int
    sh_degree: int


QUALITY_PRESETS: dict[str, BrushPreset] = {
    "fast": BrushPreset(8000, 1200, 750_000, 200, 0.0025, 0.10, 6000, 1),
    "balanced": BrushPreset(15000, 1600, 1_500_000, 200, 0.0020, 0.12, 11250, 2),
    "high": BrushPreset(30000, 2000, 2_500_000, 200, 0.0015, 0.18, 22500, 3),
    "ultra": BrushPreset(40000, 2560, 4_000_000, 150, 0.0012, 0.20, 30000, 3),
}
BATCH_CACHE_SIZE = "2GiB"
MIN_RECOMMENDED_VRAM_MIB = 6144
# Bounded streaming cache that stayed within the 16 GB card in LING-01.
MAX_FRAMES = 400
COORDINATES = "lingbot-map-prediction"
NOT_INSTALLED = (
    "LingBot-Map is not installed. Choose it again to download it once (about 9 GB:"
    " PyTorch CUDA and the 4.6 GB Apache-2.0 checkpoint); it then runs offline."
)


def home() -> Path:
    override = os.environ.get("SPLATVR_LINGBOT_HOME")
    if override:
        return Path(override)
    from .app_paths import studio_directory

    return studio_directory("lingbot-map")


def platform_limit() -> str:
    """Empty when this OS can host the CUDA LingBot runtime."""
    if sys.platform == "darwin":
        return (
            "LingBot-Map needs an NVIDIA CUDA GPU. This Mac uses OOOSplat"
            " (CPU COLMAP + Brush Metal)."
        )
    return ""


@dataclass(frozen=True)
class Installation:
    root: Path
    checkpoint_name: str = CHECKPOINT

    @property
    def python(self) -> Path:
        return self.root / "env" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")

    @property
    def source(self) -> Path:
        return self.root / "source"

    @property
    def checkpoint(self) -> Path:
        return self.root / "weights" / self.checkpoint_name

    @property
    def marker(self) -> Path:
        return self.root / "installed.json"


def status(installation: Installation | None = None) -> str:
    """Empty when LingBot-Map can run offline; otherwise the reason it cannot."""
    inst = installation or Installation(home())
    try:
        marker = json.loads(local_path(inst.marker).read_text("utf-8"))
    except (OSError, ValueError):
        return NOT_INSTALLED
    if not isinstance(marker, dict) or (
        marker.get("schemaVersion"),
        marker.get("sourceCommit"),
        marker.get("checkpointSha256"),
    ) != (MARKER_SCHEMA, SOURCE_COMMIT, CHECKPOINT_SHA256):
        return "The LingBot-Map installation is from another version. Choose it to reinstall."
    if (
        not local_path(inst.python).is_file()
        or not local_path(inst.source / "lingbot_map/__init__.py").is_file()
    ):
        return "The LingBot-Map installation is incomplete. Choose it to reinstall."
    try:
        size = local_path(inst.checkpoint).stat().st_size
    except OSError:
        size = -1
    if size != CHECKPOINT_BYTES:
        return "The LingBot-Map checkpoint is missing or incomplete. Choose it to reinstall."
    return ""


def check_request(sources: Sequence[tuple[Path, str]], projection: str, fps: float) -> None:
    if projection != "perspective":
        raise ValueError(
            "LingBot-Map supports perspective video and photos only (ADR 0003); use OOOSplat"
            " for 360° panoramas."
        )
    if not sources:
        raise ValueError("LingBot-Map needs at least one video or photo set.")
    if not math.isfinite(fps) or not 0.1 <= fps <= 30:
        raise ValueError("Choose a frame sampling rate from 0.1 to 30 FPS.")


def opengl_c2w(w2c: Sequence[Sequence[float]]) -> list[list[float]]:
    """OpenCV world-to-camera [R|t] to the Nerfstudio OpenGL camera-to-world matrix.

    C2W = [Rᵀ | -Rᵀt]; OpenGL flips the camera Y and Z axes (ADR 0003 camera contract).
    """
    rotation = [[float(w2c[row][col]) for col in range(3)] for row in range(3)]
    translation = [float(w2c[row][3]) for row in range(3)]
    inverse = [[rotation[col][row] for col in range(3)] for row in range(3)]
    centre = [-sum(inverse[row][k] * translation[k] for k in range(3)) for row in range(3)]
    flip = (1.0, -1.0, -1.0)
    matrix = [
        [inverse[row][col] * flip[col] for col in range(3)] + [centre[row]] for row in range(3)
    ]
    if not all(math.isfinite(value) for line in matrix for value in line):
        raise ValueError("LingBot-Map returned a non-finite camera pose.")
    return [*matrix, [0.0, 0.0, 0.0, 1.0]]


def observed_full_res_crop(
    original_size: tuple[int, int],
    *,
    image_size: int = 518,
    patch_size: int = 14,
) -> tuple[tuple[int, int, int, int] | None, tuple[int, int]]:
    """Return `(crop_box, (out_w, out_h))` matching the exact FOV observed by LingBot-Map.

    Landscape and square frames (`new_h <= image_size`) keep 100% of the full-resolution
    frame (`crop_box is None`). Tall portrait frames (`new_h > image_size`) are cropped
    to the exact full-resolution vertical band corresponding to `load_and_preprocess_images`
    so Brush trains at native width without unseeded/uncalibrated top/bottom strips.
    """
    orig_w, orig_h = original_size
    if orig_w <= 0 or orig_h <= 0:
        raise ValueError("Original image dimensions must be positive.")
    new_h = max(patch_size, round(orig_h * (image_size / orig_w) / patch_size) * patch_size)
    if new_h <= image_size:
        return None, (orig_w, orig_h)
    start_y = (new_h - image_size) // 2
    top = round(start_y * orig_h / new_h)
    bottom = min(orig_h, round((start_y + image_size) * orig_h / new_h))
    if bottom <= top:
        raise ValueError("Computed portrait crop window is empty.")
    return (0, top, orig_w, bottom), (orig_w, bottom - top)


def scale_intrinsics_to_full_res(
    intrinsic: Sequence[Sequence[float]],
    output_size: tuple[int, int],
    model_size: tuple[int, int],
    *,
    original_size: tuple[int, int] | None = None,
    image_size: int = 518,
    patch_size: int = 14,
) -> list[list[float]]:
    """Map intrinsics from LingBot-Map's 518px model tensor back to full-res training pixels.

    `output_size` is the saved training image `(w, h)` (full frame for landscape/square, or
    the full-res observed center crop returned by `observed_full_res_crop` for portrait).
    """
    out_w, out_h = output_size
    model_w, model_h = model_size
    if out_w <= 0 or out_h <= 0 or model_w <= 0 or model_h <= 0:
        raise ValueError("Image and model dimensions must be positive.")
    orig_w, orig_h = original_size or output_size
    new_w = image_size
    new_h = max(patch_size, round(orig_h * (new_w / orig_w) / patch_size) * patch_size)
    cropped_h = min(new_h, image_size)
    pad_top = max(0, (model_h - cropped_h) // 2)
    pad_left = max(0, (model_w - new_w) // 2)
    sx = out_w / new_w
    sy = out_h / cropped_h
    fx = float(intrinsic[0][0]) * sx
    fy = float(intrinsic[1][1]) * sy
    cx = (float(intrinsic[0][2]) - pad_left) * sx
    cy = (float(intrinsic[1][2]) - pad_top) * sy
    if not (fx > 0 and fy > 0 and math.isfinite(cx) and math.isfinite(cy)):
        raise ValueError("Scaled full-resolution intrinsics are invalid.")
    return [[fx, 0.0, cx], [0.0, fy, cy], [0.0, 0.0, 1.0]]


def transforms_document(
    names: Sequence[str],
    w2c: Sequence[Sequence[Sequence[float]]],
    intrinsics: Sequence[Sequence[Sequence[float]]],
    size: tuple[int, int] | Sequence[tuple[int, int]],
    seed: str = "points.ply",
) -> dict[str, object]:
    """A Nerfstudio transforms.json for the pinned OOOBrush reader, one camera per frame."""
    if not len(names) == len(w2c) == len(intrinsics) or not names:
        raise ValueError("LingBot-Map returned mismatched frames and cameras.")
    if (
        isinstance(size, tuple)
        and len(size) == 2
        and isinstance(size[0], int)
        and isinstance(size[1], int)
    ):
        sizes: Sequence[tuple[int, int]] = [size] * len(names)
    else:
        sizes = size
        if len(sizes) != len(names):
            raise ValueError("LingBot-Map returned mismatched frame dimensions.")
    frames = []
    for name, pose, k, (width, height) in zip(names, w2c, intrinsics, sizes, strict=True):
        fx, fy, cx, cy = (float(k[0][0]), float(k[1][1]), float(k[0][2]), float(k[1][2]))
        if not (fx > 0 and fy > 0 and math.isfinite(cx) and math.isfinite(cy)):
            raise ValueError(f"LingBot-Map returned invalid intrinsics for {name}.")
        frames.append(
            {
                "file_path": f"images/{name}",
                "transform_matrix": opengl_c2w(pose),
                "fl_x": fx,
                "fl_y": fy,
                "cx": cx,
                "cy": cy,
                "w": width,
                "h": height,
            }
        )
    return {"ply_file_path": seed, "frames": frames}


def frame_command(ffmpeg: Path, video: Path, frames: Path, fps: float) -> list[str]:
    return [
        str(ffmpeg),
        "-hide_banner",
        "-nostdin",
        "-loglevel",
        "error",
        "-i",
        str(video),
        "-vf",
        f"fps={fps:g}",
        "-q:v",
        "2",
        str(frames / "%06d.jpg"),
    ]


def infer_command(
    inst: Installation, script: Path, package: Path, frames: Path, dataset: Path
) -> list[str]:
    return [
        str(inst.python),
        "-I",
        str(script),
        "--source",
        str(inst.source),
        "--package",
        str(package),
        "--checkpoint",
        str(inst.checkpoint),
        "--frames",
        str(frames),
        "--dataset",
        str(dataset),
    ]


def vram_max_splats(quality: str, available_vram_mib: int | None) -> int:
    """Cap LingBot-Map Brush splat budget using preset defaults and free VRAM headroom."""
    preset = QUALITY_PRESETS[quality]
    if available_vram_mib is None:
        return preset.max_splats
    if available_vram_mib < 6144:
        vram_cap = 750_000
    elif available_vram_mib < 10240:
        vram_cap = 1_250_000
    elif available_vram_mib < 14336:
        vram_cap = 2_000_000
    else:
        vram_cap = preset.max_splats
    return min(preset.max_splats, vram_cap)


def brush_command(
    brush: Path,
    dataset: Path,
    output: Path,
    quality: str,
    *,
    available_vram_mib: int | None = None,
) -> list[str]:
    preset = QUALITY_PRESETS[quality]
    max_splats = vram_max_splats(quality, available_vram_mib)
    return [
        str(brush),
        "--total-train-iters",
        str(preset.total_steps),
        "--sh-degree",
        str(preset.sh_degree),
        "--max-resolution",
        str(preset.max_resolution),
        "--max-splats",
        str(max_splats),
        "--refine-every",
        str(preset.refine_every),
        "--growth-grad-threshold",
        str(preset.growth_grad_threshold),
        "--growth-select-fraction",
        str(preset.growth_select_fraction),
        "--growth-stop-iter",
        str(preset.growth_stop_iter),
        "--max-scene-batch-cache-size",
        BATCH_CACHE_SIZE,
        "--export-every",
        str(preset.total_steps),
        "--export-path",
        str(output),
        "--export-name",
        "scene.ply",
        str(dataset),
    ]


def offline_env() -> dict[str, str]:
    env = dict(os.environ)
    env.update(
        {
            "HF_HUB_OFFLINE": "1",
            "TRANSFORMERS_OFFLINE": "1",
            "PYTHONNOUSERSITE": "1",
            "PYTHONUTF8": "1",
            "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True",
            # Brush is silent without this; its export lines show training is alive.
            "RUST_LOG": "info",
        }
    )
    return env


def stage_frames(
    source: Path, frames: Path, fps: float, ffmpeg: Path, step: Callable[[list[str]], None]
) -> list[str]:
    frames.mkdir(parents=True)
    if source.is_dir():
        linked = is_referenced_image_set(source)
        images = sorted(image_set_members(source))
        for index, (_, image, digest) in enumerate(images, 1):
            target = frames / f"{index:06d}{image.suffix.lower()}"
            shutil.copyfile(image, target)
            if linked and sha256(target) != digest:
                target.unlink()
                raise ValueError(f"Linked photo changed while staging: {image.name}")
    else:
        step(frame_command(ffmpeg, source, frames, fps))
    remove_appledouble_cache(frames)
    names = sorted(path.name for path in frames.iterdir() if is_image(path))
    if len(names) < 2:
        raise ValueError("LingBot-Map needs at least two frames; raise the sampling rate.")
    if len(names) > MAX_FRAMES:
        raise ValueError(
            f"{len(names)} frames exceed the LingBot-Map limit of {MAX_FRAMES}; lower the FPS."
        )
    return names


def stage_sources_frames(
    sources: Sequence[tuple[Path, str]],
    frames: Path,
    fps: float,
    ffmpeg: Path,
    step: Callable[[list[str]], None],
    *,
    ffprobe: Path | None = None,
    quality: str = "balanced",
    max_total_frames: int | None = None,
    project: Path | None = None,
) -> tuple[list[str], list[dict[str, object]]]:
    """Stage frames for one or more videos/photo sets within LingBot-Map's MAX_FRAMES cap.

    Single-source projects keep the existing ``%06d`` layout. Multi-source projects
    proportionally allocate the frame budget (capped at ``MAX_FRAMES``) across clips
    and prefix frame filenames with ``c{clip_index:03d}_{frame_index:06d}.{ext}`` so
    downstream minimap builders can render color-coded per-clip trajectories.
    """
    if project is not None and any(
        not src.is_dir() and not src.is_relative_to(project) for src, _ in sources
    ):
        frames.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".linked-videos-", dir=frames.parent) as temp:
            checked = []
            for index, (src, digest) in enumerate(sources):
                if src.is_dir() or src.is_relative_to(project):
                    checked.append((src, digest))
                    continue
                target = Path(temp) / str(index) / src.name
                target.parent.mkdir()
                shutil.copyfile(local_path(src), target)
                if sha256(target) != digest:
                    raise ValueError(f"Linked original changed while staging: {src.name}")
                checked.append((target, digest))
            return stage_sources_frames(
                checked,
                frames,
                fps,
                ffmpeg,
                step,
                ffprobe=ffprobe,
                quality=quality,
                max_total_frames=max_total_frames,
            )
    if len(sources) == 1:
        source = local_path(sources[0][0])
        names = stage_frames(source, frames, fps, ffmpeg, step)
        return names, [{"clip": source.name, "clipIndex": 0, "start": 0, "count": len(names)}]

    from .frame_budget import (
        ClipSpec,
        allocate_frame_budget,
        parse_frame_rate,
        quality_frame_budget,
    )
    from .media import probe_video

    frames.mkdir(parents=True)
    budget_cap = min(
        max_total_frames if max_total_frames is not None else quality_frame_budget(quality),
        MAX_FRAMES,
    )
    resolved_sources = [local_path(src) for src, _ in sources]
    photo_sets: dict[int, list[Path]] = {}
    linked_photo_hashes: dict[Path, str] = {}
    video_specs: list[ClipSpec] = []
    probe_exe = str(ffprobe) if ffprobe is not None and ffprobe.is_file() else None
    for idx, src in enumerate(resolved_sources):
        if src.is_dir():
            members = sorted(image_set_members(src))
            photo_sets[idx] = [path for _, path, _ in members]
            if is_referenced_image_set(src):
                linked_photo_hashes.update((path, digest) for _, path, digest in members)
        else:
            duration_s, src_fps = 10.0, 30.0
            try:
                meta = probe_video(src, executable=probe_exe)
                if meta.duration is not None and meta.duration > 0:
                    duration_s = meta.duration
                src_fps = parse_frame_rate(meta.frame_rate, default=30.0)
            except (OSError, ValueError):
                pass
            video_specs.append(
                ClipSpec(index=idx, name=src.name, duration_s=duration_s, fps=src_fps)
            )

    total_photos = sum(len(items) for items in photo_sets.values())
    # Cap photo sets if combined with videos they would leave <4 frames per video.
    max_photos_allowed = max(0, budget_cap - len(video_specs) * 4) if video_specs else budget_cap
    if total_photos > max_photos_allowed and total_photos > 0:
        scale = max_photos_allowed / total_photos
        for idx, items in list(photo_sets.items()):
            keep = max(2, round(len(items) * scale))
            if len(items) > keep:
                photo_sets[idx] = keep_sharpest(items, keep)
        total_photos = sum(len(items) for items in photo_sets.values())

    plan = allocate_frame_budget(
        video_specs,
        quality=quality,
        max_total_frames=budget_cap,
        existing_photo_frames=total_photos,
    )
    alloc_by_idx = {item.index: item for item in plan.allocations}

    staged_names: list[str] = []
    clip_ranges: list[dict[str, object]] = []
    staging_root = frames.parent / ".clip-frames"
    staging_root.mkdir(parents=True, exist_ok=True)
    try:
        for idx, src in enumerate(resolved_sources):
            start = len(staged_names)
            if src.is_dir():
                selected = photo_sets.get(idx, [])
                for frame_idx, image in enumerate(selected, 1):
                    out_name = f"c{idx:03d}_{frame_idx:06d}{image.suffix.lower()}"
                    output = frames / out_name
                    shutil.copyfile(image, output)
                    linked_digest = linked_photo_hashes.get(image)
                    if linked_digest is not None and sha256(output) != linked_digest:
                        output.unlink()
                        raise ValueError(f"Linked photo changed while staging: {image.name}")
                    staged_names.append(out_name)
            else:
                clip_dir = staging_root / f"c{idx:03d}"
                clip_dir.mkdir(parents=True, exist_ok=True)
                alloc = alloc_by_idx[idx]
                step(frame_command(ffmpeg, src, clip_dir, alloc.target_fps))
                extracted = sorted(p for p in clip_dir.iterdir() if is_image(p) and p.is_file())
                # Trim gently if ffmpeg produced 1-2 extra boundary frames over target.
                if len(extracted) > alloc.target_frames + 2 and alloc.target_frames >= 2:
                    extracted = keep_sharpest(extracted, alloc.target_frames)
                for frame_idx, frame_path in enumerate(extracted, 1):
                    out_name = f"c{idx:03d}_{frame_idx:06d}{frame_path.suffix.lower()}"
                    shutil.move(str(frame_path), str(frames / out_name))
                    staged_names.append(out_name)
            clip_ranges.append(
                {
                    "clip": src.name,
                    "clipIndex": idx,
                    "start": start,
                    "count": len(staged_names) - start,
                }
            )
    finally:
        shutil.rmtree(staging_root, ignore_errors=True)

    # Final hard guard against exceeding MAX_FRAMES due to rounding across many clips.
    if len(staged_names) > MAX_FRAMES:
        stride = (len(staged_names) - 1) / (MAX_FRAMES - 1)
        keep_indices = {round(i * stride) for i in range(MAX_FRAMES)}
        kept: list[str] = []
        for idx_name, name in enumerate(staged_names):
            if idx_name in keep_indices:
                kept.append(name)
            else:
                (frames / name).unlink(missing_ok=True)
        staged_names = kept
        # Recompute clip_ranges from remaining prefixed filenames.
        recomputed: list[dict[str, object]] = []
        cursor = 0
        for row in clip_ranges:
            prefix = f"c{int(str(row['clipIndex'])):03d}_"
            cnt = sum(1 for n in staged_names if n.startswith(prefix))
            recomputed.append({**row, "start": cursor, "count": cnt})
            cursor += cnt
        clip_ranges = recomputed

    if len(staged_names) < 2:
        raise ValueError("LingBot-Map needs at least two frames; raise the sampling rate.")
    remove_appledouble_cache(frames)
    return staged_names, clip_ranges


def _link_or_copy(source: Path, target: Path) -> None:
    try:
        os.link(source, target)
    except OSError:
        shutil.copyfile(source, target)


def _adopt_frames(prepared: Path, frames: Path) -> tuple[list[str], list[dict[str, object]]]:
    """Reuse frames extracted while another method held the GPU."""
    frames.mkdir(parents=True, exist_ok=True)
    sources = sorted(
        path for path in prepared.iterdir() if is_image(path) and path.suffix.lower() == ".jpg"
    )
    if len(sources) < 2:
        raise ValueError("Prepared LingBot frames are incomplete.")
    names: list[str] = []
    for source in sources:
        target = frames / source.name
        if not target.exists():
            _link_or_copy(source, target)
        names.append(source.name)
    remove_appledouble_cache(frames)
    names.sort()
    if names[0].startswith("c") and "_" in names[0]:
        groups: dict[str, int] = {}
        for name in names:
            groups[name.split("_", 1)[0]] = groups.get(name.split("_", 1)[0], 0) + 1
        ranges: list[dict[str, object]] = []
        cursor = 0
        for index, prefix in enumerate(sorted(groups)):
            count = groups[prefix]
            ranges.append({"clipIndex": index, "start": cursor, "count": count})
            cursor += count
        return names, ranges
    return names, [{"clipIndex": 0, "start": 0, "count": len(names)}]


def _file_sha256(path: Path) -> str:
    with local_path(path).open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


LINGBOT_BACKENDS = frozenset({"lingbot-map", "lingbot-map-v2"})
FRAMES_MARKER = "frames.complete.json"


def tool_hashes(tools: dict[str, Path]) -> dict[str, str]:
    """SHA-256 of each existing engine tool, recorded with the attempt."""
    result: dict[str, str] = {}
    for name, path in sorted(tools.items()):
        try:
            if Path(path).is_file():
                result[name] = file_sha256(Path(path))
        except OSError:
            continue
    return result


def _set_aside(path: Path) -> None:
    """Move an incomplete intermediate aside; nothing is deleted."""
    if not path.exists():
        return
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    path.rename(path.with_name(f"{path.name}.incomplete-{stamp}"))


def _frames_complete(work: Path) -> tuple[list[str], list[dict[str, object]]] | None:
    try:
        data = json.loads((work / FRAMES_MARKER).read_text("utf-8"))
        names = [str(name) for name in data["names"]]
        ranges = list(data["clipRanges"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    frames = work / "frames"
    if len(names) < 2 or not all((frames / name).is_file() for name in names):
        return None
    return names, ranges


def _inference_complete(work: Path) -> dict[str, Any] | None:
    """The LingBot summary when the dataset was written completely (lingbot.json is last)."""
    dataset = work / "dataset"
    try:
        summary = json.loads((work / "lingbot.json").read_text("utf-8"))
        json.loads((dataset / "transforms.json").read_text("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(summary, dict) or not (dataset / "images").is_dir():
        return None
    try:
        validate_ply(dataset / "points.ply", "sparse")
    except (OSError, ValueError):
        return None
    return summary


def resume_attempt(
    project: Path, *, sources: Sequence[tuple[Path, str]], engines: dict[str, str] | None = None
) -> tuple[dict[str, Any], tuple[str, ...]] | None:
    """Newest unfinished LingBot attempt with every reason it cannot continue."""
    rows = attempts(local_path(project))
    if not rows or rows[0].get("status") not in RESUMABLE_STATUSES:
        return None
    row = rows[0]
    if row.get("backend") not in LINGBOT_BACKENDS:
        return None
    problems: list[str] = []
    if row.get("schemaVersion") != SCHEMA_VERSION:
        problems.append("The checkpoint was written by an unsupported version.")
    recorded = [tuple(item) for item in row.get("sources", [])]
    if recorded != [(Path(src).name, digest) for src, digest in sources]:
        problems.append("Source files changed since the checkpoint was saved.")
    if engines is not None and row.get("engineBinarySha256") != engines:
        problems.append("The reconstruction engine changed since the checkpoint was saved.")
    work_root = Path(str(row.get("workRoot", "")))
    if not work_root.is_absolute() or not (work_root / "work").is_dir():
        problems.append("The LingBot-Map work folder is missing.")
    return row, tuple(problems)


def lingbot_training_checkpoint(attempt: dict[str, Any]) -> tuple[int, int] | None:
    """Newest Brush checkpoint (step, total) kept for a LingBot attempt, if its plan matches."""
    saved = attempt.get("brushPlan")
    if not isinstance(saved, dict):
        return None
    staged = Path(str(attempt.get("workRoot", ""))) / "result.partial"
    try:
        manifest = json.loads(
            (staged / brush_checkpoints.DIRECTORY / brush_checkpoints.MANIFEST).read_text("utf-8")
        )
        step, total = int(manifest["iteration"]), int(manifest["total"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    found = brush_checkpoints.latest(staged, str(manifest.get("fingerprint")), total)
    if found is None or saved.get("total") != total:
        return None
    return step, total


def run(
    project: Path,
    sources: Sequence[tuple[Path, str]],
    tools: dict[str, Path],
    fps: float,
    quality: str,
    *,
    projection: str = "perspective",
    preview: bool = False,
    upstream: Path | None = None,
    scripts: Path,
    package: Path,
    installation: Installation | None = None,
    on_log: Callable[[Path], None] | None = None,
    control: RunControl | None = None,
    supervise: Callable[..., object] = run_supervised,
    vram_mib_probe: Callable[[], int | None] = free_vram_mib,
    vram_warning_probe: Callable[[], str | None] | None = None,
    backend_name: str = "lingbot-map",
    coordinate_world: str = COORDINATES,
    job_prefix: str = "lingbot",
    infer_script: str = "lingbot_infer.py",
    request_check: Callable[..., None] | None = None,
    status_check: Callable[..., str] | None = None,
    prepared_frames: Path | None = None,
    outputs: str = "both",
    idle_limit_s: float = DEFAULT_IDLE_LIMIT_S,
    resume: bool = False,
    engine_hashes: dict[str, str] | None = None,
) -> Path:
    """Run LingBot-Map then Brush into runs/<id>/result; returns its result.json.

    Every attempt is recorded in checkpoints/manifest.json. resume=True continues
    the newest stopped, paused, failed, hung or interrupted LingBot-Map attempt in its
    own job folder: completed frame extraction and LingBot inference are reused, and
    Brush training continues from its newest matching checkpoint.
    """
    if outputs not in {"both", "cloud", "splat"} or (preview and outputs == "cloud"):
        raise ValueError("Choose an output. The HTML preview requires Gaussian splats.")
    inst = installation or Installation(home())
    problem = (status_check or status)(inst)
    if problem:
        raise ValueError(problem)
    (request_check or check_request)(sources, projection, fps)
    if quality not in QUALITY:
        raise ValueError("Choose the Quick, Balanced or Quality preset.")
    preview_upstream: Path | None = None
    if preview:
        if upstream is None:
            raise ValueError("Building an offline preview requires a verified OOOSplat checkout.")
        preview_upstream = local_path(upstream)
        if not local_path(preview_upstream / ".cache/html-viewer/runtime.js").is_file():
            raise FileNotFoundError("Build the offline viewer with npm run build:html-viewer.")
    control = control or RunControl()
    project = local_path(project)
    source_rows = [[Path(src).name, digest] for src, digest in sources]
    hashes = tool_hashes(tools) if engine_hashes is None else dict(engine_hashes)
    resumed_from: dict[str, Any] | None = None
    if resume:
        candidate = resume_attempt(project, sources=sources, engines=hashes)
        if candidate is None:
            raise ValueError(
                "This project has no stopped, paused or failed LingBot-Map run to resume."
            )
        resumed_from, problems = candidate
        if problems:
            raise ValueError("The saved checkpoint cannot be resumed: " + " ".join(problems))
        saved = resumed_from.get("settings", {})
        if saved.get("backend", resumed_from.get("backend")) != backend_name:
            raise ValueError("The saved run used a different LingBot-Map version. Start a new run.")
        fps, quality = float(saved["samplingFps"]), str(saved["quality"])
        projection = str(saved["projection"])
        outputs, preview = str(saved["requestedOutputs"]), bool(saved["preview"])
        if preview and preview_upstream is None and upstream is not None:
            preview_upstream = local_path(upstream)
        job = Path(str(resumed_from["workRoot"]))
    else:
        job = project / "runs" / f"{job_prefix}-{uuid.uuid4().hex[:12]}"
    work, staged = job / "work", job / "result.partial"
    dataset = work / "dataset"
    staged.mkdir(parents=True, exist_ok=resume)
    log = job / "native.log"
    log.touch()
    attempt: dict[str, Any] = {
        "schemaVersion": SCHEMA_VERSION,
        "runId": (
            job.name if resumed_from is None else f"{job.name}-resume-{uuid.uuid4().hex[:6]}"
        ),
        "backend": backend_name,
        "status": "running",
        "ownerPid": os.getpid(),
        "startedAt": utc_now(),
        "settings": {
            "backend": backend_name,
            "samplingFps": fps,
            "quality": quality,
            "projection": projection,
            "requestedOutputs": outputs,
            "preview": preview,
        },
        "sources": source_rows,
        "engineBinarySha256": hashes,
        "workRoot": str(job),
        "nativeLog": f"runs/{job.name}/native.log",
        "resumedFrom": resumed_from["runId"] if resumed_from else None,
    }
    if resumed_from is not None and "brushPlan" in resumed_from:
        attempt["brushPlan"] = resumed_from["brushPlan"]
    save_attempt(project, attempt)
    if resumed_from is not None:
        resumed_from.update(status="resumed", resumedBy=attempt["runId"])
        save_attempt(project, resumed_from)

    def finish(status: str) -> None:
        attempt.update(status=status, endedAt=utc_now())
        attempt.pop("ownerPid", None)
        save_attempt(project, attempt)

    if on_log is not None:
        on_log(log)
    env = offline_env()

    def note(percent: int, stage: str, text: str) -> None:
        with log.open("a", encoding="utf-8") as stream:
            stream.write(f"{percent}% {stage}: {text}\n")

    def step(command: list[str]) -> None:
        try:
            report = supervise(
                command,
                cwd=work,
                env=env,
                log=log,
                control=control,
                idle_limit_s=idle_limit_s,
                finish_when=control.pause.is_set,
            )
        except NativeStopped as stopped:
            raise LingBotInterrupted(
                "stopped", f"LingBot-Map run stopped.\nLog: {log}"
            ) from stopped
        except NativeHung as hung:
            raise LingBotInterrupted("hung", f"LingBot-Map stopped: {hung}\nLog: {log}") from hung
        outcome = getattr(report, "outcome", "failed")
        if outcome == "finished-early":
            raise LingBotInterrupted(
                "stopped", f"LingBot-Map runs cannot pause, so it stopped.\nLog: {log}"
            )
        if outcome != "completed":
            raise ValueError(f"A LingBot-Map step failed ({Path(command[0]).name}). Log: {log}")

    if resume and (job / "result" / "result.json").is_file():
        # The previous attempt published its result but ended before recording completion.
        finish("completed")
        return job / "result" / "result.json"

    def execute() -> Path:
        started = datetime.now(UTC)
        work.mkdir(parents=True, exist_ok=True)
        warning = (
            vram_warning_probe()
            if vram_warning_probe is not None
            else vram_preflight_warning(low_free_mib=MIN_RECOMMENDED_VRAM_MIB)
        )
        if warning:
            with log.open("a", encoding="utf-8") as stream:
                stream.write(f"Preflight warning: {warning}\n")
        kept_frames = _frames_complete(work) if resume else None
        note(2, "ExtractingFrames", "Extracting frames for LingBot-Map")
        if kept_frames is not None:
            names, clip_ranges = kept_frames
            note(2, "ExtractingFrames", f"Reusing {len(names)} frames from the interrupted run")
        else:
            if resume:
                # Frame staging creates work/frames itself; keep an incomplete extraction aside.
                _set_aside(work / "frames")
            if prepared_frames is not None and any(local_path(prepared_frames).iterdir()):
                names, clip_ranges = _adopt_frames(local_path(prepared_frames), work / "frames")
            else:
                names, clip_ranges = stage_sources_frames(
                    sources,
                    work / "frames",
                    fps,
                    tools["ffmpeg"],
                    step,
                    ffprobe=tools.get("ffprobe"),
                    quality=quality,
                    project=project if project_uses_references(project) else None,
                )
        if kept_frames is None:
            (work / FRAMES_MARKER).write_text(
                json.dumps({"names": names, "clipRanges": clip_ranges}, indent=2) + "\n",
                encoding="utf-8",
            )
        kept_summary = _inference_complete(work) if resume else None
        if kept_summary is not None:
            summary = kept_summary
            note(
                15,
                "Reconstructing",
                "Reusing the LingBot-Map poses and points from the interrupted run",
            )
        else:
            if resume:
                # Inference creates dataset/images itself, so a partial dataset must move aside.
                _set_aside(dataset)
                _set_aside(work / "lingbot.json")
            note(15, "Reconstructing", f"LingBot-Map is estimating {len(names)} camera poses")
            step(infer_command(inst, scripts / infer_script, package, work / "frames", dataset))
            summary = json.loads((work / "lingbot.json").read_text("utf-8"))
        if len(sources) > 1:
            transforms_path = dataset / "transforms.json"
            if transforms_path.is_file():
                doc = json.loads(transforms_path.read_text("utf-8"))
                if isinstance(doc, dict):
                    doc["clipRanges"] = clip_ranges
                    transforms_path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
        scene_info = None
        if outputs != "cloud":
            available_vram = vram_mib_probe()
            total_steps = QUALITY_PRESETS[quality].total_steps
            base_command = brush_checkpoints.with_checkpoints(
                brush_command(
                    tools["brush"], dataset, staged, quality, available_vram_mib=available_vram
                ),
                total_steps,
            )
            plan = brush_checkpoints.fingerprint(base_command, dataset)
            attempt["brushPlan"] = {"fingerprint": plan, "total": total_steps}
            save_attempt(project, attempt)
            if resume and brush_checkpoints.training_complete(staged, plan, total_steps):
                note(
                    35,
                    "TrainingSplats",
                    "Reusing the completed Brush training from the interrupted run",
                )
            else:
                command = base_command
                checkpoint = brush_checkpoints.latest(staged, plan, total_steps) if resume else None
                if checkpoint is not None:
                    start, checkpoint_path = checkpoint
                    shadow = brush_checkpoints.resume_dataset(staged, dataset, checkpoint_path)
                    command = brush_checkpoints.resume_args(
                        base_command, start, total_steps, shadow
                    )
                    note(
                        35,
                        "TrainingSplats",
                        f"Continuing Brush training from checkpoint at step {start}/{total_steps}",
                    )
                else:
                    note(
                        35,
                        "TrainingSplats",
                        "Training Gaussian splats with Brush from LingBot-Map poses",
                    )
                offset = log.stat().st_size if log.exists() else 0
                watcher = brush_checkpoints.ExportWatcher(
                    log, staged, plan, total_steps, offset=offset
                )
                watcher.start()
                try:
                    step(command)
                finally:
                    watcher.stop()
            scene_info = validate_ply(staged / "scene.ply", "gaussian")
        note(97, "Exporting", "Validating exports")

        def entry(path: str, kind: str, info: PlyInfo) -> dict[str, object]:
            return {
                "path": path,
                "format": kind,
                "vertices": info.vertices,
                "sha256": info.sha256,
                "minimum": list(info.minimum),
                "maximum": list(info.maximum),
            }

        exports: dict[str, object] = {
            "schemaVersion": 1,
            "backend": backend_name,
            "coordinateFrame": {"world": coordinate_world, "scale": "arbitrary"},
        }
        poses_src = dataset / "transforms.json"
        if not poses_src.is_file():
            raise ValueError("Missing LingBot transforms.json")
        expected_cameras = summary.get("cameras") if isinstance(summary, dict) else None
        if (
            isinstance(expected_cameras, bool)
            or not isinstance(expected_cameras, int)
            or expected_cameras < 1
        ):
            raise ValueError("Invalid LingBot summary cameras count")
        poses_sha_before = _file_sha256(poses_src)
        poses_dst = staged / "transforms.json"
        shutil.copyfile(local_path(poses_src), local_path(poses_dst))
        poses_sha = _file_sha256(poses_dst)
        if poses_sha != poses_sha_before:
            raise ValueError("Staged transforms.json SHA-256 mismatch")
        centers = list(lingbot_camera_centers(staged) or ())
        if len(centers) != expected_cameras or any(
            len(c) != 3 or not all(not isinstance(v, bool) and math.isfinite(v) for v in c)
            for c in centers
        ):
            raise ValueError("Invalid or non-finite LingBot camera poses")
        exports["cameraPoses"] = {
            "path": "transforms.json",
            "format": "nerfstudio-transforms",
            "sha256": poses_sha,
            "world": coordinate_world,
            "count": len(centers),
        }
        if scene_info is not None:
            exports["scene"] = entry("scene.ply", "gaussian-ply", scene_info)
        points_info = validate_ply(dataset / "points.ply", "sparse")
        if outputs != "splat":
            _link_or_copy(dataset / "points.ply", staged / "points_predicted.ply")
            exports["points"] = entry(
                "points_predicted.ply", "lingbot-predicted-rgb-ply", points_info
            )
        if preview_upstream is not None and scene_info is not None:
            note(98, "Exporting", "Building offline HTML preview with LingBot-Map minimap")
            python = Path(sys.executable)
            if python.name.lower() == "pythonw.exe":
                python = python.with_name("python.exe")
            preview_path = staged / "preview.html"
            preview_cmd = [
                str(python),
                "-B",
                str(scripts / "build-poc-preview.py"),
                str(preview_upstream),
                str(staged / "scene.ply"),
                str(dataset),
                str(preview_path),
                "--lingbot-dataset",
                "--splat-count",
                str(scene_info.vertices),
            ]
            if quality == "ultra":
                preview_cmd.extend(["--preview-format", "detail"])
            if len(sources) > 1:
                preview_cmd.extend(f"--clip-name={local_path(src).name}" for src, _ in sources)
            step(preview_cmd)
            exports["preview"] = {
                "path": preview_path.name,
                "format": "offline-html",
                "sha256": _file_sha256(preview_path),
            }
        report: dict[str, object] = {
            "schemaVersion": 1,
            "backend": backend_name,
            "completedAt": datetime.now(UTC).isoformat(),
            **(
                {"sourceSha256": sources[0][1]}
                if len(sources) == 1
                else {
                    "sources": [
                        {"clip": local_path(src).name, "sha256": digest} for src, digest in sources
                    ],
                    "clipRanges": clip_ranges,
                }
            ),
            "requestedOutputs": outputs,
            "quality": quality,
            "projection": projection,
            "samplingFps": fps,
            "lingbot": {
                "sourceCommit": SOURCE_COMMIT,
                "modelRevision": MODEL_REVISION,
                "checkpointSha256": CHECKPOINT_SHA256,
                **summary,
            },
            "candidateViews": len(names),
            "registeredViews": int(summary.get("cameras", 0)),
            "registrationRatio": int(summary.get("cameras", 0)) / len(names),
            # Learned poses carry no SfM track evidence (ADR 0003): always inspect the scene.
            "coverageNeedsReview": True,
            "exports": "exports.json",
            "nativeLog": "../native.log",
            "supervision": {
                "elapsedSeconds": round((datetime.now(UTC) - started).total_seconds(), 1)
            },
        }
        if "preview" in exports:
            report["preview"] = "preview.html"
        (staged / "exports.json").write_text(json.dumps(exports, indent=2) + "\n", encoding="utf-8")
        (staged / "result.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        brush_checkpoints.clear(staged)
        staged.rename(job / "result")
        note(100, "Exporting", "LingBot-Map export complete")
        finish("completed")
        return job / "result" / "result.json"

    try:
        return execute()
    except LingBotInterrupted as interrupted:
        finish(interrupted.status)
        raise
    except BaseException:
        finish("failed")
        raise


class LingBotInterrupted(ValueError):
    def __init__(self, status: str, message: str) -> None:
        super().__init__(message)
        self.status = status
