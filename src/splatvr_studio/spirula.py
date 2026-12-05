"""Offline Spirula trainer adapter for the COLMAP reconstruction pipeline."""

from __future__ import annotations

import json
import os
from pathlib import Path

from .local_files import local_path
from .native_process import DEFAULT_IDLE_LIMIT_S, RunControl, run_supervised
from .ply import validate_ply
from .sparse_only import MODEL_FILES, authoritative_model

ID = "spirula"
LABEL = "Spirulae-Splat (experimental) · COLMAP + Spirula"
INSTALL_HELP = "Set SPLATVR_SPIRULA_EXE to the absolute path of a local spirula.exe."
PRESETS = {
    "fast": (3000, 250_000),
    "balanced": (7000, 750_000),
    "high": (15000, 1_500_000),
    "ultra": (30000, 3_000_000),
}


def executable() -> Path:
    default = Path(os.environ.get("LOCALAPPDATA") or Path.home())
    default = (
        default / "SplatVR Studio" / "spirula" / ("spirula.exe" if os.name == "nt" else "spirula")
    )
    raw = os.environ.get("SPLATVR_SPIRULA_EXE", str(default)).strip()
    if not raw or not Path(raw).is_absolute():
        raise FileNotFoundError(INSTALL_HELP)
    path = local_path(Path(raw))
    if path.name.lower() not in ("spirula.exe", "spirula") or not path.is_file():
        raise FileNotFoundError(INSTALL_HELP)
    return path


def status() -> str:
    try:
        executable()
    except (OSError, ValueError) as error:
        return str(error)
    return ""


def command(binary: Path, run: Path, output: Path, quality: str) -> list[str]:
    iterations, cap = PRESETS[quality]
    # The original COLMAP point frame is preserved by the points training frame.
    return [
        str(binary),
        "train",
        "3dgs",
        "--data",
        str(run / "work"),
        "--data-format",
        "colmap",
        "--colmap-recon-dir",
        str(authoritative_model(run)),
        "--image-dir",
        "colmap_frames",
        "--disable-viewer",
        "true",
        "--num-iterations",
        str(iterations),
        "--steps-per-save",
        str(iterations),
        "--output-dir-prefix",
        str(output.parent),
        "--output-dir-name",
        output.name,
        "--load-depths",
        "false",
        "--load-normals",
        "false",
        "--auto-scale-poses",
        "false",
        "--cap-max",
        str(cap),
    ]


def train(
    binary: Path,
    run: Path,
    output: Path,
    quality: str,
    *,
    env: dict[str, str],
    log: Path,
    control: RunControl | None,
    idle_limit_s: float = DEFAULT_IDLE_LIMIT_S,
) -> tuple[Path, int]:
    run, output = local_path(run), local_path(output)
    model = authoritative_model(run)
    if not local_path(run / "work/colmap_frames").is_dir() or not all(
        local_path(model / name).is_file() for name in MODEL_FILES
    ):
        raise ValueError("Spirula needs the registered COLMAP model and matching image files.")
    if output.exists():
        raise FileExistsError(output)
    with log.open("a", encoding="utf-8") as stream:
        stream.write("\n66.00% TrainingSplats: Training Gaussian splats with Spirula\n")
    report = run_supervised(
        command(binary, run, output, quality),
        cwd=output.parent,
        env=env,
        log=log,
        control=control,
        idle_limit_s=idle_limit_s,
    )
    if report.outcome != "completed" or report.exit_code != 0:
        raise ValueError(f"Spirula training failed (exit {report.exit_code}).")
    iterations, _ = PRESETS[quality]
    # The requested fork writes a numbered final checkpoint. Newer Spirula
    # Studio uses a flattened output and publishes a run status sidecar.
    scene = local_path(output / f"step-{iterations:09d}.ckpt" / "splat.ply")
    if not scene.is_file():
        scene = local_path(output / f"{output.name}.ply")
        if scene.is_file():
            check_flat_output(output, iterations)
    if not scene.is_file():
        raise FileNotFoundError("Spirula did not write the final Gaussian checkpoint.")
    return scene, validate_ply(scene, "gaussian").vertices


def check_flat_output(output: Path, iterations: int) -> None:
    report = json.loads(local_path(output / "run.json").read_text("utf-8"))
    matrix = json.loads(local_path(output / "scene_transform.json").read_text("utf-8"))
    if (
        not isinstance(report, dict)
        or report.get("status") != "completed"
        or report.get("final_step") != iterations
    ):
        raise ValueError("Spirula did not finish training.")
    identity = [[int(i == j) for j in range(4)] for i in range(4)]
    transform = matrix.get("train_from_world") if isinstance(matrix, dict) else None
    if not isinstance(transform, dict) or transform.get("matrix_4x4") != identity:
        raise ValueError("Spirula changed the COLMAP coordinate frame; refusing misaligned export.")
