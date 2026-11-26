"""Run local perspective or stitched 360° reconstruction on an imported project."""

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from splatvr_studio.local_files import local_path
from splatvr_studio.media import probe_video
from splatvr_studio.reconstruction import (
    COVERAGE_REVIEW_RATIO,
    file_sha256,
    project_sources,
    read_native_result,
    validate_erp_video,
)


def check_source_snapshot(source: Path, expected: str) -> None:
    if file_sha256(source) != expected:
        raise ValueError("Imported source changed while creating the reconstruction snapshot.")


def run_native(command: list[str], root: Path, env: dict[str, str], log: Path) -> None:
    try:
        with log.open("wb") as output:
            subprocess.run(
                command,
                cwd=root,
                env=env,
                stdout=output,
                stderr=subprocess.STDOUT,
                check=True,
                timeout=1800,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
    except subprocess.CalledProcessError as error:
        with log.open("rb") as diagnostic:
            size = diagnostic.seek(0, 2)
            diagnostic.seek(max(0, size - 64 * 1024))
            tail = diagnostic.read()
        if b"TASK_BUSY: Generation execution is locked" in tail:
            raise ValueError(
                "Another local OOOSplat reconstruction is running. Retry when it ends."
            ) from error
        if (
            b"No good initial image pair found" in tail
            and b"Failed to create any sparse model" in tail
        ):
            raise ValueError(
                "COLMAP could not establish an initial camera pair. "
                "Try moving the camera through the scene while recording overlapping views. "
                "Rotating in place may provide too little parallax."
            ) from error
        raise


def engine_tools(upstream: Path) -> dict[str, Path]:
    engines = upstream / "engines"
    tools = {
        "ooosplatCli": local_path(upstream / "src-tauri/target/debug/splatstudio.exe"),
        "colmap": local_path(engines / "colmap/bin/colmap.exe"),
        "ffprobe": local_path(engines / "ffmpeg/ffprobe.exe"),
        "ffmpeg": local_path(engines / "ffmpeg/ffmpeg.exe"),
        "brush": local_path(engines / "brush/brush_app.exe"),
    }
    if any(not path.is_file() for path in tools.values()):
        raise FileNotFoundError("The local reconstruction engine is missing or incomplete.")
    return tools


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
) -> Path:
    if not math.isfinite(fps) or not 0.1 <= fps <= 30:
        raise ValueError("Choose a frame sampling rate from 0.1 to 30 FPS.")
    if outputs not in {"cloud", "splat", "both"} or (preview and outputs == "cloud"):
        raise ValueError("Choose an output. The HTML preview requires Gaussian splats.")
    project, upstream = local_path(project), local_path(upstream)
    sources = project_sources(project)
    if len(sources) > 1 and projection != "perspective":
        raise ValueError("Multi-clip projects currently use Perspective for static scenes.")
    engines = local_path(upstream / "engines")
    tools = engine_tools(upstream)
    cli, colmap, ffprobe = tools["ooosplatCli"], tools["colmap"], tools["ffprobe"]
    if preview and not local_path(upstream / ".cache/html-viewer/runtime.js").is_file():
        raise FileNotFoundError("Build the offline viewer with npm run build:html-viewer.")
    binaries = {name: file_sha256(path) for name, path in tools.items()}
    profile = os.environ.get("LOCALAPPDATA")
    if not profile:
        raise OSError("Reconstruction requires the local Windows user Temp directory.")
    scratch_root = local_path(Path(profile) / "Temp")
    if not scratch_root.is_dir():
        raise FileNotFoundError("The local Windows user Temp directory is missing.")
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

    try:
        with TemporaryDirectory(prefix=".publish-", dir=job) as workspace:
            staged = Path(workspace) / "output"
            # Keep long Windows engine paths away from deep project locations.
            with TemporaryDirectory(prefix="svr-", dir=scratch_root) as scratch:
                root = local_path(Path(scratch))
                native = root / "native"
                native.mkdir()
                staged_sources = []
                for index, (source, digest) in enumerate(sources, 1):
                    staged_source = root / (
                        source.name if len(sources) == 1 else f"{index:04d}{source.suffix.lower()}"
                    )
                    shutil.copyfile(source, staged_source)
                    check_source_snapshot(staged_source, digest)
                    metadata = probe_video(staged_source, executable=str(ffprobe))
                    if projection == "equirectangular":
                        validate_erp_video(staged_source, metadata)
                    staged_sources.append(str(staged_source))
                native_env = {**os.environ, "TMP": str(root), "TEMP": str(root)}
                command = [
                    str(cli),
                    "--engine-dir",
                    str(engines),
                    "generate",
                    "--projects-root",
                    str(native),
                    "--quality",
                    quality,
                    "--video-projection",
                    projection,
                    "--frame-sampling-fps",
                    str(fps),
                    *staged_sources,
                ]
                run_native(command, native, native_env, log)
                result = read_native_result(log, native)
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
                if len(sources) > 1:
                    collect_args.extend(f"--clip-name={source.name}" for source, _ in sources)
                if preview:
                    collect_args.extend(["--preview-upstream", str(upstream)])
                with log.open("ab") as output:
                    subprocess.run(
                        collect_args,
                        env=native_env,
                        stdout=output,
                        stderr=subprocess.STDOUT,
                        check=True,
                        timeout=360,
                        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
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
                "nativeDurationMs": result.duration_ms,
                "candidateViews": result.input_images,
                "registeredViews": result.registered_images,
                "registrationRatio": result.registered_ratio,
                "coverageNeedsReview": result.limited_coverage
                or any(row["status"] == "unaligned" for row in alignment),
                "coverageReviewBelowRatio": COVERAGE_REVIEW_RATIO,
                "exports": "exports.json",
                "nativeLog": "../native.log",
            }
            if "preview" in exports:
                report["preview"] = exports["preview"]["path"]
            (staged / "result.json").write_text(
                json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8"
            )
            staged.rename(job / "result")
    except (OSError, TypeError, ValueError, subprocess.SubprocessError) as error:
        raise ValueError(f"Reconstruction stopped: {error}\nLog: {log}") from error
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="Directory created by splatvr-studio import")
    parser.add_argument(
        "--upstream", required=True, type=Path, help="Verified local OOOSplat checkout"
    )
    parser.add_argument("--fps", default=3.0, type=float)
    parser.add_argument("--quality", choices=("fast", "balanced", "high"), default="fast")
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
    args = parser.parse_args()
    try:
        result = reconstruct(
            args.project,
            args.upstream,
            args.fps,
            args.quality,
            preview=args.preview,
            projection=args.projection,
            outputs=args.outputs,
        )
        sys.stdout.write(f"{result}\n")
    except (OSError, TypeError, ValueError) as error:
        sys.stderr.write(f"{error}\n")
        return 1
    except KeyboardInterrupt:
        sys.stderr.write("Reconstruction interrupted. Earlier results are preserved.\n")
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
