"""Smoke the Help, source handling, and progress widgets in the real Tk workspace."""

from __future__ import annotations

import importlib
import threading
import time
from pathlib import Path
from typing import Any

import pytest


@pytest.fixture
def workspace(monkeypatch: pytest.MonkeyPatch) -> Any:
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
    try:
        app = desktop.CaseWorkspace(root, upstream="")
        root.update()
        yield app, desktop, tkinter
    finally:
        root.destroy()


def test_help_is_available_from_start_and_workspace(workspace: Any) -> None:
    app, _, tk = workspace
    assert app.help_button.winfo_ismapped()
    assert app.root.bind("<F1>")
    app.help_button.invoke()
    window = app.help_window
    app.root.update()

    def find_text(widget: Any) -> Any:
        if isinstance(widget, tk.Text):
            return widget
        for child in widget.winfo_children():
            found = find_text(child)
            if found is not None:
                return found
        return None

    text = find_text(window)
    assert text.cget("state") == "disabled"
    assert "What SplatVR Studio does" in text.get("1.0", "end")
    assert "Copy sources = Yes" in text.get("1.0", "end")
    assert "compatible viewer and headset" in text.get("1.0", "end")
    app.show_help()
    assert app.help_window is window
    window.destroy()
    app.new_project()
    assert app.help_button.winfo_ismapped()
    assert app.open_help_shortcut(None) == "break"
    assert app.help_window is not window and app.help_window.winfo_exists()


def test_tooltip_shows_and_dismisses_without_changing_the_project(workspace: Any) -> None:
    app, _, tk = workspace
    widget = app.new_button
    widget.event_generate("<Enter>", x=5, y=5)
    app.root.update()
    deadline = time.monotonic() + 2.5
    while app.tips.popup is None and time.monotonic() < deadline:
        time.sleep(0.025)
        app.root.update()
    popup = app.tips.popup
    assert popup is not None and popup.winfo_exists()
    label = next(child for child in popup.winfo_children() if isinstance(child, tk.Label))
    assert "local clips or photos" in label.cget("text")
    widget.event_generate("<Leave>")
    app.root.update()
    assert app.tips.popup is None
    assert app.view == "start" and app.project is None


def test_source_choice_and_unknown_progress_do_not_fake_percent(
    workspace: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, desktop, _ = workspace
    app.new_project()
    assert app.copy_sources.get() == "Yes"
    assert app.add_copy_sources.get() == "Yes"
    entered, finish = threading.Event(), threading.Event()
    passed: list[bool] = []
    project = tmp_path / "new-project"
    video = tmp_path / "clip.mp4"

    def fake_import(paths: list[Path], destination: Path, **options: Any) -> None:
        assert paths == [video] and destination == project
        passed.append(options["copy_sources"])
        entered.set()
        assert finish.wait(5)

    monkeypatch.setattr(desktop, "import_collection", fake_import)
    monkeypatch.setattr(
        app,
        "read_project",
        lambda _project: (project, str(video), "Uses local originals", False, 1),
    )
    monkeypatch.setattr(desktop, "remember", lambda _project: None)
    app.destination.set(str(project))
    app.source.set(str(video))
    app.copy_sources.set("No")
    app.import_button.invoke()
    try:
        assert entered.wait(1)
        app.root.update()
        assert app.working_progress.winfo_ismapped()
        assert "without copying" in app.detail.get()
        assert not app.measured_progress.winfo_ismapped()
        assert app.percent.get() == 0
    finally:
        finish.set()
    deadline = time.monotonic() + 3
    while app.busy and time.monotonic() < deadline:
        time.sleep(0.025)
        app.root.update()
    assert not app.busy
    assert passed == [False]
    assert app.measured_progress.winfo_ismapped()
    assert not app.working_progress.winfo_ismapped()
    assert app.percent.get() == 100
    assert app.metadata.get() == "Uses local originals"


def test_measured_native_progress_replaces_animation(workspace: Any, tmp_path: Path) -> None:
    app, _, _ = workspace
    app.new_project()
    app.show_working(True)
    log = tmp_path / "native.log"
    log.write_text("37.00% Reconstructing: test stage\n", encoding="utf-8")
    app.show_progress(log)
    app.root.update_idletasks()
    assert not app.working
    assert app.measured_progress.winfo_ismapped()
    assert app.percent.get() == 37


def test_mask_preview_is_async_and_keeps_existing_result(
    workspace: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, desktop, _ = workspace
    app.new_project()
    app.project = tmp_path / "existing-project"
    app.output = tmp_path / "existing-export"
    app.has_preview = app.has_pair = app.has_gaussian = True
    app.result_text.set("Existing reconstruction")
    video = tmp_path / "source.mp4"
    ffmpeg = tmp_path / "ffmpeg"
    overlay = tmp_path / "overlay.png"
    app.engine_root = tmp_path
    app.mask_mode.set("360° Filmer (nadir cone)")
    app.projection.set("360° (stitched ERP)")
    entered, finish = threading.Event(), threading.Event()
    opened: list[Path] = []

    def make_overlay(sources: object, settings: Any, projection: str, **options: Any) -> Path:
        assert sources == [(video, "digest")]
        assert projection == "equirectangular"
        assert not settings.mode.needs_neural
        assert options["ffmpeg"] == ffmpeg
        entered.set()
        assert finish.wait(5)
        return overlay

    monkeypatch.setattr(desktop, "project_sources", lambda _project: [(video, "digest")])
    monkeypatch.setattr(desktop, "engine_tools", lambda _root: {"ffmpeg": ffmpeg})
    monkeypatch.setattr(desktop.masking, "preview_project_mask", make_overlay)
    monkeypatch.setattr(app, "open_local", opened.append)
    app.preview_mask_sample()
    try:
        assert entered.wait(1)
        app.root.update()
        assert app.working_progress.winfo_ismapped()
        assert app.activity.get() == "Creating mask preview"
    finally:
        finish.set()
    deadline = time.monotonic() + 3
    while app.busy and time.monotonic() < deadline:
        time.sleep(0.025)
        app.root.update()
    assert opened == [overlay]
    assert app.output == tmp_path / "existing-export"
    assert app.has_pair and app.has_preview and app.has_gaussian
    assert app.result_text.get() == "Existing reconstruction"
    assert not app.working
