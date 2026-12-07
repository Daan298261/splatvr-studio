"""The installer only ships upstream patches whose bytes match their reviewed pins."""

import importlib.util
from pathlib import Path

import pytest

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


def test_drag_and_drop_licence_is_pinned() -> None:
    spec = importlib.util.spec_from_file_location(
        "stage_installer", REPO / "scripts/stage-installer.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    relative, digest = module.TKDND_LICENSE
    assert file_sha256(REPO / relative) == digest
    text = (REPO / relative).read_text(encoding="utf-8")
    assert "Georgios Petasis" in text and "license" in text.lower()


def test_masking_wheels_are_staged_into_site_packages(tmp_path: Path) -> None:
    spec = importlib.util.spec_from_file_location(
        "stage_installer_masking", REPO / "scripts/stage-installer.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not all((REPO / entry[0]).is_file() for entry in module.MASKING_WHEELS):
        pytest.skip("masking wheels not provisioned (docs/INSTALLER.md)")
    runtime = tmp_path / "runtime"
    app = tmp_path / "app"
    module.copy_masking_wheels(REPO, runtime, app)
    site = runtime / "Lib/site-packages"
    assert (site / "numpy").is_dir() and (site / "PIL").is_dir()
    licences = app / "vendor/licenses"
    assert (licences / "numpy-2.4.6-LICENSE.txt").is_file()
    assert (licences / "pillow-13.0.0-LICENSE.txt").is_file()


def test_tkdnd_is_staged_from_the_pinned_wheel(tmp_path: Path) -> None:
    spec = importlib.util.spec_from_file_location(
        "stage_installer_dnd", REPO / "scripts/stage-installer.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not (REPO / module.DND_WHEEL[0]).is_file():
        pytest.skip("tkinterdnd2 wheel not provisioned (docs/INSTALLER.md)")
    module.copy_tkdnd(REPO, tmp_path)
    staged = {path.name for path in (tmp_path / "vendor/tkdnd").iterdir()}
    assert "libtkdnd2.10.3.dll" in staged and "pkgIndex.tcl" in staged
    assert not any(name.endswith(".lib") for name in staged)
    licences = tmp_path / "vendor/licenses"
    assert "MIT" in (licences / "tkinterdnd2-LICENSE.txt").read_text(encoding="utf-8")
    assert (licences / "tkdnd-license.terms").is_file()
