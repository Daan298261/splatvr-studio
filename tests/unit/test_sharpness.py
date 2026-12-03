from pathlib import Path

import numpy as np
from PIL import Image

from splatvr_studio.lingbot_gates import accept_timing
from splatvr_studio.sharpness import (
    group_burst_windows,
    keep_sharpest,
    mode_from_quality,
    native_quality,
    pick_sharpest_burst,
    select_best_n,
    sharpness_score,
)


def _write_noise(path: Path, seed: int, scale: float = 1.0) -> None:
    rng = np.random.default_rng(seed)
    data = (rng.random((64, 64, 3)) * 255 * scale).astype(np.uint8)
    Image.fromarray(data).save(path)


def test_sharpness_prefers_crisp_frame(tmp_path: Path) -> None:
    sharp = tmp_path / "sharp.jpg"
    blurry = tmp_path / "blur.jpg"
    _write_noise(sharp, 1, scale=1.0)
    _write_noise(blurry, 2, scale=0.15)
    assert sharpness_score(sharp, center_weight=0.55) > sharpness_score(
        blurry, center_weight=0.55
    )
    assert pick_sharpest_burst([blurry, sharp]) == sharp


def test_burst_window_grouping() -> None:
    assert group_burst_windows([0, 1, 2, 10, 11], radius=1) == [[0, 1], [2], [10, 11]]


def test_best_n_keeps_a_sharp_frame_in_each_span(tmp_path: Path) -> None:
    scores = [1.0, 9.0, 1.0, 1.0, 8.0, 1.0]
    chosen = select_best_n(scores, 2, min_buffer=1)
    assert chosen == [1, 4]
    blurry = tmp_path / "blur.jpg"
    sharp = tmp_path / "sharp.jpg"
    _write_noise(blurry, 2, scale=0.15)
    _write_noise(sharp, 1, scale=1.0)
    kept = keep_sharpest([blurry, sharp, blurry], 1)
    assert kept == [sharp]
    assert accept_timing(1.0, 1.05, 10.0, 7.0) == "pass"
    assert accept_timing(1.0, 2.0, 10.0, 10.0) == "fail"


def test_native_quality_mapping() -> None:
    assert mode_from_quality("ultra") == "ultra"
    assert mode_from_quality("high") == "off"
    assert native_quality("ultra") == "high"
    assert native_quality("balanced") == "balanced"
