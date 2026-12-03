"""Optional gsplat MCMC + Bilateral Grid trainer (Wave 6B)."""

from __future__ import annotations

import importlib.util
import shutil
import sys


def _import_gsplat() -> bool:
    return importlib.util.find_spec("gsplat") is not None


def nvcc_available() -> bool:
    return shutil.which("nvcc") is not None


def availability_message() -> str:
    if _import_gsplat():
        return ""
    if nvcc_available():
        return (
            "gsplat is not installed; install a cu128 wheel matching torch 2.11+cu128 "
            "into the LingBot-Map venv (no nvcc required when the wheel matches)."
        )
    return (
        "gsplat backend needs a matching prebuilt cu128 wheel or CUDA Toolkit nvcc; "
        "use OOOSplat Brush Ultra (Wave 6A) instead."
    )


def train(*_args: object, **_kwargs: object) -> int:
    message = availability_message()
    if message:
        sys.stderr.write(message + "\n")
        return 2
    sys.stderr.write(
        "gsplat MCMC + Bilateral Grid trainer hook is not wired in this build; "
        "Brush Ultra remains the default trainer.\n"
    )
    return 2
