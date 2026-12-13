"""Optional post-SfM deblur / conservative 2x SR (Wave 6B, off by default)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
for candidate in (HERE.parents[1] / "src", HERE.parents[1]):
    if (candidate / "splatvr_studio").is_dir():
        sys.path.insert(0, str(candidate))
        break

from splatvr_studio.colmap_cameras import scale_cameras_bin  # noqa: E402
from splatvr_studio.enhance import (  # noqa: E402
    availability_message,
    enhance_directory,
    enhance_ready,
    ensure_weights_installed,
    resolve_weights_dir,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sparse", type=Path, required=True)
    parser.add_argument("--images", type=Path, required=True)
    parser.add_argument(
        "--mode",
        choices=("deblur", "sr2x", "both", "intrinsics-only"),
        default="intrinsics-only",
        help="intrinsics-only scales cameras.bin only (no spandrel)",
    )
    parser.add_argument("--scale", type=float, default=2.0)
    parser.add_argument("--weights-dir", type=Path, default=None)
    parser.add_argument(
        "--output-images",
        type=Path,
        default=None,
        help="Optional output folder (default: overwrite --images in place)",
    )
    args = parser.parse_args()

    sparse = args.sparse.resolve()
    images = args.images.resolve()
    cameras = sparse / "cameras.bin"
    if not cameras.is_file():
        sys.stderr.write(f"Missing cameras.bin under {sparse}\n")
        return 2
    if not images.is_dir():
        sys.stderr.write(f"Images directory not found: {images}\n")
        return 2

    needs_models = args.mode != "intrinsics-only"
    if args.mode == "deblur":
        scale = 1.0
    elif args.mode in {"sr2x", "both"} and abs(args.scale - 1.0) < 1e-9:
        scale = 2.0
    else:
        scale = args.scale

    if needs_models:
        try:
            weights_dir = ensure_weights_installed(args.weights_dir)
        except FileNotFoundError as error:
            sys.stderr.write(str(error) + "\n")
            return 2
        weights_dir = resolve_weights_dir(weights_dir)
        blocker = availability_message(weights_dir)
        if blocker:
            sys.stderr.write(blocker + "\n")
            return 2
        if not enhance_ready(weights_dir):
            sys.stderr.write(
                "enhance_frames needs spandrel in the LingBot-Map venv "
                "(scripts/wave6b_ai_install.py) and local weights.\n"
            )
            return 2
    else:
        weights_dir = resolve_weights_dir(args.weights_dir)

    if abs(scale - 1.0) > 1e-9:
        scale_cameras_bin(cameras, cameras, scale)

    if needs_models:
        code = enhance_directory(
            images,
            mode=args.mode,
            weights_dir=weights_dir,
            output=args.output_images,
        )
        if code != 0:
            return code

    print(
        f"enhance_frames: mode={args.mode} scale={scale} cameras={cameras} images={images}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
