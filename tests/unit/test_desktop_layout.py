"""Exercise the real Tcl/Tk workspace at short and normal window sizes."""

import importlib
from pathlib import Path
from types import SimpleNamespace

import pytest


def test_run_stays_visible_on_right_while_controls_scroll(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError as error:
        pytest.skip(f"Tk is not available: {error}")
    scripts = Path(__file__).resolve().parents[2] / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    desktop = importlib.import_module("desktop")
    monkeypatch.setattr(desktop, "recent", lambda: [])
    monkeypatch.setattr(desktop, "watch_resources", lambda *_args: None)
    monkeypatch.setattr(desktop.dnd, "enable", lambda _root: False)
    try:
        app = desktop.CaseWorkspace(root, upstream="")
        root.geometry("958x530")
        app.new_project()
        root.update()
        left = app.sources_scroll.canvas
        right = app.activity_scroll.canvas
        run = app.run_button
        assert run.winfo_ismapped()
        assert run.winfo_rootx() >= left.winfo_rootx() + left.winfo_width()
        assert run.winfo_rooty() + run.winfo_height() <= right.winfo_rooty()

        y_run = run.winfo_rooty()
        assert left.yview()[1] < 1
        assert (
            app.sources_scroll._wheel(SimpleNamespace(widget=app.backend_box, num=5, delta=0))
            == "break"
        )
        root.update()
        assert left.yview()[0] > 0
        assert run.winfo_rooty() == y_run
        left.yview_moveto(1)
        right.yview_moveto(1)
        root.update()
        for widget, canvas in (
            (app.preview_check, left),
            (app.dropin_button, right),
            (app.alignment_button, right),
        ):
            assert widget.winfo_ismapped()
            assert widget.winfo_rootx() >= canvas.winfo_rootx()
            assert widget.winfo_rootx() + widget.winfo_width() <= (
                canvas.winfo_rootx() + canvas.winfo_width()
            )
            assert widget.winfo_rooty() + widget.winfo_height() <= (
                canvas.winfo_rooty() + canvas.winfo_height()
            )
        root.geometry("1180x830")
        root.update()
        assert left.yview()[1] == pytest.approx(1.0)
        assert run.winfo_ismapped()
    finally:
        root.destroy()
