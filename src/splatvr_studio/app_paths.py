"""OS-specific locations for SplatVR's writable data."""

import os
import sys
from pathlib import Path


def data_directory(override: str | None = None, *, require_windows_base: bool = False) -> Path:
    if override is not None:
        base = Path(override)
    elif local := os.environ.get("LOCALAPPDATA"):
        # Tests isolate the real profile by setting LOCALAPPDATA on every OS.
        base = Path(local)
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        if require_windows_base:
            raise OSError("Recent projects need LOCALAPPDATA.")
        base = Path.home() / "AppData" / "Local"
    return base / "SplatVR"


def studio_directory(*parts: str) -> Path:
    """Optional backend installs: Windows local app data, otherwise Application Support."""
    local = os.environ.get("LOCALAPPDATA")
    if local:
        base = Path(local)
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path.home()
    return base.joinpath("SplatVR Studio", *parts)
