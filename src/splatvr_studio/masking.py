"""Optional local auto-masking for 360° filmmakers and moving pedestrians (Wave 5, ADR 0013)."""

from __future__ import annotations

import atexit
import hashlib
import math
import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from importlib import import_module
from importlib.util import find_spec
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from splatvr_studio.frame_budget import ClipSpec, FrameBudgetPlan
from splatvr_studio.lingbot import Installation
from splatvr_studio.lingbot import home as lingbot_home
from splatvr_studio.lingbot import status as lingbot_status
from splatvr_studio.local_files import local_path
from splatvr_studio.native_process import RunControl, run_supervised
from splatvr_studio.sharpness import native_quality
from splatvr_studio.sources import image_set_members


class MaskMode(StrEnum):
    OFF = "off"
    FILMER_CONE = "filmer-cone"
    FILMER = "filmer"
    PEOPLE = "people"
    BOTH = "both"

    @classmethod
    def parse(cls, value: str | None) -> MaskMode:
        if value is None:
            return cls.OFF
        normalized = value.strip().lower().replace("_", "-")
        aliases = {
            "none": cls.OFF,
            "": cls.OFF,
            "all": cls.BOTH,
        }
        if normalized in aliases:
            return aliases[normalized]
        try:
            return cls(normalized)
        except ValueError as error:
            options = ", ".join(m.value for m in cls if m is not cls.OFF)
            raise ValueError(f"Choose auto-mask mode: off or one of {options}.") from error

    @property
    def active(self) -> bool:
        return self is not MaskMode.OFF

    @property
    def needs_neural(self) -> bool:
        return self in {MaskMode.FILMER, MaskMode.PEOPLE, MaskMode.BOTH}

    @property
    def uses_filmer_cone(self) -> bool:
        return self in {MaskMode.FILMER_CONE, MaskMode.FILMER, MaskMode.BOTH}


DESKTOP_MASK_CHOICES: tuple[str, ...] = (
    "Off",
    "360° Filmer (nadir cone)",
    "360° Filmer (AI + nadir)",
    "Moving people",
    "Filmer + Moving people",
)
DESKTOP_VALUES: dict[str, str] = {
    "Off": MaskMode.OFF.value,
    "360° Filmer (nadir cone)": MaskMode.FILMER_CONE.value,
    "360° Filmer (AI + nadir)": MaskMode.FILMER.value,
    "Moving people": MaskMode.PEOPLE.value,
    "Filmer + Moving people": MaskMode.BOTH.value,
}

MAX_FRAME_COVERAGE = 0.65
PERSON_CLASS = 15  # COCO / VOC person in torchvision DeepLabV3


@dataclass(frozen=True)
class MaskSettings:
    mode: MaskMode
    nadir_degrees: float = 22.0
    model: str = "fast"
    dilation_px: int = 16
    face_size: int = 512

    def validate(self) -> None:
        if not 0.0 <= self.nadir_degrees <= 45.0:
            raise ValueError("Nadir angle must be between 0 and 45 degrees.")
        if self.model not in {"fast", "accurate"}:
            raise ValueError("Mask model must be fast or accurate.")
        if not 0 <= self.dilation_px <= 128:
            raise ValueError("Mask dilation must be between 0 and 128 pixels.")


@dataclass(frozen=True)
class MaskFrameStats:
    path: Path
    masked_fraction: float
    excluded: bool


@dataclass(frozen=True)
class MaskRunStats:
    frames: int
    masked_mean_fraction: float
    excluded_frames: int
    neural_ms_per_frame: float | None

    def summary(self) -> str:
        neural = (
            f", {self.neural_ms_per_frame:.1f} ms/frame GPU"
            if self.neural_ms_per_frame is not None
            else ", geometry-only"
        )
        return (
            f"Auto-mask ({self.frames} frames): mean masked "
            f"{self.masked_mean_fraction * 100:.1f}%"
            f"{neural}"
            + (
                f", {self.excluded_frames} frame(s) excluded (>65% masked)"
                if self.excluded_frames
                else ""
            )
        )


def vision_python() -> Path | None:
    """Return the pinned LingBot-Map interpreter when offline, else None."""
    if lingbot_status():
        return None
    python = Installation(lingbot_home()).python
    return python if local_path(python).is_file() else None


def erp_nadir_cone_mask(width: int, height: int, nadir_degrees: float) -> np.ndarray:
    """Return a uint8 keep-mask (255=keep) for the equirectangular nadir cone."""
    nadir_radians = math.radians(nadir_degrees)
    ys = np.arange(height, dtype=np.float64)
    lat = math.pi / 2.0 - (ys[:, np.newaxis] / height) * math.pi
    # Pixels below the horizon cone around the south pole (nadir / tripod).
    cutoff = -(math.pi / 2.0 - nadir_radians)
    masked = lat < cutoff
    keep = np.where(masked, 0, 255).astype(np.uint8)
    return np.broadcast_to(keep, (height, width)).copy()


def _dilate_numpy(mask: np.ndarray, radius: int) -> np.ndarray:
    padded = np.pad(mask, radius, mode="constant")
    size = 2 * radius + 1
    horizontal = np.lib.stride_tricks.sliding_window_view(padded, size, axis=1).max(axis=-1)
    vertical = np.lib.stride_tricks.sliding_window_view(horizontal, size, axis=0).max(axis=-1)
    return np.asarray(vertical, dtype=np.uint8)


def _dilate_mask(mask: np.ndarray, radius: int) -> np.ndarray:
    if radius <= 0:
        return mask
    try:
        torch = import_module("torch")
        F = import_module("torch.nn.functional")

        tensor = torch.from_numpy(mask).float().unsqueeze(0).unsqueeze(0)
        if torch.cuda.is_available():
            tensor = tensor.cuda()
        kernel = 2 * radius + 1
        dilated = F.max_pool2d(tensor, kernel_size=kernel, stride=1, padding=radius)
        return np.asarray((dilated.squeeze().cpu().numpy() >= 128) * 255, dtype=np.uint8)
    except ImportError:
        return _dilate_numpy(mask, radius)


def _load_rgb(path: Path) -> tuple[np.ndarray, bool]:
    with Image.open(path) as image:
        rgba = image.mode == "RGBA"
        rgb = np.asarray(image.convert("RGB"))
    return rgb, rgba


@lru_cache(maxsize=2)
def _load_person_model(model_name: str, device: str) -> tuple[Any, Any]:
    torch = import_module("torch")
    models = import_module(
        "torchvision.models.detection"
        if model_name == "accurate"
        else "torchvision.models.segmentation"
    )
    if model_name == "accurate":
        weights = models.MaskRCNN_ResNet50_FPN_V2_Weights.DEFAULT
        factory = models.maskrcnn_resnet50_fpn_v2
    else:
        weights = models.DeepLabV3_MobileNet_V3_Large_Weights.DEFAULT
        factory = models.deeplabv3_mobilenet_v3_large
    name = weights.url.rsplit("/", 1)[-1]
    expected = name.rsplit("-", 1)[-1].removesuffix(".pth")
    checkpoint = local_path(Path(torch.hub.get_dir()) / "checkpoints" / name)
    if not checkpoint.is_file():
        raise RuntimeError(
            "AI person masking needs pretrained model weights already installed locally. "
            "Choose 360° Filmer (nadir cone) for offline geometric masking without a model."
        )
    with checkpoint.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if len(expected) < 8 or not actual.startswith(expected):
        raise RuntimeError("The cached vision model failed its integrity check.")
    model = factory(weights=None, weights_backbone=None)
    model.load_state_dict(torch.load(checkpoint, map_location="cpu", weights_only=True))
    model.eval().to(device)
    return model, weights.transforms()


def _segment_people(rgb: np.ndarray, settings: MaskSettings, device: str) -> np.ndarray:
    torch = import_module("torch")
    model, transform = _load_person_model(settings.model, device)
    tensor = transform(Image.fromarray(rgb)).to(device)
    with torch.inference_mode(), torch.autocast(device_type="cuda", enabled=device == "cuda"):
        if settings.model == "accurate":
            outputs = model([tensor])[0]
            masks = outputs["masks"][outputs["labels"] == 1, 0] > 0.5
            if masks.numel() == 0:
                return np.zeros(rgb.shape[:2], dtype=np.uint8)
            labels = torch.any(masks, dim=0)
        else:
            labels = model(tensor.unsqueeze(0))["out"].argmax(1).squeeze(0) == PERSON_CLASS
    person = (labels.cpu().numpy() * 255).astype(np.uint8)
    if person.shape != rgb.shape[:2]:
        resized = Image.fromarray(person).resize(
            (rgb.shape[1], rgb.shape[0]), resample=Image.Resampling.NEAREST
        )
        person = np.asarray(resized, dtype=np.uint8)
    return np.asarray(person, dtype=np.uint8)


def _erp_people_mask(
    rgb: np.ndarray,
    settings: MaskSettings,
    device: str,
    nadir_keep: np.ndarray | None,
) -> np.ndarray:
    torch = import_module("torch")
    F = import_module("torch.nn.functional")

    height, width = rgb.shape[:2]
    size = 768 if settings.model == "accurate" else settings.face_size
    directions = (
        ("px", 0.0, 0.0),
        ("nx", math.pi, 0.0),
        ("py", math.pi / 2, 0.0),
        ("ny", -math.pi / 2, 0.0),
        ("pz", 0.0, math.pi / 2),
        ("nz", 0.0, -math.pi / 2),
    )
    masks: list[np.ndarray] = []
    rgb_tensor = torch.from_numpy(rgb).permute(2, 0, 1).float().unsqueeze(0)
    if device == "cuda":
        rgb_tensor = rgb_tensor.cuda()

    def face_grid(yaw: float, pitch: float) -> Any:
        ys = torch.linspace(1.0, -1.0, size, device=rgb_tensor.device)
        xs = torch.linspace(-1.0, 1.0, size, device=rgb_tensor.device)
        grid_y, grid_x = torch.meshgrid(ys, xs, indexing="ij")
        fov = math.radians(92.0)
        scale = math.tan(fov / 2.0)
        x = grid_x * scale
        y = grid_y * scale
        z = torch.ones_like(x)
        norm = torch.sqrt(x * x + y * y + z * z)
        x, y, z = x / norm, y / norm, z / norm
        cy, sy = math.cos(yaw), math.sin(yaw)
        cp, sp = math.cos(pitch), math.sin(pitch)
        rx = cy * x + sy * z
        rz = -sy * x + cy * z
        ry = cp * y - sp * rz
        rz = sp * y + cp * rz
        lon = torch.atan2(rx, rz)
        lat = torch.asin(ry.clamp(-1.0, 1.0))
        u = (lon / math.pi + 1.0) * 0.5
        v = 0.5 - lat / math.pi
        grid = torch.stack((u * 2 - 1, v * 2 - 1), dim=-1).unsqueeze(0)
        return grid

    for _, yaw, pitch in directions:
        sampled = F.grid_sample(
            rgb_tensor,
            face_grid(yaw, pitch),
            mode="bilinear",
            padding_mode="border",
            align_corners=True,
        )
        face = sampled.squeeze(0).permute(1, 2, 0).clamp(0, 255).byte().cpu().numpy()
        masks.append(_segment_people(face, settings, device))

    # Scatter face masks back to ERP (max-pool across faces; conservative).
    erp_mask = np.zeros((height, width), dtype=np.uint8)
    for (_, yaw, pitch), face_mask in zip(directions, masks, strict=True):
        grid = face_grid(yaw, pitch).squeeze(0).cpu().numpy()
        u = ((grid[..., 0] + 1) * 0.5 * width).astype(np.int64).clip(0, width - 1)
        v = ((1 - (grid[..., 1] + 1) * 0.5) * height).astype(np.int64).clip(0, height - 1)
        dilated = _dilate_mask(face_mask, settings.dilation_px)
        np.maximum.at(erp_mask, (v, u), dilated)
    if nadir_keep is not None:
        erp_mask = np.where(nadir_keep == 0, 255, erp_mask)
    return erp_mask


def mask_frame(
    path: Path,
    *,
    settings: MaskSettings,
    projection: str,
    device: str | None,
) -> tuple[np.ndarray, np.ndarray]:
    """Return (keep_mask, rgba) where keep_mask is 255=keep for COLMAP."""
    rgb, _ = _load_rgb(path)
    height, width = rgb.shape[:2]
    remove = np.zeros((height, width), dtype=bool)
    if projection == "equirectangular" and settings.mode.uses_filmer_cone:
        keep = erp_nadir_cone_mask(width, height, settings.nadir_degrees)
        remove |= keep == 0
        nadir_keep = keep
    else:
        nadir_keep = None
    if settings.mode.needs_neural:
        if device is None:
            raise RuntimeError(
                "AI auto-masking needs the LingBot-Map PyTorch environment. "
                "Install LingBot-Map once, or choose 360° Filmer (nadir cone) only."
            )
        if projection == "equirectangular":
            person = _erp_people_mask(rgb, settings, device, nadir_keep)
        else:
            person = _segment_people(rgb, settings, device)
        remove |= person >= 128
    remove = _dilate_mask((remove.astype(np.uint8) * 255), settings.dilation_px) > 0
    keep_mask = np.where(remove, 0, 255).astype(np.uint8)
    alpha = keep_mask
    rgba = np.dstack([rgb, alpha])
    return keep_mask, rgba


def _frame_paths(frames_dir: Path) -> list[Path]:
    suffixes = {".png", ".jpg", ".jpeg"}
    return sorted(
        path for path in local_path(frames_dir).iterdir() if path.suffix.lower() in suffixes
    )


def normalize_mask_frames(frames_dir: Path, *, control: RunControl | None) -> list[Path]:
    """Use PNG staging files because JPEG cannot carry the trainer's alpha mask."""
    paths = _frame_paths(frames_dir)
    stems = [path.stem.casefold() for path in paths]
    if len(set(stems)) != len(stems):
        raise ValueError("Masking requires distinct frame names before converting to PNG.")
    result = []
    for path in paths:
        if control is not None:
            control.check_preparation()
        if path.suffix.lower() in {".jpg", ".jpeg"}:
            png = path.with_suffix(".png")
            temporary = png.with_suffix(".png.partial")
            try:
                with Image.open(path) as image:
                    image.convert("RGB").save(temporary, format="PNG", compress_level=1)
                temporary.replace(png)
                path.unlink()
            finally:
                temporary.unlink(missing_ok=True)
            result.append(png)
        else:
            result.append(path)
    return result


def _resolve_device(settings: MaskSettings) -> str | None:
    if not settings.mode.needs_neural:
        return None
    try:
        torch = import_module("torch")

        return "cuda" if torch.cuda.is_available() else "cpu"
    except ImportError:
        vision = vision_python()
        if vision is None:
            raise RuntimeError(
                "Install LingBot-Map before AI person masking, or choose filmer-cone-only mode."
            ) from None
        # The executable comes from the verified local LingBot installation.
        probe = subprocess.run(  # noqa: S603
            [
                str(vision),
                "-c",
                "import torch; print('cuda' if torch.cuda.is_available() else 'cpu')",
            ],
            capture_output=True,
            text=True,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
        )
        return probe.stdout.strip() or "cpu"


def _delegate_auto_mask_script(
    frames_dir: Path,
    masks_dir: Path,
    *,
    settings: MaskSettings,
    projection: str,
    timeout: int | None = None,
    control: RunControl | None = None,
) -> MaskRunStats:
    vision = vision_python()
    if vision is None:
        raise RuntimeError("Install LingBot-Map before using AI auto-masking.")
    script = Path(__file__).resolve().parents[2] / "scripts" / "auto_mask.py"
    command = [
        str(vision),
        str(script),
        "--frames-dir",
        str(frames_dir),
        "--masks-dir",
        str(masks_dir),
        "--mode",
        settings.mode.value,
        "--projection",
        projection,
        "--nadir-angle",
        str(settings.nadir_degrees),
        "--model",
        settings.model,
        "--dilation",
        str(settings.dilation_px),
    ]
    # Local Python and packaged script; arguments are not interpreted by a shell.
    if control is None:
        output = subprocess.run(  # noqa: S603
            command,
            check=True,
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
        ).stdout
    else:
        mask_log = masks_dir / "neural-mask.log"
        report = run_supervised(
            command,
            cwd=masks_dir,
            env=dict(os.environ),
            log=mask_log,
            control=control,
            checkpoint_pause=False,
        )
        if report.exit_code != 0:
            raise subprocess.CalledProcessError(report.exit_code, command)
        output = mask_log.read_text(encoding="utf-8", errors="replace")
    import json

    payload = json.loads(output.strip().splitlines()[-1])
    return MaskRunStats(
        frames=int(payload["frames"]),
        masked_mean_fraction=float(payload["maskedMeanFraction"]),
        excluded_frames=int(payload["excludedFrames"]),
        neural_ms_per_frame=float(payload.get("msPerFrame", 0)),
    )


def apply_masks_to_directory(
    frames_dir: Path,
    masks_dir: Path,
    *,
    settings: MaskSettings,
    projection: str,
    on_progress: Callable[[str], None] | None = None,
    control: RunControl | None = None,
) -> MaskRunStats:
    settings.validate()
    if not settings.mode.active:
        raise ValueError("Auto-mask mode is off.")
    frames_dir = local_path(frames_dir)
    masks_dir = local_path(masks_dir)
    masks_dir.mkdir(parents=True, exist_ok=True)
    try:
        import_module("torch")
    except ImportError:
        if settings.mode.needs_neural:
            normalize_mask_frames(frames_dir, control=control)
            return _delegate_auto_mask_script(
                frames_dir, masks_dir, settings=settings, projection=projection, control=control
            )
    device = _resolve_device(settings)
    paths = normalize_mask_frames(frames_dir, control=control)
    if not paths:
        raise ValueError(f"No frames to mask in {frames_dir}")
    stats: list[MaskFrameStats] = []
    for index, frame in enumerate(paths, 1):
        if control is not None:
            control.check_preparation()
        if on_progress:
            on_progress(f"Masking frame {index}/{len(paths)}: {frame.name}")
        keep, rgba_arr = mask_frame(frame, settings=settings, projection=projection, device=device)
        fraction = 1.0 - (keep == 255).mean()
        excluded = fraction > MAX_FRAME_COVERAGE
        if excluded and on_progress:
            on_progress(
                f"Warning: {frame.name} is {fraction * 100:.0f}% masked; excluding from training."
            )
        Image.fromarray(keep, mode="L").save(masks_dir / f"{frame.stem}.png", compress_level=1)
        if excluded:
            rgba_arr = np.dstack([rgba_arr[..., :3], np.zeros_like(keep)])
        Image.fromarray(rgba_arr, mode="RGBA").save(frame, compress_level=1)
        stats.append(MaskFrameStats(frame, fraction, excluded))
    mean_fraction = sum(item.masked_fraction for item in stats) / len(stats)
    return MaskRunStats(
        frames=len(stats),
        masked_mean_fraction=mean_fraction,
        excluded_frames=sum(item.excluded for item in stats),
        neural_ms_per_frame=None,
    )


def parse_mask_settings(
    *,
    mode: str | None = None,
    nadir_angle: float | None = None,
    mask_model: str | None = None,
    dilation: int | None = None,
) -> MaskSettings:
    settings = MaskSettings(
        mode=MaskMode.parse(mode),
        nadir_degrees=22.0 if nadir_angle is None else float(nadir_angle),
        model="fast" if mask_model is None else mask_model,
        dilation_px=16 if dilation is None else int(dilation),
    )
    settings.validate()
    return settings


def preview_overlay(path: Path, settings: MaskSettings, projection: str, out: Path) -> None:
    """Write a red-overlay preview PNG for UI tuning."""
    rgb, _ = _load_rgb(path)
    if settings.mode.needs_neural:
        # Preview must never trigger the provider's default weight download.
        keep = _local_neural_preview_mask(path, settings, projection)
    else:
        keep, _ = mask_frame(path, settings=settings, projection=projection, device=None)
    overlay = rgb.copy()
    mask = keep < 128
    overlay[mask] = (overlay[mask] * 0.45 + np.array([220, 40, 40]) * 0.55).astype(np.uint8)
    Image.fromarray(overlay).save(out)


def _local_neural_preview_mask(path: Path, settings: MaskSettings, projection: str) -> np.ndarray:
    if find_spec("torch") is None or find_spec("torchvision") is None:
        if vision_python() is None:
            raise RuntimeError(
                "This build does not include Torch and torchvision for AI person-mask preview. "
                "For stitched 360° images, use 360° Filmer (nadir cone) without AI."
            )
        # The delegated pipeline may rewrite its inputs, so use only a private
        # thumbnail copy. Never pass a source path or a hardlink here.
        with tempfile.TemporaryDirectory(prefix="splatvr-mask-ai-") as directory:
            root = Path(directory).resolve()
            frames, output = root / "frames", root / "masks"
            frames.mkdir()
            shutil.copyfile(path, frames / "sample.png")
            try:
                _delegate_auto_mask_script(
                    frames, output, settings=settings, projection=projection, timeout=180
                )
            except subprocess.CalledProcessError as error:
                message = (error.stderr or "").strip().splitlines()
                raise RuntimeError(
                    message[-1] if message else "The local AI model could not make a preview."
                ) from error
            with Image.open(output / "sample.png") as mask_image:
                return np.array(mask_image.convert("L"), dtype=np.uint8)
    torch = import_module("torch")
    device = "cuda" if torch.cuda.is_available() else "cpu"
    keep, _ = mask_frame(path, settings=settings, projection=projection, device=device)
    return keep


def _extract_sample_frame(ffmpeg: Path, video: Path, target: Path) -> None:
    exe = local_path(ffmpeg)
    if not exe.is_file():
        raise FileNotFoundError("The local FFmpeg tool needed for video preview is missing.")
    # Decode just one frame. Scale the thumbnail, not the source or reconstruction input.
    for seek in ("1", "0"):
        command = [
            str(exe),
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-protocol_whitelist",
            "file",
            "-threads",
            "2",
            "-ss",
            seek,
            "-i",
            str(video),
            "-map",
            "0:v:0",
            "-frames:v",
            "1",
            "-vf",
            "scale=w='min(iw,1280)':h=-2",
            "-threads",
            "1",
            "-c:v",
            "png",
            "-f",
            "image2",
            "-update",
            "1",
            str(target),
        ]
        try:
            completed = subprocess.run(  # noqa: S603 - verified local executable, no shell
                command,
                capture_output=True,
                check=False,
                timeout=35,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
            )
        except subprocess.TimeoutExpired as error:
            raise RuntimeError("The video sample did not decode within 35 seconds.") from error
        if completed.returncode == 0 and target.is_file() and target.stat().st_size:
            return
        target.unlink(missing_ok=True)
    raise ValueError(f"No video frame could be decoded from {video.name}.")


def preview_project_mask(
    sources: Sequence[tuple[Path, str]],
    settings: MaskSettings,
    projection: str,
    *,
    ffmpeg: Path | None,
) -> Path:
    """Create one local overlay from a verified clip or photo, without changing project inputs."""
    settings.validate()
    if not settings.mode.active:
        raise ValueError("Choose an auto-mask mode first.")
    if projection != "equirectangular" and settings.mode is MaskMode.FILMER_CONE:
        raise ValueError("The nadir cone is only available for stitched 360° sources.")
    work = Path(tempfile.mkdtemp(prefix="splatvr-mask-preview-")).resolve()
    thumbnail, overlay = work / "sample.png", work / "mask-overlay.png"
    try:
        # Prefer an actual frame from the first clip. For a photo-only project use
        # the middle member of the first verified set.
        for source, _ in sources:
            if source.is_file() and source.suffix.lower() in {".mp4", ".mov"}:
                if ffmpeg is None:
                    raise FileNotFoundError(  # noqa: TRY301 - clean up this preview workspace
                        "Prepare local FFmpeg before previewing a video."
                    )
                _extract_sample_frame(ffmpeg, local_path(source), thumbnail)
                break
        else:
            for source, _ in sources:
                if source.is_dir():
                    images = image_set_members(source)
                    photo = images[len(images) // 2][1] if images else None
                else:
                    photo = source if source.suffix.lower() in {".jpg", ".jpeg", ".png"} else None
                if photo is not None:
                    with Image.open(local_path(photo)) as image:
                        image.draft("RGB", (1280, 720))
                        image.thumbnail((1280, 1280))
                        image.convert("RGB").save(thumbnail)
                    break
            else:
                raise ValueError(  # noqa: TRY301 - clean up this preview workspace
                    "No supported video or still photo is available for mask preview."
                )
        preview_overlay(thumbnail, settings, projection, overlay)
        thumbnail.unlink()
    except Exception:
        shutil.rmtree(work, ignore_errors=True)
        raise
    atexit.register(shutil.rmtree, work, ignore_errors=True)
    return overlay


def extract_video_for_masking(
    cli: Path,
    engines: Path,
    video: Path,
    extract_root: Path,
    *,
    quality: str,
    sampling_fps: float,
    env: dict[str, str],
    log: Path,
    control: RunControl | None = None,
) -> Path:
    """Extract frames with the bundled OOOSplat CLI into ``extract_root/frames``."""
    frames = extract_root / "frames"
    frames.mkdir(parents=True, exist_ok=True)
    command = [
        str(local_path(cli)),
        "--engine-dir",
        str(engines),
        "extract",
        str(video),
        str(frames),
        "--quality",
        native_quality(quality),
        "--frame-sampling-fps",
        str(sampling_fps),
    ]
    if control is not None:
        report = run_supervised(
            command,
            cwd=extract_root,
            env=env,
            log=log,
            control=control,
            checkpoint_pause=False,
        )
        if report.exit_code != 0:
            raise subprocess.CalledProcessError(report.exit_code, command)
        return frames
    with log.open("a", encoding="utf-8") as stream:
        # The adapter supplies the verified local OOOSplat binary, never shell text.
        subprocess.run(  # noqa: S603
            command,
            cwd=extract_root,
            env=env,
            check=True,
            stdout=stream,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
        )
    return frames


def prepare_sources_for_masking(
    staged: Sequence[str],
    specs: Sequence[ClipSpec],
    *,
    work: Path,
    cli: Path,
    engines: Path,
    settings: MaskSettings,
    projection: str,
    quality: str,
    fps: float,
    budget_plan: FrameBudgetPlan | None,
    env: dict[str, str],
    log: Path,
    on_progress: Callable[[str], None] | None = None,
    control: RunControl | None = None,
) -> list[str]:
    """Extract videos when needed, apply masks, and return paths ready for ``generate``."""
    if not settings.mode.active:
        return list(staged)
    alloc_by_index = {item.index: item for item in getattr(budget_plan, "allocations", []) or []}
    updated: list[str] = []
    prep = work / "mask-prep"
    prep.mkdir(parents=True, exist_ok=True)
    for idx, path_str in enumerate(staged):
        if control is not None:
            control.check_preparation()
        path = Path(path_str)
        if path.is_dir():
            masks = path.parent / f"{path.name}-colmap-masks"
            apply_masks_to_directory(
                path,
                masks,
                settings=settings,
                projection=projection,
                on_progress=on_progress,
                control=control,
            )
            updated.append(str(path))
            continue
        sample_fps = fps
        if idx in alloc_by_index:
            sample_fps = alloc_by_index[idx].target_fps
        root = prep / f"{idx:04d}"
        if on_progress is not None:
            on_progress(f"Extracting frames for masking: {path.name}")
        frames = extract_video_for_masking(
            cli,
            engines,
            path,
            root,
            quality=quality,
            sampling_fps=sample_fps,
            env=env,
            log=log,
            control=control,
        )
        masks = root / "masks"
        masks.mkdir(exist_ok=True)
        apply_masks_to_directory(
            frames,
            masks,
            settings=settings,
            projection=projection,
            on_progress=on_progress,
            control=control,
        )
        updated.append(str(frames))
    return updated
