"""Pure preflight budgeting: source metadata, allocation limits, and capture ordering."""

from __future__ import annotations

from pathlib import Path

import pytest

from splatvr_studio.frame_budget import (
    EXHAUSTIVE_PHOTO_LIMIT,
    ClipSpec,
    allocate_frame_budget,
    build_ooosplat_input_manifest,
    parse_frame_rate,
    quality_frame_budget,
)

from .test_sources import png


@pytest.mark.parametrize(
    ("rate", "expected"),
    [
        (" 30000/1001 ", 30000 / 1001),
        ("23.976", 23.976),
        (120, 120.0),
        (7.5, 7.5),
        ("1/0", 25.0),
        ("nan/1", 25.0),
        ("abc/25", 25.0),
        ("-1.0", 25.0),
        ("not-a-rate", 25.0),
        (float("inf"), 25.0),
        (False, 25.0),
        (None, 25.0),
    ],
)
def test_frame_rate_parses_real_probe_formats_and_falls_back(rate: object, expected: float) -> None:
    assert parse_frame_rate(rate, default=25.0) == pytest.approx(expected)


def test_photo_only_budget_and_missing_clip_are_distinct() -> None:
    plan = allocate_frame_budget([], quality="fast", existing_photo_frames=240)
    assert plan.total_budget == 180
    assert plan.video_budget == 0
    assert plan.total_frames == 240
    assert plan.summary() == "Photo-only budget: 240 photos"
    with pytest.raises(KeyError, match="clip index 0"):
        plan.allocation_for(0)
    with pytest.raises(ValueError, match="Unknown quality preset"):
        quality_frame_budget("cinematic")


def test_a_capped_clip_does_not_steal_remaining_frames_from_other_sources() -> None:
    clipped = ClipSpec(2, "capped.mp4", 5.0, 2.0)
    longer = ClipSpec(6, "longer.mp4", 10.0, 30.0)
    plan = allocate_frame_budget([clipped, longer], max_total_frames=60)
    assert plan.allocation_for(2).target_frames == 10
    assert plan.allocation_for(2).frame_removal_fps == 0.0
    assert plan.allocation_for(6).target_frames == 50
    assert plan.allocation_for(6).target_fps == 5.0
    assert plan.total_frames == 60
    assert "2.00-5.00 FPS" in plan.summary()


def test_unknown_metadata_and_low_native_fps_have_distinct_treatment() -> None:
    unknown = ClipSpec(1, "unknown.mp4", float("nan"), 0.0)
    slow = ClipSpec(4, "timelapse.mp4", 120.0, 0.05)
    plan = allocate_frame_budget([unknown, slow], max_total_frames=9, existing_photo_frames=-1)
    fallback, source_limited = plan.allocations
    assert (fallback.duration_s, fallback.source_fps) == (10.0, 30.0)
    assert source_limited.source_fps == source_limited.target_fps == 0.05
    assert source_limited.frame_removal_fps == 0.0
    assert plan.photo_frames == 0
    assert plan.total_video_frames == 9


def test_single_clip_and_photo_user_facing_summary_use_singular_terms() -> None:
    plan = allocate_frame_budget(
        [ClipSpec(0, "walk.mp4", 10.0, 30.0)], max_total_frames=21, existing_photo_frames=1
    )
    assert (
        plan.summary()
        == "Auto frame budget (balanced): ~20 video frames across 1 clip (2.00 FPS) + 1 photo"
    )


def test_photo_matching_switches_above_threshold_but_can_be_explicit(
    tmp_path: Path,
) -> None:
    photos = tmp_path / "capture"
    for index in range(EXHAUSTIVE_PHOTO_LIMIT):
        png(photos / f"{index:04}.png", width=2, height=2, seed=index)
    plan = allocate_frame_budget([], existing_photo_frames=EXHAUSTIVE_PHOTO_LIMIT)
    result = build_ooosplat_input_manifest([photos], plan)
    items = result["items"]
    assert isinstance(items, list) and len(items) == 1
    assert items[0]["imageMatchingStrategy"] == "exhaustive"
    assert items[0]["confirmedSmallImages"] is False
    png(photos / "extra.png", width=2, height=2, seed=3)
    plan = allocate_frame_budget([], existing_photo_frames=EXHAUSTIVE_PHOTO_LIMIT + 1)
    auto = build_ooosplat_input_manifest([photos], plan)["items"]
    assert isinstance(auto, list) and auto[0]["imageMatchingStrategy"] == "sequential"
    chosen = build_ooosplat_input_manifest([photos], plan, image_order="exhaustive")["items"]
    assert isinstance(chosen, list) and chosen[0]["imageMatchingStrategy"] == "exhaustive"
    assert chosen[0]["confirmedImageOrder"] is True
