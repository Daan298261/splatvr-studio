"""Wave 6B optional enhance / gsplat availability tests."""

from __future__ import annotations

from pathlib import Path

from splatvr_studio import gsplat_backend
from splatvr_studio.enhance import (
    WEIGHTS,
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


def test_weight_pins_are_documented() -> None:
    names = {name for name, *_ in WEIGHTS}
    assert names == {"NAFNet-REDS-width64.pth", "RealESRGAN_x2plus.pth"}
    for _name, size, digest, url in WEIGHTS:
        assert size > 0
        assert len(digest) == 64
        assert url.startswith("https://")


def test_spandrel_importable_with_missing_python(tmp_path: Path) -> None:
    assert not spandrel_importable(tmp_path / "missing-python.exe")
    assert not enhance_ready(weights_dir=tmp_path)


def test_gsplat_backend_reports_status() -> None:
    message = gsplat_backend.availability_message()
    # On VRPC without nvcc, CUDA ops stay disabled even if the pure-Python package is present.
    if gsplat_backend.cuda_ops_available():
        assert message == ""
    else:
        assert message
        assert "gsplat" in message.lower() or "nvcc" in message.lower()
    assert gsplat_backend.train() == 2
