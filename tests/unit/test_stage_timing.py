from pathlib import Path

import pytest

from splatvr_studio import stage_timing
from splatvr_studio.stage_timing import StageTimings


def test_first_run_shows_elapsed_but_does_not_invent_estimates() -> None:
    plan = StageTimings()
    plan.begin("verify_sources", 100)
    lines = plan.lines(111)
    assert "Verify source files: 11s elapsed" in lines
    assert "Verify engine files: not measured yet" in lines
    assert "estimated" not in lines
    plan.begin("verify_engine", 113)
    assert "Verify source files: 13s measured" in plan.lines(114)


def test_matching_history_and_live_countdown() -> None:
    plan = StageTimings({"stage_sources": 27, "Matching": 59})
    assert "Prepare source media: ~27s estimated" in plan.lines(0)
    plan.begin("stage_sources", 100)
    assert "~17s remaining" in plan.lines(110)
    assert "past previous 27s" in plan.lines(133)
    plan.begin("Matching", 137)
    assert "~12s remaining (live)" in plan.lines(145, live_remaining=12)
    plan.interrupt(149)
    assert "Feature matching: interrupted after 12s" in plan.lines(149)


def test_workload_profiles_use_current_project_and_run_options(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(stage_timing, "timing_history_path", lambda: tmp_path / "legacy.json")
    project = tmp_path / "project"
    project.mkdir()
    manifest = project / "project.json"
    manifest.write_text("original", encoding="utf-8")
    a = stage_timing.profile_path(project, ("ultra", "cloud"))
    assert a is not None
    stage_timing.save_measurements(
        a, {"stage_sources": 14.5, "invalid": 5, "Matching": float("inf")}
    )
    assert stage_timing.read_measurements(a) == {"stage_sources": 14.5}
    assert stage_timing.profile_path(project, ("ultra", "both")) != a
    manifest.write_text("edited", encoding="utf-8")
    assert stage_timing.profile_path(project, ("ultra", "cloud")) != a
    a.write_text("malformed", encoding="utf-8")
    assert stage_timing.read_measurements(a) == {}
