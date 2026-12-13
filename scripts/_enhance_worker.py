"""LingBot-venv worker: NAFNet deblur and/or RealESRGAN 2x SR over a frame folder."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import torch
from PIL import Image
from spandrel import ModelLoader
from torchvision.transforms import InterpolationMode
from torchvision.transforms.functional import resize as tv_resize
from torchvision.transforms.functional import to_pil_image, to_tensor

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp"}


def load_model(path: Path, device: torch.device):
    model = ModelLoader().load_from_file(str(path))
    return model.to(device).eval()


def enhance_tensor(
    image: torch.Tensor,
    *,
    deblur,
    sr,
    blend: float,
) -> torch.Tensor:
    # image: CHW float [0,1] on device
    out = image.unsqueeze(0)
    with torch.inference_mode():
        if deblur is not None:
            out = deblur(out).clamp(0.0, 1.0)
        if sr is not None:
            sr_out = sr(out).clamp(0.0, 1.0)
            base = tv_resize(
                out,
                [sr_out.shape[-2], sr_out.shape[-1]],
                interpolation=InterpolationMode.LANCZOS,
                antialias=True,
            )
            out = (blend * sr_out + (1.0 - blend) * base).clamp(0.0, 1.0)
    return out.squeeze(0)


def process_image(
    path: Path,
    destination: Path,
    *,
    deblur,
    sr,
    device: torch.device,
    blend: float,
) -> None:
    with Image.open(path) as image:
        rgb = image.convert("RGB")
        tensor = to_tensor(rgb).to(device)
    enhanced = enhance_tensor(tensor, deblur=deblur, sr=sr, blend=blend)
    out = to_pil_image(enhanced.cpu().clamp(0.0, 1.0))
    destination.parent.mkdir(parents=True, exist_ok=True)
    suffix = destination.suffix.lower()
    if suffix in {".jpg", ".jpeg"}:
        out.save(destination, quality=95, subsampling=0)
    elif suffix == ".png":
        out.save(destination, compress_level=1)
    else:
        out.save(destination)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--images", type=Path, required=True)
    parser.add_argument("--weights-dir", type=Path, required=True)
    parser.add_argument("--mode", choices=("deblur", "sr2x", "both"), required=True)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--blend", type=float, default=0.75)
    args = parser.parse_args()

    images = args.images.resolve()
    if not images.is_dir():
        sys.stderr.write(f"Images directory not found: {images}\n")
        return 2
    weights = args.weights_dir.resolve()
    naf = weights / "NAFNet-REDS-width64.pth"
    esr = weights / "RealESRGAN_x2plus.pth"
    if args.mode in {"deblur", "both"} and not naf.is_file():
        sys.stderr.write(f"Missing NAFNet weights: {naf}\n")
        return 2
    if args.mode in {"sr2x", "both"} and not esr.is_file():
        sys.stderr.write(f"Missing RealESRGAN weights: {esr}\n")
        return 2

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    deblur = load_model(naf, device) if args.mode in {"deblur", "both"} else None
    sr = load_model(esr, device) if args.mode in {"sr2x", "both"} else None

    files = sorted(
        p for p in images.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES
    )
    if not files:
        sys.stderr.write(f"No images under {images}\n")
        return 2

    out_root = args.output.resolve() if args.output else images
    for index, path in enumerate(files, start=1):
        target = out_root / path.name if out_root != images else path
        process_image(path, target, deblur=deblur, sr=sr, device=device, blend=args.blend)
        print(f"{index}/{len(files)} {path.name}", flush=True)

    print(
        f"enhance_worker: mode={args.mode} files={len(files)} device={device} out={out_root}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    # Keep numpy import used so mypy/ruff see the dependency for CI images.
    _ = np.__version__
    raise SystemExit(main())
