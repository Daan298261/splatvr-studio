# ruff: noqa: RUF001 - fixtures reproduce the engine's full-width punctuation.
"""Progress translation and ETA behaviour on real native log lines."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from splatvr_studio.progress import (
    CJK,
    EtaTracker,
    latest,
    load_history,
    record_history,
    translate,
)

OBSERVED = {
    "Brush 训练 · 1200/30000 步": "Gaussian training · step 1200/30000",
    "正在准备训练图片：全景帧 182/448，六面图片 1095/2688": (
        "Panorama conversion · panoramas 182/448, cube-face images 1095/2688"
    ),
    "已注册 39 张图像": "Registered 39 images",
    "正在检查可复用结果。此步骤可能耗时较长，请耐心等待": (
        "Checking reusable results (this can take a while)"
    ),
    "正在校验训练图片和相机数据：141/448": "Validating training images and cameras 141/448",
    "正在分析画面（3/90）": "Analysing images (3/90)",
    "正在保存生成检查点": "Saving checkpoint",
    "正在保存生成检查点。此步骤可能耗时较长，请耐心等待": "Saving checkpoint (this can take a while)",  # noqa: E501
    "进程已启动 · PID 4242": "Engine process started · PID 4242",
    "已提取 448 帧": "Extracted 448 frames",
    "相机重建。此步骤可能耗时较长，请耐心等待": "Camera reconstruction (this can take a while)",
    "外部进程执行失败：INPUT_CHANGED": "External process failed: INPUT_CHANGED",
    "已启用 NVIDIA GeForce RTX 5070 Ti（驱动 591.44，Compute Capability 12.0）": (
        "Using NVIDIA GeForce RTX 5070 Ti (driver 591.44, compute capability 12.0)"
    ),
}


@pytest.mark.parametrize(("native", "english"), OBSERVED.items())
def test_translates_observed_native_messages(native: str, english: str) -> None:
    assert translate(native) == english


def test_untranslated_chinese_is_never_shown_raw() -> None:
    shown = translate("某个未知的新消息 12/30")
    assert not CJK.search(shown)
    assert "native log" in shown


def test_parses_latest_line_with_counter() -> None:
    log = " 50.40% Reconstructing: 已注册 39 张图像\n 62.32% TrainingSplats: 正在准备训练图片：全景帧 182/448，六面图片 1095/2688\n"  # noqa: E501
    progress = latest(log)
    assert progress is not None
    assert (progress.percent, progress.stage, progress.counter) == (
        62.32,
        "TrainingSplats",
        (1095, 2688),
    )
    assert not CJK.search(progress.message + progress.label)


def line(percent: float, stage: str, message: str) -> str:
    return f" {percent:.2f}% {stage}: {message}\n"


def test_eta_says_calculating_until_enough_evidence_then_uses_stage_rate() -> None:
    tracker = EtaTracker()
    first = tracker.update(
        latest(line(60, "TrainingSplats", "Brush 训练 · 100/1100 步")) or pytest.fail(), 0.0
    )
    assert first.stage_remaining_s is None
    assert "Calculating" in first.lines()[0]
    later = tracker.update(
        latest(line(61, "TrainingSplats", "Brush 训练 · 200/1100 步")) or pytest.fail(), 30.0
    )
    # 100 steps in 30 s -> 900 steps left -> 270 s.
    assert later.stage_remaining_s == pytest.approx(270.0)
    assert "~4m 30s left" in later.lines()[0]


def test_completed_stage_durations_and_history_total() -> None:
    history = {"Exporting": 60.0}
    tracker = EtaTracker(history=history)
    tracker.update(
        latest(line(70, "TrainingSplats", "Brush 训练 · 0/100 步")) or pytest.fail(), 0.0
    )
    estimate = tracker.update(
        latest(line(80, "TrainingSplats", "Brush 训练 · 50/100 步")) or pytest.fail(), 50.0
    )
    assert estimate.total_remaining_s == pytest.approx(50.0 + 60.0)
    assert not estimate.total_uncertain
    done = tracker.update(
        latest(line(95, "Exporting", "正在校验并发布 final.ply")) or pytest.fail(), 120.0
    )
    assert done.completed == {"Gaussian training": 120.0}


def test_overall_eta_without_history_is_an_explicit_range() -> None:
    tracker = EtaTracker()
    tracker.update(latest(line(10, "Matching", "正在匹配图像")) or pytest.fail(), 0.0)
    early = tracker.update(latest(line(12, "Matching", "正在匹配图像")) or pytest.fail(), 60.0)
    assert early.total_remaining_s is None  # not enough evidence for an overall rate yet
    estimate = tracker.update(latest(line(20, "Matching", "正在匹配图像")) or pytest.fail(), 200.0)
    assert estimate.total_uncertain
    assert "roughly" in estimate.lines()[1]


def test_history_is_a_rolling_average(tmp_path: Path) -> None:
    path = tmp_path / "timing.json"

    def write(target: Path, value: object) -> None:
        target.write_text(json.dumps(value), "utf-8")

    record_history(
        path, "equirectangular/high", {"Matching": 0.0, "TrainingSplats": 100.0}, 300.0, write=write
    )
    assert load_history(path, "equirectangular/high") == {
        "Matching": 100.0,
        "TrainingSplats": 200.0,
    }
    record_history(
        path, "equirectangular/high", {"Matching": 0.0, "TrainingSplats": 200.0}, 400.0, write=write
    )
    assert load_history(path, "equirectangular/high") == {
        "Matching": 150.0,
        "TrainingSplats": 200.0,
    }
    path.write_text("{corrupt", "utf-8")
    assert load_history(path, "equirectangular/high") == {}


def test_stage_timeline_records_first_seen_offsets_from_complete_lines(tmp_path: Path) -> None:
    from splatvr_studio.native_process import StageTimeline

    log = tmp_path / "native.log"
    log.write_bytes(b"")
    timeline = StageTimeline(log, started=100.0)
    log.write_bytes(b" 20.00% ExtractingFrames: x\n 32.00% Match")
    timeline.feed(105.0)
    assert timeline.stages == {"ExtractingFrames": 5.0}
    with log.open("ab") as stream:
        stream.write(b"ing: y\n 33.00% Matching: z\n")
    timeline.feed(130.0)
    assert timeline.stages == {"ExtractingFrames": 5.0, "Matching": 30.0}


def test_panorama_conversion_and_training_are_separate_steps() -> None:
    tracker = EtaTracker()
    conv = latest(
        line(60.5, "TrainingSplats", "正在准备训练图片：全景帧 39/448，六面图片 239/2688")
    )
    assert conv is not None
    assert conv.label == "Panorama conversion"
    tracker.update(conv, 0.0)
    train = latest(line(70, "TrainingSplats", "Brush 训练 · 10/30000 步"))
    assert train is not None
    assert train.label == "Gaussian training"
    estimate = tracker.update(train, 1800.0)
    assert estimate.completed == {"Panorama conversion": 1800.0}
    assert estimate.stage_elapsed_s == 0.0
