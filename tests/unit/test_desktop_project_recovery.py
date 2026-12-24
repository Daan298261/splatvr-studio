"""Existing-project navigation and checkpoint recovery after an engine error."""

import importlib
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch


def _desktop() -> ModuleType:
    import sys

    scripts = str(Path(__file__).resolve().parents[2] / "scripts")
    with patch.object(sys, "path", [scripts, *sys.path]):
        return importlib.import_module("desktop")


def test_browse_and_select_current_project_preserve_state(tmp_path: Path) -> None:
    desktop = _desktop()
    project = tmp_path / "existing"
    table = Mock()
    table.selection.return_value = ("1",)
    app = SimpleNamespace(
        busy=False,
        project=project,
        recent_rows=[(tmp_path / "other", None), (project, None)],
        recent_table=table,
        refresh_start=Mock(),
        work_view=Mock(),
        start_view=Mock(),
        show_work=Mock(),
        open_project=Mock(),
        new_project=Mock(),
    )
    desktop.CaseWorkspace.show_start(app)
    assert app.view == "start" and app.project == project
    table.selection_set.assert_called_once_with("1")
    desktop.CaseWorkspace.open_selected(app)
    app.show_work.assert_called_once()
    app.open_project.assert_not_called()
    app.new_project.assert_not_called()


def test_folder_picker_only_opens_existing_projects(tmp_path: Path) -> None:
    desktop = _desktop()
    app = SimpleNamespace(busy=False, project=tmp_path / "old", root=Mock(), open_project=Mock())
    with patch.object(
        desktop.filedialog, "askdirectory", side_effect=["", str(tmp_path / "other")]
    ) as pick:
        desktop.CaseWorkspace.choose_project(app)
        app.open_project.assert_not_called()
        desktop.CaseWorkspace.choose_project(app)
    assert pick.call_args.kwargs["mustexist"] is True
    assert pick.call_args.kwargs["initialdir"] == str(tmp_path)
    app.open_project.assert_called_once_with(tmp_path / "other")


def test_failed_engine_run_rechecks_checkpoint() -> None:
    desktop = _desktop()
    app = SimpleNamespace(
        show_working=Mock(),
        sync_activity_strip=Mock(),
        refresh_resumable=Mock(),
        closing=False,
        stage=Mock(),
        activity=Mock(),
        detail=Mock(),
        update_project_bar=Mock(),
        resumable=True,
        check_continue=Mock(),
        run_button=Mock(),
    )
    desktop.CaseWorkspace.finish(app, "error", "engine failed")
    app.check_continue.assert_called_once()
    app.run_button.configure.assert_not_called()


def test_project_list_prefers_current_failed_run(tmp_path: Path) -> None:
    desktop = _desktop()
    other, active = tmp_path / "other", tmp_path / "active"
    failed = SimpleNamespace(
        unfinished=True, describe=lambda: "Failed", settings_text=lambda: "High"
    )
    app = SimpleNamespace(
        project=active,
        recent_table=Mock(),
        recent_empty=Mock(),
        start_banner=Mock(),
        continue_card=Mock(),
        projects_card=Mock(),
    )
    app.recent_table.get_children.return_value = ()
    with (
        patch.object(desktop, "recent", return_value=[other, active]),
        patch.object(desktop, "last_run", return_value=failed),
    ):
        desktop.CaseWorkspace.refresh_start(app)
    assert app.last_unfinished == active
    assert app.start_banner.set.call_args.args[0].startswith("active: Failed")
