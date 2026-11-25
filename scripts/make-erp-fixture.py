"""Render a deterministic, textured room as a synthetic monocular 360° fixture.

This optional fixture generator uses NumPy and Pillow. It generates local
photos with known poses and no external content.
"""

import argparse
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter


def texture(seed: int) -> np.ndarray:
    random = np.random.default_rng(seed)
    layers = []
    for size, sigma in ((10, 0.65), (35, 0.4), (105, 0.25)):
        noise = random.integers(0, 256, size=(size, size, 3), dtype=np.uint8)
        layer = Image.fromarray(noise).resize((512, 512), Image.Resampling.BICUBIC)
        layers.append(np.asarray(layer.filter(ImageFilter.GaussianBlur(sigma)), dtype=float))
    return np.rint(0.38 * layers[0] + 0.38 * layers[1] + 0.24 * layers[2]).astype(np.uint8)


def render(rays: np.ndarray, position: np.ndarray, textures: list[np.ndarray]) -> np.ndarray:
    # Intersect the inward-facing walls, floor and ceiling of a rectangular room.
    boundary = np.where(rays > 0, [4.25, 3.0, 5.0], [-4.25, 0.0, -5.0])
    depth = (boundary - position) / np.where(abs(rays) > 1e-10, rays, 1e-10)
    axis = np.argmin(depth, axis=-1)
    nearest = np.min(depth, axis=-1)
    side = axis * 2 + (np.take_along_axis(rays, axis[..., None], axis=-1)[..., 0] > 0)
    # Add two pieces of solid geometry to provide occlusion and depth variation.
    for index, (low, high) in enumerate(
        [
            ((-2.6, 0.0, 1.0), (-1.9, 2.6, 1.8)),
            ((1.8, 0.0, -2.4), (2.9, 1.1, -1.5)),
        ]
    ):
        safe = np.where(abs(rays) > 1e-10, rays, 1e-10)
        first, second = (np.array(low) - position) / safe, (np.array(high) - position) / safe
        entry_axis = np.argmax(np.minimum(first, second), axis=-1)
        entry = np.max(np.minimum(first, second), axis=-1)
        leave = np.min(np.maximum(first, second), axis=-1)
        hit = (entry < leave) & (entry > 0) & (entry < nearest)
        nearest[hit] = entry[hit]
        axis[hit] = entry_axis[hit]
        side[hit] = 6 + index
    location = position + rays * nearest[..., None]
    image = np.empty(rays.shape, dtype=np.uint8)
    coordinates = ((location + 9) * 70).astype(int) % 512
    for surface, material in enumerate(textures):
        for normal in range(3):
            mask = (side == surface) & (axis == normal)
            uv = coordinates[mask]
            image[mask] = material[uv[:, (normal + 1) % 3], uv[:, (normal + 2) % 3]]
    return image


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--stationary", action="store_true", help="Rotate around one optical center"
    )
    args = parser.parse_args()
    args.output.mkdir()
    width, height, count = 2048, 1024, 36
    longitude = ((np.arange(width) + 0.5) / width - 0.5) * math.tau
    latitude = (0.5 - (np.arange(height) + 0.5) / height) * math.pi
    lon, lat = np.meshgrid(longitude, latitude)
    textures = [texture(index + 370) for index in range(8)]
    for frame in range(count):
        angle = frame / count * math.tau
        yaw = angle if args.stationary else 0.22 * math.sin(angle)
        rays = np.stack(
            (np.cos(lat) * np.sin(lon + yaw), np.sin(lat), np.cos(lat) * np.cos(lon + yaw)),
            axis=-1,
        )
        motion = 0 if args.stationary else 1
        position = np.array(
            [
                motion * 1.35 * math.cos(angle),
                1.45 + motion * 0.10 * math.sin(angle),
                motion * math.sin(angle),
            ]
        )
        Image.fromarray(render(rays, position, textures)).save(
            args.output / f"{frame:03}.jpg", quality=95, subsampling=0
        )


if __name__ == "__main__":
    main()
