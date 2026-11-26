import importlib
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows Tk desktop workspace")


def test_desktop_import_and_prevent_using_the_wrong_source(
    tmp_path: Path, video: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scripts = Path(__file__).resolve().parents[2] / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    desktop = importlib.import_module("desktop")
    root = desktop.tk.Tk()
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
