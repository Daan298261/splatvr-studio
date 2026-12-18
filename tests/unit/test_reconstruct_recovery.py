# ruff: noqa: RUF001 - fixtures reproduce the engine's full-width punctuation.
import hashlib
import importlib
import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import ModuleType

import pytest

from splatvr_studio.checkpoints import attempts
from splatvr_studio.native_process import NativeHung, NativeStopped, RunControl
from splatvr_studio.projects import import_video


@pytest.fixture
def recon(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    scripts = Path(__file__).resolve().parents[2] / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    module = importlib.import_module("reconstruct")
    # These compatibility fixtures create the Windows tool layout even on macOS.
    monkeypatch.setattr(module, "_running_on_macos", lambda: False)
    monkeypatch.setattr(module, "probe_video", lambda *_, **__: None)
    return module


@pytest.fixture
def case(tmp_path: Path, video: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    project = tmp_path / "case"
    import_video(video, project)
    upstream = tmp_path / "up"
    for relative in (
        "src-tauri/target/debug/splatstudio.exe",
        "engines/colmap/bin/colmap.exe",
        "engines/ffmpeg/ffprobe.exe",
        "engines/ffmpeg/ffmpeg.exe",
        "engines/brush/brush_app.exe",
    ):
        path = upstream / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(relative.encode())
    return project, upstream


def fake_engine(record: list[list[str]], outcome: BaseException) -> object:
    def run_native(
        command: list[str], root: Path, env: dict[str, str], log: Path, **_: object
    ) -> None:
        record.append(command)
        registry = root / ".cli-task-records"
        registry.mkdir(parents=True, exist_ok=True)
        folder = root / "20261126-clip_1"
        folder.mkdir(exist_ok=True)
        (registry / "tasks.json").write_text(
            json.dumps(
                {
                    "tasks": {
                        "task-1": {
                            "task_id": "task-1",
                            "created_at": "2026-11-26T10:00:00Z",
                            "project_path": str(folder),
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        assert env["TEMP"].startswith(str(root.parent))  # Durable work root, not Windows Temp.
        raise outcome

    return run_native


def test_stop_keeps_checkpoints_and_previous_results(
    recon: ModuleType, case: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, upstream = case
    earlier = project / "runs" / "previous" / "result"
    earlier.mkdir(parents=True)
    (earlier / "scene.ply").write_bytes(b"successful splats")
    before = hashlib.sha256((earlier / "scene.ply").read_bytes()).hexdigest()
    commands: list[list[str]] = []
    monkeypatch.setattr(recon, "run_native", fake_engine(commands, NativeStopped("stopped")))
    with pytest.raises(recon.RunInterrupted, match="stopped") as stopped:
        recon.reconstruct(project, upstream, 5.0, "high", projection="perspective")
    assert stopped.value.status == "stopped"
    assert commands[0][3] == "generate"
    newest = attempts(project)[0]
    assert newest["status"] == "stopped"
    assert newest["nativeTaskId"] == "task-1"
    work = Path(newest["workRoot"])
    assert work.is_dir() and (work / "sources").is_dir()
    assert hashlib.sha256((earlier / "scene.ply").read_bytes()).hexdigest() == before

    monkeypatch.setattr(recon, "engine_supports_resume", lambda _: True)
    monkeypatch.setattr(recon, "run_native", fake_engine(commands, NativeStopped("paused")))
    with pytest.raises(recon.RunInterrupted, match="paused after a safe checkpoint"):
        recon.reconstruct(project, upstream, 1.0, "fast", resume=True)
    resume_command = commands[1]
    assert resume_command[3:] == [
        "resume",
        "--projects-root",
        str(work / "native"),
        "--task-id",
        "task-1",
    ]
    rows = attempts(project)
    assert rows[0]["settings"]["samplingFps"] == 5.0  # The saved recipe, not new UI values.
    assert rows[0]["status"] == "paused"
    assert rows[1]["status"] == "resumed"


def test_failure_and_hang_are_recorded_and_resumable(
    recon: ModuleType, case: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, upstream = case
    monkeypatch.setattr(
        recon, "run_native", fake_engine([], subprocess.CalledProcessError(7, ["engine"]))
    )
    with pytest.raises(ValueError, match="Reconstruction stopped"):
        recon.reconstruct(project, upstream, 3.0, "fast")
    assert (attempts(project)[0]["status"], attempts(project)[0]["exitCode"]) == ("failed", 7)
    monkeypatch.setattr(recon, "run_native", fake_engine([], NativeHung("no activity")))
    with pytest.raises(recon.RunInterrupted, match="no activity"):
        recon.reconstruct(project, upstream, 3.0, "fast")
    assert attempts(project)[0]["status"] == "hung"


def test_resume_rejects_a_changed_engine(
    recon: ModuleType, case: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, upstream = case
    monkeypatch.setattr(recon, "run_native", fake_engine([], NativeStopped("stopped")))
    with pytest.raises(recon.RunInterrupted):
        recon.reconstruct(project, upstream, 3.0, "fast")
    (upstream / "engines/brush/brush_app.exe").write_bytes(b"different build")
    monkeypatch.setattr(recon, "engine_supports_resume", lambda _: True)
    with pytest.raises(ValueError, match="engine changed"):
        recon.reconstruct(project, upstream, 3.0, "fast", resume=True)


def test_resume_without_a_saved_run_is_explained(
    recon: ModuleType, case: tuple[Path, Path]
) -> None:
    project, upstream = case
    with pytest.raises(ValueError, match="no stopped, paused or failed run"):
        recon.reconstruct(project, upstream, 3.0, "fast", resume=True)


def test_resume_needs_an_engine_with_the_resume_command(
    recon: ModuleType, case: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, upstream = case
    monkeypatch.setattr(recon, "run_native", fake_engine([], NativeStopped("stopped")))
    with pytest.raises(recon.RunInterrupted):
        recon.reconstruct(project, upstream, 3.0, "fast")
    monkeypatch.setattr(recon, "engine_supports_resume", lambda _: False)
    with pytest.raises(ValueError, match="cannot resume"):
        recon.reconstruct(project, upstream, 3.0, "fast", resume=True)


def test_engine_failure_messages_are_actionable(recon: ModuleType, tmp_path: Path) -> None:
    log = tmp_path / "native.log"
    log.write_bytes("外部进程执行失败\uff1aINPUT_CHANGED".encode())
    assert "360°" in recon.native_failure_message(log)
    log.write_bytes(b"No good initial image pair found\nFailed to create any sparse model")
    assert "initial camera pair" in recon.native_failure_message(log)
    log.write_bytes(b"something else")
    assert recon.native_failure_message(log) is None


def test_unknown_engine_failures_are_reported_in_english(recon: ModuleType, tmp_path: Path) -> None:
    log = tmp_path / "native.log"
    log.write_bytes(
        "视频无效：图片序列分辨率不一致：P_001.png 为 1600×3460，预期 1080×2336\n".encode()
    )
    message = recon.native_failure_message(log)
    assert message == (
        "The engine stopped: Invalid input: Photos in one set have different resolutions: "
        "P_001.png is 1600×3460, expected 1080×2336"
    )


def test_continue_check_matches_resume_rules(
    recon: ModuleType, case: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, upstream = case
    assert recon.continue_check(project, upstream) is None  # No runs yet.
    monkeypatch.setattr(recon, "run_native", fake_engine([], NativeStopped("paused")))
    with pytest.raises(recon.RunInterrupted):
        recon.reconstruct(project, upstream, 3.0, "fast")
    monkeypatch.setattr(recon, "engine_supports_resume", lambda _: True)
    check = recon.continue_check(project, upstream)
    assert check is not None and check.can_continue
    assert check.attempt["status"] == "paused"
    monkeypatch.setattr(recon, "engine_supports_resume", lambda _: False)
    blocked = recon.continue_check(project, upstream)
    assert blocked is not None and blocked.problems == (recon.ENGINE_CANNOT_RESUME,)
    monkeypatch.setattr(recon, "engine_supports_resume", lambda _: True)
    brush = upstream / "engines/brush/brush_app.exe"
    brush.write_bytes(b"a different engine build")
    changed = recon.continue_check(project, upstream)
    assert changed is not None and not changed.can_continue
    assert any("engine changed" in problem for problem in changed.problems)
    with pytest.raises(ValueError, match=r"cannot be resumed: .*engine changed"):
        recon.reconstruct(project, upstream, 3.0, "fast", resume=True)


def test_cli_pause_request_from_another_terminal(
    recon: ModuleType, case: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _ = case
    with pytest.raises(ValueError, match="Unknown request"):
        recon.request_run_change(project, "explode")
    with pytest.raises(ValueError, match="Not a SplatVR project"):
        recon.request_run_change(project / "source", "pause")
    monkeypatch.setattr(sys, "argv", ["reconstruct.py", str(project), "--pause"])
    assert recon.main() == 0  # No --upstream needed just to ask.
    request = recon.request_path(project, "pause")
    assert request.is_file()

    control, done = RunControl(), threading.Event()
    watcher = threading.Thread(target=recon.watch_requests, args=(project, control, done, 0.01))
    watcher.start()
    deadline = time.monotonic() + 5
    while not control.pause.is_set() and time.monotonic() < deadline:
        time.sleep(0.01)
    recon.request_run_change(project, "stop")
    while not control.stop.is_set() and time.monotonic() < deadline:
        time.sleep(0.01)
    done.set()
    watcher.join(5)
    assert control.pause.is_set() and control.stop.is_set()
    assert not request.exists() and not recon.request_path(project, "stop").exists()


def test_cli_run_ignores_stale_requests_and_listens_for_new_ones(
    recon: ModuleType, case: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, upstream = case
    recon.request_run_change(project, "pause")  # Left over from an earlier session.
    seen: dict[str, RunControl] = {}

    def fake_reconstruct(*_: object, control: RunControl, **__: object) -> Path:
        seen["control"] = control
        return project / "report.json"

    monkeypatch.setattr(recon, "reconstruct", fake_reconstruct)
    monkeypatch.setattr(sys, "argv", ["reconstruct.py", str(project), "--upstream", str(upstream)])
    assert recon.main() == 0
    assert not recon.request_path(project, "pause").exists()
    assert not seen["control"].pause.is_set()
    monkeypatch.setattr(sys, "argv", ["reconstruct.py", str(project)])
    with pytest.raises(SystemExit):
        recon.main()  # A run still needs the engine.
