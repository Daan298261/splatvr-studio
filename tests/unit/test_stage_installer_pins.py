"""The installer only ships upstream patches whose bytes match their reviewed pins."""

import importlib.util
from pathlib import Path

from splatvr_studio.reconstruction import file_sha256

REPO = Path(__file__).resolve().parents[2]


def test_pinned_upstream_patches_match_repository_files() -> None:
    spec = importlib.util.spec_from_file_location(
        "stage_installer", REPO / "scripts/stage-installer.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.UPSTREAM_PATCHES
    for relative, digest in module.UPSTREAM_PATCHES.items():
        assert file_sha256(REPO / relative) == digest


def test_every_upstream_patch_is_pinned() -> None:
    """A shipped CLI must account for every reviewed patch in the repository."""
    spec = importlib.util.spec_from_file_location(
        "stage_installer", REPO / "scripts/stage-installer.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    present = sorted(
        path.relative_to(REPO).as_posix()
        for path in (REPO / "upstream-patches/ooosplat").glob("*.patch")
    )
    assert sorted(module.UPSTREAM_PATCHES) == present
