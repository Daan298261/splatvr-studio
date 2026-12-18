# ruff: noqa: RUF001 - fixtures reproduce the engine's full-width punctuation.
"""Mocked regression tests for fail-closed subprocess exit status diagnostics."""

from __future__ import annotations

import hashlib
import importlib
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from splatvr_studio.checkpoints import attempts
from splatvr_studio.native_process import SupervisionReport, format_exit_code


@pytest.fixture
def recon(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    scripts = Path(__file__).resolve().parents[2] / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    module = importlib.import_module("reconstruct")
    # These compatibility fixtures create the Windows tool layout even on macOS.
    monkeypatch.setattr(module, "_running_on_macos", lambda: False)
    monkeypatch.setattr(module, "probe_video", lambda *_, **__: None)
    monkeypatch.setattr(module, "vram_preflight_warning", lambda *_, **__: None)
    return module


def _mocked_project_and_upstream(tmp_path: Path) -> tuple[Path, Path]:
    project = tmp_path / "case"
    source = project / "source" / "clip.mp4"
    source.parent.mkdir(parents=True)
    payload = b"mock-mp4-bytes-no-media-tool"
    source.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    (project / "project.json").write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "source": {
                    "type": "video",
                    "relativePath": "source/clip.mp4",
                    "sha256": digest,
                },
            }
        ),
        encoding="utf-8",
    )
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


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (0, "0"),
        (1, "1"),
        (7, "7"),
        (-9, "-9"),
        (3221225477, "3221225477 (0xC0000005)"),
        (-1073741819, "-1073741819 (0xC0000005)"),
    ],
)
def test_format_exit_code_formats_standard_and_ntstatus_values(code: int, expected: str) -> None:
    assert format_exit_code(code) == expected


def test_run_native_preserves_exit_code_when_failure_message_matches(
    recon: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = tmp_path / "native.log"
    log.write_bytes("外部进程执行失败：INPUT_CHANGED\n".encode())
    report = SupervisionReport(
        exit_code=2,
        outcome="failed",
        elapsed_s=12.4,
        max_idle_s=1.2,
        samples=6,
        stages={"FeatureExtraction": 3.5},
    )
    monkeypatch.setattr(recon, "run_supervised", lambda *_, **__: report)
    with pytest.raises(recon.NativeFailure) as raised:
        recon.run_native(["splatstudio.exe"], tmp_path, {}, log)
    assert raised.value.returncode == 2
    assert isinstance(raised.value, ValueError)
    assert "360°" in str(raised.value)
    assert "(exit code 2)" in str(raised.value)
    log_text = log.read_text(encoding="utf-8")
    assert "SplatVR diagnostic: native subprocess exited with code 2 after 12.4 s" in log_text
    assert "last stage: FeatureExtraction" in log_text


def test_reconstruct_ultra_records_exit_code_and_supervision_on_matched_cjk_failure(
    recon: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, upstream = _mocked_project_and_upstream(tmp_path)
    seen_commands: list[list[str]] = []
    seen_envs: list[dict[str, str]] = []

    def fake_supervised(
        command: list[str], *, cwd: Path, env: dict[str, str], log: Path, **_: object
    ) -> SupervisionReport:
        seen_commands.append(list(command))
        seen_envs.append(dict(env))
        with log.open("ab") as stream:
            stream.write(
                (
                    "12.50% FeatureExtraction: "
                    "视频无效：图片序列分辨率不一致：P_001.png 为 1600×3460，预期 1080×2336\n"
                ).encode()
            )
        return SupervisionReport(
            exit_code=1,
            outcome="failed",
            elapsed_s=45.6,
            max_idle_s=4.0,
            samples=22,
            stages={"ExtractingFrames": 1.0, "FeatureExtraction": 14.2},
        )

    monkeypatch.setattr(recon, "run_supervised", fake_supervised)
    with pytest.raises(ValueError, match=r"exit code 1"):
        recon.reconstruct(project, upstream, 3.0, "ultra", projection="perspective")

    assert "--quality" in seen_commands[0]
    assert seen_commands[0][seen_commands[0].index("--quality") + 1] == "high"
    assert "--detail-sharpness" in seen_commands[0]
    assert seen_commands[0][seen_commands[0].index("--detail-sharpness") + 1] == "ultra"
    assert seen_envs[0]["SPLATSTUDIO_DETAIL_SHARPNESS"] == "ultra"

    attempt = attempts(project)[0]
    assert attempt["status"] == "failed"
    assert attempt["exitCode"] == 1
    assert attempt["supervision"]["elapsedSeconds"] == 45.6
    assert attempt["supervision"]["longestQuietSeconds"] == 4.0
    assert attempt["supervision"]["stageStartedAtSeconds"] == {
        "ExtractingFrames": 1.0,
        "FeatureExtraction": 14.2,
    }
    log_path = project / attempt["nativeLog"]
    log_text = log_path.read_text(encoding="utf-8")
    assert "SplatVR diagnostic: native subprocess exited with code 1 after 45.6 s" in log_text
    assert "last stage: FeatureExtraction" in log_text
    assert not (log_path.parent / "result").exists()


def test_reconstruct_ultra_records_ntstatus_exit_without_silently_lowering_quality(
    recon: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, upstream = _mocked_project_and_upstream(tmp_path)

    def fake_supervised(
        command: list[str], *, cwd: Path, env: dict[str, str], log: Path, **_: object
    ) -> SupervisionReport:
        assert "--detail-sharpness" in command
        assert env["SPLATSTUDIO_DETAIL_SHARPNESS"] == "ultra"
        with log.open("ab") as stream:
            stream.write(b"15.00% FeatureExtraction: Covariant SIFT CPU feature extraction\n")
        return SupervisionReport(
            exit_code=3221225477,
            outcome="failed",
            elapsed_s=182.3,
            max_idle_s=8.5,
            samples=90,
            stages={"FeatureExtraction": 20.0},
        )

    monkeypatch.setattr(recon, "run_supervised", fake_supervised)
    with pytest.raises(ValueError, match=r"3221225477 \(0xC0000005\)"):
        recon.reconstruct(project, upstream, 3.0, "ultra", projection="perspective")

    attempt = attempts(project)[0]
    assert attempt["status"] == "failed"
    assert attempt["exitCode"] == 3221225477
    assert attempt["settings"]["quality"] == "ultra"
    assert attempt["supervision"]["stageStartedAtSeconds"] == {"FeatureExtraction": 20.0}
    log_path = project / attempt["nativeLog"]
    log_text = log_path.read_text(encoding="utf-8")
    assert "3221225477 (0xC0000005)" in log_text
    assert "last stage: FeatureExtraction" in log_text
    assert not (log_path.parent / "result").exists()


def test_macos_gpu_preflight_uses_explicit_engine_recommendation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, recon: ModuleType
) -> None:
    from splatvr_studio.native_process import RunControl, SupervisionReport

    device = "gpu-164af06b6ce7e487"
    control = RunControl()

    def inspect(command: list[str], **kwargs: Any) -> SupervisionReport:
        assert command[command.index("generate") + 1] == "--inspect"
        assert kwargs["control"] is control and kwargs["checkpoint_pause"] is False
        kwargs["log"].write_text(
            json.dumps(
                {
                    "gpu": {
                        "devices": [
                            {"localDeviceId": device, "name": "Radeon", "recommended": True},
                            {
                                "localDeviceId": "gpu-31b16e0cc8a43e20",
                                "name": "Intel",
                                "recommended": False,
                            },
                        ],
                        "recommendedDeviceId": device,
                    }
                }
            )
        )
        return SupervisionReport(0, "completed", 0.1, 0, 1)

    monkeypatch.setattr(recon, "run_supervised", inspect)
    command = ["engine", "--engine-dir", "/local", "generate", "fixture.mp4"]
    assert recon.macos_recommended_gpu(command, tmp_path, {}, control) == (device, "Radeon")
    assert "--inspect" not in command
