"""Run local perspective or stitched 360° reconstruction on an imported project.

Native work is kept in a durable per-project work root (never Windows Temp) and
each attempt is recorded in ``checkpoints/manifest.json``. A run that is stopped,
paused, interrupted, hung or failed keeps its native checkpoints and can be
continued with ``--resume`` when the engine provides the ``resume`` command.
"""

import argparse
import contextlib
import json
import math
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Protocol
from uuid import uuid4

from splatvr_studio import lingbot, lingbot_v2, spirula
from splatvr_studio.checkpoints import (
    SCHEMA_VERSION,
    durable_work_root,
    native_task,
    resume_candidate,
    save_attempt,
    training_checkpoint,
    utc_now,
    write_json_atomic,
)
from splatvr_studio.frame_budget import (
    ClipSpec,
    FrameBudgetPlan,
    ImageOrder,
    allocate_frame_budget,
    build_ooosplat_input_manifest,
    parse_frame_rate,
)
from splatvr_studio.local_files import local_path
from splatvr_studio.masking import MaskSettings, parse_mask_settings, prepare_sources_for_masking
from splatvr_studio.media import probe_video
from splatvr_studio.native_process import (
    DEFAULT_IDLE_LIMIT_S,
    NativeHung,
    NativeStopped,
    RunControl,
    SupervisionReport,
    run_supervised,
)
from splatvr_studio.progress import (
    CJK,
    UNTRANSLATED,
    history_key,
    record_history,
    timing_history_path,
    translate,
)
from splatvr_studio.reconstruction import (
    COVERAGE_REVIEW_RATIO,
    file_sha256,
    project_sources,
    read_native_result,
    validate_clip_projection,
    validate_erp_video,
)
from splatvr_studio.resources import vram_preflight_warning
from splatvr_studio.sharpness import append_detail_cli, mode_from_quality, native_quality
from splatvr_studio.sources import (
    image_set_members,
    image_size,
    is_image,
    is_referenced_image_set,
    remove_appledouble_cache,
    sha256,
)
from splatvr_studio.sparse_only import sparse_model_ready, sparse_result

EXPORT_IDLE_LIMIT_S = 30 * 60.0
LINE_PREFIX = re.compile(r"^\s*\d+(?:\.\d+)?% \w+:\s?")
EXHAUSTIVE_PHOTO_LIMIT = 300  # all-pairs matching beyond this gets slow
SMALL_PHOTO_SET = 30  # the engine asks for confirmation below this


def check_source_snapshot(source: Path, expected: str) -> None:
    if file_sha256(source) != expected:
        raise ValueError("Imported source changed while creating the reconstruction snapshot.")


class RunInterrupted(ValueError):
    """A run ended without results but its checkpoints are kept for Resume."""

    def __init__(self, message: str, status: str) -> None:
        super().__init__(message)
        self.status = status


def native_failure_message(log: Path) -> str | None:
    with log.open("rb") as diagnostic:
        size = diagnostic.seek(0, 2)
        diagnostic.seek(max(0, size - 64 * 1024))
        tail = diagnostic.read()
    if b"TASK_BUSY: Generation execution is locked" in tail:
        return "Another local OOOSplat reconstruction is running. Retry when it ends."
    if b"No good initial image pair found" in tail and b"Failed to create any sparse model" in tail:
        return (
            "COLMAP could not establish an initial camera pair. "
            "Try moving the camera through the scene while recording overlapping views. "
            "Rotating in place may provide too little parallax."
        )
    if b"INPUT_CHANGED" in tail[-4096:]:
        return (
            "The engine detected 360° metadata in this video but Perspective was selected. "
            "Choose 360° (stitched ERP) for a stitched panorama."
        )
    lines = [line for line in tail[-8192:].decode("utf-8", "replace").splitlines() if line.strip()]
    if lines and CJK.search(lines[-1]):
        english = translate(LINE_PREFIX.sub("", lines[-1]))
        if english != UNTRANSLATED:
            return f"The engine stopped: {english}"
    return None


def run_native(
    command: list[str],
    root: Path,
    env: dict[str, str],
    log: Path,
    *,
    control: RunControl | None = None,
    idle_limit_s: float = DEFAULT_IDLE_LIMIT_S,
    finish_when: Callable[[], bool] | None = None,
) -> SupervisionReport:
    """Run the native engine under activity supervision; no wall-clock limit."""
    report = run_supervised(
        command,
        cwd=root,
        env=env,
        log=log,
        control=control,
        idle_limit_s=idle_limit_s,
        finish_when=finish_when,
    )
    if report.exit_code != 0:
        message = native_failure_message(log)
        if message:
            raise ValueError(message)
        raise subprocess.CalledProcessError(report.exit_code, command)
    return report


def engine_supports_resume(cli: Path) -> bool:
    try:
        help_text = subprocess.run(
            [str(cli), "--help"],
            capture_output=True,
            check=False,
            timeout=60,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        ).stdout.decode("utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return False
    return any(line.strip().startswith("resume ") for line in help_text.splitlines())


ENGINE_CANNOT_RESUME = "This reconstruction engine cannot resume."


@dataclass(frozen=True)
class ContinueCheck:
    """Whether the newest unfinished run can continue, with every reason it cannot."""

    attempt: dict[str, Any]
    problems: tuple[str, ...]
    training_step: tuple[int, int] | None = None

    @property
    def can_continue(self) -> bool:
        return not self.problems


def _continue_check(
    project: Path, source_rows: list[list[str]], binaries: dict[str, str], cli: Path
) -> ContinueCheck | None:
    candidate = resume_candidate(
        project, sources=[(a, b) for a, b in source_rows], engines=binaries
    )
    if candidate is None:
        return None
    problems = candidate.problems
    if candidate.attempt.get("settings", {}).get("trainer"):
        problems = ("This trainer does not support SplatVR checkpoints. Start a new run.",)
    if not problems and not engine_supports_resume(cli):
        problems = (ENGINE_CANNOT_RESUME,)
    return ContinueCheck(candidate.attempt, problems, training_checkpoint(candidate.attempt))


def continue_check(project: Path, upstream: Path) -> ContinueCheck | None:
    """The same compatibility check ``reconstruct(resume=True)`` applies, for the UI."""
    project, upstream = local_path(project), local_path(upstream)
    sources = project_sources(project)
    tools = engine_tools(upstream)
    binaries = {name: file_sha256(path) for name, path in tools.items()}
    rows = [[source.name, digest] for source, digest in sources]
    return _continue_check(project, rows, binaries, tools["ooosplatCli"])


def macos_engine_directory(upstream: Path, architecture: str) -> Path:
    """Locate a native engine payload without PATH or cross-architecture fallback."""
    if architecture not in {"arm64", "x86_64"}:
        raise ValueError(f"Unsupported macOS architecture: {architecture}")
    base = upstream / "engines" / "macos" / architecture
    return base / ".pixi/envs/default" if architecture == "x86_64" else base


def engine_root(upstream: Path) -> Path:
    if sys.platform == "darwin":
        return local_path(macos_engine_directory(upstream, platform.machine()))
    return local_path(upstream / "engines")


def engine_tools(upstream: Path) -> dict[str, Path]:
    engines = engine_root(upstream)
    tools = {
        "ooosplatCli": local_path(upstream / "src-tauri/target/debug/splatstudio.exe"),
        "colmap": local_path(engines / "colmap/bin/colmap.exe"),
        "ffprobe": local_path(engines / "ffmpeg/ffprobe.exe"),
        "ffmpeg": local_path(engines / "ffmpeg/ffmpeg.exe"),
        "brush": local_path(engines / "brush/brush_app.exe"),
    }
    if sys.platform == "darwin":
        bin_dir = engines / "bin"
        tools = {
            "ooosplatCli": local_path(upstream / "src-tauri/target/debug/splatstudio"),
            "colmap": local_path(
                engines / "colmap/bin/colmap"
                if (engines / "colmap/bin/colmap").is_file()
                else bin_dir / "colmap"
            ),
            "ffprobe": local_path(bin_dir / "ffprobe"),
            "ffmpeg": local_path(bin_dir / "ffmpeg"),
            "brush": local_path(bin_dir / "brush_app"),
        }
    for path in tools.values():
        if not path.is_file() or (sys.platform == "darwin" and not os.access(path, os.X_OK)):
            raise FileNotFoundError(
                f"Local reconstruction executable missing or not runnable: {path}"
            )
    return tools


def _stage_file(
    source: Path, target: Path, expected_sha256: str, *, allow_hardlink: bool = True
) -> None:
    """Hardlink a verified immutable source on the same volume, falling back to verified copy."""
    source, target = local_path(source), local_path(target)
    if target.is_file():
        same_file = os.path.samefile(source, target)
        if allow_hardlink and same_file:
            return
        if not same_file:
            actual = file_sha256(target) if allow_hardlink else sha256(target)
            if actual == expected_sha256:
                return
    partial = target.with_name(f".{target.name}.partial")
    with contextlib.suppress(FileNotFoundError):
        partial.unlink()
    try:
        if allow_hardlink:
            try:
                os.link(source, partial)
            except OSError:
                shutil.copyfile(source, partial)
                check_source_snapshot(partial, expected_sha256)
        else:
            shutil.copyfile(source, partial)
            if sha256(partial) != expected_sha256:
                raise ValueError(f"Linked original changed while staging: {source.name}")
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)


def stage_sources(
    sources: list[tuple[Path, str]], work: Path, ffprobe: Path, projection: str
) -> list[str]:
    """Snapshot imported sources into the durable work root, reusing verified hardlinks/copies."""
    staged, _, _ = stage_sources_with_specs(sources, work, ffprobe, projection)
    return staged


def stage_sources_with_specs(
    sources: list[tuple[Path, str]],
    work: Path,
    ffprobe: Path,
    projection: str,
    *,
    project: Path | None = None,
) -> tuple[list[str], list[ClipSpec], int]:
    """Snapshot imported sources and return ``(staged_paths, video_specs, photo_count)``."""
    folder = work / "sources"
    folder.mkdir(parents=True, exist_ok=True)
    staged: list[str] = []
    specs: list[ClipSpec] = []
    photo_count = 0
    for index, (source, digest) in enumerate(sources, 1):
        if source.is_dir():
            staged_dir = stage_image_set(source, folder / f"{index:04d}-{source.name}")
            staged.append(str(staged_dir))
            images = sorted(p for p in staged_dir.iterdir() if is_image(p) and p.is_file())
            photo_count += len(images)
            if projection == "equirectangular":
                for image in images:
                    width, height = image_size(image)
                    if width != 2 * height:
                        raise ValueError(
                            "360° mode requires stitched 2:1 equirectangular photos. "
                            f"{image.name} is {width} x {height}."
                        )
            continue
        target = folder / (
            source.name if len(sources) == 1 else f"{index:04d}{source.suffix.lower()}"
        )
        _stage_file(
            source,
            target,
            digest,
            allow_hardlink=project is None or source.is_relative_to(project),
        )
        metadata = probe_video(target, executable=str(ffprobe))
        if projection == "equirectangular":
            validate_erp_video(target, metadata)
        if metadata is not None:
            specs.append(
                ClipSpec(
                    index=index - 1,
                    name=source.name,
                    duration_s=metadata.duration if metadata.duration is not None else 10.0,
                    fps=parse_frame_rate(metadata.frame_rate),
                    width=metadata.width,
                    height=metadata.height,
                    rotation=metadata.rotation,
                )
            )
        else:
            specs.append(ClipSpec(index=index - 1, name=source.name, duration_s=10.0, fps=30.0))
        staged.append(str(target))
    # macOS may add a new sidecar when writing to a non-native work volume.
    remove_appledouble_cache(folder)
    return staged, specs, photo_count


def stage_image_set(source: Path, target: Path) -> Path:
    """Hardlink or copy a verified project image set into the work root."""
    target.mkdir(parents=True, exist_ok=True)
    members = image_set_members(source)
    wanted = {name for name, _, _ in members}
    allow_hardlink = not is_referenced_image_set(source)
    remove_appledouble_cache(target)
    extra = sorted(path.name for path in target.iterdir() if path.name not in wanted)
    if extra:
        raise ValueError(f"Unexpected files in the staged image set: {', '.join(extra[:3])}")
    for name, image, digest in members:
        _stage_file(image, target / name, digest, allow_hardlink=allow_hardlink)
    remove_appledouble_cache(target)
    return target


def image_options(sources: list[tuple[Path, str]], order: str) -> list[str]:
    """Native confirmations for photo sets: matching order and the <30 photo warning."""
    counts = [len(image_set_members(folder)) for folder, _ in sources if folder.is_dir()]
    if not counts:
        return []
    if order == "auto":
        order = "exhaustive" if sum(counts) <= EXHAUSTIVE_PHOTO_LIMIT else "sequential"
    options = ["--image-order", order]
    if min(counts) < SMALL_PHOTO_SET:
        options.append("--accept-small-image-warning")
    return options


class TrainSplats(Protocol):
    def __call__(
        self,
        binary: Path,
        run: Path,
        output: Path,
        quality: str,
        *,
        env: dict[str, str],
        log: Path,
        control: RunControl | None,
        idle_limit_s: float,
    ) -> tuple[Path, int]: ...


@dataclass(frozen=True)
class ExternalTrainer:
    key: str
    executable: Path
    train: TrainSplats


def _native_stage_timings(report: SupervisionReport, *, resumed: bool = False) -> dict[str, float]:
    """Use observed log boundaries; skip ties and partial first/last stages."""
    ordered = sorted(report.stages.items(), key=lambda row: row[1])
    timings: dict[str, float] = {}
    if ordered and 0 < ordered[0][1] <= report.elapsed_s:
        timings["start_engine"] = ordered[0][1]
    for i, (name, start) in enumerate(ordered):
        previous = ordered[i - 1][1] if i else None
        if (previous is not None and start <= previous) or (i == 0 and resumed):
            continue
        if i + 1 < len(ordered):
            end = ordered[i + 1][1]
        elif report.outcome == "completed":
            end = report.elapsed_s
        else:
            continue  # Finished early at sparse validation, not a native stage boundary.
        if math.isfinite(end) and 0 <= start < end <= report.elapsed_s:
            timings[name] = end - start
    return timings


def reconstruct(
    project: Path,
    upstream: Path,
    fps: float,
    quality: str,
    *,
    preview: bool = False,
    projection: str = "perspective",
    outputs: str = "both",
    on_log: Callable[[Path], None] | None = None,
    control: RunControl | None = None,
    resume: bool = False,
    idle_limit_s: float = DEFAULT_IDLE_LIMIT_S,
    image_order: ImageOrder = "auto",
    auto_budget: bool = True,
    max_total_frames: int | None = None,
    mask_settings: MaskSettings | None = None,
    trainer: ExternalTrainer | None = None,
    on_phase: Callable[[str, str], None] | None = None,
    on_native_timings: Callable[[dict[str, float]], None] | None = None,
) -> Path:
    def phase(stage: str, message: str) -> None:
        if on_phase is not None:
            on_phase(stage, message)

    phase("verify_sources", "Reading and verifying the imported source files")
    project, upstream = local_path(project), local_path(upstream)
    sources = project_sources(project)
    phase("verify_engine", "Verifying the local engine files")
    engines = engine_root(upstream)
    tools = engine_tools(upstream)
    cli, colmap, ffprobe = tools["ooosplatCli"], tools["colmap"], tools["ffprobe"]
    binaries = {name: file_sha256(path) for name, path in tools.items()}
    if trainer is not None:
        binaries[trainer.key] = file_sha256(trainer.executable)
    source_rows = [[source.name, digest] for source, digest in sources]
    resumed_from = None
    if resume:
        phase("check_checkpoint", "Checking the saved run and engine compatibility")
        check = _continue_check(project, source_rows, binaries, cli)
        if check is None:
            raise ValueError("This project has no stopped, paused or failed run to resume.")
        if check.problems == (ENGINE_CANNOT_RESUME,):
            raise ValueError(f"{ENGINE_CANNOT_RESUME} Start a new run.")
        if not check.can_continue:
            raise ValueError("The saved checkpoint cannot be resumed: " + " ".join(check.problems))
        saved = check.attempt["settings"]
        fps, quality = float(saved["samplingFps"]), str(saved["quality"])
        projection, outputs, preview = (
            str(saved["projection"]),
            str(saved["requestedOutputs"]),
            bool(saved["preview"]),
        )
        saved_order = str(saved.get("imageOrder", "auto"))
        if saved_order in {"auto", "sequential", "exhaustive"}:
            image_order = saved_order  # type: ignore[assignment]
        auto_budget = bool(saved.get("autoBudget", True))
        saved_max = saved.get("maxTotalFrames")
        max_total_frames = int(saved_max) if isinstance(saved_max, int) else None
        saved_mask = saved.get("maskMode", "off")
        if mask_settings is None:
            mask_settings = parse_mask_settings(mode=str(saved_mask))
        resumed_from = check.attempt
    if not math.isfinite(fps) or not 0.1 <= fps <= 30:
        raise ValueError("Choose a frame sampling rate from 0.1 to 30 FPS.")
    if outputs not in {"cloud", "splat", "both"} or (preview and outputs == "cloud"):
        raise ValueError("Choose an output. The HTML preview requires Gaussian splats.")
    validate_clip_projection(len(sources), projection)
    if preview and not local_path(upstream / ".cache/html-viewer/runtime.js").is_file():
        raise FileNotFoundError("Build the offline viewer with npm run build:html-viewer.")
    if image_order not in {"auto", "sequential", "exhaustive"}:
        raise ValueError("Choose photo order auto, sequential or exhaustive.")
    if mask_settings is None:
        mask_settings = parse_mask_settings()
    settings: dict[str, object] = {
        "samplingFps": fps,
        **({"trainer": trainer.key} if trainer is not None else {}),
        "quality": quality,
        "projection": projection,
        "requestedOutputs": outputs,
        "preview": preview,
        "imageOrder": image_order,
        "autoBudget": auto_budget,
        "maskMode": mask_settings.mode.value,
        "maskModel": mask_settings.model,
        "nadirAngle": mask_settings.nadir_degrees,
        "maskDilation": mask_settings.dilation_px,
        **({"maxTotalFrames": max_total_frames} if max_total_frames is not None else {}),
    }
    jobs = local_path(project / "runs")
    job = local_path(jobs / uuid4().hex[:12])
    job.mkdir(parents=True)
    log = job / "native.log"
    log.touch()
    if on_log is not None:
        on_log(log)
    else:
        sys.stderr.write(f"Reconstructing locally. Progress log: {log}\n")
        sys.stderr.flush()
    vram_warning = vram_preflight_warning()
    if vram_warning:
        with log.open("a", encoding="utf-8") as stream:
            stream.write(f"Preflight warning: {vram_warning}\n")
        if on_log is None:
            sys.stderr.write(f"{vram_warning}\n")
            sys.stderr.flush()
    work = Path(resumed_from["workRoot"]) if resumed_from else durable_work_root(project) / job.name
    native = work / "native"
    if sys.platform == "darwin" and not resumed_from and not work.is_relative_to(project):
        with log.open("a", encoding="utf-8") as stream:
            stream.write("Engine scratch uses the Mac's local disk; exports stay in the project.\n")
            with contextlib.suppress(OSError):
                free_gib = shutil.disk_usage(work.parent).free / 1024**3
                if free_gib < 20:
                    stream.write(f"Low free space for engine scratch: {free_gib:.1f} GiB.\n")
    attempt: dict[str, object] = {
        "schemaVersion": SCHEMA_VERSION,
        "runId": job.name,
        "status": "running",
        "ownerPid": os.getpid(),
        "startedAt": utc_now(),
        "settings": settings,
        "sources": source_rows,
        "engineBinarySha256": binaries,
        "workRoot": str(work),
        "nativeLog": f"runs/{job.name}/native.log",
        "resumedFrom": resumed_from["runId"] if resumed_from else None,
        "nativeTaskId": resumed_from.get("nativeTaskId") if resumed_from else None,
    }
    save_attempt(project, attempt)
    if resumed_from:
        resumed_from.update(status="resumed", resumedBy=job.name)
        save_attempt(project, resumed_from)

    def finish(status: str, **extra: object) -> None:
        task = native_task(work)
        if task and not attempt.get("nativeTaskId"):
            attempt["nativeTaskId"] = task.get("task_id")
        attempt.update(status=status, endedAt=utc_now(), **extra)
        attempt.pop("ownerPid", None)
        save_attempt(project, attempt)

    supervision: SupervisionReport | None = None
    budget_plan: FrameBudgetPlan | None = None
    try:
        phase("stage_sources", "Preparing local source files and checking media for the engine")
        native.mkdir(parents=True, exist_ok=True)
        staged_sources, clip_specs, photo_count = stage_sources_with_specs(
            sources, work, ffprobe, projection, project=project
        )
        phase("prepare_engine", "Preparing the frame plan and checking engine startup")
        scratch = work / "tmp"
        scratch.mkdir(exist_ok=True)
        native_env = {**os.environ, "TMP": str(scratch), "TEMP": str(scratch)}
        if sys.platform == "darwin":
            native_env["TMPDIR"] = str(scratch)
        if mask_settings.mode.active:
            native_env["SPLATSTUDIO_BINARY_MASK_ALPHA"] = "1"
        native_env["SPLATSTUDIO_DETAIL_SHARPNESS"] = mode_from_quality(quality)
        native_cli_quality = native_quality(quality)
        if resumed_from:
            command = [
                str(cli),
                "--engine-dir",
                str(engines),
                "resume",
                "--projects-root",
                str(native),
                "--task-id",
                str(resumed_from["nativeTaskId"]),
            ]
        elif len(sources) > 1 and clip_specs and (auto_budget or max_total_frames is not None):
            budget_plan = allocate_frame_budget(
                clip_specs,
                quality=quality,
                max_total_frames=max_total_frames,
                existing_photo_frames=photo_count,
            )
            if mask_settings.mode.active:
                staged_sources = prepare_sources_for_masking(
                    staged_sources,
                    clip_specs,
                    work=work,
                    cli=cli,
                    engines=engine_root(upstream),
                    settings=mask_settings,
                    projection=projection,
                    quality=quality,
                    fps=fps,
                    budget_plan=budget_plan,
                    env=native_env,
                    log=log,
                    on_progress=lambda line, _log=log: append_log_line(_log, line),
                )
            manifest_doc = build_ooosplat_input_manifest(
                [Path(p) for p in staged_sources],
                budget_plan,
                projection=projection,
                image_order=image_order,
            )
            manifest_path = work / "input-manifest.json"
            write_json_atomic(manifest_path, manifest_doc)
            with log.open("a", encoding="utf-8") as stream:
                stream.write(f"Frame budget: {budget_plan.summary()}\n")
            command = [
                str(cli),
                "--engine-dir",
                str(engines),
                "generate",
                "--projects-root",
                str(native),
                "--quality",
                native_cli_quality,
                "--video-projection",
                projection,
                "--input-manifest",
                str(manifest_path),
            ]
            append_detail_cli(command, quality)
            if mask_settings.mode.active:
                command.extend(["--brush-alpha-mode", "masked"])
        else:
            budget_plan = None
            if clip_specs and mask_settings.mode.active:
                budget_plan = allocate_frame_budget(
                    clip_specs,
                    quality=quality,
                    max_total_frames=max_total_frames,
                    existing_photo_frames=photo_count,
                )
                staged_sources = prepare_sources_for_masking(
                    staged_sources,
                    clip_specs,
                    work=work,
                    cli=cli,
                    engines=engine_root(upstream),
                    settings=mask_settings,
                    projection=projection,
                    quality=quality,
                    fps=fps,
                    budget_plan=budget_plan,
                    env=native_env,
                    log=log,
                    on_progress=lambda line, _log=log: append_log_line(_log, line),
                )
            command = [
                str(cli),
                "--engine-dir",
                str(engines),
                "generate",
                "--projects-root",
                str(native),
                "--quality",
                native_cli_quality,
                "--video-projection",
                projection,
                "--frame-sampling-fps",
                str(fps),
                *image_options(sources, image_order),
                *staged_sources,
            ]
            append_detail_cli(command, quality)
            if mask_settings.mode.active:
                command.extend(["--brush-alpha-mode", "masked"])
        # Point cloud only: stop once validated COLMAP geometry exists; skip Gaussian training.
        sparse_only = outputs == "cloud" or trainer is not None
        phase("start_engine", "Launching the local engine and waiting for its first progress")
        supervision = run_native(
            command,
            native,
            native_env,
            log,
            control=control,
            idle_limit_s=idle_limit_s,
            finish_when=sparse_model_ready(native, log, log.stat().st_size)
            if sparse_only
            else None,
        )
        if supervision.outcome == "finished-early":
            result = sparse_result(native, round(supervision.elapsed_s * 1000))
        else:
            result = read_native_result(log, native)
        external_scene = None
        if trainer is not None:
            phase("train_external", f"Training Gaussian splats with {trainer.key}")
            external_scene, count = trainer.train(
                trainer.executable,
                result.run,
                work / trainer.key,
                quality,
                env=native_env,
                log=log,
                control=control,
                idle_limit_s=idle_limit_s,
            )
            result = replace(result, splats=count)
        phase("publish_outputs", "Collecting and validating the requested output files")
        with TemporaryDirectory(prefix=".publish-", dir=job) as workspace:
            staged = Path(workspace) / "output"
            collector = Path(__file__).with_name("collect-poc-exports.py")
            python = Path(sys.executable)
            if python.name.lower() == "pythonw.exe":
                python = python.with_name("python.exe")
            collect_args = [
                str(python),
                "-B",
                str(collector),
                str(result.run),
                str(colmap),
                str(staged),
                "--projection",
                projection,
                "--outputs",
                outputs,
            ]
            if external_scene is not None:
                collect_args.extend(["--external-scene", str(external_scene)])
            if len(sources) > 1:
                collect_args.extend(f"--clip-name={source.name}" for source, _ in sources)
            if preview:
                collect_args.extend(["--preview-upstream", str(upstream)])
                if quality == "ultra":
                    collect_args.extend(["--preview-format", "detail"])
            exported = run_supervised(
                collect_args,
                cwd=job,
                env=native_env,
                log=log,
                control=control,
                idle_limit_s=EXPORT_IDLE_LIMIT_S,
            )
            if exported.exit_code != 0:
                raise subprocess.CalledProcessError(  # noqa: TRY301 - keep the job log context
                    exported.exit_code, collect_args
                )
            exports = json.loads((staged / "exports.json").read_text("utf-8"))
            if (
                ("scene" in exports) != (outputs in {"both", "splat"})
                or ("points" in exports) != (outputs in {"both", "cloud"})
                or ("preview" in exports) != preview
            ):
                raise ValueError(  # noqa: TRY301 - attach this job log to every failure
                    "Validated exports do not match the requested formats."
                )
            if ("scene" in exports and exports["scene"]["vertices"] != result.splats) or (
                "points" in exports and exports["points"]["vertices"] != result.sparse_points
            ):
                raise ValueError(  # noqa: TRY301 - attach this job log to every failure
                    "Validated exports disagree with the native result counts."
                )
            alignment = exports.get("clipAlignment", [])
            if len(sources) > 1 and (
                [row["clip"] for row in alignment] != [source.name for source, _ in sources]
                or sum(row["candidateViews"] for row in alignment) != result.input_images
                or sum(row["registeredViews"] for row in alignment) != result.registered_images
            ):
                raise ValueError(  # noqa: TRY301 - attach this job log to every failure
                    "Clip alignment disagrees with the native reconstruction counts."
                )
            report = {
                "schemaVersion": 1,
                "completedAt": datetime.now(UTC).isoformat(),
                "backend": trainer.key if trainer is not None else DEFAULT_BACKEND,
                **(
                    {"sourceSha256": sources[0][1]}
                    if len(sources) == 1
                    else {
                        "sources": [
                            {"clip": source.name, "sha256": digest} for source, digest in sources
                        ],
                        "clipAlignment": alignment,
                    }
                ),
                "requestedOutputs": outputs,
                "engineBinarySha256": binaries,
                "quality": quality,
                "projection": projection,
                "samplingFps": fps,
                **(
                    {
                        "frameBudget": {
                            "totalBudget": budget_plan.total_budget,
                            "videoBudget": budget_plan.video_budget,
                            "photoFrames": budget_plan.photo_frames,
                            "plannedVideoFrames": budget_plan.total_video_frames,
                            "summary": budget_plan.summary(),
                            "clips": [
                                {
                                    "clip": item.name,
                                    "durationSeconds": round(item.duration_s, 3),
                                    "sourceFps": round(item.source_fps, 4),
                                    "targetFrames": item.target_frames,
                                    "targetFps": item.target_fps,
                                    "frameRemovalFps": item.frame_removal_fps,
                                }
                                for item in budget_plan.allocations
                            ],
                        }
                    }
                    if budget_plan is not None
                    else {}
                ),
                "nativeDurationMs": result.duration_ms,
                "executionPlan": {
                    "gaussianTraining": "skipped" if result.splats == 0 else "completed",
                    "stoppedAfter": "camera-reconstruction" if result.splats == 0 else None,
                },
                "candidateViews": result.input_images,
                "registeredViews": result.registered_images,
                "registrationRatio": result.registered_ratio,
                "coverageNeedsReview": result.limited_coverage
                or any(row["status"] == "unaligned" for row in alignment),
                "coverageReviewBelowRatio": COVERAGE_REVIEW_RATIO,
                "exports": "exports.json",
                "nativeLog": "../native.log",
                "supervision": {
                    "elapsedSeconds": round(supervision.elapsed_s, 1),
                    "longestQuietSeconds": round(supervision.max_idle_s, 1),
                    "idleLimitSeconds": idle_limit_s,
                    "stageStartedAtSeconds": supervision.stages,
                },
                **({"resumedFrom": resumed_from["runId"]} if resumed_from else {}),
            }
            if "preview" in exports:
                report["preview"] = exports["preview"]["path"]
            (staged / "result.json").write_text(
                json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8"
            )
            staged.rename(job / "result")
    except NativeStopped as stopped:
        finish(stopped.reason)
        if trainer is not None:
            raise RunInterrupted(
                f"External trainer stopped. Start a new run.\nLog: {log}", "stopped"
            ) from stopped
        verb = "paused after a safe checkpoint" if stopped.reason == "paused" else "stopped"
        raise RunInterrupted(
            f"Reconstruction {verb}. Completed stages are kept; choose Resume to continue.\n"
            f"Log: {log}",
            stopped.reason,
        ) from stopped
    except NativeHung as hung:
        finish("hung", detail=str(hung))
        raise RunInterrupted(f"Reconstruction stopped: {hung}\nLog: {log}", "hung") from hung
    except (OSError, TypeError, ValueError, subprocess.SubprocessError) as error:
        exit_code = getattr(error, "returncode", None)
        finish("failed", detail=str(error), exitCode=exit_code)
        raise ValueError(f"Reconstruction stopped: {error}\nLog: {log}") from error
    except BaseException:
        finish("interrupted")
        raise
    finish("completed", result=f"runs/{job.name}/result/result.json")
    if on_native_timings is not None and supervision is not None:
        on_native_timings(_native_stage_timings(supervision, resumed=resume))
    if supervision is not None and not resume and trainer is None:
        with contextlib.suppress(OSError):
            record_history(
                timing_history_path(),
                history_key(projection, quality),
                supervision.stages,
                supervision.elapsed_s,
                write=write_json_atomic,
            )
    if on_log is None:
        if result.limited_coverage:
            sys.stderr.write(
                f"Limited coverage: {result.registered_images}/{result.input_images} views "
                "registered. Inspect the scene before relying on whole-recording coverage.\n"
            )
        for index, row in enumerate(alignment, 1):
            if row["status"] == "unaligned":
                sys.stderr.write(f"Clip {index} did not align: {row['clip']}\n")
    return job / "result" / "result.json"


DEFAULT_BACKEND = "ooosplat"


@dataclass(frozen=True)
class BackendRequest:
    """Shared desktop and CLI inputs; an adapter rejects unsupported options."""

    project: Path
    upstream: Path
    fps: float
    quality: str
    projection: str = "perspective"
    outputs: str = "both"
    preview: bool = False
    on_log: Callable[[Path], None] | None = None
    control: RunControl | None = None
    resume: bool = False
    idle_limit_s: float = DEFAULT_IDLE_LIMIT_S
    auto_budget: bool = True
    max_total_frames: int | None = None
    mask_settings: MaskSettings | None = None
    prepared_frames: Path | None = None
    on_phase: Callable[[str, str], None] | None = None
    on_native_timings: Callable[[dict[str, float]], None] | None = None


@dataclass(frozen=True)
class Backend:
    label: str
    run: Callable[[BackendRequest], Path]
    availability: Callable[[], str] = str
    note: str = ""
    can_pause: bool = False
    selectable: bool = True


def _run_colmap(request: BackendRequest, trainer: ExternalTrainer | None = None) -> Path:
    return reconstruct(
        request.project,
        request.upstream,
        request.fps,
        request.quality,
        projection=request.projection,
        outputs=request.outputs,
        preview=request.preview,
        on_log=request.on_log,
        control=request.control,
        resume=request.resume,
        idle_limit_s=request.idle_limit_s,
        auto_budget=request.auto_budget,
        max_total_frames=request.max_total_frames,
        mask_settings=request.mask_settings,
        trainer=trainer,
        on_phase=request.on_phase,
        on_native_timings=request.on_native_timings,
    )


def _run_spirula(request: BackendRequest) -> Path:
    if request.projection != "perspective":
        raise ValueError(
            "Spirula supports perspective video and photos only; "
            "use OOOSplat for stitched 360-degree media."
        )
    if request.resume:
        raise ValueError("Spirula does not support SplatVR checkpoints. Start a new run.")
    if request.mask_settings and request.mask_settings.mode.active:
        raise ValueError("Masking is not supported with Spirula. Turn off masking or use OOOSplat.")
    if request.outputs == "cloud":
        return _run_colmap(request)
    return _run_colmap(request, ExternalTrainer(spirula.ID, spirula.executable(), spirula.train))


def _run_lingbot(request: BackendRequest, *, v2: bool = False) -> Path:
    if request.resume:
        raise ValueError("LingBot-Map cannot resume. Start a new run.")
    if request.mask_settings and request.mask_settings.mode.active:
        raise ValueError("Masking is not supported with LingBot-Map.")
    if request.max_total_frames is not None or not request.auto_budget:
        raise ValueError(
            "Custom frame-budget and enhancement settings are not supported with LingBot-Map."
        )
    if request.on_phase is not None:
        request.on_phase("verify_sources", "Reading and verifying the imported source files")
    sources = project_sources(request.project)
    if request.on_phase is not None:
        request.on_phase("verify_engine", "Locating the local engine files")
    tools = engine_tools(request.upstream)
    if request.on_phase is not None:
        request.on_phase("prepare_engine", "Checking the LingBot-Map model and local runtime")
    return lingbot.run(
        request.project,
        sources,
        tools,
        request.fps,
        request.quality,
        projection=request.projection,
        preview=request.preview,
        upstream=request.upstream if request.preview else None,
        scripts=Path(__file__).resolve().parent,
        package=Path(lingbot.__file__).resolve().parents[1],
        on_log=request.on_log,
        control=request.control,
        outputs=request.outputs,
        idle_limit_s=request.idle_limit_s,
        prepared_frames=request.prepared_frames,
        installation=lingbot_v2.installation() if v2 else None,
        backend_name=lingbot_v2.BACKEND if v2 else "lingbot-map",
        coordinate_world=lingbot_v2.COORDINATES if v2 else lingbot.COORDINATES,
        job_prefix="lingbot-v2" if v2 else "lingbot",
        infer_script="lingbot_v2_infer.py" if v2 else "lingbot_infer.py",
        status_check=lingbot_v2.status if v2 else None,
    )


def _run_lingbot_v2(request: BackendRequest) -> Path:
    return _run_lingbot(request, v2=True)


def _unavailable_hybrid(_request: BackendRequest) -> Path:
    raise ValueError(HYBRID_REASON)


HYBRID_REASON = (
    "Hybrid needs validated LingBot pose alignment against COLMAP (ADR 0003). "
    "Until then OOOSplat makes both the point cloud and splats."
)


def _lingbot_status() -> str:
    return lingbot.status()


BACKENDS = {
    DEFAULT_BACKEND: Backend("OOOSplat · COLMAP + Brush", _run_colmap, can_pause=True),
    "lingbot-map": Backend(
        "LingBot-Map (experimental) · learned poses + Brush",
        _run_lingbot,
        _lingbot_status,
        "LingBot-Map (ADR 0008): perspective video and photos only. "
        "Inspect the result: learned poses have no SfM evidence.",
    ),
    "hybrid": Backend(
        "Hybrid LingBot poses + Brush \u00b7 unavailable",
        _unavailable_hybrid,
        lambda: HYBRID_REASON,
        selectable=False,
    ),
    "lingbot-map-v2": Backend(
        "LingBot-Map v2 (experimental) \u00b7 learned poses + Brush",
        _run_lingbot_v2,
        lingbot_v2.status,
        lingbot_v2.LICENSE_NOTICE,
    ),
    spirula.ID: Backend(
        spirula.LABEL,
        _run_spirula,
        spirula.status,
        "Perspective video and photos only. Uses local Spirula for splats; RGB stays COLMAP.",
    ),
}


def supported_backends() -> tuple[str, ...]:
    """The first macOS release uses the native COLMAP/Brush route only."""
    return (DEFAULT_BACKEND,) if sys.platform == "darwin" else tuple(BACKENDS)


def run_backend(key: str, request: BackendRequest) -> Path:
    backend = BACKENDS.get(key)
    if backend is None:
        raise ValueError(f"Unknown reconstruction backend: {key}")
    if key not in supported_backends():
        raise ValueError(f"{backend.label} is not validated on macOS. Choose OOOSplat.")
    if request.outputs not in {"both", "splat", "cloud"} or (
        request.preview and request.outputs == "cloud"
    ):
        raise ValueError("Choose an output. The HTML preview requires Gaussian splats.")
    return backend.run(request)


REQUESTS = ("pause", "stop")


def request_path(project: Path, kind: str) -> Path:
    return project / "control" / f"{kind}.request"


def request_run_change(project: Path, kind: str) -> Path:
    """Ask a reconstruction running from another terminal to pause or stop (UX-02)."""
    if kind not in REQUESTS:
        raise ValueError(f"Unknown request: {kind}")
    if not (project / "project.json").is_file():
        raise ValueError(f"Not a SplatVR project: {project}")
    path = request_path(project, kind)
    path.parent.mkdir(exist_ok=True)
    path.write_text(datetime.now(UTC).isoformat(), encoding="utf-8")
    return path


def clear_requests(project: Path) -> None:
    for kind in REQUESTS:
        with contextlib.suppress(FileNotFoundError):
            request_path(project, kind).unlink()


def append_log_line(log: Path, line: str) -> None:
    with log.open("a", encoding="utf-8") as stream:
        stream.write(f"{line}\n")


def watch_requests(
    project: Path, control: RunControl, done: threading.Event, interval_s: float = 1.0
) -> None:
    """Turn request files into RunControl requests until the run ends."""
    while not done.wait(interval_s):
        for kind, act in (("stop", control.request_stop), ("pause", control.request_pause)):
            path = request_path(project, kind)
            if path.is_file():
                with contextlib.suppress(FileNotFoundError):
                    path.unlink()
                act()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="Directory created by splatvr-studio import")
    parser.add_argument(
        "--input-folder",
        type=Path,
        help=("Import an entire folder of videos and/or photos into PROJECT before reconstructing"),
    )
    parser.add_argument(
        "--recursive",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="When using --input-folder, scan sub-folders recursively (default: true)",
    )
    parser.add_argument(
        "--no-copy", action="store_true", help="Reference local originals with --input-folder"
    )
    parser.add_argument("--upstream", type=Path, help="Verified local OOOSplat checkout")
    parser.add_argument(
        "--backend",
        choices=[key for key, backend in BACKENDS.items() if backend.selectable],
        default=DEFAULT_BACKEND,
    )
    parser.add_argument("--fps", default=3.0, type=float)
    parser.add_argument(
        "--fixed-fps",
        action="store_true",
        help="Disable proportional cross-clip frame budgeting and sample every clip at --fps",
    )
    parser.add_argument(
        "--max-total-frames",
        type=int,
        help="Override the total video+photo frame budget for multi-source projects",
    )
    parser.add_argument(
        "--quality",
        choices=("fast", "balanced", "high", "ultra"),
        default="fast",
        help="Ultra uses backend-specific reconstruction detail and prefers original PLY preview",
    )
    parser.add_argument("--outputs", choices=("both", "cloud", "splat"), default="both")
    parser.add_argument(
        "--projection",
        choices=("perspective", "equirectangular"),
        default="perspective",
        help="Select equirectangular for a stitched, monoscopic 360° MP4",
    )
    parser.add_argument(
        "--preview", action="store_true", help="Include a self-contained offline preview"
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Continue the newest stopped, paused or failed run from its checkpoints",
    )
    parser.add_argument(
        "--idle-limit",
        type=float,
        default=DEFAULT_IDLE_LIMIT_S,
        help="Seconds without any CPU, disk or log activity before a run counts as hung",
    )
    parser.add_argument(
        "--mask-people",
        default="off",
        metavar="MODE",
        help="off | filmer-cone | filmer | people | both (default: off)",
    )
    parser.add_argument("--nadir-angle", type=float, default=22.0)
    parser.add_argument("--mask-model", choices=("fast", "accurate"), default="fast")
    parser.add_argument("--mask-dilation", type=int, default=16)
    requests = parser.add_mutually_exclusive_group()
    requests.add_argument(
        "--pause",
        action="store_true",
        help="Ask the run already going for PROJECT to pause after its next safe checkpoint",
    )
    requests.add_argument(
        "--stop", action="store_true", help="Ask the run already going for PROJECT to stop"
    )
    args = parser.parse_args()
    if args.no_copy and args.input_folder is None:
        parser.error("--no-copy requires --input-folder")
    if args.pause or args.stop:
        kind = "pause" if args.pause else "stop"
        try:
            request_run_change(args.project, kind)
        except (OSError, ValueError) as error:
            sys.stderr.write(f"{error}\n")
            return 1
        sys.stdout.write(
            "Pause requested: the run pauses after its next safe checkpoint; continue it with"
            " --resume.\n"
            if kind == "pause"
            else "Stop requested: the run stops and keeps its checkpoints.\n"
        )
        return 0
    if args.upstream is None:
        parser.error("--upstream is required to run a reconstruction")
    if args.input_folder is not None:
        from splatvr_studio.sources import import_collection

        try:
            tools = engine_tools(local_path(args.upstream))
            import_collection(
                [args.input_folder],
                args.project,
                recursive=args.recursive,
                executable=str(tools["ffprobe"]),
                copy_sources=not args.no_copy,
            )
        except (OSError, ValueError) as error:
            sys.stderr.write(f"{error}\n")
            return 1
    control, done = RunControl(), threading.Event()
    with contextlib.suppress(OSError):
        clear_requests(args.project)
    threading.Thread(target=watch_requests, args=(args.project, control, done), daemon=True).start()
    try:
        result = run_backend(
            args.backend,
            BackendRequest(
                args.project,
                args.upstream,
                args.fps,
                args.quality,
                preview=args.preview,
                projection=args.projection,
                outputs=args.outputs,
                resume=args.resume,
                idle_limit_s=args.idle_limit,
                control=control,
                auto_budget=not args.fixed_fps,
                max_total_frames=args.max_total_frames,
                mask_settings=parse_mask_settings(
                    mode=args.mask_people,
                    nadir_angle=args.nadir_angle,
                    mask_model=args.mask_model,
                    dilation=args.mask_dilation,
                ),
            ),
        )
        sys.stdout.write(f"{result}\n")
    except (RunInterrupted, lingbot.LingBotInterrupted) as error:
        sys.stderr.write(f"{error}\n")
        return 75
    except (OSError, TypeError, ValueError) as error:
        sys.stderr.write(f"{error}\n")
        return 1
    except KeyboardInterrupt:
        sys.stderr.write("Reconstruction interrupted. Checkpoints are kept; use --resume.\n")
        return 130
    finally:
        done.set()
    return 0


if __name__ == "__main__":
    sys.exit(main())
