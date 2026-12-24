"""Optional file drag-and-drop through the bundled tkdnd Tcl extension (ADR 0006, UX-03).

The installer ships tkdnd's Windows x64 build in ``app/vendor/tkdnd``. In a
development checkout the copy inside an installed ``tkinterdnd2`` wheel is used.
If neither loads, nothing is registered and the Browse buttons keep working.
"""

from __future__ import annotations

import importlib.util
import platform
import sys
import tkinter as tk
from collections.abc import Callable, Iterable
from pathlib import Path

SOURCE_SUFFIXES = frozenset({".mp4", ".mov", ".jpg", ".jpeg", ".png"})


def _tkdnd_builds() -> tuple[str, ...]:
    if sys.platform == "darwin":
        arch = "osx-arm64" if platform.machine() == "arm64" else "osx-x64"
        return (arch, f"{arch}-tcl9")
    return ("win-x64", "win-x64-tcl9")


def tkdnd_folders() -> list[Path]:
    """Where tkdnd may be found, installed layout first."""
    vendor = Path(__file__).resolve().parent.parent / "vendor" / "tkdnd"
    folders = [vendor]
    folders.extend(vendor / build for build in _tkdnd_builds())
    spec = importlib.util.find_spec("tkinterdnd2")
    for location in (spec.submodule_search_locations or []) if spec else []:
        root = Path(location) / "tkdnd"
        folders.extend(root / build for build in _tkdnd_builds())
    return folders


def enable(root: tk.Misc, folders: Iterable[Path] | None = None) -> bool:
    """Load tkdnd into this Tk interpreter; False when it is unavailable."""
    try:
        root.tk.call("package", "present", "tkdnd")
    except tk.TclError:
        pass
    else:
        return True
    for folder in tkdnd_folders() if folders is None else folders:
        if not (folder / "pkgIndex.tcl").is_file():
            continue
        try:
            root.tk.call("lappend", "auto_path", folder.as_posix())
            root.tk.call("package", "require", "tkdnd")
        except tk.TclError:
            continue
        return True
    return False


def register(widget: tk.Misc, on_drop: Callable[[list[Path]], None]) -> None:
    """Accept dropped files and folders on ``widget`` (and its children)."""
    widget.tk.call("tkdnd::drop_target", "register", widget._w, "DND_Files")  # type: ignore[attr-defined]

    def dropped(data: str) -> str:
        on_drop([Path(item) for item in widget.tk.splitlist(data)])
        return "copy"

    command = widget.register(dropped)
    widget.tk.call("bind", widget._w, "<<Drop>>", f"{command} %D")  # type: ignore[attr-defined]


def split_sources(paths: Iterable[Path]) -> tuple[list[Path], list[Path]]:
    """Dropped paths SplatVR can import (videos, photos, folders) and the rest."""
    usable: list[Path] = []
    refused: list[Path] = []
    for path in paths:
        ok = path.is_dir() or (path.is_file() and path.suffix.lower() in SOURCE_SUFFIXES)
        (usable if ok else refused).append(path)
    return usable, refused


def refusal_text(refused: list[Path]) -> str:
    names = ", ".join(path.name or str(path) for path in refused[:5])
    more = f" and {len(refused) - 5} more" if len(refused) > 5 else ""
    return (
        f"These can't be used as sources: {names}{more}. "
        "Drop MP4 or MOV videos, JPG or PNG photos, or folders of videos and photos."
    )
