"""Optional gsplat MCMC + Bilateral Grid trainer (Wave 6B)."""

from __future__ import annotations

import importlib.util
import os
import shutil
import sys
from pathlib import Path


# Standard Toolkit layouts plus optional operator-managed extract under AppData.
_CUDA_CANDIDATE_ROOTS = (
    Path(r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA"),
    Path(os.environ.get("LOCALAPPDATA") or Path.home())
    / "SplatVR Studio"
    / "cuda-toolkit",
)


def _import_gsplat() -> bool:
    return importlib.util.find_spec("gsplat") is not None


def _nvcc_candidates() -> list[Path]:
    found: list[Path] = []
    which = shutil.which("nvcc")
    if which:
        found.append(Path(which))
    for key in ("CUDA_HOME", "CUDA_PATH"):
        root = os.environ.get(key)
        if root:
            candidate = Path(root) / "bin" / ("nvcc.exe" if os.name == "nt" else "nvcc")
            if candidate.is_file():
                found.append(candidate)
    nvcc_name = "nvcc.exe" if os.name == "nt" else "nvcc"
    for base in _CUDA_CANDIDATE_ROOTS:
        if not base.is_dir():
            continue
        # Flat extract: .../cuda-toolkit/bin/nvcc.exe
        flat = base / "bin" / nvcc_name
        if flat.is_file():
            found.append(flat)
        # Prefer the highest versioned toolkit folder when several exist.
        versions = sorted(
            (p for p in base.iterdir() if p.is_dir() and (p / "bin" / nvcc_name).is_file()),
            key=lambda p: p.name,
            reverse=True,
        )
        for version_dir in versions:
            found.append(version_dir / "bin" / nvcc_name)
    # Deduplicate while preserving order.
    seen: set[str] = set()
    unique: list[Path] = []
    for path in found:
        key = str(path.resolve()) if path.exists() else str(path)
        if key in seen:
            continue
        seen.add(key)
        unique.append(path)
    return unique


def resolve_nvcc() -> Path | None:
    """Return the first usable nvcc path, or None when the toolkit is absent."""
    for candidate in _nvcc_candidates():
        if candidate.is_file():
            return candidate
    return None


def nvcc_available() -> bool:
    return resolve_nvcc() is not None


def cuda_home() -> Path | None:
    """Toolkit root for CUDA_HOME / CUDA_PATH when nvcc is discoverable."""
    nvcc = resolve_nvcc()
    if nvcc is None:
        return None
    # .../bin/nvcc -> toolkit root
    return nvcc.parent.parent


def ensure_cuda_env() -> Path | None:
    """Populate CUDA_HOME/PATH from a discovered toolkit so gsplat can load a warm .pyd."""
    home = cuda_home()
    if home is None:
        return None
    os.environ.setdefault("CUDA_HOME", str(home))
    os.environ.setdefault("CUDA_PATH", str(home))
    bin_dir = str(home / "bin")
    path = os.environ.get("PATH", "")
    if bin_dir.lower() not in path.lower():
        os.environ["PATH"] = bin_dir + os.pathsep + path
    return home


def cuda_ops_available() -> bool:
    """True only when gsplat's CUDA extension actually loads (needs nvcc or a matching wheel)."""
    if not _import_gsplat():
        return False
    ensure_cuda_env()
    try:
        import gsplat.cuda._backend as backend  # type: ignore[import-not-found]
    except Exception:  # noqa: BLE001
        return False
    # Upstream sets the compiled module to None when the toolkit is missing.
    compiled = getattr(backend, "_C", None)
    if compiled is None:
        # Some builds expose helpers without _C; probe CameraModelType as a second signal.
        return hasattr(backend, "CameraModelType") and backend.CameraModelType is not None
    return True


def availability_message() -> str:
    if cuda_ops_available():
        return ""
    has_gsplat = _import_gsplat()
    has_nvcc = nvcc_available()
    if has_gsplat and not has_nvcc:
        return (
            "gsplat 1.5.3 is installed but CUDA ops are disabled: no CUDA Toolkit nvcc "
            "and no prebuilt cu128 Windows wheel for torch 2.11+cu128 / sm_120. "
            "Install NVIDIA CUDA Toolkit 12.8 (nvcc) matching torch.version.cuda, "
            "then re-run scripts/wave6b_ai_install.py, or use OOOSplat Brush Ultra."
        )
    if has_nvcc and not has_gsplat:
        return (
            "gsplat is not installed; install gsplat into the LingBot-Map venv "
            "(scripts/wave6b_ai_install.py) so nvcc can build the CUDA extension."
        )
    if has_gsplat and has_nvcc:
        home = cuda_home()
        hint = f" (CUDA_HOME={home})" if home is not None else ""
        return (
            "gsplat is installed and nvcc was found"
            f"{hint}, but the CUDA extension failed to load. "
            "Re-run scripts/wave6b_ai_install.py from a VS x64 Developer shell "
            "(vcvars64) so JIT/source build can compile ops, or use Brush Ultra."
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
