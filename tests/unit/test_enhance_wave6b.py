"""Wave 6B optional enhance / gsplat availability tests."""

from __future__ import annotations

import hashlib
import os
import subprocess
import types
from pathlib import Path
from typing import Any

import pytest

from splatvr_studio import enhance as enhance_mod
from splatvr_studio import gsplat_backend
from splatvr_studio.enhance import (
    WEIGHTS,
    availability_message,
    default_weights_dir,
    enhance_directory,
    enhance_ready,
    ensure_weights_installed,
    list_images,
    resolve_weights_dir,
    spandrel_importable,
    weight_paths,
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
    assert set(weight_paths(tmp_path)) == {
        "NAFNet-REDS-width64.pth",
        "RealESRGAN_x2plus.pth",
    }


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


def test_resolve_weights_dir_prefers_explicit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SPLATVR_ENHANCE_MODELS", str(tmp_path / "from-env"))
    assert default_weights_dir() == tmp_path / "from-env"
    assert resolve_weights_dir(tmp_path / "explicit") == tmp_path / "explicit"


def test_list_images_filters_suffixes(tmp_path: Path) -> None:
    (tmp_path / "a.JPG").write_bytes(b"1")
    (tmp_path / "b.png").write_bytes(b"2")
    (tmp_path / "c.txt").write_bytes(b"3")
    names = [p.name.lower() for p in list_images(tmp_path)]
    assert names == ["a.jpg", "b.png"]


def test_ensure_weights_installed_copies_from_vendor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Mirror src/splatvr_studio/enhance.py so parents[2] is the repo root.
    repo_root = tmp_path / "repo_root"
    mod_dir = repo_root / "src" / "splatvr_studio"
    mod_dir.mkdir(parents=True)
    fake_module = mod_dir / "enhance.py"
    fake_module.write_text("# stub\n", encoding="utf-8")
    tiny = [
        ("a.pth", 3, hashlib.sha256(b"aaa").hexdigest(), "https://example.invalid/a"),
        ("b.pth", 3, hashlib.sha256(b"bbb").hexdigest(), "https://example.invalid/b"),
    ]
    staged = repo_root / ".verify" / "vendor" / "enhance-models"
    staged.mkdir(parents=True)
    (staged / "a.pth").write_bytes(b"aaa")
    (staged / "b.pth").write_bytes(b"bbb")
    dest = tmp_path / "dest"
    monkeypatch.setattr(enhance_mod, "WEIGHTS", tiny)
    monkeypatch.setattr(enhance_mod, "__file__", str(fake_module))
    monkeypatch.setattr(enhance_mod, "bundled_weights_dir", lambda: None)
    installed = ensure_weights_installed(dest)
    assert installed == dest
    assert weights_available(dest)


def test_ensure_weights_installed_raises_when_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tiny = [
        ("missing-a.pth", 1, "0" * 64, "https://example.invalid/a"),
        ("missing-b.pth", 1, "1" * 64, "https://example.invalid/b"),
    ]
    monkeypatch.setattr(enhance_mod, "WEIGHTS", tiny)
    monkeypatch.setattr(enhance_mod, "bundled_weights_dir", lambda: None)
    with pytest.raises(FileNotFoundError, match="enhance_frames"):
        ensure_weights_installed(tmp_path / "empty")


def test_enhance_directory_fail_closed_without_weights(tmp_path: Path) -> None:
    assert enhance_directory(tmp_path, mode="deblur", weights_dir=tmp_path) == 2
    with pytest.raises(ValueError, match="unsupported"):
        enhance_directory(tmp_path, mode="nope", weights_dir=tmp_path)


def test_enhance_directory_fail_closed_without_spandrel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "NAFNet-REDS-width64.pth").write_bytes(b"x")
    (tmp_path / "RealESRGAN_x2plus.pth").write_bytes(b"y")
    monkeypatch.setattr(enhance_mod, "spandrel_importable", lambda python=None: False)
    assert enhance_directory(tmp_path, mode="sr2x", weights_dir=tmp_path) == 2


def test_enhance_directory_invokes_worker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "NAFNet-REDS-width64.pth").write_bytes(b"x")
    (tmp_path / "RealESRGAN_x2plus.pth").write_bytes(b"y")
    py = tmp_path / "python.exe"
    py.write_bytes(b"")
    monkeypatch.setattr(enhance_mod, "spandrel_importable", lambda python=None: True)
    monkeypatch.setattr(enhance_mod, "_lingbot_python", lambda: py)

    original_is_file = Path.is_file

    def is_file(self: Path) -> bool:
        if self.name == "_enhance_worker.py":
            return True
        return original_is_file(self)

    monkeypatch.setattr(Path, "is_file", is_file)
    calls: list[list[str]] = []

    def fake_run(command: list[str], check: bool = False) -> Any:
        calls.append(list(command))

        class Result:
            returncode = 0

        return Result()

    monkeypatch.setattr(subprocess, "run", fake_run)
    code = enhance_directory(
        tmp_path / "images",
        mode="both",
        weights_dir=tmp_path,
        python=py,
        output=tmp_path / "out",
    )
    assert code == 0
    assert calls
    assert "--mode" in calls[0]
    assert "both" in calls[0]
    assert "--output" in calls[0]


def test_gsplat_backend_reports_status() -> None:
    message = gsplat_backend.availability_message()
    if gsplat_backend.cuda_ops_available():
        assert message == ""
    else:
        assert message
        assert "gsplat" in message.lower() or "nvcc" in message.lower()
    assert gsplat_backend.train() == 2


def test_gsplat_availability_message_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gsplat_backend, "cuda_ops_available", lambda: True)
    assert gsplat_backend.availability_message() == ""

    monkeypatch.setattr(gsplat_backend, "cuda_ops_available", lambda: False)
    monkeypatch.setattr(gsplat_backend, "_import_gsplat", lambda: True)
    monkeypatch.setattr(gsplat_backend, "nvcc_available", lambda: False)
    assert "nvcc" in gsplat_backend.availability_message().lower()

    monkeypatch.setattr(gsplat_backend, "_import_gsplat", lambda: False)
    monkeypatch.setattr(gsplat_backend, "nvcc_available", lambda: True)
    assert "not installed" in gsplat_backend.availability_message().lower()

    monkeypatch.setattr(gsplat_backend, "_import_gsplat", lambda: True)
    monkeypatch.setattr(gsplat_backend, "nvcc_available", lambda: True)
    monkeypatch.setattr(gsplat_backend, "cuda_home", lambda: Path("C:/CUDA"))
    assert "failed to load" in gsplat_backend.availability_message().lower()

    monkeypatch.setattr(gsplat_backend, "_import_gsplat", lambda: False)
    monkeypatch.setattr(gsplat_backend, "nvcc_available", lambda: False)
    assert "Brush Ultra" in gsplat_backend.availability_message()


def test_resolve_nvcc_and_cuda_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CUDA_HOME", raising=False)
    monkeypatch.delenv("CUDA_PATH", raising=False)
    monkeypatch.setattr("splatvr_studio.gsplat_backend.shutil.which", lambda _name: None)
    monkeypatch.setattr(gsplat_backend, "_CUDA_CANDIDATE_ROOTS", (tmp_path / "missing",))
    assert gsplat_backend.resolve_nvcc() is None
    assert gsplat_backend.cuda_home() is None
    assert gsplat_backend.nvcc_available() is False

    toolkit = tmp_path / "CUDA" / "v12.8"
    nvcc = toolkit / "bin" / ("nvcc.exe" if os.name == "nt" else "nvcc")
    nvcc.parent.mkdir(parents=True)
    nvcc.write_bytes(b"")
    monkeypatch.setattr(gsplat_backend, "_CUDA_CANDIDATE_ROOTS", (tmp_path / "CUDA",))
    assert gsplat_backend.resolve_nvcc() == nvcc
    assert gsplat_backend.cuda_home() == toolkit
    assert gsplat_backend.nvcc_available() is True

    monkeypatch.setenv("CUDA_HOME", str(toolkit))
    monkeypatch.setattr(gsplat_backend, "_CUDA_CANDIDATE_ROOTS", (tmp_path / "missing",))
    assert gsplat_backend.resolve_nvcc() == nvcc


def test_ensure_cuda_env_sets_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    toolkit = tmp_path / "toolkit"
    nvcc = toolkit / "bin" / ("nvcc.exe" if os.name == "nt" else "nvcc")
    nvcc.parent.mkdir(parents=True)
    nvcc.write_bytes(b"")
    monkeypatch.delenv("CUDA_HOME", raising=False)
    monkeypatch.delenv("CUDA_PATH", raising=False)
    monkeypatch.setattr(gsplat_backend, "cuda_home", lambda: toolkit)
    assert gsplat_backend.ensure_cuda_env() == toolkit
    assert os.environ["CUDA_HOME"] == str(toolkit)
    assert str(toolkit / "bin") in os.environ["PATH"]


def test_gsplat_cuda_ops_available_handles_import_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(gsplat_backend, "_import_gsplat", lambda: False)
    assert gsplat_backend.cuda_ops_available() is False

    monkeypatch.setattr(gsplat_backend, "_import_gsplat", lambda: True)
    backend = types.SimpleNamespace(_C=None, CameraModelType=None)
    import sys

    monkeypatch.setitem(sys.modules, "gsplat", types.ModuleType("gsplat"))
    monkeypatch.setitem(sys.modules, "gsplat.cuda", types.ModuleType("gsplat.cuda"))
    monkeypatch.setitem(sys.modules, "gsplat.cuda._backend", backend)
    assert gsplat_backend.cuda_ops_available() is False

    backend._C = object()
    assert gsplat_backend.cuda_ops_available() is True


def test_bundled_and_resolve_weights_fallbacks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "app"
    pkg = root / "lib" / "splatvr_studio"
    pkg.mkdir(parents=True)
    fake = pkg / "enhance.py"
    fake.write_text("# stub\n", encoding="utf-8")
    bundled = root / "enhance-models"
    bundled.mkdir()
    (bundled / "NAFNet-REDS-width64.pth").write_bytes(b"x")
    (bundled / "RealESRGAN_x2plus.pth").write_bytes(b"y")
    monkeypatch.setattr(enhance_mod, "__file__", str(fake))
    assert enhance_mod.bundled_weights_dir() == bundled

    empty_primary = tmp_path / "empty-primary"
    empty_primary.mkdir()
    monkeypatch.setattr(enhance_mod, "default_weights_dir", lambda: empty_primary)
    assert resolve_weights_dir() == bundled

    # Second layout: vendor/enhance-models under a parent.
    other = tmp_path / "other" / "pkg"
    other.mkdir(parents=True)
    other_mod = other / "enhance.py"
    other_mod.write_text("# stub\n", encoding="utf-8")
    vendor = tmp_path / "other" / "vendor" / "enhance-models"
    vendor.mkdir(parents=True)
    (vendor / "NAFNet-REDS-width64.pth").write_bytes(b"x")
    (vendor / "RealESRGAN_x2plus.pth").write_bytes(b"y")
    monkeypatch.setattr(enhance_mod, "__file__", str(other_mod))
    assert enhance_mod.bundled_weights_dir() == vendor


def test_ensure_weights_short_circuits_when_present(tmp_path: Path) -> None:
    (tmp_path / "NAFNet-REDS-width64.pth").write_bytes(b"x")
    (tmp_path / "RealESRGAN_x2plus.pth").write_bytes(b"y")
    assert ensure_weights_installed(tmp_path) == tmp_path


def test_spandrel_importable_subprocess_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    py = tmp_path / "python.exe"
    py.write_bytes(b"")

    class Ok:
        returncode = 0

    monkeypatch.setattr(subprocess, "run", lambda *a, **k: Ok())
    assert spandrel_importable(py) is True

    def boom(*_a: object, **_k: object) -> None:
        raise subprocess.TimeoutExpired(cmd="x", timeout=1)

    monkeypatch.setattr(subprocess, "run", boom)
    assert spandrel_importable(py) is False

    monkeypatch.setattr(
        enhance_mod,
        "_lingbot_python",
        lambda: None,
    )
    assert spandrel_importable() is False


def test_gsplat_train_when_cuda_ops_present(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gsplat_backend, "cuda_ops_available", lambda: True)
    assert gsplat_backend.train() == 2


def test_gsplat_cuda_ops_import_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gsplat_backend, "_import_gsplat", lambda: True)

    import builtins

    real_import = builtins.__import__

    def fake_import(name: str, *args: object, **kwargs: object) -> Any:
        if name.startswith("gsplat"):
            raise ImportError("no gsplat cuda")
        return real_import(name, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(builtins, "__import__", fake_import)
    assert gsplat_backend.cuda_ops_available() is False


def test_bundled_weights_dir_none_when_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    orphan = tmp_path / "orphan" / "enhance.py"
    orphan.parent.mkdir(parents=True)
    orphan.write_text("# stub\n", encoding="utf-8")
    monkeypatch.setattr(enhance_mod, "__file__", str(orphan))
    assert enhance_mod.bundled_weights_dir() is None


def test_resolve_weights_prefers_primary_when_populated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    primary = tmp_path / "primary"
    primary.mkdir()
    (primary / "NAFNet-REDS-width64.pth").write_bytes(b"x")
    (primary / "RealESRGAN_x2plus.pth").write_bytes(b"y")
    monkeypatch.setattr(enhance_mod, "default_weights_dir", lambda: primary)
    monkeypatch.setattr(enhance_mod, "bundled_weights_dir", lambda: None)
    assert resolve_weights_dir() == primary
    monkeypatch.setattr(enhance_mod, "default_weights_dir", lambda: tmp_path / "missing")
    assert resolve_weights_dir() == tmp_path / "missing"


def test_lingbot_python_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "lingbot"
    exe = root / "env" / "Scripts" / "python.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    monkeypatch.setenv("SPLATVR_LINGBOT_HOME", str(root))
    assert enhance_mod._lingbot_python() == exe


def test_ensure_weights_skips_bad_digest_and_sized_dst(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_root = tmp_path / "repo_root"
    mod_dir = repo_root / "src" / "splatvr_studio"
    mod_dir.mkdir(parents=True)
    fake_module = mod_dir / "enhance.py"
    fake_module.write_text("# stub\n", encoding="utf-8")
    tiny = [
        ("a.pth", 3, hashlib.sha256(b"aaa").hexdigest(), "https://example.invalid/a"),
        ("b.pth", 3, hashlib.sha256(b"bbb").hexdigest(), "https://example.invalid/b"),
    ]
    staged = repo_root / ".verify" / "vendor" / "enhance-models"
    staged.mkdir(parents=True)
    (staged / "a.pth").write_bytes(b"BAD")  # wrong digest → skip (covers sha mismatch)
    # Omit b.pth so install cannot succeed on the first pass.
    dest = tmp_path / "dest"
    dest.mkdir()
    monkeypatch.setattr(enhance_mod, "WEIGHTS", tiny)
    monkeypatch.setattr(enhance_mod, "__file__", str(fake_module))
    monkeypatch.setattr(enhance_mod, "bundled_weights_dir", lambda: None)
    with pytest.raises(FileNotFoundError):
        ensure_weights_installed(dest)
    # Sized destination skip path: pre-seed a.pth, then repair vendor copies.
    (dest / "a.pth").write_bytes(b"aaa")
    (staged / "a.pth").write_bytes(b"aaa")
    (staged / "b.pth").write_bytes(b"bbb")
    assert ensure_weights_installed(dest) == dest


def test_enhance_directory_falls_back_to_package_scripts_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "NAFNet-REDS-width64.pth").write_bytes(b"x")
    (tmp_path / "RealESRGAN_x2plus.pth").write_bytes(b"y")
    py = tmp_path / "python.exe"
    py.write_bytes(b"")
    monkeypatch.setattr(enhance_mod, "spandrel_importable", lambda python=None: True)
    calls: list[list[str]] = []

    def fake_run(command: list[str], check: bool = False) -> Any:
        calls.append(list(command))

        class Result:
            returncode = 0

        return Result()

    monkeypatch.setattr(subprocess, "run", fake_run)
    worker_probes = {"n": 0}
    original_is_file = Path.is_file

    def is_file(self: Path) -> bool:
        if self.name == "_enhance_worker.py":
            worker_probes["n"] += 1
            # First probe (repo scripts) misses; second (package scripts) hits.
            return worker_probes["n"] > 1
        return original_is_file(self)

    monkeypatch.setattr(Path, "is_file", is_file)
    assert (
        enhance_directory(tmp_path / "images", mode="deblur", weights_dir=tmp_path, python=py) == 0
    )
    assert worker_probes["n"] >= 2
    assert calls
