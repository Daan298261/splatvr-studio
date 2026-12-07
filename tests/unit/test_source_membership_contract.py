"""Folder membership and revision behavior using real local media and manifests."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from splatvr_studio import sources

from .test_sources import png


def test_overlapping_membership_preserves_natural_order_and_drops_stray_cover(
    tmp_path: Path, video: Path
) -> None:
    mixed = tmp_path / "inbox"
    nested = mixed / "scene"
    nested.mkdir(parents=True)
    clip2 = Path(shutil.copyfile(video, mixed / "clip2.mp4"))
    clip10 = Path(shutil.copyfile(video, nested / "clip10.mp4"))
    png(nested / "cover.png")
    (nested / "notes.txt").write_text("notes are not media", encoding="utf-8")
    (mixed / "Thumbs.db").write_bytes(b"windows metadata")
    png(mixed / ".hidden" / "cover.png", seed=1)
    first, second = png(tmp_path / "stem2.png", seed=2), png(tmp_path / "stem10.png", seed=3)

    assert sources.folder_videos(mixed, recursive=False) == [clip2]
    assert sources.folder_videos(mixed, recursive=True) == [clip2, clip10]
    assert sources.folder_images(mixed, recursive=True) == [nested / "cover.png"]
    assert sources.plan_sets([first, mixed, clip2, second, first, nested], recursive=True) == [
        ("images", "photos", [first, second]),
        ("video", clip2.name, [clip2]),
        ("video", clip10.name, [clip10]),
        ("images", "scene", [nested / "cover.png"]),
    ]


def test_copy_of_video_is_skipped_when_importing_a_mixed_project(
    tmp_path: Path, video: Path
) -> None:
    duplicated = Path(shutil.copyfile(video, tmp_path / "duplicate.mp4"))
    originals = [png(tmp_path / label, seed=seed) for seed, label in enumerate(("a.png", "b.png"))]
    project = tmp_path / "case"
    path = sources.import_collection([video, duplicated, *originals], project)
    manifest = json.loads(path.read_text(encoding="utf-8"))
    assert [row["type"] for row in manifest["sources"]] == ["video", "images"]
    assert manifest["skippedDuplicates"] == [{"name": duplicated.name, "duplicateOf": video.name}]
    assert [row["kind"] for row in sources.source_inventory(project)] == ["Video", "Photos"]
    assert [p.name for p in (project / "source" / "0002").iterdir()] == ["photos"]
    assert duplicated.read_bytes() == video.read_bytes()


def test_source_limits_fail_without_creating_a_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sources, "MAX_IMAGES", 2)
    items = [png(tmp_path / f"{i}.png", seed=i) for i in range(3)]
    folder = tmp_path / "project"
    with pytest.raises(ValueError, match="at most 2 photos"):
        sources.import_collection(items, folder)
    assert not folder.exists()
    with pytest.raises(ValueError, match="only once"):
        sources.import_collection([items[0], items[0]], folder)
    with pytest.raises(ValueError, match="at least one video"):
        sources.import_collection([], folder)
    with pytest.raises(FileNotFoundError, match="parent directory"):
        sources.import_collection(items[:2], tmp_path / "missing" / "project")
    assert not (tmp_path / "missing").exists()


def test_existing_project_has_priority_and_keeps_its_original_bytes(tmp_path: Path) -> None:
    items = [png(tmp_path / f"{i}.png", seed=i) for i in range(2)]
    project = tmp_path / "project"
    manifest = sources.import_collection(items, project)
    original = manifest.read_bytes()
    with pytest.raises(FileExistsError, match="Already exists"):
        sources.import_collection(items, project)
    assert manifest.read_bytes() == original
    assert len(sources.source_inventory(project)) == 1


def test_folder_name_collision_keeps_unique_labels_and_folder_membership(tmp_path: Path) -> None:
    first = tmp_path / "first" / "images"
    second = tmp_path / "second" / "images"
    for index, folder in enumerate((first, second)):
        png(folder / "same.png", seed=index + 10)
        png(folder / "other.png", seed=index + 20)
    project = tmp_path / "project"
    manifest = json.loads(sources.import_collection([first, second], project).read_text("utf-8"))
    assert [entry["label"] for entry in manifest["sources"]] == ["images", "images-2"]
    assert [row["name"] for row in sources.source_inventory(project)] == ["images", "images-2"]
    assert manifest["skippedDuplicates"] == []
