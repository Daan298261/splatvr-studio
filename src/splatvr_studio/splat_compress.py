"""Optional Gaussian PLY compression via bundled @playcanvas/splat-transform.

Keeps the canonical lossless scene.ply untouched and produces compact `.sog`,
`.compressed.ply`, or `.spz` derivatives for fast offline HTML previews and sharing.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .local_files import local_path
from .resources import free_vram_mib

PreviewFormat = Literal["auto", "sog", "compressed-ply", "ply"]
CompactFormat = Literal["sog", "compressed-ply", "spz"]
AssetFormat = Literal["sog", "compressed-ply", "ply"]

# GPU SOG encoding via Dawn D3D12 (-g 0) needs free VRAM headroom so it does not
# compete with active desktop CUDA workloads and trigger WDDM paging.
MIN_SOG_GPU_VRAM_MIB = 2560
SOG_MAX_WORKERS = 8
SOG_TIMEOUT_SECONDS = 240
CPU_COMPRESS_TIMEOUT_SECONDS = 180
# Avoid deliberately making very large self-contained HTML assets in Ultra.
DETAIL_RAW_PREVIEW_LIMIT_BYTES = 128 * 1024 * 1024

_ASSET_FILENAME: dict[AssetFormat, str] = {
    "sog": "model.sog",
    "compressed-ply": "model.compressed.ply",
    "ply": "model.ply",
}


@dataclass(frozen=True)
class PreviewAsset:
    path: Path
    filename: str
    asset_format: AssetFormat
    fallback_reason: str | None = None


def detail_preview_format(scene_bytes: int) -> PreviewFormat:
    """Prefer original splat attributes for detail previews of practicable size."""
    return "ply" if 0 < scene_bytes <= DETAIL_RAW_PREVIEW_LIMIT_BYTES else "auto"


def find_node(explicit: Path | None = None) -> Path | None:
    """Locate a local Node.js executable for invoking @playcanvas/splat-transform."""
    if explicit is not None:
        candidate = local_path(explicit)
        return candidate if candidate.is_file() else None
    env_override = os.environ.get("SPLATVR_NODE")
    if env_override:
        candidate = local_path(Path(env_override))
        if candidate.is_file():
            return candidate
    discovered = shutil.which("node")
    if discovered:
        return Path(discovered)
    if os.name == "nt":
        default_win = Path(r"C:\Program Files\nodejs\node.exe")
        if default_win.is_file():
            return default_win
    return None


def find_splat_transform(upstream: Path | None = None, explicit: Path | None = None) -> Path | None:
    """Locate the bundled @playcanvas/splat-transform CLI entry point."""
    if explicit is not None:
        candidate = local_path(explicit)
        return candidate if candidate.is_file() else None
    env_override = os.environ.get("SPLATVR_SPLAT_TRANSFORM")
    if env_override:
        candidate = local_path(Path(env_override))
        if candidate.is_file():
            return candidate
    if upstream is not None:
        bundled = (
            local_path(upstream)
            / "node_modules"
            / "@playcanvas"
            / "splat-transform"
            / "bin"
            / "cli.mjs"
        )
        if bundled.is_file():
            return bundled
    return None


def compress_command(
    node_exe: Path,
    cli_mjs: Path,
    source: Path,
    target: Path,
    target_format: CompactFormat,
    *,
    max_workers: int = SOG_MAX_WORKERS,
) -> list[str]:
    """Build the @playcanvas/splat-transform CLI invocation for a target format.

    SOG uses the default platform WebGPU backend (D3D12 on Windows) with `-g 0`;
    Dawn Vulkan is intentionally never forced because vulkan-1.dll rejects it on Windows.
    """
    command = [str(node_exe), str(cli_mjs), "-w", "-q", "--no-tty"]
    if target_format == "sog":
        command.extend(["-g", "0", "--max-workers", str(max_workers)])
    command.extend([str(source), str(target)])
    return command


def compress_splat(
    source: Path,
    target: Path,
    target_format: CompactFormat,
    *,
    upstream: Path | None = None,
    splat_transform: Path | None = None,
    node_exe: Path | None = None,
    timeout: int | None = None,
) -> Path:
    """Compress a verified Gaussian PLY into `.sog`, `.compressed.ply`, or `.spz`."""
    source_path = local_path(source)
    target_path = local_path(target)
    node = find_node(node_exe)
    if node is None:
        raise FileNotFoundError("Node.js runtime not found for splat-transform.")
    cli = find_splat_transform(upstream, splat_transform)
    if cli is None:
        raise FileNotFoundError("@playcanvas/splat-transform CLI not found.")
    command = compress_command(node, cli, source_path, target_path, target_format)
    effective_timeout = (
        timeout
        if timeout is not None
        else (SOG_TIMEOUT_SECONDS if target_format == "sog" else CPU_COMPRESS_TIMEOUT_SECONDS)
    )
    completed = subprocess.run(  # noqa: S603
        command,
        capture_output=True,
        text=True,
        check=False,
        timeout=effective_timeout,
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        raise RuntimeError(
            f"splat-transform ({target_format}) failed with code {completed.returncode}"
            + (f": {detail}" if detail else "")
        )
    if not target_path.is_file() or target_path.stat().st_size == 0:
        raise RuntimeError(f"splat-transform ({target_format}) produced an empty output.")
    return target_path


def prepare_preview_asset(
    scene: Path,
    work_dir: Path,
    *,
    upstream: Path | None = None,
    preview_format: PreviewFormat = "auto",
    splat_transform: Path | None = None,
    node_exe: Path | None = None,
    free_vram_probe: Callable[[], int | None] = free_vram_mib,
    compressor: Callable[..., Path] = compress_splat,
) -> PreviewAsset:
    """Prepare the asset to embed in preview.html with automatic safe fallback.

    Leaves `scene` untouched. Order of attempts:
    - `auto`: `.sog` (when free VRAM >= 2.5 GiB) -> `.compressed.ply` -> raw `.ply`
    - `sog`: `.sog` -> `.compressed.ply` -> raw `.ply`
    - `compressed-ply`: `.compressed.ply` -> raw `.ply`
    - `ply`: raw `.ply`
    """
    scene_path = local_path(scene)
    if preview_format == "ply":
        return PreviewAsset(scene_path, _ASSET_FILENAME["ply"], "ply")

    node = find_node(node_exe)
    cli = find_splat_transform(upstream, splat_transform)
    if node is None or cli is None:
        missing = "node" if node is None else "splat-transform"
        return PreviewAsset(
            scene_path,
            _ASSET_FILENAME["ply"],
            "ply",
            fallback_reason=f"{missing} unavailable; embedded raw PLY",
        )

    candidates: list[Literal["sog", "compressed-ply"]]
    reason: str | None = None
    if preview_format == "auto":
        free_mib = free_vram_probe()
        if free_mib is not None and free_mib >= MIN_SOG_GPU_VRAM_MIB:
            candidates = ["sog", "compressed-ply"]
        else:
            candidates = ["compressed-ply"]
            reason = (
                f"free VRAM {free_mib} MiB < {MIN_SOG_GPU_VRAM_MIB} MiB; skipped GPU SOG"
                if free_mib is not None
                else "free VRAM unavailable; skipped GPU SOG"
            )
    elif preview_format == "sog":
        candidates = ["sog", "compressed-ply"]
    else:
        candidates = ["compressed-ply"]

    errors: list[str] = []
    for fmt in candidates:
        filename = _ASSET_FILENAME[fmt]
        target = local_path(work_dir) / filename
        try:
            produced = compressor(
                scene_path,
                target,
                fmt,
                upstream=upstream,
                splat_transform=cli,
                node_exe=node,
            )
            return PreviewAsset(
                produced,
                filename,
                fmt,
                fallback_reason="; ".join(errors) if errors else reason,
            )
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
            errors.append(f"{fmt}: {exc}")
            if target.exists():
                target.unlink(missing_ok=True)

    return PreviewAsset(
        scene_path,
        _ASSET_FILENAME["ply"],
        "ply",
        fallback_reason="; ".join(errors) if errors else reason,
    )
