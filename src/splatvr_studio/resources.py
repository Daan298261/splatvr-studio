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
LOW_FREE_VRAM_MIB = 8192
COMPETING_VRAM_MIB = 2048
GPU_QUERY = "--query-gpu=utilization.gpu,memory.used,memory.total"
VRAM_FREE_QUERY = "--query-gpu=memory.free,memory.total"
COMPUTE_APPS_QUERY = "--query-compute-apps=pid,process_name,used_gpu_memory"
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


def gpu_memory_mib(smi: str | None = None, runner: Runner = run_smi) -> tuple[int, int] | None:
    """(free MiB, total MiB) of the first NVIDIA GPU, or None."""
    executable = smi if smi is not None else shutil.which("nvidia-smi")
    if not executable:
        return None
    try:
        line = (
            runner([executable, VRAM_FREE_QUERY, "--format=csv,noheader,nounits"])
            .strip()
            .splitlines()[0]
        )
        free_mib, total_mib = (int(float(value.strip())) for value in line.split(","))
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None
    if total_mib <= 0 or free_mib < 0:
        return None
    return free_mib, total_mib


def free_vram_mib(smi: str | None = None, runner: Runner = run_smi) -> int | None:
    """Free GPU memory in MiB on the first NVIDIA GPU, or None."""
    memory_info = gpu_memory_mib(smi, runner)
    return memory_info[0] if memory_info is not None else None


def competing_gpu_processes(
    smi: str | None = None,
    runner: Runner = run_smi,
    *,
    min_mib: int = COMPETING_VRAM_MIB,
    exclude_pid: int | None = None,
) -> list[tuple[int, str, int]]:
    """Return (pid, process_name, used_mib) for other CUDA processes >= min_mib."""
    executable = smi if smi is not None else shutil.which("nvidia-smi")
    if not executable:
        return []
    ignored = os.getpid() if exclude_pid is None else exclude_pid
    try:
        output = runner([executable, COMPUTE_APPS_QUERY, "--format=csv,noheader,nounits"])
    except (OSError, subprocess.SubprocessError):
        return []
    found: list[tuple[int, str, int]] = []
    for raw in output.splitlines():
        parts = [part.strip() for part in raw.split(",")]
        if len(parts) < 3:
            continue
        try:
            pid = int(parts[0])
            used_mib = int(float(parts[-1]))
        except ValueError:
            continue
        if pid == ignored or used_mib < min_mib:
            continue
        raw_name = ",".join(parts[1:-1]).strip().strip('"')
        name = raw_name.replace("\\", "/").rsplit("/", 1)[-1] or raw_name
        found.append((pid, name, used_mib))
    found.sort(key=lambda row: row[2], reverse=True)
    return found


def vram_preflight_warning(
    smi: str | None = None,
    runner: Runner = run_smi,
    *,
    low_free_mib: int = LOW_FREE_VRAM_MIB,
    competitor_mib: int = COMPETING_VRAM_MIB,
    exclude_pid: int | None = None,
) -> str | None:
    """Return an actionable warning when free VRAM is tight or another CUDA app holds >2 GiB."""
    executable = smi if smi is not None else shutil.which("nvidia-smi")
    if not executable:
        return None
    memory_info = gpu_memory_mib(executable, runner)
    competitors = competing_gpu_processes(
        executable, runner, min_mib=competitor_mib, exclude_pid=exclude_pid
    )
    low_free = memory_info is not None and memory_info[0] < low_free_mib
    if not low_free and not competitors:
        return None
    details: list[str] = []
    if memory_info is not None:
        free_gib, total_gib = memory_info[0] / 1024, memory_info[1] / 1024
        details.append(f"{free_gib:.1f}/{total_gib:.1f} GiB GPU memory free")
    if competitors:
        names = ", ".join(f"{name} ({used / 1024:.1f} GiB)" for _, name, used in competitors[:3])
        details.append(f"other GPU apps using VRAM: {names}")
    return (
        "GPU memory warning: "
        + "; ".join(details)
        + ". Close competing GPU apps to avoid WDDM VRAM spilling and severe slowdowns."
    )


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
