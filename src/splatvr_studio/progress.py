"""English progress, stage timing and honest ETAs for native engine logs.

The native engine reports progress as ``" 62.32% TrainingSplats: <Chinese text>"``.
The original lines stay untouched in ``native.log``; this module only derives
what the desktop shows: an English stage name and message, stage and overall
elapsed times, and ETAs that say "Calculating…" until there is enough evidence.
"""

# ruff: noqa: RUF001 - native templates must match the engine's full-width punctuation exactly.
from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .app_paths import data_directory

LINE = re.compile(r"^\s*(\d+(?:\.\d+)?)% (\w+):\s?(.*)$", re.MULTILINE)
COUNTER = re.compile(r"(\d+)\s*/\s*(\d+)")
CJK = re.compile(r"[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]")

STAGES = {
    "Created": "Input validation",
    "PreparingMasks": "Preparing masks",
    "PreparingEngine": "Preparing reconstruction engine",
    "ProbingVideo": "Reading source metadata",
    "PlanningFrames": "Selecting frames",
    "ExtractingFrames": "Frame extraction",
    "ExtractingFeatures": "Feature extraction",
    "Matching": "Feature matching",
    "Reconstructing": "Camera reconstruction",
    "TrainingSplats": "Training images and Gaussian training",
    "Exporting": "Output validation and export",
}

# Native template -> English. "{}" captures a value that is carried over unchanged.
_TEMPLATES: tuple[tuple[str, str], ...] = (
    (
        "正在保存生成检查点。此步骤可能耗时较长，请耐心等待",
        "Saving checkpoint (this can take a while)",
    ),
    ("正在保存生成检查点", "Saving checkpoint"),
    ("Brush 训练 · {}/{} 步", "Gaussian training · step {}/{}"),
    (
        "正在准备训练图片：全景帧 {}/{}，六面图片 {}/{}",
        "Panorama conversion · panoramas {}/{}, cube-face images {}/{}",
    ),
    (
        "正在准备训练图片：全景图片 {}/{}，六面图片 {}/{}",
        "Panorama conversion · panoramas {}/{}, cube-face images {}/{}",
    ),
    ("正在准备训练图片：{}/{}", "Preparing training images {}/{}"),
    ("正在准备训练图片 {}/{}", "Preparing training images {}/{}"),
    ("正在准备训练图片", "Preparing training images"),
    ("训练图片准备完成，即将启动训练", "Training images ready; starting Gaussian training"),
    ("已注册 {} 张图像", "Registered {} images"),
    ("正在分析画面（{}/{}）", "Analysing images ({}/{})"),
    ("进程已启动 · PID {}", "Engine process started · PID {}"),
    ("正在检查图片焦距信息", "Checking image focal-length metadata"),
    ("FFmpeg 已输出 {} 帧", "FFmpeg wrote {} frames"),
    ("FFmpeg 开始提取画面", "FFmpeg started extracting frames"),
    ("正在校验训练图片和相机数据：{}/{}", "Validating training images and cameras {}/{}"),
    ("正在校验训练图片和相机数据", "Validating training images and cameras"),
    ("正在检查可复用结果", "Checking reusable results"),
    ("正在还原拍摄场景（{}）", "Reconstructing the scene ({})"),
    ("正在还原拍摄场景", "Reconstructing the scene"),
    ("相机重建。此步骤可能耗时较长，请耐心等待", "Camera reconstruction (this can take a while)"),
    ("正在读取视频信息", "Reading video metadata"),
    ("正在读取视频帧时间信息", "Reading video frame timestamps"),
    ("正在匹配图像", "Matching images"),
    ("正在增量重建相机轨迹", "Incrementally reconstructing the camera path"),
    ("视频 {} 秒 · {} FPS · {}", "Video {} s · {} FPS · {}"),
    ("已启用 {}（驱动 {}，Compute Capability {}）", "Using {} (driver {}, compute capability {})"),
    ("已提取 {} 帧", "Extracted {} frames"),
    (
        "预计提取 {} 帧（目标 {} FPS，候选池 {} 帧 / 最高约 {} FPS）",
        "Planning {} frames (target {} FPS, candidate pool {} frames / up to about {} FPS)",
    ),
    ("正在提取画面信息", "Extracting image features"),
    ("正在提取全景画面", "Extracting panorama frames"),
    ("正在规划均匀抽帧", "Planning evenly spaced frames"),
    ("已发布 {} 个 Splat", "Published {} splats"),
    (
        "正在校验并发布 final.ply。此步骤可能耗时较长，请耐心等待",
        "Validating and publishing final.ply (this can take a while)",
    ),
    ("正在校验并发布 final.ply", "Validating and publishing final.ply"),
    ("已复用 {} 帧检查点", "Reused checkpoint for {} frames"),
    ("已复用 Brush 训练检查点", "Reused Gaussian training checkpoint"),
    ("已复用特征提取检查点", "Reused feature extraction checkpoint"),
    ("已复用相机重建检查点", "Reused camera reconstruction checkpoint"),
    ("已复用穷举匹配检查点", "Reused exhaustive matching checkpoint"),
    ("已复用顺序匹配检查点", "Reused sequential matching checkpoint"),
    ("已校验并复用训练缓存", "Validated and reused the training cache"),
    ("已准备 {} 张图片", "Prepared {} images"),
    ("已准备 {} 张图片和 {} 张 Mask", "Prepared {} images and {} masks"),
    ("正在导入图片 {}/{} 张", "Importing images {}/{}"),
    ("正在建立画面链接或复制 {}/{} 张", "Linking or copying images {}/{}"),
    ("正在建立画面链接或复制", "Linking or copying images"),
    ("正在快速读取图片头", "Reading image headers"),
    ("正在准备全景图片 {}/{}", "Preparing panorama images {}/{}"),
    ("正在准备全景图片", "Preparing panorama images"),
    ("正在核验注册率和三维点", "Checking registration rate and 3D points"),
    ("正在恢复结果发布", "Resuming result publication"),
    ("正在处理", "Processing"),
    ("外部进程执行失败：{}", "External process failed: {}"),
    ("视频无效：{}", "Invalid input: {}"),
    (
        "图片序列分辨率不一致：{} 为 {}，预期 {}",
        "Photos in one set have different resolutions: {} is {}, expected {}",
    ),
)


UNTRANSLATED = "Engine status (details in the native log)"
_SLOW_SUFFIX = "。此步骤可能耗时较长，请耐心等待"
_SLOW_ENGLISH = " (this can take a while)"


def _compile(template: str) -> re.Pattern[str]:
    parts = [re.escape(part) for part in template.split("{}")]
    return re.compile("^" + "(.+?)".join(parts) + "$")


_COMPILED = tuple((_compile(source), target) for source, target in _TEMPLATES)


def translate(message: str) -> str:
    """English for a native status message; untranslatable CJK is never shown raw."""
    text = message.strip()
    if not CJK.search(text):
        return text
    if text.endswith(_SLOW_SUFFIX) and text != _SLOW_SUFFIX:
        stem = translate(text[: -len(_SLOW_SUFFIX)])
        if stem != UNTRANSLATED and not stem.endswith(_SLOW_ENGLISH):
            return stem + _SLOW_ENGLISH
    for pattern, target in _COMPILED:
        match = pattern.match(text)
        if match:
            parts = [translate(part) if CJK.search(part) else part for part in match.groups()]
            return target.format(*parts)
    return UNTRANSLATED


@dataclass(frozen=True)
class Progress:
    percent: float
    stage: str
    label: str
    message: str
    counter: tuple[int, int] | None


def latest(text: str) -> Progress | None:
    rows = list(LINE.finditer(text))
    if not rows:
        return None
    percent, stage, message = rows[-1].groups()
    counters = COUNTER.findall(message)
    counter = (int(counters[-1][0]), int(counters[-1][1])) if counters else None
    if counter and (counter[1] <= 0 or counter[0] > counter[1]):
        counter = None
    english = translate(message)
    label = next(
        (step for step in SUB_STEPS if english.startswith(step)), STAGES.get(stage, "Processing")
    )
    return Progress(min(float(percent), 99.9), stage, label, english, counter)


def tail(log: Path, limit: int = 16384) -> str:
    with log.open("rb") as stream:
        size = stream.seek(0, 2)
        stream.seek(max(0, size - limit))
        return stream.read().decode("utf-8", errors="replace")


def duration(seconds: float) -> str:
    seconds = max(0, round(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


MIN_EVIDENCE_S = 20.0
MIN_OVERALL_EVIDENCE_S = 120.0
# Sub-steps inside one native stage that have their own rate (and their own ETA).
SUB_STEPS = ("Panorama conversion", "Gaussian training")


@dataclass
class _Rate:
    start_t: float
    start_v: float
    last_t: float
    last_v: float

    def remaining(
        self, target: float, now: float, evidence: float = MIN_EVIDENCE_S
    ) -> float | None:
        span, done = self.last_t - self.start_t, self.last_v - self.start_v
        if span < evidence or done <= 0:
            return None
        return max(0.0, (target - self.last_v) * span / done - (now - self.last_t))


@dataclass
class Estimate:
    stage: str
    label: str
    message: str
    percent: float
    stage_elapsed_s: float
    total_elapsed_s: float
    stage_remaining_s: float | None
    total_remaining_s: float | None
    total_uncertain: bool
    completed: dict[str, float]
    last_activity_s: float

    def lines(self) -> tuple[str, str]:
        stage_eta = (
            f"~{duration(self.stage_remaining_s)} left"
            if self.stage_remaining_s is not None
            else "Calculating…"
        )
        if self.total_remaining_s is None:
            total = "Calculating…"
        elif self.total_uncertain:
            low, high = self.total_remaining_s * 0.7, self.total_remaining_s * 1.5
            total = f"roughly {duration(low)}–{duration(high)} left"
        else:
            total = f"~{duration(self.total_remaining_s)} left"
        first = f"{self.label} · {duration(self.stage_elapsed_s)} elapsed · {stage_eta}"
        second = f"Overall {self.percent:.1f}% · {duration(self.total_elapsed_s)} elapsed · {total}"
        return first, second


@dataclass
class EtaTracker:
    """Rolling per-stage counter rates plus historical stage durations (if any)."""

    history: dict[str, float] = field(default_factory=dict)
    clock_start: float | None = None
    stage: str | None = None
    stage_start: float = 0.0
    counter_rate: _Rate | None = None
    percent_rate: _Rate | None = None
    completed: dict[str, float] = field(default_factory=dict)
    last_change: float = 0.0
    last_key: tuple[float, str, str] | None = None
    step_label: str = ""

    def update(self, progress: Progress, now: float) -> Estimate:
        if self.clock_start is None:
            self.clock_start = now
        key = (progress.percent, progress.stage, progress.message)
        if key != self.last_key:
            self.last_change, self.last_key = now, key
        step = f"{progress.stage}/{progress.label}"
        if step != self.stage:
            if self.stage is not None:
                self.completed[self.step_label] = now - self.stage_start
            self.stage, self.stage_start, self.counter_rate = step, now, None
            self.step_label = progress.label
        if progress.counter:
            value, total = progress.counter
            rate = self.counter_rate
            if rate is None or value < rate.last_v:
                self.counter_rate = _Rate(now, value, now, value)
            elif value > rate.last_v:
                rate.last_t, rate.last_v = now, value
            stage_remaining = self.counter_rate.remaining(total, now) if self.counter_rate else None
        else:
            stage_remaining = None
            hist = (
                self.history.get(progress.stage)
                if progress.label == STAGES.get(progress.stage)
                else None
            )
            if hist:
                stage_remaining = max(0.0, hist - (now - self.stage_start)) or None
        if self.percent_rate is None or progress.percent < self.percent_rate.last_v:
            self.percent_rate = _Rate(now, progress.percent, now, progress.percent)
        elif progress.percent > self.percent_rate.last_v:
            self.percent_rate.last_t, self.percent_rate.last_v = now, progress.percent
        total_remaining = self._history_total(progress, stage_remaining)
        uncertain = total_remaining is None
        if total_remaining is None:
            total_remaining = self.percent_rate.remaining(100.0, now, MIN_OVERALL_EVIDENCE_S)
        return Estimate(
            progress.stage,
            progress.label,
            progress.message,
            progress.percent,
            now - self.stage_start,
            now - self.clock_start,
            stage_remaining,
            total_remaining,
            uncertain,
            dict(self.completed),
            now - self.last_change,
        )

    def _history_total(self, progress: Progress, stage_remaining: float | None) -> float | None:
        order, stage = list(STAGES), progress.stage
        if (
            not self.history
            or stage not in order
            or stage_remaining is None
            # The last sub-step of a stage ends with the stage; earlier ones do not.
            or progress.label not in (STAGES[stage], SUB_STEPS[-1])
        ):
            return None
        later = order[order.index(stage) + 1 :]
        if any(name not in self.history for name in later):
            return None
        return stage_remaining + sum(self.history[name] for name in later)


def timing_history_path() -> Path:
    return data_directory() / "timing-history.json"


def history_key(projection: str, quality: str) -> str:
    return f"{projection}/{quality}"


def load_history(path: Path, key: str) -> dict[str, float]:
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    rows = data.get(key) if isinstance(data, dict) else None
    if not isinstance(rows, dict):
        return {}
    return {k: float(v) for k, v in rows.items() if isinstance(v, int | float) and v > 0}


def record_history(
    path: Path,
    key: str,
    stage_starts: dict[str, float],
    total_s: float,
    *,
    write: Callable[[Path, object], None],
) -> None:
    """Store measured stage durations (from first-seen offsets) as rolling averages."""
    ordered = sorted(stage_starts.items(), key=lambda row: row[1])
    durations = {
        name: (ordered[index + 1][1] if index + 1 < len(ordered) else total_s) - start
        for index, (name, start) in enumerate(ordered)
    }
    try:
        data = json.loads(path.read_text("utf-8"))
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    stored = data.get(key)
    previous: dict[str, float] = stored if isinstance(stored, dict) else {}
    data[key] = {
        name: round((0.5 * float(previous[name]) + 0.5 * value) if name in previous else value, 1)
        for name, value in durations.items()
        if value > 0
    }
    write(path, data)
