import math
from pathlib import Path

import pytest

from splatvr_studio.frame_budget import (
    ClipSpec,
    allocate_frame_budget,
    build_ooosplat_input_manifest,
    parse_frame_rate,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (25, 25),
        (29.97, 29.97),
        (" 30000/1001 ", 30000 / 1001),
        (" 59.94 ", 59.94),
        (True, 12),
        (False, 12),
        (0, 12),
        (math.inf, 12),
        ("2/0", 12),
        ("-2/1", 12),
        ("x/4", 12),
        ("NaN", 12),
        ("not a rate", 12),
        (None, 12),
        ("Infinity/2", 12),
    ],
)
def test_invalid_probe_rates_use_the_exact_configured_fallback(
    raw: object, expected: float
) -> None:
    assert parse_frame_rate(raw, default=12) == pytest.approx(expected)


def test_photo_only_and_unprobeable_clips_have_deterministic_budgets() -> None:
    photos = allocate_frame_budget([], existing_photo_frames=9, max_total_frames=8)
    assert photos.total_frames == 9
    assert photos.video_budget == 0
    assert photos.summary() == "Photo-only budget: 9 photos"
    with pytest.raises(KeyError, match="clip index 0"):
        photos.allocation_for(0)
    with pytest.raises(ValueError, match="Unknown quality"):
        allocate_frame_budget([], quality="unknown")

    mixed = allocate_frame_budget(
        [ClipSpec(3, "missing.mp4", math.nan, math.inf)],
        existing_photo_frames=1,
        max_total_frames=18,
    )
    allocated = mixed.allocation_for(3)
    assert allocated.duration_s == 10 and allocated.source_fps == 30
    assert allocated.target_frames == 17
    assert "1 clip (" in mixed.summary() and "+ 1 photo" in mixed.summary()


@pytest.mark.parametrize(
    ("order", "expected"), [("auto", "sequential"), ("exhaustive", "exhaustive")]
)
def test_large_photo_set_and_unallocated_video_have_separate_manifest_controls(
    tmp_path: Path,
    order: str,
    expected: str,
) -> None:
    photos = tmp_path / "360 photos"
    photos.mkdir()
    for i in range(301):
        (photos / f"{i:04d}.jpg").touch()
    plan = allocate_frame_budget([], existing_photo_frames=301)
    inputs = build_ooosplat_input_manifest(
        [photos, tmp_path / "later.mp4"],
        plan,
        projection="equirectangular",
        image_order="auto" if order == "auto" else "exhaustive",
    )["items"]
    assert isinstance(inputs, list)
    stills, clip = inputs
    assert stills["imageMatchingStrategy"] == expected
    assert stills["confirmedSmallImages"] is False
    assert "frameRemovalFps" not in stills and "frameRemovalFps" not in clip
    assert clip["projection"] == "equirectangular"
