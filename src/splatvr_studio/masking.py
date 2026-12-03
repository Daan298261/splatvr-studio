"""Optional local auto-masking for 360° filmmakers and moving pedestrians (Wave 5, ADR 0013)."""

from __future__ import annotations

import math
import os
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import numpy as np
from PIL import Image

from splatvr_studio.frame_budget import ClipSpec, FrameBudgetPlan
from splatvr_studio.lingbot import Installation, home
from splatvr_studio.lingbot import status as lingbot_status
from splatvr_studio.local_files import local_path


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
    python = Installation(home()).python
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


def _dilate_mask(mask: np.ndarray, radius: int) -> np.ndarray:
    if radius <= 0:
        return mask
    try:
        import torch
        import torch.nn.functional as F

        tensor = torch.from_numpy(mask).float().unsqueeze(0).unsqueeze(0)
        if torch.cuda.is_available():
            tensor = tensor.cuda()
        kernel = 2 * radius + 1
        dilated = F.max_pool2d(tensor, kernel_size=kernel, stride=1, padding=radius)
        return (dilated.squeeze().cpu().numpy() >= 128).astype(np.uint8) * 255
    except ImportError:
        try:
            from scipy import ndimage

            structure = np.ones((2 * radius + 1, 2 * radius + 1), dtype=bool)
            return ndimage.grey_dilation(mask, footprint=structure).astype(np.uint8)
        except ImportError:
            height, width = mask.shape
            out = mask.copy()
            for y in range(height):
                y0 = max(0, y - radius)
                y1 = min(height, y + radius + 1)
                for x in range(width):
                    x0 = max(0, x - radius)
                    x1 = min(width, x + radius + 1)
                    out[y, x] = mask[y0:y1, x0:x1].max()
            return out.astype(np.uint8)


def _load_rgb(path: Path) -> tuple[np.ndarray, bool]:
    with Image.open(path) as image:
        rgba = image.mode == "RGBA"
        rgb = np.asarray(image.convert("RGB"))
    return rgb, rgba


def _segment_people(
    rgb: np.ndarray, settings: MaskSettings, device: str
) -> np.ndarray:  # pragma: no cover
    import torch
    import torchvision.transforms as T
    from torchvision.models.segmentation import (
        DeepLabV3_MobileNet_V3_Large_Weights,
        deeplabv3_mobilenet_v3_large,
        maskrcnn_resnet50_fpn_v2,
    )

    if settings.model == "accurate":
        weights = None
        model = maskrcnn_resnet50_fpn_v2(weights=weights)
        model.eval().to(device)
        transform = T.Compose([T.ToTensor()])
        tensor = transform(rgb).to(device)
        with torch.inference_mode(), torch.autocast(device_type="cuda", enabled=device == "cuda"):
            outputs = model([tensor])[0]
        if outputs["labels"].numel() == 0:
            return np.zeros(rgb.shape[:2], dtype=np.uint8)
        keep = (outputs["labels"] == 1) | (outputs["labels"] == PERSON_CLASS)
        masks = outputs["masks"][keep, 0] > 0.5
        if masks.numel() == 0:
            return np.zeros(rgb.shape[:2], dtype=np.uint8)
        combined = torch.any(masks, dim=0).float()
        person = (combined.cpu().numpy() * 255).astype(np.uint8)
    else:
        weights = DeepLabV3_MobileNet_V3_Large_Weights.DEFAULT
        model = deeplabv3_mobilenet_v3_large(weights=weights)
        model.eval().to(device)
        transform = weights.transforms()
        tensor = transform(Image.fromarray(rgb)).unsqueeze(0).to(device)
        with torch.inference_mode(), torch.autocast(device_type="cuda", enabled=device == "cuda"):
            logits = model(tensor)["out"]
        labels = logits.argmax(1).squeeze(0)
        person = (labels == PERSON_CLASS).cpu().numpy().astype(np.uint8) * 255
    return person


def _erp_people_mask(  # pragma: no cover
    rgb: np.ndarray, settings: MaskSettings, device: str, nadir_keep: np.ndarray | None
) -> np.ndarray:
    import torch
    import torch.nn.functional as F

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

    def face_grid(yaw: float, pitch: float) -> torch.Tensor:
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


def _resolve_device(settings: MaskSettings) -> str | None:  # pragma: no cover
    if not settings.mode.needs_neural:
        return None
    try:
        import torch

        return "cuda" if torch.cuda.is_available() else "cpu"
    except ImportError:
        vision = vision_python()
        if vision is None:
            raise RuntimeError(
                "Install LingBot-Map before AI person masking, or choose filmer-cone-only mode."
            ) from None
        probe = subprocess.run(  # noqa: S603 - trusted local vision python with fixed -c probe
            [
                str(vision),
                "-c",
                "import torch; print('cuda' if torch.cuda.is_available() else 'cpu')",
            ],
            capture_output=True,
            text=True,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        return probe.stdout.strip() or "cpu"


def _delegate_auto_mask_script(  # pragma: no cover
    frames_dir: Path,
    masks_dir: Path,
    *,
    settings: MaskSettings,
    projection: str,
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
    completed = subprocess.run(  # noqa: S603 - trusted studio mask script with bounded argv
        command,
        check=True,
        capture_output=True,
        text=True,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    import json

    payload = json.loads(completed.stdout.strip().splitlines()[-1])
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
) -> MaskRunStats:
    settings.validate()
    if not settings.mode.active:
        raise ValueError("Auto-mask mode is off.")
    frames_dir = local_path(frames_dir)
    masks_dir = local_path(masks_dir)
    masks_dir.mkdir(parents=True, exist_ok=True)
    try:
        import torch  # noqa: F401
    except ImportError:
        if settings.mode.needs_neural:
            return _delegate_auto_mask_script(
                frames_dir, masks_dir, settings=settings, projection=projection
            )
    device = _resolve_device(settings)
    paths = _frame_paths(frames_dir)
    if not paths:
        raise ValueError(f"No frames to mask in {frames_dir}")
    stats: list[MaskFrameStats] = []
    for index, frame in enumerate(paths, 1):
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
    keep, _ = mask_frame(
        path,
        settings=settings,
        projection=projection,
        device=None if not settings.mode.needs_neural else "cuda",
    )
    rgb, _ = _load_rgb(path)
    overlay = rgb.copy()
    mask = keep < 128
    overlay[mask] = (overlay[mask] * 0.45 + np.array([220, 40, 40]) * 0.55).astype(np.uint8)
    Image.fromarray(overlay).save(out)


def extract_video_for_masking(  # pragma: no cover
    cli: Path,
    engines: Path,
    video: Path,
    extract_root: Path,
    *,
    quality: str,
    sampling_fps: float,
    env: dict[str, str],
    log: Path,
) -> Path:
    """Extract frames with the bundled OOOSplat CLI into ``extract_root/frames``."""
    frames = extract_root / "frames"
    frames.mkdir(parents=True, exist_ok=True)
    command = [
        str(cli),
        "--engine-dir",
        str(engines),
        "extract",
        str(video),
        str(frames),
        "--quality",
        quality,
        "--frame-sampling-fps",
        str(sampling_fps),
    ]
    with log.open("a", encoding="utf-8") as stream:
        subprocess.run(  # noqa: S603 - trusted ffmpeg/extract script with bounded argv
            command,
            cwd=extract_root,
            env=env,
            check=True,
            stdout=stream,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    return frames


def prepare_sources_for_masking(  # pragma: no cover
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
    budget_plan: FrameBudgetPlan,
    env: dict[str, str],
    log: Path,
    on_progress: Callable[[str], None] | None = None,
) -> list[str]:
    """Extract videos when needed, apply masks, and return paths ready for ``generate``."""
    if not settings.mode.active:
        return list(staged)
    alloc_by_index = {item.index: item for item in getattr(budget_plan, "allocations", []) or []}
    updated: list[str] = []
    prep = work / "mask-prep"
    prep.mkdir(parents=True, exist_ok=True)
    for idx, path_str in enumerate(staged):
        path = Path(path_str)
        if path.is_dir():
            masks = path.parent / f"{path.name}-colmap-masks"
            apply_masks_to_directory(
                path,
                masks,
                settings=settings,
                projection=projection,
                on_progress=on_progress,
            )
            updated.append(str(path))
            continue
        sample_fps = fps
        if idx in alloc_by_index:
            sample_fps = alloc_by_index[idx].frame_removal_fps
        root = prep / f"{idx:04d}"
        frames = extract_video_for_masking(
            cli,
            engines,
            path,
            root,
            quality=quality,
            sampling_fps=sample_fps,
            env=env,
            log=log,
        )
        masks = root / "masks"
        masks.mkdir(exist_ok=True)
        apply_masks_to_directory(
            frames,
            masks,
            settings=settings,
            projection=projection,
            on_progress=on_progress,
        )
        updated.append(str(frames))
    return updated
