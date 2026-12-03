"""Unit tests for Wave 5 auto-masking helpers."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from splatvr_studio.masking import (
    MaskMode,
    MaskRunStats,
    MaskSettings,
    apply_masks_to_directory,
    erp_nadir_cone_mask,
    mask_frame,
    parse_mask_settings,
    preview_overlay,
)


def test_mask_run_stats_summary_text() -> None:
    stats = MaskRunStats(
        frames=4,
        masked_mean_fraction=0.12,
        excluded_frames=1,
        neural_ms_per_frame=3.5,
    )
    text = stats.summary()
    assert "4 frames" in text
    assert "excluded" in text
    assert "3.5 ms/frame" in text


def test_mask_mode_parse_and_aliases() -> None:
    assert MaskMode.parse("off") is MaskMode.OFF
    assert MaskMode.parse("none") is MaskMode.OFF
    assert MaskMode.parse("all") is MaskMode.BOTH
    assert MaskMode.parse("filmer-cone").uses_filmer_cone
    assert MaskMode.parse("people").needs_neural


def test_nadir_cone_masks_south_pole_band(tmp_path: Path) -> None:
    width, height = 384, 192
    keep = erp_nadir_cone_mask(width, height, 22.0)
    assert keep.shape == (height, width)
    assert keep[height - 1].mean() < 50
    assert keep[0].mean() > 200


def test_filmer_cone_writes_rgba_and_masks(tmp_path: Path) -> None:
    frame = tmp_path / "frame_000001.png"
    rgb = np.zeros((64, 128, 3), dtype=np.uint8)
    rgb[:, :] = (40, 80, 120)
    Image.fromarray(rgb).save(frame)
    masks = tmp_path / "masks"
    stats = apply_masks_to_directory(
        tmp_path,
        masks,
        settings=MaskSettings(mode=MaskMode.FILMER_CONE, nadir_degrees=22.0),
        projection="equirectangular",
    )
    assert stats.frames == 1
    assert (masks / "frame_000001.png").is_file()
    with Image.open(frame) as image:
        assert image.mode == "RGBA"
        assert np.asarray(image)[:, :, 3].min() == 0


def test_parse_mask_settings_validates_bounds() -> None:
    with pytest.raises(ValueError):
        parse_mask_settings(mode="off", nadir_angle=90)


def test_parse_mask_settings_defaults() -> None:
    settings = parse_mask_settings(mode="filmer-cone", nadir_angle=22, dilation=4)
    assert settings.mode is MaskMode.FILMER_CONE
    assert settings.nadir_degrees == 22.0
    assert settings.dilation_px == 4


def test_mask_frame_filmer_cone_returns_keep_mask(tmp_path: Path) -> None:
    frame = tmp_path / "probe.png"
    rgb = np.full((32, 64, 3), 120, dtype=np.uint8)
    Image.fromarray(rgb).save(frame)
    settings = MaskSettings(mode=MaskMode.FILMER_CONE, nadir_degrees=25.0, dilation_px=2)
    keep, rgba = mask_frame(frame, settings=settings, projection="equirectangular", device="cpu")
    assert keep.shape == (32, 64)
    assert rgba.shape == (32, 64, 4)


def test_preview_overlay_writes_output(tmp_path: Path) -> None:
    frame = tmp_path / "in.png"
    out = tmp_path / "out.png"
    rgb = np.zeros((32, 64, 3), dtype=np.uint8)
    Image.fromarray(rgb).save(frame)
    settings = MaskSettings(mode=MaskMode.FILMER_CONE, nadir_degrees=22.0)
    preview_overlay(frame, settings, "equirectangular", out)
    assert out.is_file()
