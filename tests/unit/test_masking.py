"""Unit tests for Wave 5 auto-masking helpers."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from splatvr_studio.masking import (
    MaskMode,
    MaskSettings,
    apply_masks_to_directory,
    erp_nadir_cone_mask,
    parse_mask_settings,
)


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
