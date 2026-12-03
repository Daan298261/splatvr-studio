"""Headless LingBot-Map inference inside its own installed environment (ADR 0008).

Writes a Brush dataset: images/ (the exact preprocessed frames the model saw), transforms.json
(per-frame K and OpenGL C2W) and points.ply (depth unprojected with confidence >= 1.5, a learned
XYZ/RGB seed, not SfM). Network access is refused before the model is built.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

CONFIDENCE = 1.5
STRIDE = 10
MAX_SEED_POINTS = 50_000
SCALE_FRAMES, WINDOW, KEYFRAME_INTERVAL = 2, 12, 4  # bounded cache measured in LING-01


def refuse_network() -> None:
    def blocked(*_: object, **__: object) -> None:
        raise OSError("LingBot-Map runs offline; network access is disabled.")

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

    import numpy as np
    import torch
    from lingbot_map.models.gct_stream import GCTStream
    from lingbot_map.utils.geometry import closed_form_inverse_se3_general
    from lingbot_map.utils.load_fn import load_and_preprocess_images
    from lingbot_map.utils.pose_enc import pose_encoding_to_extri_intri
    from PIL import Image, ImageOps

    from splatvr_studio.lingbot import (
        observed_full_res_crop,
        scale_intrinsics_to_full_res,
        transforms_document,
    )

    if not torch.cuda.is_available():
        sys.stderr.write("LingBot-Map needs a CUDA GPU; none is available.\n")
        return 2
    if torch.cuda.get_device_capability()[0] >= 8:
        torch.backends.cuda.matmul.allow_tf32 = True
        torch.backends.cudnn.allow_tf32 = True
    paths = sorted(str(path) for path in args.frames.iterdir())
    started = time.monotonic()
    images = load_and_preprocess_images(paths, mode="crop", image_size=518, patch_size=14)
    print(f"Preprocessed {len(paths)} frames to {images.shape[-1]}x{images.shape[-2]}", flush=True)
    model = GCTStream(
        img_size=518,
        patch_size=14,
        enable_3d_rope=True,
        max_frame_num=1024,
        kv_cache_sliding_window=WINDOW,
        kv_cache_scale_frames=SCALE_FRAMES,
        kv_cache_cross_frame_special=True,
        kv_cache_include_scale_frames=True,
        use_sdpa=True,
        camera_num_iterations=4,
    )
    state = torch.load(args.checkpoint, map_location="cpu", weights_only=True, mmap=True)
    model.load_state_dict(state.get("model", state), strict=True)
    del state
    device = torch.device("cuda")
    model = model.to(device).eval()
    dtype = torch.bfloat16 if torch.cuda.get_device_capability()[0] >= 8 else torch.float16
    model.aggregator = model.aggregator.to(dtype=dtype)
    print(f"Model ready in {time.monotonic() - started:.1f}s", flush=True)
    inferred = time.monotonic()
    with torch.inference_mode(), torch.amp.autocast("cuda", dtype=dtype):
        predictions = model.inference_streaming(
            images.to(device),
            num_scale_frames=SCALE_FRAMES,
            keyframe_interval=KEYFRAME_INTERVAL,
            output_device=torch.device("cpu"),
        )
    inference_s = time.monotonic() - inferred
    peak = torch.cuda.max_memory_allocated() / 2**30
    print(f"Inference done in {inference_s:.1f}s, peak {peak:.2f} GiB", flush=True)
    extrinsic, intrinsic = pose_encoding_to_extri_intri(
        predictions["pose_enc"].float(), images.shape[-2:]
    )
    c2w = torch.zeros((*extrinsic.shape[:-2], 4, 4), dtype=torch.float32)
    c2w[..., :3, :4] = extrinsic.float().cpu()
    c2w[..., 3, 3] = 1.0
    w2c = closed_form_inverse_se3_general(c2w)[..., :3, :4]  # demo: decoder C2W -> W2C
    w2c, k = w2c.reshape(-1, 3, 4).numpy(), intrinsic.float().cpu().reshape(-1, 3, 3).numpy()
    depth = predictions["depth"].float().cpu().reshape(len(paths), *images.shape[-2:]).numpy()
    conf = predictions["depth_conf"].float().cpu().reshape(depth.shape).numpy()
    pixels = (images.permute(0, 2, 3, 1).numpy() * 255).clip(0, 255).astype(np.uint8)

    target = args.dataset / "images"
    target.mkdir(parents=True)
    names = [f"{index:06d}.jpg" for index in range(len(paths))]

    def save_full_res(item: tuple[str, str]) -> tuple[tuple[int, int], tuple[int, int]]:
        src_path, name = item
        dst_path = target / name
        with Image.open(src_path) as opened:
            exif_orientation = opened.getexif().get(274)
            is_upright_rgb_jpeg = (
                opened.format == "JPEG" and opened.mode == "RGB" and exif_orientation in (None, 1)
            )
            if is_upright_rgb_jpeg:
                orig_size = opened.size
                crop_box, out_size = observed_full_res_crop(
                    orig_size, image_size=518, patch_size=14
                )
                if crop_box is not None:
                    img = opened.crop(crop_box)
                    img.save(dst_path, format="JPEG", quality=95, subsampling=0)
                    return orig_size, img.size
            else:
                img = ImageOps.exif_transpose(opened)
                if img.mode == "RGBA":
                    bg = Image.new("RGBA", img.size, (255, 255, 255, 255))
                    img = Image.alpha_composite(bg, img)
                img = img.convert("RGB")
                orig_size = img.size
                crop_box, out_size = observed_full_res_crop(
                    orig_size, image_size=518, patch_size=14
                )
                if crop_box is not None:
                    img = img.crop(crop_box)
                img.save(dst_path, format="JPEG", quality=95, subsampling=0)
                return orig_size, img.size
        try:
            os.link(src_path, dst_path)
        except OSError:
            shutil.copyfile(src_path, dst_path)
        return orig_size, out_size

    workers = min(8, max(1, os.cpu_count() or 1), len(names))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        size_pairs = list(pool.map(save_full_res, zip(paths, names, strict=True)))
    orig_sizes = [pair[0] for pair in size_pairs]
    full_sizes = [pair[1] for pair in size_pairs]

    height, width = depth.shape[1:]
    vs, us = np.mgrid[0:height:STRIDE, 0:width:STRIDE]
    xyz_all, rgb_all = [], []
    for index in range(len(names)):
        d, c = depth[index][vs, us], conf[index][vs, us]
        keep = np.isfinite(d) & (d > 0) & (c >= CONFIDENCE)
        u, v, z = us[keep], vs[keep], d[keep]
        fx, fy, cx, cy = k[index][0, 0], k[index][1, 1], k[index][0, 2], k[index][1, 2]
        cam = np.stack([(u - cx) / fx * z, (v - cy) / fy * z, z], axis=1)
        rotation, translation = w2c[index][:, :3], w2c[index][:, 3]
        xyz_all.append((cam - translation) @ rotation)  # Rᵀ(x - t)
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
        sys.stderr.write("LingBot-Map produced no confident depth points.\n")
        return 3
    full_intrinsics = [
        scale_intrinsics_to_full_res(
            k[index].tolist(),
            full_sizes[index],
            (width, height),
            original_size=orig_sizes[index],
            image_size=518,
            patch_size=14,
        )
        for index in range(len(names))
    ]
    document = transforms_document(names, w2c.tolist(), full_intrinsics, full_sizes)
    (args.dataset / "transforms.json").write_text(json.dumps(document), encoding="utf-8")
    summary = {
        "cameras": len(names),
        "predictedPoints": count,
        "imageSize": [full_sizes[0][0], full_sizes[0][1]],
        "modelImageSize": [width, height],
        "inferenceSeconds": round(inference_s, 2),
        "peakAllocatedGiB": round(peak, 2),
        "cache": {
            "scaleFrames": SCALE_FRAMES,
            "window": WINDOW,
            "keyframeInterval": KEYFRAME_INTERVAL,
        },
    }
    (args.dataset.parent / "lingbot.json").write_text(json.dumps(summary), encoding="utf-8")
    print(f"Wrote {len(names)} cameras and {count} predicted points", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
