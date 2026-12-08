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


def test_sample_preview_extracts_mp4_to_separate_thumbnail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from splatvr_studio import masking

    source = tmp_path / "capture.MP4"
    source.write_bytes(b"untouched source")
    ffmpeg = tmp_path / "ffmpeg"
    ffmpeg.touch()
    calls = []

    def extract(binary: Path, video: Path, sample: Path) -> None:
        calls.append((binary, video, sample))
        Image.new("RGB", (128, 64), (40, 80, 120)).save(sample)

    monkeypatch.setattr(masking, "_extract_sample_frame", extract)
    output = masking.preview_project_mask(
        [(source, "a")],
        MaskSettings(mode=MaskMode.FILMER_CONE, dilation_px=0),
        "equirectangular",
        ffmpeg=ffmpeg,
    )
    assert len(calls) == 1
    assert calls[0][:2] == (ffmpeg, source)
    assert source.read_bytes() == b"untouched source"
    with Image.open(output) as image:
        assert image.getpixel((64, 0)) == (40, 80, 120)
        bottom = image.getpixel((64, 63))
        assert isinstance(bottom, tuple) and bottom[0] > 100


def test_photo_preview_preserves_source_and_needs_no_ffmpeg(tmp_path: Path) -> None:
    from splatvr_studio import masking

    photo = tmp_path / "large.jpg"
    Image.new("RGB", (2560, 1280), (40, 80, 120)).save(photo)
    source_bytes = photo.read_bytes()
    output = masking.preview_project_mask(
        [(photo, "a")],
        MaskSettings(mode=MaskMode.FILMER_CONE),
        "equirectangular",
        ffmpeg=None,
    )
    with Image.open(output) as image:
        assert image.size == (1280, 640)
    assert photo.read_bytes() == source_bytes


def test_missing_neural_runtime_gives_supported_alternative(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from splatvr_studio import masking

    photo = tmp_path / "image.png"
    Image.new("RGB", (128, 64)).save(photo)
    monkeypatch.setattr(masking, "find_spec", lambda _: None)
    monkeypatch.setattr(masking, "vision_python", lambda: None)
    with pytest.raises(RuntimeError, match="nadir cone"):
        masking.preview_project_mask(
            [(photo, "a")], MaskSettings(mode=MaskMode.BOTH), "equirectangular", ffmpeg=None
        )
