"""Apply optional person / filmer masks to extracted frames before COLMAP + Brush."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from splatvr_studio.masking import (  # noqa: E402
    apply_masks_to_directory,
    mask_frame,
    parse_mask_settings,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frames-dir", type=Path, required=True)
    parser.add_argument("--masks-dir", type=Path, required=True)
    parser.add_argument(
        "--mode",
        default="off",
        help="off | filmer-cone | filmer | people | both",
    )
    parser.add_argument(
        "--projection", choices=("perspective", "equirectangular"), default="perspective"
    )
    parser.add_argument("--nadir-angle", type=float, default=22.0)
    parser.add_argument("--model", choices=("fast", "accurate"), default="fast")
    parser.add_argument("--dilation", type=int, default=16)
    parser.add_argument("--only", help="Process a single frame name inside frames-dir")
    parser.add_argument(
        "--in-process",
        action="store_true",
        help="Internal: mask one frame without rewriting the whole directory",
    )
    args = parser.parse_args()
    settings = parse_mask_settings(
        mode=args.mode,
        nadir_angle=args.nadir_angle,
        mask_model=args.model,
        dilation=args.dilation,
    )
    if not settings.mode.active:
        print(json.dumps({"status": "skipped", "mode": "off"}))
        return 0
    frames_dir = args.frames_dir.resolve()
    masks_dir = args.masks_dir.resolve()
    if args.in_process and args.only:
        from PIL import Image

        path = frames_dir / args.only
        started = time.perf_counter()
        try:
            import torch

            device = "cuda" if torch.cuda.is_available() else "cpu"
        except ImportError:
            device = None
        keep, rgba = mask_frame(path, settings=settings, projection=args.projection, device=device)
        masks_dir.mkdir(parents=True, exist_ok=True)
        Image.fromarray(keep, mode="L").save(masks_dir / f"{path.stem}.png", compress_level=1)
        Image.fromarray(rgba, mode="RGBA").save(path, compress_level=1)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        print(json.dumps({"status": "ok", "frame": path.name, "ms": round(elapsed_ms, 2)}))
        return 0

    def progress(line: str) -> None:
        print(line, file=sys.stderr)

    started = time.perf_counter()
    if args.only:
        frames = sorted(p for p in frames_dir.iterdir() if p.name == args.only)
        if not frames:
            raise SystemExit(f"Frame not found: {args.only}")
        subset = frames_dir / ".single"
        subset.mkdir(exist_ok=True)
        for frame in frames:
            target = subset / frame.name
            if not target.exists():
                target.hardlink_to(frame) if hasattr(Path, "hardlink_to") else target.write_bytes(
                    frame.read_bytes()
                )
        stats = apply_masks_to_directory(
            subset,
            masks_dir,
            settings=settings,
            projection=args.projection,
            on_progress=progress,
        )
    else:
        stats = apply_masks_to_directory(
            frames_dir,
            masks_dir,
            settings=settings,
            projection=args.projection,
            on_progress=progress,
        )
    elapsed_ms = (time.perf_counter() - started) * 1000.0 / max(stats.frames, 1)
    print(
        json.dumps(
            {
                "status": "ok",
                "frames": stats.frames,
                "maskedMeanFraction": round(float(stats.masked_mean_fraction), 4),
                "excludedFrames": int(stats.excluded_frames),
                "msPerFrame": round(elapsed_ms, 3),
            }
        )
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1) from error
