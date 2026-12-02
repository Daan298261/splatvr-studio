"""Optional LingBot-Map backend: learned camera poses and a point seed, then Brush splats.

Apache-2.0 code and publisher checkpoint are installed once on request (never bundled) and run
fully offline afterwards. See ADR 0008; the evaluation gates in ADR 0003 still apply.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import sys
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from .local_files import local_path
from .native_process import NativeHung, NativeStopped, RunControl, run_supervised
from .ply import PlyInfo, validate_ply
from .resources import free_vram_mib, vram_preflight_warning

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

SOURCE_COMMIT = "b9dd1b1de535e6d36e777fb42b8433c781bfd783"
SOURCE_URL = f"https://codeload.github.com/Robbyant/lingbot-map/zip/{SOURCE_COMMIT}"
SOURCE_SHA256 = "2192df500209e51dd0a6364e1aef4109f299de8df3f5713f2b548d22de181fc7"
MODEL_REVISION = "e8984048a940fbdfa19909f8cc0c0ad834c1ee5a"
CHECKPOINT = "lingbot-map.pt"
CHECKPOINT_URL = (
    f"https://huggingface.co/robbyant/lingbot-map/resolve/{MODEL_REVISION}/{CHECKPOINT}"
)
CHECKPOINT_BYTES = 4_632_303_465
CHECKPOINT_SHA256 = "ee665103348e07e6b826d529b8e61de8f413d5432a4f2e84970d6c8fd2e1cd72"
TORCH_INDEX = "https://download.pytorch.org/whl/cu128"
# The measured LING-01 environment (docs/LINGBOT-MAP-EVIDENCE.md); no viewer, sky masking or
# FlashInfer (ADR 0003 offline gates). OpenCV is only used by the upstream viewer code, and its
# 4.12 wheel conflicts with numpy 2.4, so it is not installed.
REQUIREMENTS = (
    "torch==2.11.0+cu128",
    "torchvision==0.26.0+cu128",
    "numpy==2.4.6",
    "pillow==12.3.0",
    "einops==0.8.2",
    "safetensors==0.8.0",
    "scipy==1.17.1",
    "tqdm==4.70.0",
    "huggingface-hub==0.36.2",
)
MARKER_SCHEMA = 1
# Brush steps and maximum resolution per preset, as in the native OOOSplat recipe.
QUALITY = {"fast": (8000, 1200), "balanced": (15000, 1600), "high": (30000, 2000)}


@dataclass(frozen=True)
class BrushPreset:
    total_steps: int
    max_resolution: int
    max_splats: int
    refine_every: int
    growth_grad_threshold: float
    growth_select_fraction: float
    growth_stop_iter: int


QUALITY_PRESETS: dict[str, BrushPreset] = {
    "fast": BrushPreset(8000, 1200, 750_000, 200, 0.0025, 0.10, 6000),
    "balanced": BrushPreset(15000, 1600, 1_500_000, 200, 0.0020, 0.12, 11250),
    "high": BrushPreset(30000, 2000, 2_500_000, 200, 0.0015, 0.18, 22500),
}
BATCH_CACHE_SIZE = "2GiB"
MIN_RECOMMENDED_VRAM_MIB = 6144
# Bounded streaming cache that stayed within the 16 GB card in LING-01.
MAX_FRAMES = 400
IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png")
COORDINATES = "lingbot-map-prediction"
NOT_INSTALLED = (
    "LingBot-Map is not installed. Choose it again to download it once (about 9 GB:"
    " PyTorch CUDA and the 4.6 GB Apache-2.0 checkpoint); it then runs offline."
)


def home() -> Path:
    override = os.environ.get("SPLATVR_LINGBOT_HOME")
    if override:
        return Path(override)
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "SplatVR Studio" / "lingbot-map"


@dataclass(frozen=True)
class Installation:
    root: Path

    @property
    def python(self) -> Path:
        return self.root / "env" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")

    @property
    def source(self) -> Path:
        return self.root / "source"

    @property
    def checkpoint(self) -> Path:
        return self.root / "weights" / CHECKPOINT

    @property
    def marker(self) -> Path:
        return self.root / "installed.json"


def status(installation: Installation | None = None) -> str:
    """Empty when LingBot-Map can run offline; otherwise the reason it cannot."""
    inst = installation or Installation(home())
    try:
        marker = json.loads(local_path(inst.marker).read_text("utf-8"))
    except (OSError, ValueError):
        return NOT_INSTALLED
    if not isinstance(marker, dict) or (
        marker.get("schemaVersion"),
        marker.get("sourceCommit"),
        marker.get("checkpointSha256"),
    ) != (MARKER_SCHEMA, SOURCE_COMMIT, CHECKPOINT_SHA256):
        return "The LingBot-Map installation is from another version. Choose it to reinstall."
    if (
        not local_path(inst.python).is_file()
        or not local_path(inst.source / "lingbot_map/__init__.py").is_file()
    ):
        return "The LingBot-Map installation is incomplete. Choose it to reinstall."
    try:
        size = local_path(inst.checkpoint).stat().st_size
    except OSError:
        size = -1
    if size != CHECKPOINT_BYTES:
        return "The LingBot-Map checkpoint is missing or incomplete. Choose it to reinstall."
    return ""


def check_request(sources: Sequence[tuple[Path, str]], projection: str, fps: float) -> None:
    if projection != "perspective":
        raise ValueError(
            "LingBot-Map supports perspective video and photos only (ADR 0003); use OOOSplat"
            " for 360° panoramas."
        )
    if len(sources) != 1:
        raise ValueError("LingBot-Map reconstructs one video or photo set at a time.")
    if not math.isfinite(fps) or not 0.1 <= fps <= 30:
        raise ValueError("Choose a frame sampling rate from 0.1 to 30 FPS.")


def opengl_c2w(w2c: Sequence[Sequence[float]]) -> list[list[float]]:
    """OpenCV world-to-camera [R|t] to the Nerfstudio OpenGL camera-to-world matrix.

    C2W = [Rᵀ | -Rᵀt]; OpenGL flips the camera Y and Z axes (ADR 0003 camera contract).
    """
    rotation = [[float(w2c[row][col]) for col in range(3)] for row in range(3)]
    translation = [float(w2c[row][3]) for row in range(3)]
    inverse = [[rotation[col][row] for col in range(3)] for row in range(3)]
    centre = [-sum(inverse[row][k] * translation[k] for k in range(3)) for row in range(3)]
    flip = (1.0, -1.0, -1.0)
    matrix = [
        [inverse[row][col] * flip[col] for col in range(3)] + [centre[row]] for row in range(3)
    ]
    if not all(math.isfinite(value) for line in matrix for value in line):
        raise ValueError("LingBot-Map returned a non-finite camera pose.")
    return [*matrix, [0.0, 0.0, 0.0, 1.0]]


def transforms_document(
    names: Sequence[str],
    w2c: Sequence[Sequence[Sequence[float]]],
    intrinsics: Sequence[Sequence[Sequence[float]]],
    size: tuple[int, int],
    seed: str = "points.ply",
) -> dict[str, object]:
    """A Nerfstudio transforms.json for the pinned OOOBrush reader, one camera per frame."""
    if not len(names) == len(w2c) == len(intrinsics) or not names:
        raise ValueError("LingBot-Map returned mismatched frames and cameras.")
    width, height = size
    frames = []
    for name, pose, k in zip(names, w2c, intrinsics, strict=True):
        fx, fy, cx, cy = (float(k[0][0]), float(k[1][1]), float(k[0][2]), float(k[1][2]))
        if not (fx > 0 and fy > 0 and math.isfinite(cx) and math.isfinite(cy)):
            raise ValueError(f"LingBot-Map returned invalid intrinsics for {name}.")
        frames.append(
            {
                "file_path": f"images/{name}",
                "transform_matrix": opengl_c2w(pose),
                "fl_x": fx,
                "fl_y": fy,
                "cx": cx,
                "cy": cy,
                "w": width,
                "h": height,
            }
        )
    return {"ply_file_path": seed, "frames": frames}


def frame_command(ffmpeg: Path, video: Path, frames: Path, fps: float) -> list[str]:
    return [
        str(ffmpeg),
        "-hide_banner",
        "-nostdin",
        "-loglevel",
        "error",
        "-i",
        str(video),
        "-vf",
        f"fps={fps:g}",
        "-q:v",
        "2",
        str(frames / "%06d.jpg"),
    ]


def infer_command(
    inst: Installation, script: Path, package: Path, frames: Path, dataset: Path
) -> list[str]:
    return [
        str(inst.python),
        "-I",
        str(script),
        "--source",
        str(inst.source),
        "--package",
        str(package),
        "--checkpoint",
        str(inst.checkpoint),
        "--frames",
        str(frames),
        "--dataset",
        str(dataset),
    ]


def vram_max_splats(quality: str, available_vram_mib: int | None) -> int:
    """Cap LingBot-Map Brush splat budget using preset defaults and free VRAM headroom."""
    preset = QUALITY_PRESETS[quality]
    if available_vram_mib is None:
        return preset.max_splats
    if available_vram_mib < 6144:
        vram_cap = 750_000
    elif available_vram_mib < 10240:
        vram_cap = 1_250_000
    elif available_vram_mib < 14336:
        vram_cap = 2_000_000
    else:
        vram_cap = preset.max_splats
    return min(preset.max_splats, vram_cap)


def brush_command(
    brush: Path,
    dataset: Path,
    output: Path,
    quality: str,
    *,
    available_vram_mib: int | None = None,
) -> list[str]:
    preset = QUALITY_PRESETS[quality]
    max_splats = vram_max_splats(quality, available_vram_mib)
    return [
        str(brush),
        "--total-train-iters",
        str(preset.total_steps),
        "--max-resolution",
        str(preset.max_resolution),
        "--max-splats",
        str(max_splats),
        "--refine-every",
        str(preset.refine_every),
        "--growth-grad-threshold",
        str(preset.growth_grad_threshold),
        "--growth-select-fraction",
        str(preset.growth_select_fraction),
        "--growth-stop-iter",
        str(preset.growth_stop_iter),
        "--max-scene-batch-cache-size",
        BATCH_CACHE_SIZE,
        "--export-every",
        str(preset.total_steps),
        "--export-path",
        str(output),
        "--export-name",
        "scene.ply",
        str(dataset),
    ]


def offline_env() -> dict[str, str]:
    env = dict(os.environ)
    env.update(
        {
            "HF_HUB_OFFLINE": "1",
            "TRANSFORMERS_OFFLINE": "1",
            "PYTHONNOUSERSITE": "1",
            "PYTHONUTF8": "1",
            "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True",
            # Brush is silent without this; its export lines show training is alive.
            "RUST_LOG": "info",
        }
    )
    return env


def stage_frames(
    source: Path, frames: Path, fps: float, ffmpeg: Path, step: Callable[[list[str]], None]
) -> list[str]:
    frames.mkdir(parents=True)
    if source.is_dir():
        images = sorted(path for path in source.iterdir() if path.suffix.lower() in IMAGE_SUFFIXES)
        for index, image in enumerate(images, 1):
            shutil.copyfile(image, frames / f"{index:06d}{image.suffix.lower()}")
    else:
        step(frame_command(ffmpeg, source, frames, fps))
    names = sorted(path.name for path in frames.iterdir())
    if len(names) < 2:
        raise ValueError("LingBot-Map needs at least two frames; raise the sampling rate.")
    if len(names) > MAX_FRAMES:
        raise ValueError(
            f"{len(names)} frames exceed the LingBot-Map limit of {MAX_FRAMES}; lower the FPS."
        )
    return names


def _link_or_copy(source: Path, target: Path) -> None:
    try:
        os.link(source, target)
    except OSError:
        shutil.copyfile(source, target)


def _file_sha256(path: Path) -> str:
    with local_path(path).open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def run(
    project: Path,
    sources: Sequence[tuple[Path, str]],
    tools: dict[str, Path],
    fps: float,
    quality: str,
    *,
    projection: str = "perspective",
    preview: bool = False,
    upstream: Path | None = None,
    scripts: Path,
    package: Path,
    installation: Installation | None = None,
    on_log: Callable[[Path], None] | None = None,
    control: RunControl | None = None,
    supervise: Callable[..., object] = run_supervised,
    vram_mib_probe: Callable[[], int | None] = free_vram_mib,
    vram_warning_probe: Callable[[], str | None] | None = None,
) -> Path:
    """Run LingBot-Map then Brush into runs/<id>/result; returns its result.json."""
    inst = installation or Installation(home())
    problem = status(inst)
    if problem:
        raise ValueError(problem)
    check_request(sources, projection, fps)
    if quality not in QUALITY:
        raise ValueError("Choose the Quick, Balanced or Quality preset.")
    preview_upstream: Path | None = None
    if preview:
        if upstream is None:
            raise ValueError("Building an offline preview requires a verified OOOSplat checkout.")
        preview_upstream = local_path(upstream)
        if not local_path(preview_upstream / ".cache/html-viewer/runtime.js").is_file():
            raise FileNotFoundError("Build the offline viewer with npm run build:html-viewer.")
    control = control or RunControl()
    project = local_path(project)
    job = project / "runs" / f"lingbot-{uuid.uuid4().hex[:12]}"
    work, staged = job / "work", job / "result.partial"
    dataset = work / "dataset"
    staged.mkdir(parents=True)
    log = job / "native.log"
    log.touch()
    if on_log is not None:
        on_log(log)
    env = offline_env()

    def note(percent: int, stage: str, text: str) -> None:
        with log.open("a", encoding="utf-8") as stream:
            stream.write(f"{percent}% {stage}: {text}\n")

    def step(command: list[str]) -> None:
        try:
            report = supervise(
                command,
                cwd=work,
                env=env,
                log=log,
                control=control,
                finish_when=control.pause.is_set,
            )
        except NativeStopped as stopped:
            raise LingBotInterrupted(
                "stopped", f"LingBot-Map run stopped.\nLog: {log}"
            ) from stopped
        except NativeHung as hung:
            raise LingBotInterrupted("hung", f"LingBot-Map stopped: {hung}\nLog: {log}") from hung
        outcome = getattr(report, "outcome", "failed")
        if outcome == "finished-early":
            raise LingBotInterrupted(
                "stopped", f"LingBot-Map runs cannot pause, so it stopped.\nLog: {log}"
            )
        if outcome != "completed":
            raise ValueError(f"A LingBot-Map step failed ({Path(command[0]).name}). Log: {log}")

    started = datetime.now(UTC)
    work.mkdir(parents=True, exist_ok=True)
    warning = (
        vram_warning_probe()
        if vram_warning_probe is not None
        else vram_preflight_warning(low_free_mib=MIN_RECOMMENDED_VRAM_MIB)
    )
    if warning:
        with log.open("a", encoding="utf-8") as stream:
            stream.write(f"Preflight warning: {warning}\n")
    source = local_path(sources[0][0])
    note(2, "ExtractingFrames", "Extracting frames for LingBot-Map")
    names = stage_frames(source, work / "frames", fps, tools["ffmpeg"], step)
    note(15, "Reconstructing", f"LingBot-Map is estimating {len(names)} camera poses")
    step(infer_command(inst, scripts / "lingbot_infer.py", package, work / "frames", dataset))
    summary = json.loads((work / "lingbot.json").read_text("utf-8"))
    available_vram = vram_mib_probe()
    note(35, "TrainingSplats", "Training Gaussian splats with Brush from LingBot-Map poses")
    step(brush_command(tools["brush"], dataset, staged, quality, available_vram_mib=available_vram))
    note(97, "Exporting", "Validating exports")
    scene_info = validate_ply(staged / "scene.ply", "gaussian")
    _link_or_copy(dataset / "points.ply", staged / "points_predicted.ply")
    points_info = validate_ply(staged / "points_predicted.ply", "sparse")

    def entry(path: str, kind: str, info: PlyInfo) -> dict[str, object]:
        return {
            "path": path,
            "format": kind,
            "vertices": info.vertices,
            "sha256": info.sha256,
            "minimum": list(info.minimum),
            "maximum": list(info.maximum),
        }

    exports: dict[str, object] = {
        "schemaVersion": 1,
        "backend": "lingbot-map",
        "coordinateFrame": {"world": COORDINATES, "scale": "arbitrary"},
        "scene": entry("scene.ply", "gaussian-ply", scene_info),
        "points": entry("points_predicted.ply", "lingbot-predicted-rgb-ply", points_info),
    }
    if preview_upstream is not None:
        note(98, "Exporting", "Building offline HTML preview with LingBot-Map minimap")
        python = Path(sys.executable)
        if python.name.lower() == "pythonw.exe":
            python = python.with_name("python.exe")
        preview_path = staged / "preview.html"
        step(
            [
                str(python),
                "-B",
                str(scripts / "build-poc-preview.py"),
                str(preview_upstream),
                str(staged / "scene.ply"),
                str(dataset),
                str(preview_path),
                "--lingbot-dataset",
                "--splat-count",
                str(scene_info.vertices),
            ]
        )
        exports["preview"] = {
            "path": preview_path.name,
            "format": "offline-html",
            "sha256": _file_sha256(preview_path),
        }
    report: dict[str, object] = {
        "schemaVersion": 1,
        "backend": "lingbot-map",
        "completedAt": datetime.now(UTC).isoformat(),
        "sourceSha256": sources[0][1],
        "requestedOutputs": "both",
        "quality": quality,
        "projection": projection,
        "samplingFps": fps,
        "lingbot": {
            "sourceCommit": SOURCE_COMMIT,
            "modelRevision": MODEL_REVISION,
            "checkpointSha256": CHECKPOINT_SHA256,
            **summary,
        },
        "candidateViews": len(names),
        "registeredViews": int(summary.get("cameras", 0)),
        "registrationRatio": int(summary.get("cameras", 0)) / len(names),
        # Learned poses carry no SfM track evidence (ADR 0003): always inspect the scene.
        "coverageNeedsReview": True,
        "exports": "exports.json",
        "nativeLog": "../native.log",
        "supervision": {"elapsedSeconds": round((datetime.now(UTC) - started).total_seconds(), 1)},
    }
    if "preview" in exports:
        report["preview"] = "preview.html"
    (staged / "exports.json").write_text(json.dumps(exports, indent=2) + "\n", encoding="utf-8")
    (staged / "result.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    staged.rename(job / "result")
    note(100, "Exporting", "LingBot-Map export complete")
    return job / "result" / "result.json"


class LingBotInterrupted(ValueError):
    def __init__(self, status: str, message: str) -> None:
        super().__init__(message)
        self.status = status
