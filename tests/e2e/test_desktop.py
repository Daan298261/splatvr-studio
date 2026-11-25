import importlib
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
        app = desktop.CaseWorkspace(root, upstream="")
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
        assert app.run_button.instate(["!disabled"])

        app.source.set(str(video))
        assert app.run_button.instate(["disabled"])
        app.run()
        assert not app.busy
        assert not (project / "runs").exists()

        app.source.set(str(project / "source" / video.name))
        app.destination.set(str(tmp_path / "Other case"))
        assert app.run_button.instate(["disabled"])
        app.destination.set(str(project))
        assert app.run_button.instate(["!disabled"])
    finally:
        root.destroy()
