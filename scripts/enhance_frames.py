"""Optional post-SfM deblur / conservative 2x SR (Wave 6B, deferred without spandrel wheel)."""

from __future__ import annotations

import argparse
import sys


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sparse", type=str, required=True)
    parser.add_argument("--images", type=str, required=True)
    parser.add_argument(
        "--mode",
        choices=("deblur", "sr2x", "both"),
        default="sr2x",
    )
    args = parser.parse_args()
    sys.stderr.write(
        "Wave 6B enhance_frames is not bundled yet (spandrel + CameraBin scaler). "
        f"Args: sparse={args.sparse!r} images={args.images!r} mode={args.mode}\n"
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
