"""Proportional cross-clip frame budgeting for multi-input reconstructions.

When N videos (and optionally photo sets) of the same scene are combined into a
single 3D map, allocating a fixed per-clip FPS would explode the total frame count
linearly with N (e.g. 20 clips x 3 FPS x 30s = 1,800 frames). This module divides
the quality tier's total frame budget proportionally across video clips by duration
while guaranteeing a registration floor per clip, and emits OOOSplat's
``--input-manifest`` JSON with exact per-clip ``frameRemovalFps`` values.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

QUALITY_TOTAL_FRAME_BUDGET: dict[str, int] = {
    "fast": 180,
    "balanced": 320,
    "high": 480,
    "ultra": 900,
}

MIN_CLIP_FRAMES = 6
HARD_MIN_CLIP_FRAMES = 4
MIN_TARGET_FPS = 0.1
# Preview28 inspects sub-1 FPS collections but rejects them during generation.
OOOSPLAT_ERP_MIN_TARGET_FPS = 1.0
MAX_TARGET_FPS = 30.0
# Keep a tiny safety margin above OOOSplat's 0.1 FPS floor against float rounding.
_FPS_SAFETY_EPS = 1e-4

ImageOrder = Literal["auto", "sequential", "exhaustive"]
EXHAUSTIVE_PHOTO_LIMIT = 300
SMALL_PHOTO_SET = 30


@dataclass(frozen=True)
class ClipSpec:
    """Probed video clip metadata used to compute proportional frame budgets."""

    index: int
    name: str
    duration_s: float
    fps: float
    width: int = 0
    height: int = 0
    rotation: int = 0


@dataclass(frozen=True)
class ClipAllocation:
    """Budgeted frame count and sampling rate for one video clip."""

    index: int
    name: str
    duration_s: float
    source_fps: float
    target_frames: int
    target_fps: float
    frame_removal_fps: float


@dataclass(frozen=True)
class FrameBudgetPlan:
    """Proportional cross-clip frame allocation for a multi-source project."""

    quality: str
    total_budget: int
    video_budget: int
    photo_frames: int
    allocations: tuple[ClipAllocation, ...]

    @property
    def total_video_frames(self) -> int:
        return sum(item.target_frames for item in self.allocations)

    @property
    def total_frames(self) -> int:
        return self.total_video_frames + self.photo_frames

    def allocation_for(self, index: int) -> ClipAllocation:
        for item in self.allocations:
            if item.index == index:
                return item
        raise KeyError(f"No frame allocation for clip index {index}")

    def summary(self) -> str:
        return format_budget_summary(self)


def quality_frame_budget(quality: str) -> int:
    if quality not in QUALITY_TOTAL_FRAME_BUDGET:
        raise ValueError(f"Unknown quality preset for frame budget: {quality!r}")
    return QUALITY_TOTAL_FRAME_BUDGET[quality]


def _clamp_clip_duration(duration_s: float) -> float:
    if not math.isfinite(duration_s) or duration_s <= 0.0:
        return 10.0
    return duration_s


def _clamp_source_fps(fps: float) -> float:
    if not math.isfinite(fps) or fps <= 0.0:
        return 30.0
    return fps


def parse_frame_rate(value: object, default: float = 30.0) -> float:
    """Parse an FFprobe frame-rate string (e.g. ``'30000/1001'``) or number into FPS."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        rate = float(value)
        return rate if math.isfinite(rate) and rate > 0.0 else default
    if isinstance(value, str):
        text = value.strip()
        if "/" in text:
            num_s, _, den_s = text.partition("/")
            try:
                num, den = float(num_s), float(den_s)
                if den > 0.0 and math.isfinite(num / den) and num / den > 0.0:
                    return num / den
            except ValueError:
                return default
        else:
            try:
                rate = float(text)
                if math.isfinite(rate) and rate > 0.0:
                    return rate
            except ValueError:
                return default
    return default


def allocate_frame_budget(
    clips: Sequence[ClipSpec],
    *,
    quality: str = "balanced",
    max_total_frames: int | None = None,
    min_frames_per_clip: int = MIN_CLIP_FRAMES,
    existing_photo_frames: int = 0,
    minimum_target_fps: float = MIN_TARGET_FPS,
) -> FrameBudgetPlan:
    """Allocate a total frame budget proportionally across video clips by duration.

    Each clip receives at least ``effective_floor`` frames (up to its natural frame
    count) so short clips still register cleanly, and any remaining budget is
    water-filled proportionally to clip duration without exceeding each clip's
    native frame count or ``MAX_TARGET_FPS``.
    """
    if (
        not math.isfinite(minimum_target_fps)
        or not MIN_TARGET_FPS <= minimum_target_fps <= MAX_TARGET_FPS
    ):
        raise ValueError("Invalid minimum target frame rate.")
    if max_total_frames is not None:
        if max_total_frames < 2:
            raise ValueError("Total frame budget must be at least 2 frames.")
        total_budget = max_total_frames
    else:
        total_budget = quality_frame_budget(quality)
    photo_frames = max(0, existing_photo_frames)
    if not clips:
        return FrameBudgetPlan(
            quality=quality,
            total_budget=total_budget,
            video_budget=max(0, total_budget - photo_frames),
            photo_frames=photo_frames,
            allocations=(),
        )

    n = len(clips)
    durations = [_clamp_clip_duration(clip.duration_s) for clip in clips]
    source_fps_list = [_clamp_source_fps(clip.fps) for clip in clips]
    max_selectable = [
        max(1, round(dur * min(src_fps, MAX_TARGET_FPS)))
        for dur, src_fps in zip(durations, source_fps_list, strict=True)
    ]

    min_per_clip = max(HARD_MIN_CLIP_FRAMES, min_frames_per_clip)
    # Guarantee enough room for at least HARD_MIN_CLIP_FRAMES per video clip even
    # when paired with a large photo set.
    video_budget = max(n * HARD_MIN_CLIP_FRAMES, total_budget - photo_frames)
    effective_floor = (
        min_per_clip
        if n * min_per_clip <= video_budget
        else max(HARD_MIN_CLIP_FRAMES, video_budget // n)
    )

    frames = [min(cap, effective_floor) for cap in max_selectable]
    remaining = max(0, video_budget - sum(frames))

    # Water-filling distribution by clip duration among clips not yet at their cap.
    active = [idx for idx in range(n) if frames[idx] < max_selectable[idx]]
    while remaining > 0 and active:
        total_weight = sum(durations[idx] for idx in active)
        if total_weight <= 0.0:
            break
        exact_adds = {idx: remaining * (durations[idx] / total_weight) for idx in active}
        capped_any = False
        next_active: list[int] = []
        for idx in active:
            headroom = max_selectable[idx] - frames[idx]
            if exact_adds[idx] >= headroom:
                frames[idx] = max_selectable[idx]
                remaining -= headroom
                capped_any = True
            else:
                next_active.append(idx)
        if capped_any:
            active = next_active
            continue

        # Nobody hit a cap: distribute integer parts + largest remainders.
        floored = {idx: math.floor(exact_adds[idx]) for idx in active}
        for idx, add in floored.items():
            frames[idx] += add
            remaining -= add
        order = sorted(
            active,
            key=lambda idx: (-(exact_adds[idx] - floored[idx]), -durations[idx], idx),
        )
        for idx in order[:remaining]:
            if frames[idx] < max_selectable[idx]:
                frames[idx] += 1
                remaining -= 1
        break

    allocations: list[ClipAllocation] = []
    for clip, dur, src_fps, count in zip(clips, durations, source_fps_list, frames, strict=True):
        min_fps = min(minimum_target_fps, src_fps)
        raw_target = count / dur
        safe_floor = min(src_fps, min_fps + _FPS_SAFETY_EPS) if src_fps > min_fps else src_fps
        target_fps = max(safe_floor, min(src_fps, raw_target))
        removal = max(0.0, src_fps - target_fps)
        # Round removal down to 6 decimal places so target_fps = src_fps - removal never
        # dips below OOOSplat's minimum due to decimal rounding.
        removal = math.floor(removal * 1_000_000) / 1_000_000
        effective_target = max(min_fps, src_fps - removal)
        # Report the effective native floor, including unavoidable budget overage.
        reported_frames = (
            max(count, 1, round(dur * effective_target))
            if minimum_target_fps > MIN_TARGET_FPS
            else count
        )
        allocations.append(
            ClipAllocation(
                index=clip.index,
                name=clip.name,
                duration_s=dur,
                source_fps=src_fps,
                target_frames=reported_frames,
                target_fps=round(effective_target, 4),
                frame_removal_fps=removal,
            )
        )

    return FrameBudgetPlan(
        quality=quality,
        total_budget=total_budget,
        video_budget=video_budget,
        photo_frames=photo_frames,
        allocations=tuple(allocations),
    )


def format_budget_summary(plan: FrameBudgetPlan) -> str:
    """Human-readable one-line summary for the desktop UI and CLI logs."""
    video_count = len(plan.allocations)
    if video_count == 0:
        return f"Photo-only budget: {plan.photo_frames} photos"
    fps_values = [item.target_fps for item in plan.allocations]
    lo, hi = min(fps_values), max(fps_values)
    fps_range = f"{lo:.2f} FPS" if abs(hi - lo) < 0.01 else f"{lo:.2f}-{hi:.2f} FPS"
    parts = [
        f"Auto frame budget ({plan.quality}): ~{plan.total_video_frames} video frames across"
        f" {video_count} clip{'s' if video_count != 1 else ''} ({fps_range})"
    ]
    if plan.photo_frames:
        parts.append(f"+ {plan.photo_frames} photo{'s' if plan.photo_frames != 1 else ''}")
    if plan.total_frames > plan.total_budget:
        parts.append(f"(exceeds {plan.total_budget}-frame target to respect minimums)")
    return " ".join(parts)


def build_ooosplat_input_manifest(
    staged_sources: Sequence[Path],
    plan: FrameBudgetPlan,
    *,
    projection: str = "perspective",
    image_order: ImageOrder = "auto",
) -> dict[str, object]:
    """Build an OOOSplat ``--input-manifest`` JSON document with per-clip budgets.

    Each video source receives its proportional ``frameRemovalFps`` while image
    folder sources receive the resolved ``imageMatchingStrategy`` and small-set
    confirmations without ``frameRemovalFps`` (which OOOSplat rejects on non-videos).
    """
    alloc_by_index = {item.index: item for item in plan.allocations}
    photo_counts = {
        idx: sum(1 for item in path.iterdir() if item.is_file())
        for idx, path in enumerate(staged_sources)
        if path.is_dir()
    }
    total_photos = sum(photo_counts.values())
    resolved_order: str
    if image_order == "auto":
        resolved_order = "exhaustive" if total_photos <= EXHAUSTIVE_PHOTO_LIMIT else "sequential"
    else:
        resolved_order = image_order

    items: list[dict[str, object]] = []
    for idx, path in enumerate(staged_sources):
        item_id = f"src-{idx + 1:04d}"
        if path.is_dir():
            count = photo_counts.get(idx, 0)
            items.append(
                {
                    "id": item_id,
                    "source": {"kind": "imageFolder", "path": str(path)},
                    "projection": projection,
                    "imageMatchingStrategy": resolved_order,
                    "confirmedSmallImages": count < SMALL_PHOTO_SET,
                    "confirmedImageOrder": True,
                }
            )
        else:
            alloc = alloc_by_index.get(idx)
            entry: dict[str, object] = {
                "id": item_id,
                "source": {"kind": "video", "path": str(path)},
                "projection": projection,
                "imageMatchingStrategy": "sequential",
                "confirmedSmallImages": False,
                "confirmedImageOrder": False,
            }
            if alloc is not None:
                entry["frameRemovalFps"] = alloc.frame_removal_fps
            items.append(entry)

    return {"mode": "materials", "items": items}
