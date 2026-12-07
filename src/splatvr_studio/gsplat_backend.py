"""Optional gsplat MCMC + Bilateral Grid trainer (Wave 6B, requires CUDA Toolkit nvcc)."""

from __future__ import annotations

import shutil
import sys


def nvcc_available() -> bool:
    return shutil.which("nvcc") is not None


def availability_message() -> str:
    if nvcc_available():
        return ""
    return (
        "gsplat backend requires NVIDIA CUDA Toolkit (nvcc) or a matching cu128 wheel; "
        "not available on this host — use OOOSplat Brush Ultra (Wave 6A) instead."
    )


def train(*_args: object, **_kwargs: object) -> int:
    message = availability_message()
    if message:
        sys.stderr.write(message + "\n")
        return 2
    sys.stderr.write("gsplat backend is not wired in Wave 6A; use Brush Ultra.\n")
    return 2
