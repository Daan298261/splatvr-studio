import importlib
import json
from pathlib import Path
from types import ModuleType

import pytest

from splatvr_studio.checkpoints import attempts
from splatvr_studio.native_process import SupervisionReport
from splatvr_studio.projects import import_video
from splatvr_studio.reconstruction import NativeResult


@pytest.fixture
def recon(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    module = importlib.import_module("reconstruct")
    monkeypatch.setattr(module, "probe_video", lambda *_, **__: None)
    monkeypatch.setattr(module, "vram_preflight_warning", lambda: None)
    return module


@pytest.fixture
def project(
    recon: ModuleType, tmp_path: Path, video: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path]:
    project = tmp_path / "project"
    import_video(video, project)
    tool = tmp_path / "tool"
    tool.write_bytes(b"mock native binary")
    monkeypatch.setattr(
        recon, "engine_tools", lambda _: dict.fromkeys(("ooosplatCli", "colmap", "ffprobe"), tool)
    )
    return project, tool


@pytest.mark.parametrize("external, bad_export", [(False, False), (True, False), (False, True)])
def test_backend_reports_real_work_and_waits_for_a_valid_result(
    recon: ModuleType,
    project: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    external: bool,
    bad_export: bool,
) -> None:
    folder, tool = project
    events: list[str] = []
    durations: list[dict[str, float]] = []
    native = SupervisionReport(
        0, "completed", 15.0, 0.0, 3, stages={"ExtractingFrames": 2.0, "Reconstructing": 5.0}
    )
    if external:
        native.outcome = "finished-early"

    def launch(*_args: object, **_kwargs: object) -> SupervisionReport:
        assert events[-1] == "start_engine"
        return native

    def train(*_args: object, **_kwargs: object) -> tuple[Path, int]:
        assert events[-1] == "train_external"
        return folder / "external.ply", 17

    def collect(command: list[str], **_kwargs: object) -> SupervisionReport:
        assert events[-1] == "publish_outputs"
        output = Path(command[5])
        output.mkdir()
        exports = {"scene": {"vertices": 4 if bad_export else 17}, "points": {"vertices": 19}}
        (output / "exports.json").write_text(json.dumps(exports), encoding="utf-8")
        return SupervisionReport(0, "completed", 24.0, 0.0, 1)

    def phase(stage: str, message: str) -> None:
        assert message
        events.append(stage)

    def completed(values: dict[str, float]) -> None:
        attempt = attempts(folder)[0]
        assert attempt["status"] == "completed"
        assert (folder / attempt["result"]).is_file()
        durations.append(values)

    monkeypatch.setattr(recon, "run_native", launch)
    monkeypatch.setattr(recon, "sparse_result", lambda *_: NativeResult(folder, 20, 20, 0, 19, 15))
    monkeypatch.setattr(
        recon, "read_native_result", lambda *_: NativeResult(folder, 20, 20, 17, 19, 15)
    )
    monkeypatch.setattr(recon, "run_supervised", collect)
    request = recon.BackendRequest(
        folder, folder, 3.0, "fast", on_phase=phase, on_native_timings=completed
    )
    trainer = recon.ExternalTrainer("test-trainer", tool, train) if external else None
    if bad_export:
        with pytest.raises(ValueError, match="exports disagree"):
            recon._run_colmap(request, trainer)
        assert durations == []
    else:
        assert recon._run_colmap(request, trainer).is_file()
        expected = {"start_engine": 2.0, "ExtractingFrames": 3.0}
        if not external:
            expected["Reconstructing"] = 10.0
        assert durations == [expected]
    assert events == [
        "verify_sources",
        "verify_engine",
        "stage_sources",
        "prepare_engine",
        "start_engine",
        *(["train_external"] if external else []),
        "publish_outputs",
    ]


def test_resume_announces_checkpoint_check_before_rejecting_missing_run(
    recon: ModuleType, project: tuple[Path, Path]
) -> None:
    folder, _tool = project
    phases: list[str] = []
    request = recon.BackendRequest(
        folder, folder, 3.0, "fast", resume=True, on_phase=lambda stage, _: phases.append(stage)
    )
    with pytest.raises(ValueError, match="no stopped, paused or failed run"):
        recon._run_colmap(request)
    assert phases == ["verify_sources", "verify_engine", "check_checkpoint"]


def test_timing_omits_stages_first_seen_together_and_partial_resume(recon: ModuleType) -> None:
    report = SupervisionReport(
        0,
        "completed",
        15.0,
        0.0,
        3,
        stages={"Partial": 1.0, "TiedA": 5.0, "TiedB": 5.0, "TrainingSplats": 9.0},
    )
    assert recon._native_stage_timings(report) == {
        "start_engine": 1.0,
        "Partial": 4.0,
        "TrainingSplats": 6.0,
    }
    assert recon._native_stage_timings(report, resumed=True) == {
        "start_engine": 1.0,
        "TrainingSplats": 6.0,
    }
