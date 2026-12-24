import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from splatvr_studio.native_process import (
    CHECKPOINT_MARKER,
    Activity,
    NativeHung,
    NativeStopped,
    PowerRequest,
    RunControl,
    checkpoint_completed,
    run_supervised,
)


class FakeClock:
    """Simulated wall clock; every poll advances it by ``step`` seconds."""

    def __init__(self, step: float) -> None:
        self.now = 0.0
        self.step = step

    def __call__(self) -> float:
        return self.now

    def sleep(self, _: float) -> None:
        self.now += self.step
        time.sleep(0.05)


def recording_power() -> tuple[PowerRequest, list[int]]:
    calls: list[int] = []

    def setter(flags: int) -> int:
        calls.append(flags)
        return 1

    return PowerRequest(setter), calls


def python(code: str) -> list[str]:
    return [sys.executable, "-c", code]


def test_busy_silent_engine_is_never_killed_by_wall_clock(tmp_path: Path) -> None:
    """Regression for run 584cfb2f0577: a healthy run was killed at exactly 1800 s."""
    clock = FakeClock(step=600.0)  # 10 simulated minutes per poll.
    cpu = iter(range(1, 10_000))
    power, calls = recording_power()
    report = run_supervised(
        python("import time; time.sleep(2)"),
        cwd=tmp_path,
        env={},
        log=tmp_path / "native.log",
        idle_limit_s=3600,
        poll_s=0,
        clock=clock,
        sleep=clock.sleep,
        activity_probe=lambda _: Activity(cpu_seconds=float(next(cpu)), io_bytes=0),
        power=power,
    )
    assert report.outcome == "completed"
    assert report.exit_code == 0
    assert report.elapsed_s > 1800 * 2  # Simulated hours, well beyond the old cap.
    assert report.max_idle_s == 0
    assert calls == [0x80000001, 0x80000000]  # Acquired, then released.


def test_engine_without_any_activity_is_reported_as_hung(tmp_path: Path) -> None:
    clock = FakeClock(step=60.0)
    power, calls = recording_power()
    with pytest.raises(NativeHung, match="no CPU, disk or log activity"):
        run_supervised(
            python("import time; time.sleep(60)"),
            cwd=tmp_path,
            env={},
            log=tmp_path / "native.log",
            idle_limit_s=300,
            poll_s=0,
            clock=clock,
            sleep=clock.sleep,
            activity_probe=lambda _: Activity(cpu_seconds=1.0, io_bytes=5),
            power=power,
        )
    assert calls == [0x80000001, 0x80000000]


def test_log_growth_counts_as_activity(tmp_path: Path) -> None:
    clock = FakeClock(step=120.0)
    report = run_supervised(
        python("import sys, time\nfor i in range(20):\n print(i, flush=True); time.sleep(0.1)"),
        cwd=tmp_path,
        env={},
        log=tmp_path / "native.log",
        idle_limit_s=1000,
        poll_s=0,
        clock=clock,
        sleep=clock.sleep,
        activity_probe=lambda _: None,
    )
    assert report.outcome == "completed"


def test_failure_exit_code_is_returned(tmp_path: Path) -> None:
    report = run_supervised(
        python("import sys; print('boom'); sys.exit(3)"),
        cwd=tmp_path,
        env={},
        log=tmp_path / "native.log",
        poll_s=0.05,
    )
    assert (report.exit_code, report.outcome) == (3, "failed")
    assert "boom" in (tmp_path / "native.log").read_text()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Job Object scope")
def test_stop_terminates_the_whole_owned_tree_only(tmp_path: Path) -> None:
    pid_file = tmp_path / "child.pid"
    bystander = subprocess.Popen(python("import time; time.sleep(60)"))
    code = (
        "import subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open(r'{pid_file}', 'w').write(str(child.pid))\n"
        "time.sleep(60)\n"
    )
    control = RunControl()

    def stop_when_child_exists() -> None:
        for _ in range(200):
            if pid_file.is_file() and pid_file.read_text():
                break
            time.sleep(0.05)
        control.request_stop()

    threading.Thread(target=stop_when_child_exists).start()
    try:
        with pytest.raises(NativeStopped, match="stopped"):
            run_supervised(
                python(code),
                cwd=tmp_path,
                env={},
                log=tmp_path / "n.log",
                control=control,
                poll_s=0.05,
            )
        child = int(pid_file.read_text())
        time.sleep(0.5)
        from splatvr_studio.checkpoints import _pid_alive

        assert not _pid_alive(child)
        assert bystander.poll() is None  # A process we do not own keeps running.
    finally:
        bystander.kill()
        bystander.wait()


def test_pause_waits_for_a_completed_checkpoint(tmp_path: Path) -> None:
    code = (
        "import time\n"
        "for i in range(400):\n"
        f"    print('{CHECKPOINT_MARKER}' if i % 10 == 5 else f'{{i}}% Stage: work', flush=True)\n"
        "    time.sleep(0.02)\n"
    )
    control = RunControl()
    control.request_pause()
    log = tmp_path / "native.log"
    with pytest.raises(NativeStopped, match="paused"):
        run_supervised(
            python(code),
            cwd=tmp_path,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            log=log,
            control=control,
            poll_s=0.05,
        )
    lines = log.read_text(encoding="utf-8").splitlines()
    assert any(CHECKPOINT_MARKER in line for line in lines)
    assert len(lines) < 400  # Paused before the engine would have finished.


def test_checkpoint_completion_needs_later_progress() -> None:
    assert not checkpoint_completed("1% A: x\n")
    assert not checkpoint_completed(f"1% A: x\n2% A: {CHECKPOINT_MARKER}\n")
    assert checkpoint_completed(f"2% A: {CHECKPOINT_MARKER}\n3% B: next\n")


def test_power_request_is_released_when_the_run_raises(tmp_path: Path) -> None:
    power, calls = recording_power()

    def broken_popen(*_: object, **__: object) -> subprocess.Popen[bytes]:
        raise OSError("cannot start")

    with pytest.raises(OSError, match="cannot start"):
        run_supervised(
            ["missing.exe"],
            cwd=tmp_path,
            env={},
            log=tmp_path / "n.log",
            popen=broken_popen,
            power=power,
        )
    assert calls == [0x80000001, 0x80000000]


def test_power_request_is_a_noop_without_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("splatvr_studio.native_process.os.name", "posix")
    monkeypatch.setattr("splatvr_studio.native_process.sys.platform", "linux")
    with PowerRequest() as request:
        assert not request.acquired


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS caffeinate keep-awake")
def test_macos_power_request_starts_caffeinate() -> None:
    with PowerRequest() as request:
        assert request.acquired


def test_pause_without_checkpoint_stops_without_claiming_pause(tmp_path: Path) -> None:
    control = RunControl()
    control.request_pause()
    clock = FakeClock(step=60)
    with pytest.raises(NativeStopped, match=r"^stopped$"):
        run_supervised(
            python("import time; time.sleep(60)"),
            cwd=tmp_path,
            env={},
            log=tmp_path / "run.log",
            control=control,
            clock=clock,
            sleep=clock.sleep,
        )


@pytest.mark.skipif(os.name != "posix", reason="POSIX process groups")
@pytest.mark.parametrize("interrupt", ["stop", "pause"])
def test_interrupt_scopes_termination_to_owned_process_group(
    tmp_path: Path, interrupt: str
) -> None:
    ready = tmp_path / "ready"
    leaked = tmp_path / "leaked"

    def interrupt_when_ready() -> None:
        for _ in range(100):
            if ready.is_file():
                getattr(control, f"request_{interrupt}")()
                return
            time.sleep(0.02)
        control.request_stop()

    control = RunControl()
    child = (
        "from pathlib import Path; import sys, time;"
        "Path(sys.argv[1]).touch(); time.sleep(1.0); Path(sys.argv[2]).touch()"
    )
    parent = (
        "import subprocess, sys, time;"
        f"subprocess.Popen([sys.executable, '-c', {child!r}, *sys.argv[1:]]); time.sleep(60)"
    )
    worker = threading.Thread(target=interrupt_when_ready)
    bystander = subprocess.Popen(python("import time; time.sleep(60)"))
    worker.start()
    try:
        started = time.monotonic()
        with pytest.raises(NativeStopped, match=r"^stopped$"):
            run_supervised(
                [*python(parent), str(ready), str(leaked)],
                cwd=tmp_path,
                env={},
                log=tmp_path / "run.log",
                control=control,
                poll_s=0.02,
                checkpoint_pause=False,
            )
        assert ready.is_file()
        assert time.monotonic() - started < 1
        time.sleep(1.05)
        assert not leaked.exists()
        assert bystander.poll() is None
    finally:
        worker.join(timeout=3)
        bystander.kill()
        bystander.wait(timeout=5)
