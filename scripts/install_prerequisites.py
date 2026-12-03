"""Install-time checks. Reconstruction itself stays offline.

Prints what the installer includes. ``--fetch-godot`` is the only network step,
and it runs only when asked. A failed checksum leaves nothing installed.

# TODO: GDGS Raster has no pinned binary, so this script does not fetch it.
"""

from __future__ import annotations

import argparse
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve()
for candidate in (HERE.parents[1] / "src", HERE.parents[1]):
    if (candidate / "splatvr_studio").is_dir():
        sys.path.insert(0, str(candidate))
        break

from splatvr_studio.prerequisites import (  # noqa: E402
    GODOT_BYTES,
    GODOT_NAME,
    GODOT_URL,
    requirement_report,
    verify_godot_archive,
)


def fetch_godot(destination: Path) -> Path:
    destination.mkdir(parents=True, exist_ok=True)
    target = destination / GODOT_NAME
    part = target.with_name(target.name + ".part")
    if target.is_file():
        try:
            verify_godot_archive(target)
        except (OSError, ValueError):
            target.unlink()
        else:
            return target
    part.unlink(missing_ok=True)
    with urllib.request.urlopen(GODOT_URL, timeout=60) as response, part.open("wb") as stream:
        while block := response.read(8 * 2**20):
            stream.write(block)
    try:
        verify_godot_archive(part)
    except (OSError, ValueError):
        part.unlink(missing_ok=True)
        raise
    if part.stat().st_size != GODOT_BYTES:
        part.unlink(missing_ok=True)
        raise ValueError("Godot download was the wrong size.")
    part.replace(target)
    return target


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fetch-godot", action="store_true")
    parser.add_argument("--godot-dir", type=Path, default=Path("viewer-bin"))
    args = parser.parse_args()
    for row in requirement_report():
        print(f"{row['status']}: {row['name']} — {row['detail']}", flush=True)
    if args.fetch_godot:
        print(f"Downloading pinned Godot 4.3 into {args.godot_dir}", flush=True)
        print(fetch_godot(args.godot_dir), flush=True)
        print("Stock Godot does not include GDGS. Splat rendering stays a TODO.", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
