"""Verify the real Tk activity strip across indeterminate and measured work."""

from __future__ import annotations

import importlib
import threading
import time
from pathlib import Path

import pytest

from splatvr_studio.stage_timing import StageTimings


def test_visible_activity_and_elapsed_from_open_through_processing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tkinter = pytest.importorskip("tkinter")
    try:
        root = tkinter.Tk()
    except tkinter.TclError as error:
        pytest.skip(f"Tk is not available: {error}")
    scripts = Path(__file__).resolve().parents[2] / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    desktop = importlib.import_module("desktop")
    monkeypatch.setattr(desktop, "recent", lambda: [])
    monkeypatch.setattr(desktop, "watch_resources", lambda *_args: None)
    monkeypatch.setattr(desktop.dnd, "enable", lambda _root: False)
    monkeypatch.setattr(desktop, "remember", lambda _path: None)
    entered, finish = threading.Event(), threading.Event()

    def read_project(project: Path) -> tuple[Path, str, str, bool, int]:
        entered.set()
        assert finish.wait(3)
        return project, "capture.mp4", "One source", False, 1

    try:
        app = desktop.CaseWorkspace(root, upstream="")
        root.update_idletasks()
        assert app.activity_phase.winfo_manager() == "pack"
        assert not app.activity_meter.winfo_manager()
        monkeypatch.setattr(app, "read_project", read_project)
        app.open_project(tmp_path)
        assert entered.wait(1)
        root.update_idletasks()
        assert app.activity_meter.winfo_manager() == "pack"
        assert str(app.activity_meter.cget("mode")) == "indeterminate"
        assert app.activity_phase.cget("text") == "Opening project"
        assert app.activity_started is not None
        app.activity_started -= 8
        app.sync_activity_strip()
        assert app.activity_elapsed.cget("text").startswith("Elapsed: 8s")
        finish.set()
        event = app.events.get(timeout=2)
        app.events.put(event)
        app.poll()
        assert not app.busy and app.activity_started is None
        assert not app.activity_meter.winfo_manager()

        app.busy = True
        app.show_working(True)
        app.activity.set("Preparing reconstruction")
        app.sync_activity_strip()
        assert str(app.activity_meter.cget("mode")) == "indeterminate"
        assert "%" not in app.activity_phase.cget("text")
        started = app.activity_started
        log = tmp_path / "native.log"
        log.write_text("37.00% Reconstructing: test stage\n", encoding="utf-8")
        app.show_progress(log)
        app.sync_activity_strip()
        assert str(app.activity_meter.cget("mode")) == "determinate"
        assert float(app.activity_meter.cget("value")) == 37
        assert "37.0%" in app.activity_phase.cget("text")
        assert app.activity_started == started
        t = time.monotonic()
        app.events.put(("stage-plan", StageTimings({"stage_sources": 23})))
        app.events.put(("stage-phase", ("verify_sources", "Checking source checksums", t - 8)))
        app.events.put(("stage-phase", ("stage_sources", "Copying media to scratch", t - 3)))
        app.poll()
        assert "Copying media to scratch" in app.activity_phase.cget("text")
        assert "Verify source files: 5s measured" in app.timing.get()
        assert "Prepare source media: 3s elapsed" in app.timing.get()
        assert "~20s remaining" in app.timing.get()
        app.finish("queue-done", 1)
        assert app.activity_phase.cget("text") == "Ready"
        assert app.activity_elapsed.cget("text") == ""
        assert not app.activity_meter.winfo_manager()
    finally:
        finish.set()
        root.destroy()
