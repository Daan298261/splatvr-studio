"""Unit tests for proportional cross-clip frame budgeting and OOOSplat manifest emission."""

from __future__ import annotations

from pathlib import Path

import pytest

from splatvr_studio.frame_budget import (
    HARD_MIN_CLIP_FRAMES,
    MIN_CLIP_FRAMES,
    ClipSpec,
    allocate_frame_budget,
    build_ooosplat_input_manifest,
)


def test_proportional_allocation_matches_quality_tier_budget() -> None:
    clips = [
        ClipSpec(index=0, name="clip-a.mp4", duration_s=15.0, fps=30.0),
        ClipSpec(index=1, name="clip-b.mp4", duration_s=15.0, fps=30.0),
        ClipSpec(index=2, name="e2e-30s.mp4", duration_s=30.0, fps=30.0),
    ]
    plan = allocate_frame_budget(clips, quality="fast")
    assert plan.total_budget == 180
    assert plan.total_video_frames == 180
    # 15s : 15s : 30s -> 45 : 45 : 90 (or proportional after floor)
    a, b, c = plan.allocations
    assert abs(a.target_frames - b.target_frames) <= 1
    assert c.target_frames > a.target_frames
    assert abs(c.target_frames - 2 * a.target_frames) <= 10
    for item in plan.allocations:
        assert 0.1 <= item.target_fps <= 30.0
        assert item.source_fps - item.frame_removal_fps >= 0.1


def test_forty_clip_folder_stays_within_budget_with_registration_floor() -> None:
    clips = [
        ClipSpec(index=i, name=f"clip_{i + 1:02d}.mp4", duration_s=10.0 + (i % 5) * 5.0, fps=30.0)
        for i in range(40)
    ]
    balanced = allocate_frame_budget(clips, quality="balanced")
    assert balanced.total_budget == 320
    assert balanced.total_video_frames == 320
    assert all(item.target_frames >= MIN_CLIP_FRAMES for item in balanced.allocations)
    # Every clip respects OOOSplat's collection minimum target FPS (0.1 FPS)
    assert all(item.source_fps - item.frame_removal_fps >= 0.1 for item in balanced.allocations)

    fast = allocate_frame_budget(clips, quality="fast")
    assert fast.total_budget == 180
    assert fast.total_video_frames == 180
    assert all(item.target_frames >= HARD_MIN_CLIP_FRAMES for item in fast.allocations)


def test_mixed_video_and_photos_reserves_budget_without_starving_videos() -> None:
    clips = [
        ClipSpec(index=0, name="walk.mp4", duration_s=20.0, fps=30.0),
        ClipSpec(index=2, name="detail.mp4", duration_s=10.0, fps=30.0),
    ]
    plan = allocate_frame_budget(clips, quality="fast", existing_photo_frames=40)
    assert plan.photo_frames == 40
    assert plan.video_budget == 140
    assert plan.total_video_frames == 140
    assert plan.total_frames == 180
    assert "+ 40 photos" in plan.summary()


def test_ooosplat_input_manifest_omits_frame_removal_on_image_folders(tmp_path: Path) -> None:
    vid = tmp_path / "0001.mp4"
    vid.write_bytes(b"mp4")
    photos = tmp_path / "0002-photos"
    photos.mkdir()
    for i in range(5):
        (photos / f"p{i}.jpg").write_bytes(b"jpg")

    plan = allocate_frame_budget(
        [ClipSpec(index=0, name="clip.mp4", duration_s=15.0, fps=30.0)],
        quality="fast",
        existing_photo_frames=5,
    )
    manifest = build_ooosplat_input_manifest(
        [vid, photos], plan, projection="perspective", image_order="auto"
    )
    assert manifest["mode"] == "materials"
    items = manifest["items"]
    assert isinstance(items, list) and len(items) == 2

    vid_item = items[0]
    assert vid_item["source"] == {"kind": "video", "path": str(vid)}
    assert "frameRemovalFps" in vid_item
    assert vid_item["projection"] == "perspective"

    img_item = items[1]
    assert img_item["source"] == {"kind": "imageFolder", "path": str(photos)}
    assert "frameRemovalFps" not in img_item
    assert img_item["imageMatchingStrategy"] == "exhaustive"
    assert img_item["confirmedSmallImages"] is True
    assert img_item["confirmedImageOrder"] is True


def test_rejects_invalid_budget_or_quality() -> None:
    clip = ClipSpec(index=0, name="a.mp4", duration_s=10.0, fps=30.0)
    with pytest.raises(ValueError, match="Unknown quality"):
        allocate_frame_budget([clip], quality="ultra")
    with pytest.raises(ValueError, match="at least 2"):
        allocate_frame_budget([clip], max_total_frames=1)
