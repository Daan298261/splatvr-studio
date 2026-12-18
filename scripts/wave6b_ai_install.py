"""Provision Wave 6B offline AI deps: enhance weights + LingBot venv packages.

Build-time / operator-driven network use only. Runtime reconstruction stays offline.

When NVIDIA CUDA Toolkit ``nvcc`` matching the LingBot torch CUDA build is present
(and MSVC ``cl.exe`` is on PATH via vcvars), this script rebuilds ``gsplat`` so CUDA
ops load. Without nvcc, packages still install and gsplat stays fail-closed.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve()
for candidate in (HERE.parents[1] / "src", HERE.parents[1]):
    if (candidate / "splatvr_studio").is_dir():
        sys.path.insert(0, str(candidate))
        break

from splatvr_studio.enhance import WEIGHTS, default_weights_dir  # noqa: E402
from splatvr_studio import gsplat_backend  # noqa: E402

CHUNK = 8 * 2**20
RETRIES = 6
PACKAGES = (
    "spandrel==0.4.2",
    "kornia==0.9.2",
    "gsplat==1.5.3",
    "ninja",
    "jaxtyping",
    "rich",
)
# Kornia ALIKED + LightGlue checkpoints (Apache-2.0). Cached for offline first-run.
FEATURE_WEIGHTS = (
    (
        "aliked-n16.pth",
        None,  # size verified after download
        None,
        "https://github.com/Shiaoming/ALIKED/raw/main/models/aliked-n16.pth",
    ),
    (
        "aliked_lightglue_v0-1_arxiv-pth",
        None,
        None,
        "https://github.com/cvg/LightGlue/releases/download/v0.1_arxiv/aliked_lightglue.pth",
    ),
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(CHUNK):
            digest.update(block)
    return digest.hexdigest()


def fetch(url: str, part: Path, size: int | None, label: str) -> None:
    have = part.stat().st_size if part.is_file() else 0
    if size is not None and have == size:
        return
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "SplatVR-Studio-wave6b-ai-install/1.0",
            **({"Range": f"bytes={have}-"} if have else {}),
        },
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        if have and getattr(response, "status", 200) not in {200, 206}:
            have = 0
        with part.open("ab" if have else "wb") as stream:
            done = have
            while block := response.read(CHUNK):
                stream.write(block)
                done += len(block)
                if size and done // (32 * 2**20) != (done - len(block)) // (32 * 2**20):
                    print(f"  {label}: {done / 2**20:.0f} / {size / 2**20:.0f} MiB", flush=True)


def download(url: str, target: Path, size: int, digest: str, label: str) -> None:
    if target.is_file() and target.stat().st_size == size and sha256(target) == digest:
        print(f"  {label}: already present", flush=True)
        return
    part = target.with_name(target.name + ".part")
    for attempt in range(1, RETRIES + 1):
        try:
            fetch(url, part, size, label)
            break
        except (OSError, http.client.HTTPException) as error:
            if attempt == RETRIES:
                raise SystemExit(
                    f"{label} download failed after {RETRIES} attempts: {error}"
                ) from error
            print(f"  {label}: {error}; retry {attempt + 1}", flush=True)
            time.sleep(min(30, 2**attempt))
    if sha256(part) != digest:
        part.unlink(missing_ok=True)
        raise SystemExit(f"{label} failed SHA-256 check; nothing installed.")
    if size and part.stat().st_size != size:
        part.unlink(missing_ok=True)
        raise SystemExit(f"{label} size mismatch; nothing installed.")
    part.replace(target)


def lingbot_python() -> Path:
    root = Path.home() / "AppData" / "Local" / "SplatVR Studio" / "lingbot-map" / "env"
    exe = root / "Scripts" / "python.exe"
    if not exe.is_file():
        raise SystemExit(
            "LingBot-Map venv not found. Install LingBot first (desktop optional backend), "
            f"expected {exe}"
        )
    return exe


def _cuda_env() -> dict[str, str]:
    """Environment with CUDA_HOME/PATH populated when nvcc is discoverable."""
    env = dict(os.environ)
    home = gsplat_backend.cuda_home()
    nvcc = gsplat_backend.resolve_nvcc()
    if home is not None:
        env["CUDA_HOME"] = str(home)
        env["CUDA_PATH"] = str(home)
        bin_dir = str(home / "bin")
        path = env.get("PATH", "")
        if bin_dir.lower() not in path.lower():
            env["PATH"] = bin_dir + os.pathsep + path
    if nvcc is not None and shutil.which("nvcc", path=env.get("PATH")) is None:
        # Ensure the resolved nvcc directory is on PATH even for flat layouts.
        bin_dir = str(nvcc.parent)
        env["PATH"] = bin_dir + os.pathsep + env.get("PATH", "")
    return env


def install_packages(python: Path) -> None:
    print("Installing Wave 6B Python packages into LingBot venv…", flush=True)
    env = _cuda_env()
    subprocess.run(
        [
            str(python),
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "--no-input",
            *PACKAGES,
        ],
        check=True,
        env=env,
    )


def _apply_windows_gsplat_patches(python: Path) -> None:
    """Apply torch/gsplat Windows JIT patches (small macro, MSVC flags, .pyd load)."""
    if os.name != "nt":
        return
    patch = HERE.parent / "patch_gsplat_windows.py"
    if not patch.is_file():
        print(f"WARNING: missing {patch}; Windows JIT patches skipped", flush=True)
        return
    subprocess.run([str(python), str(patch)], check=False)


def rebuild_gsplat_cuda(python: Path) -> None:
    """Force a source/JIT-capable gsplat install when nvcc is present.

    The default PyPI wheel is pure-Python. With CUDA Toolkit nvcc (+ MSVC on PATH),
    ``--no-build-isolation`` lets torch's cpp_extension compile ops at install/import.
    """
    if not gsplat_backend.nvcc_available():
        print(
            "nvcc not found: leaving gsplat pure-Python (CUDA ops stay fail-closed).",
            flush=True,
        )
        return
    if shutil.which("cl") is None and os.name == "nt":
        print(
            "WARNING: cl.exe not on PATH. Open a VS x64 Developer shell (vcvars64) "
            "and re-run this script so gsplat can compile CUDA ops.",
            flush=True,
        )
    home = gsplat_backend.cuda_home()
    print(f"Rebuilding gsplat==1.5.3 with CUDA toolkit at {home}…", flush=True)
    env = _cuda_env()
    # Prefer architectures that match this host when torch reports a device.
    if "TORCH_CUDA_ARCH_LIST" not in env:
        env["TORCH_CUDA_ARCH_LIST"] = "8.9;9.0;10.0;12.0"
    if os.name == "nt":
        env.setdefault("DISTUTILS_USE_SDK", "1")
        # Avoid rpcndr.h ``#define small char`` colliding with torch headers.
        env["CL"] = (env.get("CL", "") + " /Usmall").strip()
    # Never pull a different torch: keep the LingBot cu128 pin intact.
    subprocess.run(
        [
            str(python),
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "--no-input",
            "--no-deps",
            "gsplat==1.5.3",
        ],
        check=True,
        env=env,
    )
    _apply_windows_gsplat_patches(python)
    # Trigger JIT compile once so subsequent imports see a warm extension.
    jit = subprocess.run(
        [
            str(python),
            "-c",
            "from gsplat.cuda._backend import _C; print('gsplat_cuda_ops', _C is not None)",
        ],
        check=False,
        env=env,
    )
    if jit.returncode != 0:
        print(
            "gsplat CUDA ops probe failed; ops stay fail-closed until compile succeeds.",
            flush=True,
        )


def install_feature_weights(vendor: Path, appdata: Path) -> None:
    """Download ALIKED/LightGlue weights into vendor + torch hub cache (offline runtime)."""
    vendor.mkdir(parents=True, exist_ok=True)
    appdata.mkdir(parents=True, exist_ok=True)
    hub = Path.home() / ".cache" / "torch" / "hub" / "checkpoints"
    hub.mkdir(parents=True, exist_ok=True)
    for name, _size, _digest, url in FEATURE_WEIGHTS:
        targets = (vendor / name, appdata / name, hub / name)
        existing = next(
            (path for path in targets if path.is_file() and path.stat().st_size > 1024),
            None,
        )
        if existing is None:
            print(f"Downloading feature weight {name}…", flush=True)
            part = vendor / (name + ".part")
            for attempt in range(1, RETRIES + 1):
                try:
                    fetch(url, part, None, name)
                    break
                except (OSError, http.client.HTTPException) as error:
                    if attempt == RETRIES:
                        raise SystemExit(f"{name} download failed: {error}") from error
                    time.sleep(min(30, 2**attempt))
            if part.stat().st_size < 1024:
                raise SystemExit(f"{name} download looks empty")
            part.replace(vendor / name)
            existing = vendor / name
        for target in targets:
            if target == existing:
                continue
            if not target.is_file() or target.stat().st_size != existing.stat().st_size:
                shutil.copyfile(existing, target)
        print(f"  {name}: OK ({existing.stat().st_size} bytes)", flush=True)


def install_weights(destination: Path, vendor: Path | None) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    if vendor is not None:
        vendor.mkdir(parents=True, exist_ok=True)
    for name, size, digest, url in WEIGHTS:
        target = destination / name
        if vendor is not None:
            cached = vendor / name
            if not cached.is_file():
                print(f"Downloading {name}…", flush=True)
                download(url, cached, size, digest, name)
            elif sha256(cached) != digest:
                print(f"Re-downloading corrupt cache {name}…", flush=True)
                download(url, cached, size, digest, name)
            if not target.is_file() or sha256(target) != digest:
                shutil.copyfile(cached, target)
        else:
            print(f"Downloading {name}…", flush=True)
            download(url, target, size, digest, name)
        print(f"  {name}: OK ({size} bytes)", flush=True)


def probe_packages(python: Path) -> None:
    env = _cuda_env()
    probe = (
        "import importlib.util, os, shutil, sys\n"
        "sys.path.insert(0, r'" + str(HERE.parents[1] / "src").replace("\\", "\\\\") + "')\n"
        "from splatvr_studio import gsplat_backend\n"
        "print('spandrel', bool(importlib.util.find_spec('spandrel')))\n"
        "print('kornia', bool(importlib.util.find_spec('kornia')))\n"
        "print('gsplat', bool(importlib.util.find_spec('gsplat')))\n"
        "print('nvcc', gsplat_backend.nvcc_available())\n"
        "print('cuda_home', gsplat_backend.cuda_home())\n"
        "print('cuda_ops', gsplat_backend.cuda_ops_available())\n"
        "print('torch_cuda', end=' ')\n"
        "try:\n"
        " import torch; print(torch.version.cuda)\n"
        "except Exception as e:\n"
        " print('err', e)\n"
    )
    subprocess.run([str(python), "-c", probe], check=False, env=env)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--weights-dir", type=Path, default=default_weights_dir())
    parser.add_argument(
        "--vendor-dir",
        type=Path,
        default=HERE.parents[1] / ".verify" / "vendor" / "enhance-models",
        help="Build cache for installer staging (gitignored)",
    )
    parser.add_argument("--skip-packages", action="store_true")
    parser.add_argument("--skip-weights", action="store_true")
    parser.add_argument(
        "--skip-gsplat-rebuild",
        action="store_true",
        help="Do not force-rebuild gsplat even when nvcc is present",
    )
    args = parser.parse_args()

    if not args.skip_packages:
        install_packages(lingbot_python())
        if not args.skip_gsplat_rebuild:
            rebuild_gsplat_cuda(lingbot_python())
    if not args.skip_weights:
        install_weights(args.weights_dir.resolve(), args.vendor_dir.resolve())
        install_feature_weights(
            HERE.parents[1] / ".verify" / "vendor" / "feature-models",
            Path.home() / "AppData" / "Local" / "SplatVR Studio" / "feature-models",
        )
    if not args.skip_packages:
        # Probe gsplat CUDA ops; never fail the install when nvcc is absent.
        probe_packages(lingbot_python())
    print("Wave 6B AI install complete.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
