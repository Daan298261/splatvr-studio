import importlib
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.mark.parametrize(
    ("platform", "available", "projection", "outputs", "masked", "resume", "expected"),
    [
        ("win32", True, "perspective", "both", False, False, "spirula"),
        ("win32", True, "perspective", "splat", False, False, "spirula"),
        ("win32", False, "perspective", "both", False, False, "ooosplat"),
        ("darwin", True, "perspective", "both", False, False, "spirula"),
        ("darwin", False, "perspective", "both", False, False, "ooosplat"),
        ("win32", True, "equirectangular", "both", False, False, "ooosplat"),
        ("win32", True, "perspective", "cloud", False, False, "ooosplat"),
        ("win32", True, "perspective", "both", True, False, "ooosplat"),
        ("win32", True, "perspective", "both", False, True, "ooosplat"),
    ],
)
def test_auto_backend_selects_only_compatible_spirula(
    monkeypatch: pytest.MonkeyPatch,
    platform: str,
    available: bool,
    projection: str,
    outputs: str,
    masked: bool,
    resume: bool,
    expected: str,
) -> None:
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    recon = importlib.import_module("reconstruct")
    monkeypatch.setattr(recon, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(recon.spirula, "status", lambda: "" if available else "Unavailable")
    chosen, reason = recon.automatic_backend(
        projection=projection, outputs=outputs, masked=masked, resume=resume
    )
    assert chosen == expected
    assert reason
