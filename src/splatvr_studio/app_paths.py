"""OS-specific locations for SplatVR's writable data."""

import os
import sys
from pathlib import Path


def data_directory(override: str | None = None, *, require_windows_base: bool = False) -> Path:
    if override is not None:
        base = Path(override)
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        local = os.environ.get("LOCALAPPDATA")
        if require_windows_base and not local:
            raise OSError("Recent projects need LOCALAPPDATA.")
        base = Path(local) if local else Path.home() / "AppData" / "Local"
    return base / "SplatVR"
