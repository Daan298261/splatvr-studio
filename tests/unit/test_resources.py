"""Resource monitor sampling and formatting."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import pytest

from splatvr_studio.resources import GIB, ResourceMonitor, Snapshot, gpu


def test_cpu_ram_gpu_and_disk_are_sampled_and_formatted(tmp_path: Path) -> None:
    ticks = iter([(100, 1000), (150, 1200)])
    commands: list[list[str]] = []

    def smi(command: list[str]) -> str:
        commands.append(command)
        return "97, 15360, 16303\n"

    monitor = ResourceMonitor(
        smi="nvidia-smi.exe",
        runner=smi,
        times=lambda: next(ticks),
        ram=lambda: (21.04, 63.8),
        free=lambda _: 812 * GIB,
    )
    snap = monitor.sample(tmp_path)
    assert snap.cpu_percent == 75.0  # 150 of 200 ticks were busy.
    assert snap.gpu_percent == 97.0 and snap.vram_used_gb == 15.0
    assert snap.disk_free_gb == 812.0 and not snap.low_disk
    assert snap.text() == (
        "CPU 75% \u00b7 RAM 21.0/64 GB \u00b7 GPU 97% \u00b7 "
        "VRAM 15.0/16 GB \u00b7 Disk free 812 GB"
    )
    assert commands[0][1] == "--query-gpu=utilization.gpu,memory.used,memory.total"


def test_missing_or_failing_probes_degrade_to_what_is_known() -> None:
    def broken(_: list[str]) -> str:
        raise subprocess.TimeoutExpired("nvidia-smi", 3)

    assert gpu(None) is None
    assert gpu("nvidia-smi", broken) is None
    assert gpu("nvidia-smi", lambda _: "[N/A], 1, 2") is None

    def no_disk(_: Path) -> int:
        raise OSError("gone")

    monitor = ResourceMonitor(
        smi="nvidia-smi", runner=broken, times=lambda: None, ram=lambda: None, free=no_disk
    )
    assert monitor.sample(Path("missing")) == Snapshot()
    assert Snapshot().text() == "Resource usage unavailable"
    low = Snapshot(disk_free_gb=12.0)
    assert low.low_disk and low.text().endswith("Low disk space: free some space before a long run")


@pytest.mark.skipif(sys.platform not in {"win32", "darwin"}, reason="OS system counters")
def test_real_windows_counters_are_plausible(tmp_path: Path) -> None:
    monitor = ResourceMonitor(smi="", runner=lambda _: "")
    time.sleep(0.25)  # CPU load is the busy share of the time since the previous sample.
    snap = monitor.sample(tmp_path)
    assert snap.cpu_percent is not None and 0 <= snap.cpu_percent <= 100
    assert snap.ram_total_gb is not None and snap.ram_used_gb is not None
    assert 0 < snap.ram_used_gb < snap.ram_total_gb
    assert snap.disk_free_gb is not None and snap.disk_free_gb > 0


def test_vram_preflight_warns_on_low_free_vram_or_competing_apps() -> None:
    from splatvr_studio.resources import (
        competing_gpu_processes,
        free_vram_mib,
        vram_preflight_warning,
    )

    def healthy(command: list[str]) -> str:
        if "memory.free" in command[1]:
            return "13000, 16303\n"
        return "9999, small.exe, 512\n"

    assert free_vram_mib("nvidia-smi", healthy) == 13000
    assert competing_gpu_processes("nvidia-smi", healthy) == []
    assert vram_preflight_warning("nvidia-smi", healthy) is None

    def crowded(command: list[str]) -> str:
        if "memory.free" in command[1]:
            return "4200, 16303\n"
        return "42, C:\\Apps\\strata-poly.exe, 11800\n99, self.exe, 4096\n"

    competitors = competing_gpu_processes("nvidia-smi", crowded, exclude_pid=99)
    assert competitors == [(42, "strata-poly.exe", 11800)]
    warning = vram_preflight_warning("nvidia-smi", crowded, exclude_pid=99)
    assert warning is not None
    assert "4.1/15.9 GiB" in warning
    assert "strata-poly.exe (11.5 GiB)" in warning
