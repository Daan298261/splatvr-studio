"""Headless LingBot-Map v2 inference inside its own installed environment.

Streams frames through ``load_model(..., compile=False)``. The first result arrives after the
8-frame prefix. OpenCV camera-to-world poses are inverted and handed to the same Brush
dataset writer as v1. Network access is refused before the model is built.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import socket
import sys
import time
from pathlib import Path

CONFIDENCE = 1.5
STRIDE = 10
MAX_SEED_POINTS = 50_000
DEVICE_ATTENTION_NAME = "torch-sdpa-device-kv"
DEVICE_KV_ENV_VAR = "SPLATVR_LINGBOT_V2_DEVICE_KV"
DEVICE_KV_FRAME_LIMIT = 65
DEVICE_KV_MIN_FREE_GIB = 10.0


def refuse_network() -> None:
    def blocked(*_: object, **__: object) -> None:
        raise OSError("LingBot-Map v2 runs offline; network access is disabled.")

    socket.socket.connect = blocked  # type: ignore[method-assign]
    socket.create_connection = blocked  # type: ignore[assignment]
    socket.getaddrinfo = blocked  # type: ignore[assignment]


def select_kv_cache_mode(
    *,
    opt_in: bool,
    frame_count: int,
    free_cuda_gib: float | None,
    platform: str = sys.platform,
) -> tuple[bool, dict[str, object]]:
    """Choose CPU vs. opt-in CUDA-resident K/V cache with strict Windows VRAM/frame gates."""
    rounded_free = (
        round(free_cuda_gib, 2)
        if free_cuda_gib is not None and math.isfinite(free_cuda_gib)
        else None
    )
    if not opt_in:
        return True, {
            "mode": "cpu",
            "requested": "cpu",
            "fallback": False,
            "reason": "default_cpu",
            "freeCudaGiB": rounded_free,
        }
    if platform != "win32":
        return True, {
            "mode": "cpu",
            "requested": "device",
            "fallback": True,
            "reason": f"unsupported_platform:{platform}",
            "freeCudaGiB": rounded_free,
        }
    if frame_count >= DEVICE_KV_FRAME_LIMIT:
        return True, {
            "mode": "cpu",
            "requested": "device",
            "fallback": True,
            "reason": f"frame_count_exceeds_limit:{frame_count}>={DEVICE_KV_FRAME_LIMIT}",
            "freeCudaGiB": rounded_free,
        }
    if free_cuda_gib is None or not math.isfinite(free_cuda_gib):
        return True, {
            "mode": "cpu",
            "requested": "device",
            "fallback": True,
            "reason": "free_vram_unavailable",
            "freeCudaGiB": None,
        }
    if free_cuda_gib < DEVICE_KV_MIN_FREE_GIB:
        return True, {
            "mode": "cpu",
            "requested": "device",
            "fallback": True,
            "reason": f"insufficient_free_vram:{free_cuda_gib:.2f}<{DEVICE_KV_MIN_FREE_GIB:.1f}",
            "freeCudaGiB": rounded_free,
        }
    return False, {
        "mode": "device",
        "requested": "device",
        "fallback": False,
        "reason": "device_kv_gate_passed",
        "freeCudaGiB": rounded_free,
    }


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
    parser.add_argument(
        "--device-kv",
        action="store_true",
        help="Use device K/V on Windows for at most 64 frames with at least 10 GiB free VRAM.",
    )
    args = parser.parse_args()
    if args.max_points < 1:
        parser.error("--max-points must be >= 1")
    device_kv_opt_in = args.device_kv or os.environ.get(DEVICE_KV_ENV_VAR, "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    sys.path[:0] = [str(args.source), str(args.package)]
    refuse_network()
    import numpy as np
    import torch
    from lingbot_map2.aggregator import stream as native_stream
    from lingbot_map2.models.gcr_stream import load_model
    from PIL import Image, ImageOps

    from splatvr_studio.lingbot import transforms_document
    from splatvr_studio.lingbot_v2 import (
        ATTENTION_NAME,
        CONFIG_FILE,
        MAX_FRAMES,
        MODEL_HEIGHT,
        MODEL_REVISION,
        MODEL_WIDTH,
        PREFIX_FRAMES,
        SOURCE_COMMIT,
        WEIGHTS_SHA256,
        WINDOW,
        cover_crop_box,
        cover_intrinsics,
        opencv_c2w_to_w2c,
    )
    from splatvr_studio.lingbot_v2_attention import make_paged_cache

    if not torch.cuda.is_available():
        sys.stderr.write("LingBot-Map v2 needs a CUDA GPU; none is available.\n")
        return 2
    if not torch.cuda.is_bf16_supported():
        sys.stderr.write("LingBot-Map v2 needs a BF16-capable CUDA GPU.\n")
        return 2
    native_stream.PagedKVCache = make_paged_cache(torch)
    paths = sorted(
        path for path in args.frames.iterdir() if path.suffix.lower() in {".jpg", ".jpeg", ".png"}
    )
    if not PREFIX_FRAMES <= len(paths) <= MAX_FRAMES:
        sys.stderr.write(f"LingBot-Map v2 expects {PREFIX_FRAMES} to {MAX_FRAMES} frames.\n")
        return 2
    started = time.monotonic()
    model = load_model(
        args.checkpoint,
        config=args.source / CONFIG_FILE,
        compile=False,
        width=MODEL_WIDTH,
        height=MODEL_HEIGHT,
        backbone_bf16=True,
        max_frames=len(paths),
    )
    load_s = time.monotonic() - started
    print(f"Model ready in {load_s:.1f}s", flush=True)
    free_cuda_gib: float | None = None
    if device_kv_opt_in:
        try:
            free_bytes, _ = torch.cuda.mem_get_info()
            free_cuda_gib = free_bytes / 2**30
        except RuntimeError:
            pass  # An unavailable memory probe must keep the existing CPU path.
    offload_kv, kv_info = select_kv_cache_mode(
        opt_in=device_kv_opt_in,
        frame_count=len(paths),
        free_cuda_gib=free_cuda_gib,
    )
    if kv_info["mode"] == "device":
        print(
            f"KV cache mode: device (offload_kv=False; frames={len(paths)}, "
            f"free={kv_info['freeCudaGiB']:.2f} GiB >= {DEVICE_KV_MIN_FREE_GIB:.1f} GiB)",
            flush=True,
        )
    elif kv_info["fallback"]:
        free_text = (
            f"{kv_info['freeCudaGiB']:.2f} GiB" if kv_info["freeCudaGiB"] is not None else "unknown"
        )
        print(
            f"KV cache mode: cpu fallback (offload_kv=True; reason={kv_info['reason']}, "
            f"frames={len(paths)}, free={free_text})",
            flush=True,
        )
    else:
        print("KV cache mode: cpu (offload_kv=True; default)", flush=True)
    poses, intrinsics, depths, confidences, pixels = [], [], [], [], []
    inferred = time.monotonic()
    with model.create_stream(
        output_device="cpu", offload_kv=offload_kv, depth_chunk_size=1
    ) as stream:
        for frame_index, path in enumerate(paths):
            with Image.open(path) as opened:
                frame = np.asarray(ImageOps.exif_transpose(opened).convert("RGB"))
            result = stream.online(frame, persistent=True)
            if result is None:
                continue
            batch_poses = np.asarray(result["poses_c2w"])
            batch_k = np.asarray(result["intrinsics"])
            batch_depth = np.asarray(result["depth"]).reshape(-1, MODEL_HEIGHT, MODEL_WIDTH)
            batch_conf = np.asarray(result["depth_conf"]).reshape(-1, MODEL_HEIGHT, MODEL_WIDTH)
            indices = np.asarray(result["frame_indices"]).tolist()
            if indices != list(range(len(poses), len(poses) + len(batch_poses))):
                raise ValueError("LingBot-Map v2 returned out-of-order frame results.")
            if not len(batch_poses) == len(batch_k) == len(batch_depth) == len(batch_conf):
                raise ValueError("LingBot-Map v2 returned inconsistent batch dimensions.")
            for index in range(len(batch_poses)):
                poses.append(batch_poses[index])
                intrinsics.append(batch_k[index])
                depths.append(batch_depth[index])
                confidences.append(batch_conf[index])
            if (frame_index + 1) % 8 == 0 or frame_index + 1 == len(paths):
                pct = 16 + 17 * (frame_index + 1) / len(paths)
                message = f"{pct:.1f}% Reconstructing: {frame_index + 1}/{len(paths)} v2 views"
                print(message, flush=True)
    if len(poses) != len(paths):
        sys.stderr.write("LingBot-Map v2 did not return one pose per frame.\n")
        return 3
    torch.cuda.synchronize()
    inference_s = time.monotonic() - inferred
    peak = torch.cuda.max_memory_allocated() / 2**30
    print(f"Inference done in {inference_s:.1f}s, peak {peak:.2f} GiB", flush=True)

    exporting = time.monotonic()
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
        keep = np.isfinite(d) & (d > 0) & np.isfinite(c) & (c >= CONFIDENCE)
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
    if len(xyz) == 0:
        sys.stderr.write("LingBot-Map v2 produced no confident depth points.\n")
        return 3
    count = write_points(args.dataset / "points.ply", xyz, rgb)
    document = transforms_document(names, w2c, full_intrinsics, full_sizes)
    (args.dataset / "transforms.json").write_text(json.dumps(document), encoding="utf-8")
    summary = {
        "sourceCommit": SOURCE_COMMIT,
        "modelRevision": MODEL_REVISION,
        "checkpointSha256": WEIGHTS_SHA256,
        "cameras": len(names),
        "predictedPoints": count,
        "imageSize": list(full_sizes[0]),
        "modelImageSize": [MODEL_WIDTH, MODEL_HEIGHT],
        "modelLoadSeconds": round(load_s, 2),
        "inferenceSeconds": round(inference_s, 2),
        "datasetExportSeconds": round(time.monotonic() - exporting, 2),
        "peakAllocatedGiB": round(peak, 2),
        "cache": {
            "attention": ATTENTION_NAME if offload_kv else DEVICE_ATTENTION_NAME,
            "scaleFrames": PREFIX_FRAMES,
            "window": WINDOW,
            "kvMode": kv_info["mode"],
            "kvRequested": kv_info["requested"],
            "kvOffload": offload_kv,
            "kvFallback": kv_info["fallback"],
            "kvReason": kv_info["reason"],
            "kvFreeCudaGiB": kv_info["freeCudaGiB"],
        },
    }
    (args.dataset.parent / "lingbot.json").write_text(json.dumps(summary), encoding="utf-8")
    print(f"Wrote {count} seed points and {len(names)} cameras", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
