"""Wave 6B optional enhance / gsplat availability tests."""

from __future__ import annotations

from splatvr_studio import gsplat_backend
from splatvr_studio.enhance import availability_message, default_weights_dir


def test_enhance_availability_without_weights() -> None:
    message = availability_message(default_weights_dir().parent / "missing-enhance-dir")
    assert "NAFNet" in message


def test_gsplat_backend_reports_status() -> None:
    message = gsplat_backend.availability_message()
    assert message
    assert gsplat_backend.train() == 2