"""Local resource monitor: CPU, RAM, GPU/VRAM and free disk space, without extra packages."""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

GIB = 1024**3
LOW_DISK_GB = 20.0
GPU_QUERY = "--query-gpu=utilization.gpu,memory.used,memory.total"
CREATE_NO_WINDOW = 0x08000000


@dataclass(frozen=True)
class Snapshot:
    cpu_percent: float | None = None
    ram_used_gb: float | None = None
    ram_total_gb: float | None = None
    gpu_percent: float | None = None
    vram_used_gb: float | None = None
    vram_total_gb: float | None = None
    disk_free_gb: float | None = None

    @property
    def low_disk(self) -> bool:
        return self.disk_free_gb is not None and self.disk_free_gb < LOW_DISK_GB

    def text(self) -> str:
        parts = []
        if self.cpu_percent is not None:
            parts.append(f"CPU {self.cpu_percent:.0f}%")
        if self.ram_used_gb is not None and self.ram_total_gb:
            parts.append(f"RAM {self.ram_used_gb:.1f}/{self.ram_total_gb:.0f} GB")
        if self.gpu_percent is not None:
            parts.append(f"GPU {self.gpu_percent:.0f}%")
        if self.vram_used_gb is not None and self.vram_total_gb:
            parts.append(f"VRAM {self.vram_used_gb:.1f}/{self.vram_total_gb:.0f} GB")
        if self.disk_free_gb is not None:
            parts.append(f"Disk free {self.disk_free_gb:.0f} GB")
        text = " \u00b7 ".join(parts) or "Resource usage unavailable"
        if self.low_disk:
            text += " \u00b7 Low disk space: free some space before a long run"
        return text


class _FileTime(ctypes.Structure):
    _fields_ = [("low", ctypes.c_uint32), ("high", ctypes.c_uint32)]

    def value(self) -> int:
        return int(self.high << 32) | int(self.low)


class _MemoryStatus(ctypes.Structure):
    _fields_ = [
        ("length", ctypes.c_uint32),
        ("load", ctypes.c_uint32),
        ("total_phys", ctypes.c_uint64),
        ("avail_phys", ctypes.c_uint64),
        ("total_page", ctypes.c_uint64),
        ("avail_page", ctypes.c_uint64),
        ("total_virtual", ctypes.c_uint64),
        ("avail_virtual", ctypes.c_uint64),
        ("avail_extended", ctypes.c_uint64),
    ]


def system_times() -> tuple[int, int] | None:
    """(idle, total) CPU time in 100 ns units, or None off Windows."""
    if os.name != "nt":
        return None
    idle, kernel, user = _FileTime(), _FileTime(), _FileTime()
    if not ctypes.windll.kernel32.GetSystemTimes(
        ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)
    ):
        return None
    return idle.value(), kernel.value() + user.value()  # Kernel time includes idle time.


def memory() -> tuple[float, float] | None:
    """(used, total) physical memory in GiB, or None off Windows."""
    if os.name != "nt":
        return None
    status = _MemoryStatus()
    status.length = ctypes.sizeof(_MemoryStatus)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return (status.total_phys - status.avail_phys) / GIB, status.total_phys / GIB


Runner = Callable[[list[str]], str]


def run_smi(command: list[str]) -> str:
    return subprocess.run(  # noqa: S603 - the driver's nvidia-smi with fixed query arguments
        command,
        capture_output=True,
        text=True,
        timeout=3,
        check=True,
        creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
    ).stdout


def gpu(smi: str | None, runner: Runner = run_smi) -> tuple[float, float, float] | None:
    """(utilisation %, used GiB, total GiB) of the first NVIDIA GPU, or None."""
    if smi is None:
        return None
    try:
        line = runner([smi, GPU_QUERY, "--format=csv,noheader,nounits"]).strip().splitlines()[0]
        percent, used, total = (float(value) for value in line.split(","))
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None
    return percent, used / 1024, total / 1024  # nvidia-smi reports MiB.


class ResourceMonitor:
    def __init__(
        self,
        *,
        smi: str | None = None,
        runner: Runner = run_smi,
        times: Callable[[], tuple[int, int] | None] = system_times,
        ram: Callable[[], tuple[float, float] | None] = memory,
        free: Callable[[Path], int] = lambda path: shutil.disk_usage(path).free,
    ) -> None:
        self.smi = smi if smi is not None else shutil.which("nvidia-smi")
        self.runner, self.times, self.ram, self.free = runner, times, ram, free
        self.previous = times()

    def sample(self, disk: Path | None = None) -> Snapshot:
        cpu = None
        now = self.times()
        if now is not None and self.previous is not None:
            idle, total = now[0] - self.previous[0], now[1] - self.previous[1]
            if total > 0:
                cpu = max(0.0, min(100.0, 100.0 * (total - idle) / total))
        self.previous = now
        ram = self.ram()
        card = gpu(self.smi, self.runner)
        free = None
        if disk is not None:
            try:
                free = self.free(disk) / GIB
            except OSError:
                free = None
        return Snapshot(
            cpu_percent=cpu,
            ram_used_gb=ram[0] if ram else None,
            ram_total_gb=ram[1] if ram else None,
            gpu_percent=card[0] if card else None,
            vram_used_gb=card[1] if card else None,
            vram_total_gb=card[2] if card else None,
            disk_free_gb=free,
        )
