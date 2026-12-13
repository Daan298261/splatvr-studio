"""Optional gsplat MCMC + Bilateral Grid trainer (Wave 6B)."""

from __future__ import annotations

import importlib.util
import shutil
import sys


def _import_gsplat() -> bool:
    return importlib.util.find_spec("gsplat") is not None


def nvcc_available() -> bool:
    return shutil.which("nvcc") is not None


def cuda_ops_available() -> bool:
    """True only when gsplat's CUDA extension actually loads (needs nvcc or a matching wheel)."""
    if not _import_gsplat():
        return False
    try:
        import gsplat.cuda._backend as backend  # type: ignore[import-not-found]
    except Exception:  # noqa: BLE001
        return False
    # Upstream sets the compiled module to None when the toolkit is missing.
    compiled = getattr(backend, "_C", None)
    if compiled is None:
        # Some builds expose helpers without _C; probe CameraModelType as a second signal.
        return (
            hasattr(backend, "CameraModelType") and backend.CameraModelType is not None
        )
    return True


def availability_message() -> str:
    if cuda_ops_available():
        return ""
    if _import_gsplat() and not nvcc_available():
        return (
            "gsplat 1.5.3 is installed but CUDA ops are disabled: no CUDA Toolkit nvcc "
            "and no prebuilt cu128 Windows wheel for torch 2.11+cu128 / sm_120. "
            "Install NVIDIA CUDA Toolkit 12.8 (nvcc) to JIT-compile, or use OOOSplat Brush Ultra."
        )
    if nvcc_available():
        return (
            "gsplat is not installed; install gsplat into the LingBot-Map venv "
            "(scripts/wave6b_ai_install.py) so nvcc can build the CUDA extension."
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
    # CUDA ops present: still no full MCMC trainer CLI wired in this build.
    # Keep fail-closed rather than claiming a silent success.
    sys.stderr.write(
        "gsplat CUDA ops are available, but the MCMC + Bilateral Grid trainer CLI "
        "is not wired in this build; Brush Ultra remains the default trainer.\n"
    )
    return 2
