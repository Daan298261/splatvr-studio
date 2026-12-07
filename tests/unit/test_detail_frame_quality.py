import hashlib
import itertools
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageFilter

from splatvr_studio.lingbot import stage_sources_frames
from splatvr_studio.media import ffprobe_executable
from splatvr_studio.sharpness import bounded_clip_indices, sharpness_score


def test_analysis_thumbnail_prefers_detail_to_noise_independent_of_pixel_count(
    tmp_path: Path,
) -> None:
    yy, xx = np.indices((256, 256))
    pattern = ((yy // 16 + xx // 16) % 2 * 180 + 37).astype(np.uint8)
    clean = Image.fromarray(pattern)
    blurred = clean.filter(ImageFilter.GaussianBlur(radius=3))
    rng = np.random.default_rng(42)
    noise = rng.normal(0, 27, size=pattern.shape)
    noisy = Image.fromarray(
        np.clip(np.asarray(blurred, dtype=float) + noise, 0, 255).astype("uint8")
    )
    flat = Image.new("L", clean.size, 210)
    clean_2x = clean.resize((512, 512), Image.Resampling.NEAREST)
    scores = []
    for i, image in enumerate((clean, clean_2x, blurred, noisy, flat)):
        path = tmp_path / f"{i}.png"
        image.save(path)
        scores.append(sharpness_score(path, center_weight=0.55))
    assert scores[0] == pytest.approx(scores[1], abs=0.01)
    assert scores[0] > max(scores[2:4])
    assert scores[4] == 0.0


def test_low_texture_keeps_cadence_and_strong_detail_cannot_skip_overlap() -> None:
    flat = [0.05 * (i % 3) for i in range(31)]
    assert bounded_clip_indices(flat, 6) == [0, 6, 12, 18, 24, 30]
    sharp = [float((i * 13) % 51) for i in range(31)]
    selected = bounded_clip_indices(sharp, 6)
    assert len(selected) == 6 and selected[0] == 0 and selected[-1] == 30
    assert selected != bounded_clip_indices(flat, 6)
    assert all(3 <= b - a <= 9 for a, b in itertools.pairwise(selected))
    assert bounded_clip_indices([9, 4, 3, 10, 4], 4) == [0, 1, 3, 4]


def test_over_budget_clips_keep_byte_identical_extracted_frames_and_ranges(
    tmp_path: Path, video: Path
) -> None:
    ffmpeg_name = shutil.which("ffmpeg")
    assert ffmpeg_name is not None
    ffprobe = Path(ffprobe_executable())
    second = tmp_path / "second capture.mp4"
    shutil.copyfile(video, second)
    sources = [(video, "perspective"), (second, "perspective")]
    candidates: list[list[str]] = []

    def step(argv: list[str]) -> None:
        # Simulate an extractor that returned too many frames using a real local
        # FFmpeg run. The ordinary stage must trim its verified output to budget.
        assert argv[argv.index("-vf") + 1] == "fps=4"
        oversampling = argv[:]
        oversampling[argv.index("-vf") + 1] = "fps=8"
        subprocess.run(oversampling, check=True, timeout=30)
        candidates.append(
            [
                hashlib.sha256(path.read_bytes()).hexdigest()
                for path in sorted(Path(argv[-1]).parent.glob("*.jpg"))
            ]
        )

    frames = tmp_path / "frames"
    input_hash = hashlib.sha256(video.read_bytes()).hexdigest()
    names, ranges = stage_sources_frames(
        sources, frames, 4.0, Path(ffmpeg_name), step, ffprobe=ffprobe, max_total_frames=8
    )
    assert len(names) == 8
    for i, (row, extracted) in enumerate(zip(ranges, candidates, strict=True)):
        assert row == {"clip": sources[i][0].name, "clipIndex": i, "start": i * 4, "count": 4}
        assert len(extracted) == 8
        retained = [
            hashlib.sha256((frames / name).read_bytes()).hexdigest()
            for name in names[i * 4 : (i + 1) * 4]
        ]
        candidate_indices = [extracted.index(digest) for digest in retained]
        assert candidate_indices == sorted(set(candidate_indices))
        assert candidate_indices[0] == 0 and candidate_indices[-1] == 7
    assert not (tmp_path / ".clip-frames").exists()
    assert hashlib.sha256(video.read_bytes()).hexdigest() == input_hash
