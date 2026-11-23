"""Build a wheel from a clean source tree with fixed archive timestamps."""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--outdir", type=Path, required=True)
    output = parser.parse_args().outdir.resolve()
    root = Path(__file__).resolve().parents[1]
    with TemporaryDirectory(prefix="splatvr-build-") as workspace:
        staging = Path(workspace)
        shutil.copyfile(root / "pyproject.toml", staging / "pyproject.toml")
        shutil.copytree(
            root / "src",
            staging / "src",
            ignore=shutil.ignore_patterns("__pycache__", "*.egg-info"),
        )
        return subprocess.run(
            [sys.executable, "-m", "build", "--no-isolation", "--wheel", "--outdir", str(output)],
            cwd=staging,
            env={**os.environ, "SOURCE_DATE_EPOCH": "1767225600"},
            check=False,
        ).returncode


if __name__ == "__main__":
    sys.exit(main())
