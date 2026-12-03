"""Wave 6B optional enhance / gsplat availability tests."""

from __future__ import annotations

from pathlib import Path

from splatvr_studio import gsplat_backend
from splatvr_studio.enhance import (
    availability_message,
    default_weights_dir,
    enhance_ready,
    spandrel_importable,
    weights_available,
)


def test_enhance_availability_without_weights() -> None:
    message = availability_message(default_weights_dir().parent / "missing-enhance-dir")
    assert "NAFNet" in message


def test_weights_available_requires_both_checkpoints(tmp_path: Path) -> None:
    assert not weights_available(tmp_path)
    (tmp_path / "NAFNet-REDS-width64.pth").write_bytes(b"x")
    assert not weights_available(tmp_path)
    (tmp_path / "RealESRGAN_x2plus.pth").write_bytes(b"y")
    assert weights_available(tmp_path)
    assert availability_message(tmp_path) == ""


def test_spandrel_importable_with_missing_python(tmp_path: Path) -> None:
    assert not spandrel_importable(tmp_path / "missing-python.exe")
    assert not enhance_ready(weights_dir=tmp_path)


def test_gsplat_backend_reports_status() -> None:
    message = gsplat_backend.availability_message()
    assert message
    assert gsplat_backend.train() == 2
