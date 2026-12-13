"""Post-SfM frame enhancement helpers (Wave 6B, opt-in, offline)."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

from .local_files import local_path

# Pinned offline weights (MIT NAFNet / BSD-3 RealESRGAN). Provision via
# ``scripts/wave6b_ai_install.py`` or installer staging from ``.verify/vendor/enhance-models``.
WEIGHTS = (
    (
        "NAFNet-REDS-width64.pth",
        271_756_689,
        "175fe8b3cdf3abedfbc87769779c3d9f491e05bb2e73ea9d627883f90a4b2df3",
        # Qualcomm AI Hub mirror of the megvii REDS checkpoint (byte-identical).
        "https://qaihub-public-assets.s3.us-west-2.amazonaws.com/qai-hub-models/models/nafnet_deblur/v1/NAFNet-REDS-width64.pth",
    ),
    (
        "RealESRGAN_x2plus.pth",
        67_061_725,
        "49fafd45f8fd7aa8d31ab2a22d14d91b536c34494a5cfe31eb5d89c2fa266abb",
        "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.1/RealESRGAN_x2plus.pth",
    ),
)

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp"}
SR_BLEND = 0.75  # conservative: 0.75 SR + 0.25 Lanczos2x


def default_weights_dir() -> Path:
    override = os.environ.get("SPLATVR_ENHANCE_MODELS")
    if override:
        return Path(override)
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "SplatVR Studio" / "enhance-models"


def bundled_weights_dir() -> Path | None:
    """Installer-staged copy next to the app package, when present."""
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "enhance-models"
        if (candidate / WEIGHTS[0][0]).is_file():
            return candidate
        candidate = parent / "vendor" / "enhance-models"
        if (candidate / WEIGHTS[0][0]).is_file():
            return candidate
    return None


def _has_weight_files(root: Path) -> bool:
    return all((root / name).is_file() for name, *_ in WEIGHTS)


def resolve_weights_dir(weights_dir: Path | None = None) -> Path:
    if weights_dir is not None:
        return local_path(weights_dir)
    primary = default_weights_dir()
    if _has_weight_files(primary):
        return primary
    bundled = bundled_weights_dir()
    if bundled is not None and _has_weight_files(bundled):
        return bundled
    return primary


def weights_available(weights_dir: Path | None = None) -> bool:
    root = resolve_weights_dir(weights_dir)
    return _has_weight_files(root)


def weight_paths(weights_dir: Path | None = None) -> dict[str, Path]:
    root = resolve_weights_dir(weights_dir)
    return {name: root / name for name, *_ in WEIGHTS}


def availability_message(weights_dir: Path | None = None) -> str:
    root = resolve_weights_dir(weights_dir)
    if weights_available(root):
        return ""
    return (
        "Optional enhance_frames needs local NAFNet + RealESRGAN weights under "
        f"{root} (offline copies; run scripts/wave6b_ai_install.py — no runtime download)."
    )


def _lingbot_python() -> Path | None:
    root = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "SplatVR Studio" / "lingbot-map"
    override = os.environ.get("SPLATVR_LINGBOT_HOME")
    if override:
        root = Path(override)
    exe = root / "env" / "Scripts" / "python.exe"
    return exe if exe.is_file() else None


def spandrel_importable(python: Path | None = None) -> bool:
    """Return whether ``spandrel`` imports in the LingBot venv (no network)."""
    if python is None:
        python = _lingbot_python()
    if python is None or not python.is_file():
        return False
    script = "import spandrel"
    try:
        completed = subprocess.run(  # noqa: S603
            [str(python), "-c", script],
            capture_output=True,
            check=False,
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return completed.returncode == 0


def enhance_ready(weights_dir: Path | None = None) -> bool:
    return spandrel_importable() and weights_available(weights_dir)


def ensure_weights_installed(weights_dir: Path | None = None) -> Path:
    """Copy pinned vendor weights into the AppData enhance-models folder when missing."""
    destination = local_path(weights_dir or default_weights_dir())
    destination.mkdir(parents=True, exist_ok=True)
    if weights_available(destination):
        return destination
    for source_root in (
        Path(__file__).resolve().parents[2] / ".verify" / "vendor" / "enhance-models",
        bundled_weights_dir(),
    ):
        if source_root is None or not source_root.is_dir():
            continue
        for name, size, digest, _url in WEIGHTS:
            src = source_root / name
            dst = destination / name
            if dst.is_file() and dst.stat().st_size == size:
                continue
            if not src.is_file():
                continue
            if _sha256(src) != digest:
                continue
            shutil.copyfile(src, dst)
        if weights_available(destination):
            return destination
    raise FileNotFoundError(availability_message(destination))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with local_path(path).open("rb") as stream:
        while block := stream.read(8 * 1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def list_images(folder: Path) -> list[Path]:
    root = local_path(folder)
    return sorted(p for p in root.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES)


def enhance_directory(
    images: Path,
    *,
    mode: str,
    weights_dir: Path | None = None,
    python: Path | None = None,
    output: Path | None = None,
) -> int:
    """Run deblur / SR over ``images`` using the LingBot venv. Returns process exit code."""
    if mode not in {"deblur", "sr2x", "both"}:
        raise ValueError(f"unsupported enhance mode: {mode}")
    weights = resolve_weights_dir(weights_dir)
    blocker = availability_message(weights)
    if blocker:
        sys.stderr.write(blocker + "\n")
        return 2
    py = python or _lingbot_python()
    if py is None or not spandrel_importable(py):
        sys.stderr.write(
            "enhance_frames needs spandrel in the LingBot-Map venv "
            "(scripts/wave6b_ai_install.py).\n"
        )
        return 2
    worker = Path(__file__).resolve().parents[2] / "scripts" / "_enhance_worker.py"
    if not worker.is_file():
        # Installed layout: scripts live next to the package under app/scripts.
        alt = Path(__file__).resolve().parents[1] / "scripts" / "_enhance_worker.py"
        worker = alt if alt.is_file() else worker
    command = [
        str(py),
        str(worker),
        "--images",
        str(local_path(images)),
        "--weights-dir",
        str(weights),
        "--mode",
        mode,
        "--blend",
        str(SR_BLEND),
    ]
    if output is not None:
        command.extend(["--output", str(local_path(output))])
    completed = subprocess.run(command, check=False)  # noqa: S603
    return int(completed.returncode)
