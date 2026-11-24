"""Collect distinct, validated PLY exports from a completed OOOSplat perspective run."""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

from splatvr_studio.local_files import local_path
from splatvr_studio.ply import validate_ply


def sha256(path: Path) -> str:
    with local_path(path).open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def build_preview(
    upstream: Path, colmap: Path, training_model: Path, workspace: Path, scene: Path
) -> dict[str, str]:
    text_model = workspace / "camera-model"
    text_model.mkdir()
    subprocess.run(
        [
            str(colmap),
            "model_converter",
            "--input_path",
            str(training_model),
            "--output_path",
            str(text_model),
            "--output_type",
            "TXT",
        ],
        cwd=text_model,
        check=True,
        timeout=60,
    )
    preview = scene.with_name("preview.html")
    builder = Path(__file__).with_name("build-poc-preview.py")
    subprocess.run(
        [
            sys.executable,
            str(builder),
            str(upstream),
            str(scene),
            str(text_model),
            str(preview),
            "--colmap-text",
        ],
        check=True,
        timeout=90,
    )
    return {"path": preview.name, "format": "offline-html", "sha256": sha256(preview)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument(
        "colmap", type=Path, help="Trusted executable from the verified engine bundle"
    )
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--preview-upstream", type=Path, help="Verified checkout with offline viewer assets"
    )
    args = parser.parse_args()
    run, colmap, output = map(local_path, (args.run, args.colmap, args.output))
    if colmap.name.lower() != "colmap.exe" or not colmap.is_file():
        raise ValueError("Select colmap.exe from your verified local engine bundle.")
    if output.exists():
        raise FileExistsError(output)
    source = local_path(run / "final.ply")
    model = local_path(run / "work/colmap/authoritative")
    training_model = local_path(run / "work/brush/dataset/sparse/0")
    hashes = {name: sha256(model / name) for name in ("cameras.bin", "images.bin", "points3D.bin")}
    training_matches = all(
        sha256(training_model / name) == digest for name, digest in hashes.items()
    )

    with TemporaryDirectory(prefix=".splat-exports-", dir=output.parent) as work:
        staged = Path(work) / "outputs"
        staged.mkdir()
        scene = staged / "scene.ply"
        sparse = staged / "points_sparse.ply"
        shutil.copyfile(source, scene)
        gaussian_info = validate_ply(scene, "gaussian")
        subprocess.run(
            [
                str(colmap),
                "model_converter",
                "--input_path",
                str(model),
                "--output_path",
                str(sparse),
                "--output_type",
                "PLY",
            ],
            cwd=staged,
            check=True,
            timeout=120,
        )
        sparse_info = validate_ply(sparse, "sparse")
        manifest: dict[str, object] = {
            "schemaVersion": 1,
            "scene": {"path": scene.name, "format": "gaussian-ply", **asdict(gaussian_info)},
            "points": {
                "path": sparse.name,
                "format": "colmap-sparse-rgb-ply",
                **asdict(sparse_info),
            },
            "sourceModelSha256": hashes,
            "trainingModelByteMatch": training_matches,
        }
        if args.preview_upstream is not None:
            manifest["preview"] = build_preview(
                local_path(args.preview_upstream), colmap, training_model, Path(work), scene
            )
        (staged / "exports.json").write_text(
            json.dumps(manifest, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
        if output.exists():
            raise FileExistsError(output)
        staged.rename(output)


if __name__ == "__main__":
    main()
