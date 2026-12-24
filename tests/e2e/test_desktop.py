import importlib
import subprocess
import sys
import tkinter
from collections.abc import Iterator
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform not in {"win32", "darwin"}, reason="Tk desktop workspace"
)

# One Tcl interpreter per test process, as in the app. Creating a fresh Tk() for every test
# made Tcl start-up fail intermittently ("couldn't read file .../init.tcl") once earlier
# windows had run background threads; each test gets its own Toplevel window instead.
_INTERPRETER: list[tkinter.Tk] = []


def new_root() -> tkinter.Toplevel:
    if not _INTERPRETER:
        interpreter = tkinter.Tk()
        interpreter.withdraw()
        _INTERPRETER.append(interpreter)
    return tkinter.Toplevel(_INTERPRETER[0])


@pytest.fixture(autouse=True, scope="module")
def shared_interpreter() -> Iterator[None]:
    yield
    while _INTERPRETER:
        _INTERPRETER.pop().destroy()


def test_desktop_import_and_prevent_using_the_wrong_source(
    tmp_path: Path, video: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scripts = Path(__file__).resolve().parents[2] / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    desktop = importlib.import_module("desktop")
    root = new_root()
    root.withdraw()
    try:
        app = desktop.CaseWorkspace(root, upstream=str(tmp_path))
        project = tmp_path / "Case"
        app.source.set(str(video))
        app.destination.set(str(project))
        assert app.run_button.instate(["disabled"])
        app.import_button.invoke()

        def await_import() -> None:
            if app.busy:
                root.after(20, await_import)
            else:
                root.quit()

        root.after(20, await_import)
        timeout = root.after(15_000, root.quit)
        root.mainloop()
        root.after_cancel(timeout)
        assert app.activity.get() == "Source verified", app.detail.get()
        assert app.source.get() == str(project / "source" / video.name)
        assert app.is_active_source()
        assert not app.erp_available
        assert app.projection_box.instate(["disabled"])
        assert app.projection.get() == "Perspective (standard video)"
        assert app.run_button.instate(["disabled"])
        assert app.engine_root is None
        assert not hasattr(app, "choose_upstream")

        app.source.set(str(video))
        assert not app.is_active_source()
        app.run()
        assert not app.busy
        assert not (project / "runs").exists()

        app.source.set(str(project / "source" / video.name))
        app.destination.set(str(tmp_path / "Other case"))
        assert not app.is_active_source()
        app.destination.set(str(project))
        assert app.is_active_source()
    finally:
        root.destroy()


def test_installed_launch_ignores_development_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scripts = Path(__file__).resolve().parents[2] / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    desktop = importlib.import_module("desktop")
    launcher = tmp_path / "app" / "scripts" / "desktop.py"
    assert (
        desktop.engine_root_for_launch(launcher, "dev-checkout", installed=False) == "dev-checkout"
    )
    bundled = desktop.engine_root_for_launch(launcher, "dev-checkout", installed=True)
    assert bundled == str(tmp_path / "backend")
    # The installed app owns one Tk root in its process. Exercise the same lifecycle.
    subprocess.run(
        [
            sys.executable,
            "-c",
            """import sys
from desktop import CaseWorkspace, tk
root = tk.Tk()
root.withdraw()
try:
    app = CaseWorkspace(root, sys.argv[1], installed=True)
    assert app.import_button.instate(["disabled"])
    assert app.run_button.instate(["disabled"])
finally:
    root.destroy()
""",
            bundled,
        ],
        cwd=scripts,
        check=True,
        timeout=20,
    )


def pump(root: object, done: object, timeout_ms: int = 15_000) -> None:
    """Run the Tk loop until done() is true (or the timeout passes)."""

    def check() -> None:
        if done():  # type: ignore[operator]
            root.quit()  # type: ignore[attr-defined]
        else:
            root.after(20, check)  # type: ignore[attr-defined]

    root.after(20, check)  # type: ignore[attr-defined]
    timeout = root.after(timeout_ms, root.quit)  # type: ignore[attr-defined]
    root.mainloop()  # type: ignore[attr-defined]
    root.after_cancel(timeout)  # type: ignore[attr-defined]


def imported_project(
    desktop: object, tmp_path: Path, video: Path, *, remembered: bool = True
) -> Path:
    # One Tk root per test: build the project with the same import call the button uses.
    project = tmp_path / "Garden"
    desktop.import_collection([video], project, recursive=False, executable=None)  # type: ignore[attr-defined]
    if remembered:
        desktop.remember(project)  # type: ignore[attr-defined]
    from splatvr_studio.checkpoints import save_attempt

    save_attempt(
        project,
        {
            "schemaVersion": 1,
            "runId": "paused1",
            "status": "paused",
            "startedAt": "2026-11-26T12:54:00+00:00",
            "settings": {
                "quality": "high",
                "projection": "perspective",
                "samplingFps": 3.0,
                "requestedOutputs": "both",
            },
            "nativeLog": "runs/paused1/native.log",
        },
    )
    log = project / "runs" / "paused1" / "native.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(" 41.00% Reconstructing: Registering image pair\n", encoding="utf-8")
    return project


def test_start_view_lists_recent_projects_and_continues_the_unfinished_run(
    tmp_path: Path, video: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scripts = Path(__file__).resolve().parents[2] / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    desktop = importlib.import_module("desktop")
    project = imported_project(desktop, tmp_path, video)  # Importing remembers the project.
    checks: list[Path] = []

    def compatible(folder: Path, upstream: str) -> object:
        checks.append(folder)
        return desktop.ContinueCheck({"runId": "paused1"}, (), (9000, 45000))

    monkeypatch.setattr(desktop, "continue_check", compatible)
    root = new_root()
    root.withdraw()
    try:
        app = desktop.CaseWorkspace(root, upstream=str(tmp_path))
        assert app.view == "start"
        assert "photos" in app.metadata.get() and "photos" in app.detail.get()
        rows = [app.recent_table.item(i, "values") for i in app.recent_table.get_children()]
        assert [row[0] for row in rows] == ["Garden"]
        assert rows[0][1].startswith("Paused at 41%")
        assert app.last_unfinished == project
        assert "Garden: Paused at 41%" in app.start_banner.get()
        assert "Continue run picks up from the last valid checkpoint" in app.start_banner.get()

        resumed: list[bool] = []
        app.engine_root = str(tmp_path)
        app.resume = lambda: resumed.append(True)
        app.start_continue_button.invoke()
        pump(root, lambda: bool(resumed))
        assert resumed == [True] and checks == [project]
        assert app.view == "work"
        assert app.project_title.get() == "Project: Garden"
        assert "Last run: Paused at 41%" in app.project_state.get()
        assert app.activity.get() == "Unfinished run \u00b7 Paused"
        assert "Last stage: Camera reconstruction (41%)" in app.detail.get()
        assert "Original settings: High" in app.detail.get()
        assert "Splat training continues from step 9,000 of 45,000" in app.detail.get()
        assert app.run_button.cget("text") == "Start new run"
        assert app.resume_button.instate(["!disabled"])
        assert app.resume_button.cget("style") == "Primary.TButton"
        assert app.run_button.cget("style") == "TButton"
    finally:
        root.destroy()


def test_open_existing_project_explains_when_the_run_cannot_continue(
    tmp_path: Path, video: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scripts = Path(__file__).resolve().parents[2] / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    desktop = importlib.import_module("desktop")
    project = imported_project(desktop, tmp_path, video, remembered=False)
    reason = "The selected sources changed since this run."
    monkeypatch.setattr(
        desktop, "continue_check", lambda *_: desktop.ContinueCheck({"runId": "x"}, (reason,))
    )
    root = new_root()
    root.withdraw()
    try:
        app = desktop.CaseWorkspace(root, upstream=str(tmp_path))
        app.engine_root = str(tmp_path)
        resumed: list[bool] = []
        app.resume = lambda: resumed.append(True)
        app.open_project(project)
        pump(root, lambda: app.continue_result is not None)
        assert app.continue_problems == (reason,)
        assert desktop.recent() == [project]  # Opening a project records it as recent.
        assert "can't continue" in app.detail.get() and reason in app.detail.get()
        assert "Start new run" in app.detail.get()
        assert app.resume_button.instate(["disabled"])
        assert app.run_button.cget("style") == "Primary.TButton"
        assert app.run_button.cget("text") == "Start new run"
        assert resumed == []
        app.show_start()
        assert app.view == "start"
    finally:
        root.destroy()


def test_build_label_names_the_installed_preview(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scripts = Path(__file__).resolve().parents[2] / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    desktop = importlib.import_module("desktop")
    launcher = tmp_path / "SplatVR Studio preview20" / "app" / "scripts" / "desktop.py"
    assert desktop.build_label(launcher, installed=True) == "preview20"
    assert desktop.build_label(launcher, installed=False) == "development"
    other = tmp_path / "SplatVR Studio" / "app" / "scripts" / "desktop.py"
    assert desktop.build_label(other, installed=True) == "SplatVR Studio"


def test_header_shows_live_resource_usage_and_warns_about_low_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scripts = Path(__file__).resolve().parents[2] / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    desktop = importlib.import_module("desktop")
    from splatvr_studio.resources import Snapshot

    class Monitor:
        def __init__(self) -> None:
            self.folders: list[Path] = []

        def sample(self, folder: Path) -> Snapshot:
            self.folders.append(folder)
            return Snapshot(cpu_percent=41.0, gpu_percent=99.0, disk_free_gb=9.0)

    monitor = Monitor()
    root = new_root()
    root.withdraw()
    try:
        app = desktop.CaseWorkspace(root, upstream=str(tmp_path), monitor=monitor)
        pump(root, lambda: app.resources.get().startswith("CPU"))
        assert app.resources.get().startswith("CPU 41% \u00b7 GPU 99% \u00b7 Disk free 9 GB")
        assert "Low disk space" in app.resources.get()
        assert app.resource_label.cget("fg") == "#ffb3b8"
        assert monitor.folders[0] == Path.home()
    finally:
        root.destroy()
    assert app.monitor_done.is_set()


def test_sources_window_lists_and_changes_the_project_sources(
    tmp_path: Path, video: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scripts = Path(__file__).resolve().parents[2] / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    desktop = importlib.import_module("desktop")
    from tests.unit.test_sources import png

    project = tmp_path / "Garden"
    desktop.import_collection([video], project, recursive=False, executable=None)
    photos = tmp_path / "shed"
    photos.mkdir()
    for index in range(3):
        png(photos / f"shed-{index}.png", seed=index)
    root = new_root()
    root.withdraw()
    try:
        app = desktop.CaseWorkspace(root, upstream=str(tmp_path))
        app.open_project(project)
        pump(root, lambda: not app.busy)
        assert app.sources_button.instate(["!disabled"])
        app.sources_button.invoke()
        pump(root, lambda: not app.busy and app.sources_window is not None)
        table = app.sources_table
        assert [table.item(i, "values")[1:3] for i in table.get_children()] == [
            ("Video", video.name)
        ]
        app.change_sources(add=(photos,))
        pump(root, lambda: not app.busy)
        assert app.activity.get() == "Source verified", app.detail.get()
        assert "3 photos in 1 set(s)" in app.metadata.get()
        assert not app.sources_window.winfo_exists()
        assert len(list((project / "previous-sources").iterdir())) == 1
        app.change_sources(remove=frozenset({2}))
        pump(root, lambda: not app.busy)
        rows = desktop.source_inventory(project)
        assert [row["name"] for row in rows] == [video.name]
    finally:
        root.destroy()


def test_backend_selector_explains_unavailable_backends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scripts = Path(__file__).resolve().parents[2] / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    desktop = importlib.import_module("desktop")
    root = new_root()
    root.withdraw()
    try:
        app = desktop.CaseWorkspace(root, upstream=str(tmp_path))
        assert app.capture_height.get() == "165"
        names = list(desktop.BACKENDS)
        assert app.backend.get() == names[0]
        assert tuple(app.backend_box.cget("values")) == tuple(names)
        assert names[1] == desktop.BACKEND_REGISTRY[desktop.DEFAULT_BACKEND].label
        assert names[2] == desktop.LINGBOT
        hybrid = next(name for name in names if name.endswith("unavailable"))
        app.backend.set(hybrid)
        app.choose_backend()
        assert app.backend.get() == names[1]  # Never left on an unusable backend.
        assert "ADR 0003" in app.backend_note.get()
        # LingBot-Map not installed: the install is offered, and declining keeps OOOSplat.
        monkeypatch.setenv("SPLATVR_LINGBOT_HOME", str(tmp_path / "lingbot"))
        offers: list[str] = []

        def decline(title: str, text: str, **_: object) -> bool:
            offers.append(text)
            return False

        monkeypatch.setattr(desktop.messagebox, "askyesno", decline)
        app.backend.set(desktop.LINGBOT)
        app.choose_backend()
        assert app.backend.get() == names[1] and not app.busy
        if sys.platform == "darwin":
            assert "NVIDIA CUDA GPU" in app.backend_note.get()
            assert offers == []
        else:
            assert app.backend_note.get() == desktop.lingbot.NOT_INSTALLED
            assert len(offers) == 1 and "offline" in offers[0] and "9 GB" in offers[0]
        # Installed: it stays selected and explains its limits.
        monkeypatch.setattr(desktop.lingbot, "status", lambda *_: "")
        app.backend.set(desktop.LINGBOT)
        app.choose_backend()
        if sys.platform == "darwin":
            assert app.backend.get() == names[1]
            assert "NVIDIA CUDA GPU" in app.backend_note.get()
        else:
            assert app.backend.get() == desktop.LINGBOT
            assert "ADR 0008" in app.backend_note.get() and "SfM" in app.backend_note.get()
        # Spirula has no network installer and does not silently fall back.
        monkeypatch.setenv("SPLATVR_SPIRULA_EXE", str(tmp_path / "spirula.exe"))
        app.backend.set(next(name for name in names if name.startswith("Spirulae-Splat")))
        app.choose_backend()
        assert app.backend.get().startswith("Spirulae-Splat")
        assert "SPLATVR_SPIRULA_EXE" in app.backend_note.get()
        assert len(offers) == (0 if sys.platform == "darwin" else 1)
        app.backend.set(names[1])
        app.choose_backend()
        assert app.backend_note.get() == ""
    finally:
        root.destroy()


def test_dropped_files_start_a_new_project_and_unsupported_files_are_named(
    tmp_path: Path, video: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """UX-03: a real tkdnd <<Drop>> on the window, including a folder with spaces."""
    scripts = Path(__file__).resolve().parents[2] / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    desktop = importlib.import_module("desktop")
    photos = tmp_path / "my photos"
    photos.mkdir()
    notes = tmp_path / "notes.txt"
    notes.write_text("not a source", encoding="utf-8")
    warnings: list[str] = []
    monkeypatch.setattr(
        desktop.messagebox, "showwarning", lambda title, text, **_: warnings.append(text)
    )
    root = new_root()
    root.withdraw()
    try:
        app = desktop.CaseWorkspace(root, upstream=str(tmp_path))
        assert app.drop_enabled, "tkdnd did not load"
        assert "drop videos, photos or folders" in app.drop_hint.get()
        assert app.view == "start"
        # Exactly what tkdnd runs on a drop: the bound script with %D as a Tcl list.
        command = root.bind("<<Drop>>").split()[0]
        result = root.tk.call(command, root.tk.call("list", str(video), str(photos), str(notes)))
        assert result == "copy"
        assert app.view == "work"
        assert app.pending_clips == (str(video), str(photos))
        assert app.source.get() == "1 video + 1 folder selected"
        assert warnings and "notes.txt" in warnings[0]
    finally:
        root.destroy()


def test_drop_on_the_sources_window_adds_to_the_open_project(
    tmp_path: Path, video: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scripts = Path(__file__).resolve().parents[2] / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    desktop = importlib.import_module("desktop")
    project = tmp_path / "Garden"
    desktop.import_collection([video], project, recursive=False, executable=None)
    photos = tmp_path / "shed"
    photos.mkdir()
    asked: list[str] = []

    def decline(title: str, text: str, **_: object) -> bool:
        asked.append(text)
        return False

    monkeypatch.setattr(desktop.messagebox, "askyesno", decline)
    root = new_root()
    root.withdraw()
    try:
        app = desktop.CaseWorkspace(root, upstream=str(tmp_path))
        app.open_project(project)
        pump(root, lambda: not app.busy)
        added: list[tuple[Path, ...]] = []
        monkeypatch.setattr(app, "change_sources", lambda add=(), **_: added.append(add))
        # On the main window an open project is only changed after confirmation.
        app.on_drop([photos])
        assert asked and "Garden" in asked[0] and added == []
        app.sources_button.invoke()
        pump(root, lambda: not app.busy and app.sources_window is not None)
        window = app.sources_window
        command = window.bind("<<Drop>>").split()[0]
        window.tk.call(command, window.tk.call("list", str(photos)))
        assert added == [(photos,)]
    finally:
        root.destroy()
