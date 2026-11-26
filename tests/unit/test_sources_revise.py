"""Incremental source changes on an existing project."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from splatvr_studio.reconstruction import project_sources
from splatvr_studio.sources import import_collection, revise_sources, source_inventory

from .test_sources import png


def folder(root: Path, name: str, count: int, seed: int, size: tuple[int, int] = (8, 4)) -> Path:
    path = root / name
    path.mkdir()
    for index in range(count):
        png(path / f"{name}-{index}.png", *size, seed=seed + index)
    return path


def test_add_then_remove_sources_keeps_previous_and_project_state(
    tmp_path: Path, video: Path
) -> None:
    originals = tmp_path / "originals"
    originals.mkdir()
    garden = folder(originals, "garden", 3, 0)
    shed = folder(originals, "shed", 2, 10, (6, 6))
    project = tmp_path / "Case"
    import_collection([garden], project)
    (project / "runs").mkdir()
    (project / "runs" / "keep.txt").write_text("run history", encoding="utf-8")
    before = (project / "project.json").read_text("utf-8")

    revise_sources(project, add=[shed, video])
    rows = source_inventory(project)
    assert [(row["kind"], row["name"]) for row in rows] == [
        ("Photos", "garden"),
        ("Photos", "shed"),
        ("Video", video.name),
    ]
    assert rows[0]["detail"] == "3 photos \u00b7 8x4"
    assert len(project_sources(project)) == 3  # Everything re-verifies.
    manifest = json.loads((project / "project.json").read_text("utf-8"))
    event = manifest["history"][-1]
    assert manifest["history"][0]["event"] == "source-imported"
    assert event["event"] == "sources-revised" and event["added"] == ["shed", video.name]
    previous = project / event["previous"]
    assert (previous / "project.json").read_text("utf-8") == before
    assert (previous / "source").is_dir()
    assert (project / "runs" / "keep.txt").read_text("utf-8") == "run history"
    assert not list(project.glob(".revise-*"))
    assert sorted(p.name for p in garden.iterdir()) == [f"garden-{i}.png" for i in range(3)]

    revise_sources(project, remove={1, 3})
    assert [row["name"] for row in source_inventory(project)] == ["shed"]
    assert len(list((project / "previous-sources").iterdir())) == 2


def test_invalid_revisions_change_nothing(tmp_path: Path) -> None:
    originals = tmp_path / "originals"
    originals.mkdir()
    garden = folder(originals, "garden", 3, 0)
    project = tmp_path / "Case"
    import_collection([garden], project)
    before = (project / "project.json").read_text("utf-8")
    with pytest.raises(ValueError, match="No source number 2"):
        revise_sources(project, remove={2})
    with pytest.raises(ValueError, match="at least one source"):
        revise_sources(project, remove={1})
    with pytest.raises(ValueError, match="add or remove"):
        revise_sources(project)
    with pytest.raises(ValueError, match="outside the project folder"):
        revise_sources(project, add=[project / "source"])
    lonely = folder(originals, "lonely", 1, 50)
    with pytest.raises(ValueError, match="needs 2"):
        revise_sources(project, add=[lonely])  # The import itself refuses; nothing swapped.
    assert (project / "project.json").read_text("utf-8") == before
    assert not (project / "previous-sources").exists()
    assert not list(project.glob(".revise-*"))
