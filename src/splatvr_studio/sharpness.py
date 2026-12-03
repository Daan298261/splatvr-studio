"""Burst sharpness-aware frame picking (Wave 6A).

Scores candidate frames with Tenengrad + Laplacian variance on center-weighted luma
and keeps the sharpest frame in each micro-burst around a target timestamp.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

from .local_files import local_path


@dataclass(frozen=True)
class BurstPickSettings:
    radius: int = 3
    center_weight: float = 0.55


def _load_luma(path: Path) -> np.ndarray:
    with Image.open(local_path(path)) as im:
        rgb = np.asarray(im.convert("RGB"), dtype=np.float32)
    return 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]


def sharpness_score(path: Path, *, center_weight: float) -> float:
    y = _load_luma(path)
    gy, gx = np.gradient(y)
    tenengrad = float(np.sum(gx * gx + gy * gy))
    lap = (
        -4 * y[1:-1, 1:-1]
        + y[:-2, 1:-1]
        + y[2:, 1:-1]
        + y[1:-1, :-2]
        + y[1:-1, 2:]
    )
    lap_var = float(np.var(lap))
    h, w = y.shape
    yy, xx = np.mgrid[0:h, 0:w]
    cy, cx = (h - 1) / 2.0, (w - 1) / 2.0
    dist = np.hypot(yy - cy, xx - cx) / max(np.hypot(cy, cx), 1.0)
    weight = 1.0 - (1.0 - center_weight) * dist
    weighted = float(np.mean(y * weight))
    return tenengrad + lap_var + 0.25 * weighted


def pick_sharpest_burst(
    candidate_paths: Sequence[Path],
    *,
    settings: BurstPickSettings | None = None,
) -> Path:
    """Return the sharpest path from a micro-burst (same target window)."""
    if not candidate_paths:
        raise ValueError("candidate_paths must not be empty")
    settings = settings or BurstPickSettings()
    return max(
        candidate_paths,
        key=lambda p: sharpness_score(p, center_weight=settings.center_weight),
    )


def group_burst_windows(indices: Sequence[int], radius: int) -> list[list[int]]:
    """Group sorted frame indices into burst windows around each anchor."""
    if radius < 0:
        raise ValueError("radius must be >= 0")
    if not indices:
        return []
    unique = sorted(set(indices))
    windows: list[list[int]] = []
    consumed: set[int] = set()
    for anchor in unique:
        if anchor in consumed:
            continue
        lo, hi = anchor - radius, anchor + radius
        window = [value for value in unique if lo <= value <= hi and value not in consumed]
        if not window:
            continue
        windows.append(window)
        consumed.update(window)
    return windows


def mode_from_quality(quality: str) -> str:
    """Detail-sharpness CLI/env mode for the native stack."""
    if quality == "ultra":
        return "ultra"
    return "off"


def native_quality(quality: str) -> str:
    """OOOSplat ``--quality`` value (Ultra maps to High + detail flags)."""
    return "high" if quality == "ultra" else quality


def append_detail_cli(command: list[str], quality: str) -> None:
    detail = mode_from_quality(quality)
    if detail == "ultra":
        command.extend(["--detail-sharpness", detail])


def select_best_n(scores: Sequence[float], count: int, *, min_buffer: int = 1) -> list[int]:
    """Distributed sharp subset.

    The spacing rule follows Sharp Frames by Reflct (MIT). A minimum number of
    frames stay between picks, and each timeline segment prefers the sharper frame.
    """
    frame_count = len(scores)
    if frame_count == 0 or count <= 0:
        return []
    distance = max(0, min_buffer) + 1
    quota = min(count, ((frame_count - 1) // distance) + 1)
    low, high = min(scores), max(scores)
    span = high - low
    normal = [1.0 if span == 0 else (score - low) / span for score in scores]
    selected: list[int] = []
    previous: int | None = None
    for slot in range(quota):
        segment_start = (slot * frame_count) // quota
        segment_end = ((slot + 1) * frame_count) // quota - 1
        segment_end = min(frame_count - 1, max(segment_start, segment_end))
        remaining = quota - slot - 1
        feasible_start = 0 if previous is None else previous + distance
        feasible_end = frame_count - 1 - remaining * distance
        start = max(segment_start, feasible_start)
        end = min(segment_end, feasible_end)
        if start > end:
            start, end = feasible_start, feasible_end
        ideal = (segment_start + segment_end) / 2
        scale = max(1.0, (segment_end - segment_start + 1) / 2)
        best = start
        best_key: tuple[float, float, int] | None = None
        for position in range(start, end + 1):
            distribution = max(0.0, 1.0 - abs(position - ideal) / scale)
            key = (normal[position] * 0.7 + distribution * 0.3, scores[position], -position)
            if best_key is None or key > best_key:
                best_key = key
                best = position
        selected.append(best)
        previous = best
    return selected


def _even_sample(paths: Sequence[Path], count: int) -> list[Path]:
    ordered = list(paths)
    if count >= len(ordered):
        return ordered
    if count <= 1:
        return ordered[:count]
    stride = (len(ordered) - 1) / (count - 1)
    return [ordered[round(index * stride)] for index in range(count)]


def keep_sharpest(paths: Sequence[Path], count: int) -> list[Path]:
    """Keep ``count`` frames, preferring sharp ones that stay spread across the clip.

    Unreadable files fall back to an even sample so a placeholder frame list still stages.
    """
    ordered = list(paths)
    if count >= len(ordered):
        return ordered
    scores: list[float] = []
    for path in ordered:
        try:
            scores.append(sharpness_score(path, center_weight=0.55))
        except (OSError, ValueError):
            return _even_sample(ordered, count)
    return [ordered[index] for index in select_best_n(scores, count)]
