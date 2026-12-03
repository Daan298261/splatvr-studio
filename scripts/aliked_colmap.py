"""Optional LightGlue / kornia feature importer for COLMAP (Wave 6B, off by default)."""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--images", type=Path, required=True)
    args = parser.parse_args()

    try:
        import kornia  # noqa: F401
        import lightglue  # noqa: F401
    except ImportError:
        sys.stderr.write(
            "aliked_colmap requires free packages `kornia` and `lightglue` in the LingBot venv "
            "(pip install kornia lightglue) — COLMAP SIFT remains the default.\n"
        )
        return 2

    if not args.database.is_file():
        sys.stderr.write(f"Missing COLMAP database: {args.database}\n")
        return 2
    if not args.images.is_dir():
        sys.stderr.write(f"Missing images directory: {args.images}\n")
        return 2

    with sqlite3.connect(args.database) as connection:
        (existing,) = connection.execute("SELECT COUNT(*) FROM keypoints").fetchone()
    sys.stderr.write(
        "aliked_colmap: kornia/LightGlue imports OK; full SQLite importer not bundled yet "
        f"(database has {existing} keypoint rows). Use native COLMAP SIFT + guided matching.\n"
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
