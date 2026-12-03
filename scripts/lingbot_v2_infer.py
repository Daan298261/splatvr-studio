"""Headless LingBot-Map v2 inference inside its own installed environment.

Streams frames through ``load_model(..., compile=False)``. The first result arrives after the
8-frame prefix. OpenCV camera-to-world poses are inverted and handed to the same Brush
dataset writer as v1. Network access is refused before the model is built.
"""

from __future__ import annotations

import argparse
import json
import socket
import sys
import time
from pathlib import Path

CONFIDENCE = 1.5
STRIDE = 10
MAX_SEED_POINTS = 50_000


def refuse_network() -> None:
    def blocked(*_: object, **__: object) -> None:
        raise OSError("LingBot-Map v2 runs offline; network access is disabled.")

    socket.socket.connect = blocked  # type: ignore[method-assign]
    socket.create_connection = blocked  # type: ignore[assignment]
    socket.getaddrinfo = blocked  # type: ignore[assignment]


def write_points(path: Path, xyz: object, rgb: object) -> int:
    import numpy as np

    xyz = np.ascontiguousarray(xyz, dtype="<f4")
    rgb = np.ascontiguousarray(rgb, dtype="u1")
    rows = np.empty(len(xyz), dtype=[("p", "<f4", 3), ("c", "u1", 3)])
    rows["p"], rows["c"] = xyz, rgb
    header = (
        "ply\nformat binary_little_endian 1.0\n"
        f"element vertex {len(rows)}\n"
        "property float x\nproperty float y\nproperty float z\n"
        "property uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n"
    )
    path.write_bytes(header.encode("ascii") + rows.tobytes())
    return len(rows)


def main() -> int:
    parser = argparse.ArgumentParser()
    for name in ("source", "package", "checkpoint", "frames", "dataset"):
        parser.add_argument(f"--{name}", required=True, type=Path)
    parser.add_argument("--max-points", type=int, default=MAX_SEED_POINTS)
    args = parser.parse_args()
    if args.max_points < 1:
        parser.error("--max-points must be >= 1")
    sys.path[:0] = [str(args.source), str(args.package)]
    refuse_network()
    try:
        import flashinfer  # noqa: F401
    except ImportError:
        sys.stderr.write("LingBot-Map v2 needs FlashInfer, which did not import.\n")
        return 4

    import numpy as np
    import torch
    from lingbot_map2.models.gcr_stream import load_model
    from PIL import Image, ImageOps

    from splatvr_studio.lingbot import transforms_document
    from splatvr_studio.lingbot_v2 import (
        CONFIG_FILE,
        MODEL_HEIGHT,
        MODEL_WIDTH,
        cover_crop_box,
        cover_intrinsics,
        opencv_c2w_to_w2c,
    )

    if not torch.cuda.is_available():
        sys.stderr.write("LingBot-Map v2 needs a CUDA GPU; none is available.\n")
        return 2
    paths = sorted(
        path for path in args.frames.iterdir() if path.suffix.lower() in {".jpg", ".jpeg", ".png"}
    )
    if len(paths) < 8:
        sys.stderr.write("LingBot-Map v2 needs its 8-frame prefix before it can reconstruct.\n")
        return 2
    started = time.monotonic()
    model = load_model(
        args.checkpoint,
        config=args.source / CONFIG_FILE,
        compile=False,
        width=MODEL_WIDTH,
        height=MODEL_HEIGHT,
    )
    print(f"Model ready in {time.monotonic() - started:.1f}s", flush=True)
    poses, intrinsics, depths, confidences, pixels = [], [], [], [], []
    inferred = time.monotonic()
    with model.create_stream(output_device="cpu") as stream:
        for path in paths:
            with Image.open(path) as opened:
                frame = np.asarray(ImageOps.exif_transpose(opened).convert("RGB"))
            result = stream.online(frame, persistent=True)
            if result is None:
                continue
            batch_poses = np.asarray(result["poses_c2w"])
            batch_k = np.asarray(result["intrinsics"])
            batch_depth = np.squeeze(np.asarray(result["depth"]))
            batch_conf = np.squeeze(np.asarray(result["depth_conf"]))
            if batch_poses.ndim == 2:
                batch_poses = batch_poses[None, ...]
                batch_k = batch_k[None, ...]
                batch_depth = batch_depth[None, ...]
                batch_conf = batch_conf[None, ...]
            for index in range(len(batch_poses)):
                poses.append(batch_poses[index])
                intrinsics.append(batch_k[index])
                depths.append(batch_depth[index])
                confidences.append(batch_conf[index])
    if len(poses) != len(paths):
        sys.stderr.write("LingBot-Map v2 did not return one pose per frame.\n")
        return 3
    inference_s = time.monotonic() - inferred
    peak = torch.cuda.max_memory_allocated() / 2**30
    print(f"Inference done in {inference_s:.1f}s, peak {peak:.2f} GiB", flush=True)

    target = args.dataset / "images"
    target.mkdir(parents=True)
    names = [f"{index:06d}.jpg" for index in range(len(paths))]
    full_sizes: list[tuple[int, int]] = []
    full_intrinsics = []
    w2c = []
    for path, name, pose, intrinsic in zip(paths, names, poses, intrinsics, strict=True):
        with Image.open(path) as opened:
            image = ImageOps.exif_transpose(opened).convert("RGB")
        left, top, right, bottom = cover_crop_box(image.size)
        cropped = image.crop((left, top, right, bottom))
        cropped.save(target / name, format="JPEG", quality=95, subsampling=0)
        full_sizes.append(cropped.size)
        full_intrinsics.append(cover_intrinsics(intrinsic, image.size))
        w2c.append(opencv_c2w_to_w2c(pose))
        pixels.append(np.asarray(cropped.resize((MODEL_WIDTH, MODEL_HEIGHT))))

    height, width = depths[0].shape[:2]
    vs, us = np.mgrid[0:height:STRIDE, 0:width:STRIDE]
    xyz_all, rgb_all = [], []
    for index in range(len(names)):
        depth, confidence = depths[index], confidences[index]
        if depth.ndim == 3:
            depth, confidence = depth[..., 0], confidence[..., 0]
        d, c = depth[vs, us], confidence[vs, us]
        keep = np.isfinite(d) & (d > 0) & (c >= CONFIDENCE)
        u, v, z = us[keep], vs[keep], d[keep]
        matrix = intrinsics[index]
        fx, fy, cx, cy = matrix[0, 0], matrix[1, 1], matrix[0, 2], matrix[1, 2]
        camera = np.stack([(u - cx) / fx * z, (v - cy) / fy * z, z], axis=1)
        pose = w2c[index]
        rotation, translation = np.asarray(pose)[:, :3], np.asarray(pose)[:, 3]
        xyz_all.append((camera - translation) @ rotation)
        rgb_all.append(pixels[index][v, u])
    xyz = np.concatenate(xyz_all)
    rgb = np.concatenate(rgb_all)
    finite = np.isfinite(xyz).all(axis=1)
    xyz, rgb = xyz[finite], rgb[finite]
    if len(xyz) > args.max_points:
        pick = np.linspace(0, len(xyz) - 1, args.max_points, dtype=np.int64)
        xyz, rgb = xyz[pick], rgb[pick]
    count = write_points(args.dataset / "points.ply", xyz, rgb)
    if count == 0:
        sys.stderr.write("LingBot-Map v2 produced no confident depth points.\n")
        return 3
    document = transforms_document(names, w2c, full_intrinsics, full_sizes)
    (args.dataset / "transforms.json").write_text(json.dumps(document), encoding="utf-8")
    print(f"Wrote {count} seed points and {len(names)} cameras", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
