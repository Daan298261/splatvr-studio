"""Burst sharpness-aware frame picking (Wave 6A).

Scores only a standardised analysis thumbnail, then selects original frames
near uniformly spaced clip anchors. Training pixels are not filtered.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

from .local_files import local_path


@dataclass(frozen=True)
class BurstPickSettings:
    radius: int = 3
    center_weight: float = 0.55


SCORE_LONG_EDGE = 256
SCORE_MIN_IMPROVEMENT = 1.0


def _load_luma(path: Path) -> np.ndarray:
    with Image.open(local_path(path)) as image:
        scale = SCORE_LONG_EDGE / max(image.size)
        size = tuple(max(1, round(length * scale)) for length in image.size)
        thumb = image.convert("L").resize((size[0], size[1]), Image.Resampling.BOX)
        # Work only on this bounded luma copy; filtering reduces single-pixel noise.
        return np.asarray(thumb.filter(ImageFilter.GaussianBlur(radius=1.1)), dtype=np.float32)


def sharpness_score(path: Path, *, center_weight: float) -> float:
    """Rank nearby views by edge detail, not image size, brightness or fine-grain noise."""
    if not 0.0 <= center_weight <= 1.0:
        raise ValueError("center_weight must be between zero and one")
    y = _load_luma(path)
    h, w = y.shape
    if min(h, w) < 3:
        return 0.0
    gy, gx = np.gradient(y)
    # Downweight fine noise and cap very strong edges so a single contrast boundary
    # (glare or a letterbox) does not dominate structure distributed over the frame.
    edge = np.clip(np.hypot(gx, gy) - 1.5, 0.0, 40.0)
    yy, xx = np.ogrid[:h, :w]
    dist = np.hypot((yy - (h - 1) / 2) / h, (xx - (w - 1) / 2) / w)
    weight = 1.0 - (1.0 - center_weight) * np.minimum(1.0, dist * 1.414214)
    return float(np.sum(edge * weight) / np.sum(weight))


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


def bounded_clip_indices(scores: Sequence[float], count: int) -> list[int]:
    """Keep clip endpoints and move interior anchors by at most quarter cadence.

    This preserves each clip's requested count and bounds gaps between retained
    frames to roughly 0.5-1.5 times the nominal cadence, allowing an extra candidate for rounding.
    A small score improvement cannot move an anchor in a low-texture interval.
    """
    frame_count = len(scores)
    if count <= 0 or frame_count == 0:
        return []
    if count >= frame_count:
        return list(range(frame_count))
    if count == 1:
        return select_best_n(scores, count)
    stride = (frame_count - 1) / (count - 1)
    radius = int(stride / 4 + 0.5) if stride >= 2 else 0
    selected = [0]
    for slot in range(1, count - 1):
        anchor = round(slot * stride)
        start = max(selected[-1] + 1, anchor - radius)
        end = min(round((slot + 1) * stride) - 1, anchor + radius)
        best = max(
            range(start, end + 1),
            key=lambda index: (scores[index], -abs(index - anchor), -index),
        )
        selected.append(best if scores[best] >= scores[anchor] + SCORE_MIN_IMPROVEMENT else anchor)
    return [*selected, frame_count - 1]


def keep_sharpest(paths: Sequence[Path], count: int) -> list[Path]:
    """Keep original frames near cadence anchors; unreadable scores use even spacing."""
    ordered = list(paths)
    if count <= 0:
        return []
    if count >= len(ordered):
        return ordered
    scores: list[float] = []
    for path in ordered:
        try:
            scores.append(sharpness_score(path, center_weight=0.55))
        except (OSError, ValueError):
            return _even_sample(ordered, count)
    return [ordered[index] for index in bounded_clip_indices(scores, count)]
