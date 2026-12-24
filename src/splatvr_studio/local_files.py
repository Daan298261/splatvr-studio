"""Local path admission for the offline development tool."""

import ctypes
import os
import stat
from pathlib import Path

_REMOTE_DRIVE = 4


def local_path(path: Path) -> Path:
    candidate = Path(os.path.abspath(path.expanduser()))
    if candidate.drive.startswith(("\\", "//")) or (
        os.name == "nt"
        and ctypes.windll.kernel32.GetDriveTypeW(  # type: ignore[attr-defined]
            ctypes.c_wchar_p(candidate.anchor)
        )
        == _REMOTE_DRIVE
    ):
        raise ValueError("Use a local drive for video, project and engine files.")

    # Inspect each component without following it. This blocks junctions, symlinks,
    # and cloud placeholders before opening any file below them.
    current = Path(candidate.anchor)
    for part in candidate.parts[1:]:
        if os.name == "nt" and (":" in part or Path(part).is_reserved()):
            raise ValueError("Use an ordinary local filename or directory name.")
        current /= part
        try:
            info = current.lstat()
        except FileNotFoundError:
            break
        attributes = getattr(info, "st_file_attributes", 0)
        if stat.S_ISLNK(info.st_mode) or attributes & (
            stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_OFFLINE
        ):
            raise ValueError(f"Use a regular local path without links or placeholders: {current}")
    return candidate
