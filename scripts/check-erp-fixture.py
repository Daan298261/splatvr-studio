"""Check the native Fast artifacts from a moving stitched 360° fixture."""

import argparse
import json
import struct
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from splatvr_studio.ply import validate_ply

# Right, down and forward axes of each pinhole camera in ERP camera space.
FACE_ROTATIONS = {
    "front": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
    "back": [[-1, 0, 0], [0, 1, 0], [0, 0, -1]],
    "left": [[0, 0, 1], [0, 1, 0], [-1, 0, 0]],
    "right": [[0, 0, -1], [0, 1, 0], [1, 0, 0]],
    "up": [[1, 0, 0], [0, 0, 1], [0, -1, 0]],
    "down": [[1, 0, 0], [0, 0, -1], [0, 1, 0]],
}
XYZ_RGB = struct.Struct("<3f3B")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def pose(values: list[float]) -> tuple[np.ndarray, np.ndarray]:
    w, x, y, z, tx, ty, tz = values
    require(abs(w * w + x * x + y * y + z * z - 1) < 1e-6, "Invalid pose quaternion")
    rotation = np.array(
        [
            [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
        ]
    )
    return -rotation.T @ [tx, ty, tz], rotation


def read_poses(folder: Path, camera_model: str) -> dict:
    cameras = [
        row.split()
        for row in (folder / "cameras.txt").read_text().splitlines()
        if row and not row.startswith("#")
    ]
    require(len(cameras) == 1 and cameras[0][1] == camera_model, "Unexpected camera model")
    focal = 256 / np.tan(np.deg2rad(46))
    expected = (
        [512, 512, focal, focal, 256, 256]
        if camera_model == "PINHOLE"
        else [2048, 1024, 2048, 1024]
    )
    require(
        np.allclose(list(map(float, cameras[0][2:])), expected, atol=1e-7, rtol=0),
        "Unexpected fixture intrinsics",
    )
    rows = (folder / "images.txt").read_text().splitlines()
    records = [row for row in rows if not row.startswith("#")]
    return {
        int(fields[0]): (fields[9], pose(list(map(float, fields[1:8]))))
        for row in records[::2]
        for fields in [row.split(maxsplit=9)]
    }


def check_tracks(folder: Path, cameras: set[int], sparse_ply: Path) -> None:
    edges = {image: set() for image in cameras}
    expected: Counter[bytes] = Counter()
    with (folder / "points3D.txt").open() as stream:
        for row in stream:
            if not row.strip() or row.startswith("#"):
                continue
            fields = row.split()
            point = XYZ_RGB.pack(*map(float, fields[1:4]), *map(int, fields[4:7]))
            expected[point] += 1
            track = list(map(int, fields[8::2]))
            for image in track[1:]:
                edges[track[0]].add(image)
                edges[image].add(track[0])
    pending = {next(iter(cameras))}
    reached = set()
    while pending:
        image = pending.pop()
        reached.add(image)
        pending.update(edges[image] - reached)
    require(reached == cameras, "Authoritative camera track graph is disconnected")
    with sparse_ply.open("rb") as stream:
        for line in stream:
            if line.strip() == b"end_header":
                break
        payload = stream.read()
    actual = Counter(
        payload[index : index + XYZ_RGB.size] for index in range(0, len(payload), XYZ_RGB.size)
    )
    require(actual == expected, "Sparse PLY XYZ/RGB records differ from COLMAP tracks")


def check_faces(
    manifest: Path, times: Path, sphere: dict, faces: dict, *, physical: bool
) -> np.ndarray:
    cache = json.loads(manifest.read_text(encoding="utf-8"))
    time_rows = json.loads(times.read_text(encoding="utf-8"))
    if not physical:
        require(len(time_rows) == len(sphere) == 36, "Expected every synthetic frame to register")
    timestamps = {row["sourceFrameIndex"]: row for row in time_rows}
    require(
        len(cache["faces"]) == len(faces) == 6 * len(sphere),
        "Expected all six faces per registered frame",
    )
    ordinals = {
        index: ordinal
        for ordinal, index in enumerate(
            sorted({face["source_frame_index"] for face in cache["faces"]})
        )
    }
    grouped = defaultdict(set)
    centers = {}
    for face in cache["faces"]:
        index, direction = face["source_frame_index"], face["face"]
        timestamp = timestamps[index]
        require(
            face["pts"] == timestamp["pts"]
            and abs(face["timestamp_seconds"] - timestamp["timestampSeconds"]) < 1e-9
            and (physical or abs(face["timestamp_seconds"] - index / 6) < 1e-6),
            "Face timestamps do not match the source video",
        )
        erp_name, (center, rotation) = sphere[face["erp_image_id"]]
        pinhole_name, (pinhole_center, pinhole_rotation) = faces.pop(face["image_id"])
        manifest_center, manifest_rotation = pose(face["qvec"] + face["tvec"])
        require(erp_name == face["erp_name"], "ERP image identifier mismatch")
        require(
            pinhole_name == face["image_name"]
            and pinhole_name == f"frame_{ordinals[index]:010}/{direction}.png"
            and (manifest.parent / "images" / pinhole_name).is_file(),
            "Training image identifier mismatch",
        )
        require(
            np.allclose(pinhole_center, center, atol=1e-7, rtol=0)
            and np.allclose(pinhole_center, manifest_center, atol=1e-7, rtol=0)
            and np.allclose(pinhole_rotation, manifest_rotation, atol=1e-7, rtol=0)
            and np.allclose(
                pinhole_rotation, FACE_ROTATIONS[direction] @ rotation, atol=1e-7, rtol=0
            ),
            "Training pose does not match the co-centered cube face",
        )
        grouped[index].add(direction)
        require(
            centers.setdefault(index, face["erp_image_id"]) == face["erp_image_id"],
            "Faces disagree on the source image",
        )
    require(
        len(grouped) == len(sphere)
        and len(set(centers.values())) == len(sphere)
        and all(directions == FACE_ROTATIONS.keys() for directions in grouped.values()),
        "Incomplete or duplicated mapping between ERP and training views",
    )
    return np.array([sphere[centers[index]][1][0] for index in sorted(centers)])


def path_error(centers: np.ndarray) -> float:
    angle = np.arange(36) * (2 * np.pi / 36)
    truth = np.column_stack((1.35 * np.cos(angle), 0.10 * np.sin(angle), np.sin(angle)))
    estimated = centers - centers.mean(axis=0)
    span = np.linalg.norm(estimated)
    require(span > 1e-6, "Recovered path has no measurable translation")
    # Compare shapes after fitting the arbitrary SfM axes and scale.
    u, singular_values, vt = np.linalg.svd(estimated.T @ truth)
    aligned = (estimated @ u @ vt) * (singular_values.sum() / span**2)
    return float(np.linalg.norm(aligned - truth) / np.linalg.norm(truth))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("manifest", "times", "authoritative", "sphere", "training", "gaussian", "sparse"):
        parser.add_argument(name, type=Path)
    parser.add_argument(
        "--physical", action="store_true", help="Check translation without known poses"
    )
    args = parser.parse_args()
    authoritative = read_poses(args.authoritative, "EQUIRECTANGULAR")
    sphere = read_poses(args.sphere, "EQUIRECTANGULAR")
    require(
        sphere.keys() == authoritative.keys()
        and all(
            np.allclose(center, authoritative[image_id][1][0], atol=1e-7, rtol=0)
            and np.allclose(rotation, authoritative[image_id][1][1], atol=1e-7, rtol=0)
            for image_id, (_, (center, rotation)) in sphere.items()
        ),
        "Spherical training poses differ from the authoritative solution",
    )
    faces = read_poses(args.training, "PINHOLE")
    face_count = len(faces)
    centers = check_faces(args.manifest, args.times, sphere, faces, physical=args.physical)
    if args.physical:
        geometry = np.loadtxt(args.authoritative / "points3D.txt", usecols=(1, 2, 3), ndmin=2)
        reference_range = float(np.median(np.linalg.norm(geometry - centers.mean(axis=0), axis=1)))
        require(np.isfinite(reference_range) and reference_range > 0, "Invalid sparse scene range")
        span = max(float(np.max(np.linalg.norm(centers - center, axis=1))) for center in centers)
        span_ratio = span / reference_range
        require(span_ratio >= 0.01, "Registered camera span is below 1% of median scene range")
        motion = {"camera_span_to_median_scene_range": span_ratio}
    else:
        error = path_error(centers)
        require(error < 0.05, f"Aligned camera path error exceeds 5% ({error:.2%})")
        motion = {"relative_camera_path_error": error}
    sparse = validate_ply(args.sparse, "sparse")
    check_tracks(args.authoritative, set(authoritative), args.sparse)
    gaussian = validate_ply(args.gaussian, "gaussian")
    print(
        json.dumps(
            {
                "registered_frames": len(sphere),
                "timestamp_linked_faces": face_count,
                "track_components": 1,
                **motion,
                "sparse": {"vertices": sparse.vertices, "sha256": sparse.sha256},
                "gaussian": {"vertices": gaussian.vertices, "sha256": gaussian.sha256},
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
