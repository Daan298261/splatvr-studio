"""Desktop queue behaviour that does not need the Windows-only end-to-end harness."""

from __future__ import annotations

import importlib
import json
import threading
import time
from pathlib import Path

import pytest


def _report(folder: Path, backend: str, splats: int) -> Path:
    folder.mkdir(parents=True)
    report = folder / "result.json"
    report.write_text(
        json.dumps(
            {
                "backend": backend,
                "registeredViews": 3,
                "candidateViews": 4,
                "coverageNeedsReview": False,
                "preview": None,
                "clipAlignment": [],
            }
        ),
        encoding="utf-8",
    )
    (folder / "exports.json").write_text(
        json.dumps({"scene": {"vertices": splats}, "points": {"vertices": 8}}),
        encoding="utf-8",
    )
    return report


def test_height_starts_at_165_and_the_first_result_shows_before_the_second_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tkinter = pytest.importorskip("tkinter")
    try:
        root = tkinter.Tk()
    except tkinter.TclError as error:
        pytest.skip(f"Tk is not available: {error}")
    root.withdraw()
    scripts = Path(__file__).resolve().parents[2] / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    desktop = importlib.import_module("desktop")
    monkeypatch.setattr(desktop, "supported_backends", lambda: tuple(desktop.BACKEND_REGISTRY))
    released = threading.Event()
    second_returned = threading.Event()

    def fake_reconstruct(*_args: object, **_kwargs: object) -> Path:
        return _report(tmp_path / "ooo", "ooosplat", 111)

    def fake_lingbot(*_args: object, **_kwargs: object) -> Path:
        released.wait(5)
        second_returned.set()
        return _report(tmp_path / "v1", "lingbot-map", 222)

    def fake_backend(key: str, request: object) -> Path:
        return (fake_lingbot if key == "lingbot-map" else fake_reconstruct)(request)

    monkeypatch.setattr(desktop, "run_backend", fake_backend)
    monkeypatch.setattr(desktop.lingbot, "status", lambda *_args, **_kwargs: "")
    monkeypatch.setattr(desktop.lingbot, "platform_limit", lambda: "")
    monkeypatch.setattr(
        desktop,
        "engine_tools",
        lambda _root: {
            "ffmpeg": Path("ffmpeg"),
            "ffprobe": Path("ffprobe"),
            "brush": Path("brush"),
        },
    )
    monkeypatch.setattr(
        desktop,
        "project_sources",
        lambda _project, **_kwargs: [(tmp_path / "clip.mp4", "ab" * 32)],
    )
    try:
        app = desktop.CaseWorkspace(root, upstream=str(tmp_path))
        assert app.capture_height.get() == "165"
        assert app.preset.get() == "Ultra detail"
        assert "Good" in app.method_card.get()
        assert "AI enhancement off" in app.method_card.get()
        app.project = tmp_path / "project"
        app.project.mkdir()
        app.engine_root = tmp_path
        app.is_active_source = lambda: True
        app.also_v1.set(True)
        app.run()
        seen = ""
        for _ in range(100):
            app.poll()
            seen = app.result_text.get()
            if "111" in seen:
                break
            time.sleep(0.02)
        assert "111" in seen, (app.activity.get(), app.detail.get(), seen)
        assert "222" not in seen
        assert not second_returned.is_set()
        released.set()
        for _ in range(100):
            app.poll()
            if not app.busy and "222" in app.result_text.get():
                break
            time.sleep(0.02)
        assert "111" in app.result_text.get()
        assert "222" in app.result_text.get()
        assert not app.busy
    finally:
        root.destroy()
