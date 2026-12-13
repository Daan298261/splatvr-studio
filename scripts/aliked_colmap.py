"""Optional ALIKED + LightGlue feature importer for COLMAP (Wave 6B, off by default).

Uses ``kornia.feature.ALIKED`` and ``kornia.feature.LightGlue`` inside the LingBot
PyTorch CUDA venv (no separate ``lightglue`` PyPI package). Writes keypoints,
descriptors and tentative matches into COLMAP's SQLite ``database.db``. Native
COLMAP SIFT remains the default pipeline path.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
for candidate in (HERE.parents[1] / "src", HERE.parents[1]):
    if (candidate / "splatvr_studio").is_dir():
        sys.path.insert(0, str(candidate))
        break

from splatvr_studio.aliked_db import (  # noqa: E402
    clear_features,
    open_database,
    read_images,
    write_descriptors,
    write_keypoints,
    write_matches,
)

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}


def _import_kornia():
    try:
        import kornia  # noqa: F401
        from kornia.feature import ALIKED, LightGlue
    except ImportError as error:
        raise SystemExit(
            "aliked_colmap requires free package `kornia` (with ALIKED + LightGlue) "
            "in the LingBot venv — run scripts/wave6b_ai_install.py. "
            "COLMAP SIFT remains the default.\n"
            f"Import error: {error}"
        ) from error
    return ALIKED, LightGlue


def _load_rgb_tensor(path: Path, device):
    from PIL import Image
    from torchvision.transforms.functional import to_tensor

    with Image.open(path) as image:
        rgb = image.convert("RGB")
        tensor = to_tensor(rgb).to(device)
    return tensor.unsqueeze(0)


def _seed_torch_hub_from_vendor() -> None:
    """Prefer installer/AppData copies so first-run stays offline when provisioned."""
    import shutil

    import torch

    hub = Path(torch.hub.get_dir()) / "checkpoints"
    hub.mkdir(parents=True, exist_ok=True)
    candidates = [
        Path.home() / "AppData" / "Local" / "SplatVR Studio" / "feature-models",
        HERE.parents[1] / ".verify" / "vendor" / "feature-models",
    ]
    for root in candidates:
        if not root.is_dir():
            continue
        for name in ("aliked-n16.pth", "aliked_lightglue_v0-1_arxiv-pth"):
            src = root / name
            dst = hub / name
            if src.is_file() and not dst.is_file():
                shutil.copyfile(src, dst)


def run_importer(
    database: Path,
    images_dir: Path,
    *,
    max_keypoints: int = 2048,
    replace: bool = False,
    max_pairs: int | None = None,
) -> dict[str, int]:
    import os

    import torch

    # Fail closed offline when weights were not provisioned (no runtime HF/GitHub fetch).
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TORCH_HOME", str(Path.home() / ".cache" / "torch"))
    _seed_torch_hub_from_vendor()

    ALIKED, LightGlue = _import_kornia()
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    try:
        extractor = ALIKED.from_pretrained("aliked-n16").to(device)
    except Exception as error:
        raise SystemExit(
            "aliked_colmap could not load offline ALIKED weights. "
            "Run scripts/wave6b_ai_install.py first.\n"
            f"Detail: {error}"
        ) from error
    extractor.max_num_keypoints = max_keypoints
    extractor.eval()
    try:
        matcher = LightGlue(features="aliked").to(device).eval()
    except Exception as error:
        raise SystemExit(
            "aliked_colmap could not load offline LightGlue weights. "
            "Run scripts/wave6b_ai_install.py first.\n"
            f"Detail: {error}"
        ) from error

    images_root = images_dir.resolve()
    with open_database(database) as connection:
        rows = read_images(connection)
        if not rows:
            raise SystemExit(f"COLMAP database has no images rows: {database}")
        if replace:
            clear_features(connection)

        features: dict[int, dict[str, object]] = {}
        for row in rows:
            path = images_root / row.name
            if not path.is_file():
                # COLMAP sometimes stores only the basename.
                path = images_root / Path(row.name).name
            if not path.is_file():
                raise SystemExit(f"Missing image for database row {row.image_id}: {row.name}")
            rgb = _load_rgb_tensor(path, device)
            height, width = int(rgb.shape[-2]), int(rgb.shape[-1])
            with torch.inference_mode():
                batch = extractor(rgb)
            feat = batch[0]
            keypoints = feat.keypoints.detach()
            descriptors = feat.descriptors.detach()
            write_keypoints(connection, row.image_id, keypoints.cpu().numpy())
            write_descriptors(connection, row.image_id, descriptors.cpu().numpy())
            features[row.image_id] = {
                "keypoints": keypoints,
                "descriptors": descriptors,
                "image_size": torch.tensor([[width, height]], device=device),
            }

        pair_count = 0
        match_rows = 0
        ids = [row.image_id for row in rows]
        for index, left_id in enumerate(ids):
            for right_id in ids[index + 1 :]:
                if max_pairs is not None and pair_count >= max_pairs:
                    break
                left = features[left_id]
                right = features[right_id]
                data0 = {
                    "keypoints": left["keypoints"].unsqueeze(0).to(device),
                    "descriptors": left["descriptors"].unsqueeze(0).to(device),
                    "image_size": left["image_size"],
                }
                data1 = {
                    "keypoints": right["keypoints"].unsqueeze(0).to(device),
                    "descriptors": right["descriptors"].unsqueeze(0).to(device),
                    "image_size": right["image_size"],
                }
                with torch.inference_mode():
                    result = matcher({"image0": data0, "image1": data1})
                matches = result["matches"][0].detach().cpu().numpy()
                write_matches(connection, left_id, right_id, matches)
                pair_count += 1
                match_rows += int(matches.shape[0])
            if max_pairs is not None and pair_count >= max_pairs:
                break
        connection.commit()
    return {
        "images": len(rows),
        "pairs": pair_count,
        "match_rows": match_rows,
        "device": 1 if device.type == "cuda" else 0,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--images", type=Path, required=True)
    parser.add_argument("--max-keypoints", type=int, default=2048)
    parser.add_argument(
        "--replace",
        action="store_true",
        help="Clear existing keypoints/descriptors/matches before writing",
    )
    parser.add_argument(
        "--max-pairs",
        type=int,
        default=None,
        help="Optional cap on image pairs (useful for smoke tests)",
    )
    args = parser.parse_args()

    if not args.database.is_file():
        sys.stderr.write(f"Missing COLMAP database: {args.database}\n")
        return 2
    if not args.images.is_dir():
        sys.stderr.write(f"Missing images directory: {args.images}\n")
        return 2

    try:
        summary = run_importer(
            args.database.resolve(),
            args.images.resolve(),
            max_keypoints=args.max_keypoints,
            replace=args.replace,
            max_pairs=args.max_pairs,
        )
    except SystemExit as error:
        message = str(error)
        if message:
            sys.stderr.write(message if message.endswith("\n") else message + "\n")
        return 2
    except Exception as error:  # noqa: BLE001 — fail closed with clear message
        sys.stderr.write(f"aliked_colmap failed: {error}\n")
        return 2

    print(
        "aliked_colmap: "
        f"images={summary['images']} pairs={summary['pairs']} "
        f"match_rows={summary['match_rows']} cuda={bool(summary['device'])}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
