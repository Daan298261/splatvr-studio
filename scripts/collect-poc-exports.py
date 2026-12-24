"""Collect distinct, validated PLY exports from a completed native run."""

import argparse
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

from splatvr_studio.clip_alignment import alignment_report
from splatvr_studio.local_files import local_path
from splatvr_studio.ply import validate_ply
from splatvr_studio.room_scale import colmap_bin_camera_centers


def _link_or_copy(source: Path, target: Path) -> None:
    try:
        os.link(source, target)
    except OSError:
        shutil.copyfile(source, target)


def sha256(path: Path) -> str:
    with local_path(path).open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def convert_model(colmap: Path, model: Path, output: Path, format_name: str) -> None:
    subprocess.run(
        [
            str(colmap),
            "model_converter",
            "--input_path",
            str(model),
            "--output_path",
            str(output),
            "--output_type",
            format_name,
        ],
        cwd=output.parent,
        check=True,
        timeout=120,
    )


def build_preview(
    upstream: Path,
    colmap: Path,
    model: Path,
    workspace: Path,
    scene: Path,
    *,
    panorama: bool,
    splat_count: int | None = None,
    preview_format: str = "auto",
    panorama_manifest: Path | None = None,
    minimap_colmap: Path | None = None,
    clip_names: list[str] | None = None,
) -> dict[str, str]:
    text_model = workspace / "camera-model"
    text_model.mkdir()
    convert_model(colmap, model, text_model, "TXT")
    preview = scene.with_name("preview.html")
    builder = Path(__file__).with_name("build-poc-preview.py")
    subprocess.run(
        [
            sys.executable,
            "-B",
            str(builder),
            str(upstream),
            str(scene),
            str(text_model),
            str(preview),
            "--colmap-text",
            "--preview-format",
            preview_format,
            *(["--panorama-front"] if panorama else []),
            *(["--splat-count", str(splat_count)] if splat_count is not None else []),
            *(["--panorama-manifest", str(panorama_manifest)] if panorama_manifest else []),
            *(["--minimap-colmap", str(minimap_colmap)] if minimap_colmap is not None else []),
            *(f"--clip-name={name}" for name in (clip_names or [])),
        ],
        check=True,
        timeout=300,
    )
    return {"path": preview.name, "format": "offline-html", "sha256": sha256(preview)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument(
        "colmap", type=Path, help="Trusted executable from the verified engine bundle"
    )
    parser.add_argument("output", type=Path)
    parser.add_argument("--outputs", choices=("both", "cloud", "splat"), default="both")
    parser.add_argument("--external-scene", type=Path, help="Validated external trainer PLY")
    parser.add_argument("--clip-name", action="append", default=[])
    parser.add_argument(
        "--projection", choices=("perspective", "equirectangular"), default="perspective"
    )
    parser.add_argument(
        "--preview-upstream", type=Path, help="Verified checkout with offline viewer assets"
    )
    parser.add_argument(
        "--preview-format",
        choices=("auto", "sog", "compressed-ply", "ply", "detail"),
        default="auto",
        help="Embedded splat format for preview.html",
    )
    args = parser.parse_args()
    if args.outputs == "cloud" and args.preview_upstream is not None:
        parser.error("The HTML preview requires Gaussian splats.")
    run, colmap, output = map(local_path, (args.run, args.colmap, args.output))
    colmap_name = "colmap" if sys.platform == "darwin" else "colmap.exe"
    if colmap.name.lower() != colmap_name or not colmap.is_file():
        raise ValueError(f"The verified local engine bundle must contain {colmap_name}.")
    if output.exists():
        raise FileExistsError(output)
    source = local_path(args.external_scene or run / "final.ply")
    coverage_model = local_path(run / "work/colmap/authoritative")
    training_model = (
        coverage_model
        if args.external_scene is not None
        else local_path(run / "work/brush/dataset/sparse/0")
    )
    # Native ERP Brush trains in a derived COLMAP frame. Publish its matching
    # poses/cloud, not the ERP model used to report registration coverage.
    use_training_frame = (
        args.projection == "equirectangular"
        and args.external_scene is None
        and args.outputs != "cloud"
    )
    model = training_model if use_training_frame else coverage_model
    hashes = {name: sha256(model / name) for name in ("cameras.bin", "images.bin", "points3D.bin")}
    # Point-cloud-only runs stop before the engine stages a Gaussian training dataset.
    trained = args.outputs != "cloud" or (training_model / "images.bin").is_file()
    training_hashes = {name: sha256(training_model / name) for name in hashes} if trained else None
    training_matches = hashes == training_hashes if trained else None

    with TemporaryDirectory(prefix=".splat-exports-", dir=output.parent) as work:
        staged = Path(work) / "outputs"
        staged.mkdir()
        scene = staged / "scene.ply"
        sparse = staged / "points_sparse.ply"
        camera_poses = staged / "images.bin"
        shutil.copyfile(model / "images.bin", camera_poses)
        camera_poses_sha256 = sha256(camera_poses)
        if camera_poses_sha256 != hashes["images.bin"]:
            raise ValueError("Staged camera poses digest does not match authoritative images.bin.")
        camera_centers = colmap_bin_camera_centers(camera_poses)
        if not camera_centers or not all(
            math.isfinite(coord) for center in camera_centers for coord in center
        ):
            raise ValueError("Authoritative images.bin has no finite camera poses.")
        # Splat-only does not need a derived RGB PLY. Still verify provenance:
        # identical source seed binaries don't need two equivalent conversions.
        same_seed = training_hashes is not None and (
            hashes["points3D.bin"] == training_hashes["points3D.bin"]
        )
        needs_ply = args.outputs != "splat" or (trained and not same_seed)
        sparse_info = None
        if needs_ply:
            convert_model(colmap, model, sparse, "PLY")
            sparse_info = validate_ply(sparse, "sparse")
            if trained and not training_matches:
                seed = Path(work) / "training-seed.ply"
                convert_model(colmap, training_model, seed, "PLY")
                if sha256(seed) != sparse_info.sha256:
                    raise ValueError(
                        "Gaussian training seed and authoritative XYZ/RGB cloud differ."
                    )
        seed_digest = sparse_info.sha256 if trained and sparse_info is not None else None
        manifest: dict[str, object] = {
            "schemaVersion": 1,
            "sourceModelSha256": hashes,
            "trainingModelByteMatch": training_matches,
            "trainingModelSha256": training_hashes,
            "trainingSeedPlySha256": seed_digest,
            "trainingSeedPoints3DBinSha256": hashes["points3D.bin"] if trained else None,
            "coordinateFrame": {
                "world": "colmap-reconstruction",
                "scale": "arbitrary",
                "pointsToScene": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
            },
            "cameraPoses": {
                "path": camera_poses.name,
                "format": "colmap-images-bin",
                "sha256": camera_poses_sha256,
                "world": "colmap-reconstruction",
                "count": len(camera_centers),
            },
        }
        if use_training_frame:
            manifest["coordinateFrameSource"] = "brush-training-colmap"
            manifest["coverageModelSha256"] = {
                name: sha256(coverage_model / name) for name in hashes
            }
        gaussian_info = None
        if args.outputs != "cloud":
            _link_or_copy(source, scene)
            gaussian_info = validate_ply(scene, "gaussian")
            manifest["scene"] = {
                "path": scene.name,
                "format": "gaussian-ply",
                **asdict(gaussian_info),
            }
        if args.outputs != "splat":
            if sparse_info is None:
                raise ValueError("Point cloud export is missing.")
            manifest["points"] = {
                "path": sparse.name,
                "format": "colmap-sparse-rgb-ply",
                **asdict(sparse_info),
            }
        else:
            sparse.unlink(missing_ok=True)
        authority_text: Path | None = None
        if len(args.clip_name) > 1:
            authority_text = Path(work) / "authoritative"
            authority_text.mkdir()
            convert_model(colmap, coverage_model, authority_text, "TXT")
            manifest["clipAlignment"] = alignment_report(
                authority_text, local_path(run / "work/frames"), args.clip_name
            )
        if args.preview_upstream is not None:
            panorama = args.projection == "equirectangular"
            # The staged Brush dataset aliases image names. The derived cache keeps cube faces.
            preview_model = (
                local_path(run / "work/panorama-training/sparse/0") if panorama else training_model
            )
            face_map = preview_model.parents[1] / "manifest.json" if panorama else None
            manifest["preview"] = build_preview(
                local_path(args.preview_upstream),
                colmap,
                preview_model,
                Path(work),
                scene,
                panorama=panorama,
                splat_count=gaussian_info.vertices if gaussian_info is not None else None,
                preview_format=args.preview_format,
                # Coverage coordinates may differ from the trained ERP scene.
                minimap_colmap=None if panorama else authority_text,
                panorama_manifest=face_map if face_map and face_map.is_file() else None,
                clip_names=args.clip_name if len(args.clip_name) > 1 else None,
            )
        (staged / "exports.json").write_text(
            json.dumps(manifest, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
        if output.exists():
            raise FileExistsError(output)
        staged.rename(output)


if __name__ == "__main__":
    main()
