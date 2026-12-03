"""Post-SfM frame enhancement helpers (Wave 6B, opt-in, offline)."""

from __future__ import annotations

from pathlib import Path


def default_weights_dir() -> Path:
    return Path.home() / "AppData" / "Local" / "SplatVR Studio" / "enhance-models"


def weights_available(weights_dir: Path | None = None) -> bool:
    root = weights_dir or default_weights_dir()
    nafnet = root / "NAFNet-REDS-width64.pth"
    realesrgan = root / "RealESRGAN_x2plus.pth"
    return nafnet.is_file() and realesrgan.is_file()


def availability_message(weights_dir: Path | None = None) -> str:
    if weights_available(weights_dir):
        return ""
    root = weights_dir or default_weights_dir()
    return (
        "Optional enhance_frames needs local NAFNet + RealESRGAN weights under "
        f"{root} (offline copies; no automatic download)."
    )


def spandrel_importable(python: Path | None = None) -> bool:
    """Return whether ``spandrel`` imports in the LingBot venv (no network)."""
    if python is None:
        python = _lingbot_python()
    if python is None or not python.is_file():
        return False
    import subprocess

    script = "import spandrel"
    try:
        completed = subprocess.run(  # noqa: S603
            [str(python), "-c", script],
            capture_output=True,
            check=False,
        )
    except OSError:
        return False
    return completed.returncode == 0


def _lingbot_python() -> Path | None:
    root = Path.home() / "AppData" / "Local" / "SplatVR Studio" / "lingbot-map" / "env"
    exe = root / "Scripts" / "python.exe"
    return exe if exe.is_file() else None


def enhance_ready(weights_dir: Path | None = None) -> bool:
    return spandrel_importable() and weights_available(weights_dir)
