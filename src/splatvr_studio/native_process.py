"""Supervise long-running native reconstruction processes without wall-clock caps.

The native OOOSplat pipeline can legitimately run for hours (for example a High
quality 360° bundle adjustment). Instead of an absolute timeout, the supervisor
watches the owned process tree for activity: CPU time, disk IO, native log
growth. Only an owned tree that shows none of these for a long idle window is
treated as hung. Windows Job Objects scope termination to the owned tree, and a
power request keeps the PC from sleeping while a run is active.
"""

from __future__ import annotations

import ctypes
import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

CHECKPOINT_MARKER = "正在保存生成检查点"  # "Saving generation checkpoint" in the native log.
DEFAULT_IDLE_LIMIT_S = 60 * 60.0
DEFAULT_POLL_S = 2.0

_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001


@lru_cache(maxsize=1)
def _kernel32() -> Any:
    dll = ctypes.WinDLL("kernel32", use_last_error=True)
    dll.CreateJobObjectW.restype = ctypes.c_void_p
    dll.OpenProcess.restype = ctypes.c_void_p
    dll.SetThreadExecutionState.argtypes = [ctypes.c_uint32]
    dll.SetThreadExecutionState.restype = ctypes.c_uint32
    return dll


class NativeStopped(Exception):
    """The user stopped or paused the run; checkpoints are kept."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class NativeHung(Exception):
    """The owned tree showed no activity at all for the idle window."""


@dataclass(frozen=True)
class Activity:
    """Cumulative counters for the whole owned process tree."""

    cpu_seconds: float
    io_bytes: int


@dataclass
class RunControl:
    """Thread-safe user requests for an active native run."""

    stop: threading.Event = field(default_factory=threading.Event)
    pause: threading.Event = field(default_factory=threading.Event)

    def request_stop(self) -> None:
        self.stop.set()

    def request_pause(self) -> None:
        self.pause.set()


@dataclass
class SupervisionReport:
    exit_code: int
    outcome: str  # completed | finished-early | failed | stopped | paused | hung
    elapsed_s: float
    max_idle_s: float
    samples: int
    detail: str = ""
    stages: dict[str, float] = field(default_factory=dict)  # stage -> first seen (s)


STAGE_LINE = re.compile(rb"^\s*\d+(?:\.\d+)?% (\w+):", re.MULTILINE)


class StageTimeline:
    """Record when each native stage first appears in the log, from complete lines only."""

    def __init__(self, log: Path, started: float) -> None:
        self.log = log
        self.started = started
        self.offset = _log_size(log)
        self.stages: dict[str, float] = {}

    def feed(self, now: float) -> None:
        try:
            with self.log.open("rb") as stream:
                stream.seek(self.offset)
                chunk = stream.read(4 * 1024 * 1024)
        except OSError:
            return
        end = chunk.rfind(b"\n")
        if end < 0:
            return
        for match in STAGE_LINE.finditer(chunk[: end + 1]):
            stage = match.group(1).decode("ascii", errors="replace")
            self.stages.setdefault(stage, round(now - self.started, 1))
        self.offset += end + 1


class PowerRequest:
    """Keep Windows from sleeping while a reconstruction is active.

    Uses SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED) on a
    dedicated thread so the request is bound to a thread we own for the whole
    run. The display may still turn off and the session may lock; processing
    continues because the native work does not depend on the interactive desktop.
    """

    def __init__(self, setter: Callable[[int], int] | None = None) -> None:
        self._setter = setter
        self._release = threading.Event()
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self.acquired = False

    def _default_setter(self) -> Callable[[int], int] | None:
        if os.name != "nt":
            return None
        function: Callable[[int], int] = _kernel32().SetThreadExecutionState
        return function

    def _hold(self, setter: Callable[[int], int]) -> None:
        self.acquired = bool(setter(_ES_CONTINUOUS | _ES_SYSTEM_REQUIRED))
        self._ready.set()
        self._release.wait()
        setter(_ES_CONTINUOUS)

    def __enter__(self) -> PowerRequest:
        setter = self._setter or self._default_setter()
        if setter is None:
            return self
        self._thread = threading.Thread(target=self._hold, args=(setter,), daemon=True)
        self._thread.start()
        self._ready.wait(5)
        return self

    def __exit__(self, *_: object) -> None:
        self._release.set()
        if self._thread is not None:
            self._thread.join(5)


class _IoCounters(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_uint64),
        ("WriteOperationCount", ctypes.c_uint64),
        ("OtherOperationCount", ctypes.c_uint64),
        ("ReadTransferCount", ctypes.c_uint64),
        ("WriteTransferCount", ctypes.c_uint64),
        ("OtherTransferCount", ctypes.c_uint64),
    ]


class _BasicAccounting(ctypes.Structure):
    _fields_ = [
        ("TotalUserTime", ctypes.c_int64),
        ("TotalKernelTime", ctypes.c_int64),
        ("ThisPeriodTotalUserTime", ctypes.c_int64),
        ("ThisPeriodTotalKernelTime", ctypes.c_int64),
        ("TotalPageFaultCount", ctypes.c_uint32),
        ("TotalProcesses", ctypes.c_uint32),
        ("ActiveProcesses", ctypes.c_uint32),
        ("TotalTerminatedProcesses", ctypes.c_uint32),
    ]


class _BasicAndIoAccounting(ctypes.Structure):
    _fields_ = [("BasicInfo", _BasicAccounting), ("IoInfo", _IoCounters)]


class _BasicLimit(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", ctypes.c_uint32),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", ctypes.c_uint32),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", ctypes.c_uint32),
        ("SchedulingClass", ctypes.c_uint32),
    ]


class _ExtendedLimit(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimit),
        ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


_JOB_BASIC_AND_IO_ACCOUNTING = 8
_JOB_EXTENDED_LIMIT = 9
_KILL_ON_JOB_CLOSE = 0x2000
_PROCESS_ALL_ACCESS = 0x1F0FFF


def _session_processes(session: int) -> list[tuple[int, float]]:
    """Read CPU time for the private macOS session, including new child groups."""
    if sys.platform == "win32":
        return []
    try:
        table = subprocess.run(
            ["/bin/ps", "-ax", "-o", "pid=", "-o", "time="],
            check=True,
            timeout=3,
            capture_output=True,
            text=True,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    members = []
    for row in table.splitlines():
        try:
            pid_text, cpu = row.split()
            pid = int(pid_text)
            if os.getsid(pid) != session:
                continue
            seconds = sum(float(part) * 60**i for i, part in enumerate(cpu.split(":")[::-1]))
            members.append((pid, seconds))
        except (OSError, ValueError):
            continue
    return members


class OwnedTree:
    """The native process and descendants, scoped by a Job Object or macOS session."""

    def __init__(self, process: subprocess.Popen[bytes]) -> None:
        self.process = process
        self._job: int | None = None
        self._session = process.pid if sys.platform == "darwin" else None
        if os.name == "nt":
            self._attach()

    def _attach(self) -> None:
        kernel32 = _kernel32()
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return
        limits = _ExtendedLimit()
        limits.BasicLimitInformation.LimitFlags = _KILL_ON_JOB_CLOSE
        kernel32.SetInformationJobObject(
            ctypes.c_void_p(job),
            _JOB_EXTENDED_LIMIT,
            ctypes.byref(limits),
            ctypes.sizeof(limits),
        )
        handle = kernel32.OpenProcess(_PROCESS_ALL_ACCESS, False, self.process.pid)
        if handle and kernel32.AssignProcessToJobObject(
            ctypes.c_void_p(job), ctypes.c_void_p(handle)
        ):
            self._job = job
        else:
            kernel32.CloseHandle(ctypes.c_void_p(job))
        if handle:
            kernel32.CloseHandle(ctypes.c_void_p(handle))

    @property
    def scoped(self) -> bool:
        return self._job is not None or self._session is not None

    def activity(self) -> Activity | None:
        if self._session is not None:
            rows = _session_processes(self._session)
            return Activity(sum(seconds for _, seconds in rows), 0) if rows else None
        if self._job is None:
            return None
        info = _BasicAndIoAccounting()
        ok = _kernel32().QueryInformationJobObject(
            ctypes.c_void_p(self._job),
            _JOB_BASIC_AND_IO_ACCOUNTING,
            ctypes.byref(info),
            ctypes.sizeof(info),
            None,
        )
        if not ok:
            return None
        cpu = (info.BasicInfo.TotalUserTime + info.BasicInfo.TotalKernelTime) / 10_000_000
        io = info.IoInfo.ReadTransferCount + info.IoInfo.WriteTransferCount
        return Activity(cpu_seconds=cpu, io_bytes=int(io))

    def terminate(self) -> None:
        """Terminate only the owned tree."""
        if self._job is not None:
            _kernel32().TerminateJobObject(ctypes.c_void_p(self._job), 1)
        elif sys.platform != "win32" and self._session is not None:
            if self.process.poll() is None:
                self.process.kill()
            for pid, _ in _session_processes(self._session):
                with suppress(ProcessLookupError, PermissionError):
                    if os.getsid(pid) == self._session:
                        os.kill(pid, signal.SIGKILL)
        elif self.process.poll() is None:
            self.process.kill()

    def close(self) -> None:
        if self._job is not None:
            _kernel32().CloseHandle(ctypes.c_void_p(self._job))
            self._job = None


def _log_size(log: Path) -> int:
    try:
        return log.stat().st_size
    except OSError:
        return -1


@contextmanager
def _owned(process: subprocess.Popen[bytes]) -> Iterator[OwnedTree]:
    tree = OwnedTree(process)
    try:
        yield tree
    finally:
        if process.poll() is None:
            tree.terminate()
            try:
                process.wait(30)
            except subprocess.TimeoutExpired:
                process.kill()
        tree.close()


def run_supervised(
    command: Sequence[str],
    *,
    cwd: Path,
    env: dict[str, str],
    log: Path,
    control: RunControl | None = None,
    idle_limit_s: float = DEFAULT_IDLE_LIMIT_S,
    poll_s: float = DEFAULT_POLL_S,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    activity_probe: Callable[[OwnedTree], Activity | None] | None = None,
    popen: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen,
    power: PowerRequest | None = None,
    finish_when: Callable[[], bool] | None = None,
) -> SupervisionReport:
    """Run a trusted local executable until it ends, is stopped, or truly hangs."""
    control = control or RunControl()
    probe = activity_probe or (lambda tree: tree.activity())
    started = clock()
    samples = 0
    max_idle = 0.0
    pause_offset: int | None = None
    with power or PowerRequest(), log.open("ab") as output:
        process = popen(
            list(command),
            cwd=cwd,
            env=env,
            stdout=output,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            start_new_session=sys.platform == "darwin",
        )
        with _owned(process) as tree:
            last_activity = probe(tree)
            last_size = _log_size(log)
            last_change = clock()
            timeline = StageTimeline(log, started)
            while True:
                code = process.poll()
                if code is not None:
                    timeline.feed(clock())
                    outcome = "completed" if code == 0 else "failed"
                    return SupervisionReport(
                        code, outcome, clock() - started, max_idle, samples, "", timeline.stages
                    )
                if finish_when is not None and finish_when():
                    tree.terminate()
                    process.wait()
                    timeline.feed(clock())
                    return SupervisionReport(
                        0,
                        "finished-early",
                        clock() - started,
                        max_idle,
                        samples,
                        "Stopped after the requested outputs were ready.",
                        timeline.stages,
                    )
                if control.stop.is_set():
                    tree.terminate()
                    process.wait()
                    raise NativeStopped("stopped")
                if control.pause.is_set():
                    if pause_offset is None:
                        pause_offset = max(0, _log_size(log))
                    elif checkpoint_completed(appended_text(log, pause_offset)):
                        tree.terminate()
                        process.wait()
                        raise NativeStopped("paused")
                sleep(poll_s)
                samples += 1
                now = clock()
                activity = probe(tree)
                size = _log_size(log)
                active = size != last_size or (
                    activity is not None
                    and last_activity is not None
                    and (
                        activity.cpu_seconds > last_activity.cpu_seconds + 0.01
                        or activity.io_bytes != last_activity.io_bytes
                    )
                )
                if active:
                    last_change = now
                if size != last_size:
                    timeline.feed(now)
                last_activity, last_size = activity, size
                idle = now - last_change
                max_idle = max(max_idle, idle)
                if idle >= idle_limit_s:
                    tree.terminate()
                    process.wait()
                    raise NativeHung(
                        f"The native engine showed no CPU, disk or log activity for {idle:.0f} s "
                        f"(limit {idle_limit_s:.0f} s). Its checkpoints are kept; resume to retry."
                    )


def appended_text(log: Path, offset: int, limit: int = 4 * 1024 * 1024) -> str:
    """Text written to the log after byte ``offset`` (bounded to the newest ``limit`` bytes)."""
    try:
        with log.open("rb") as stream:
            size = stream.seek(0, 2)
            stream.seek(max(offset, size - limit))
            return stream.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


def checkpoint_completed(appended: str) -> bool:
    """True when a checkpoint save after the pause request was followed by other progress."""
    lines = [line for line in appended.splitlines() if line.strip()]
    for index, line in enumerate(lines):
        if CHECKPOINT_MARKER in line and any(
            CHECKPOINT_MARKER not in later for later in lines[index + 1 :]
        ):
            return True
    return False
