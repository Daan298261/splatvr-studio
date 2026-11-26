"""Photo, image-folder and mixed source import (schema 3 projects)."""

from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path

import pytest

from splatvr_studio.reconstruction import project_sources
from splatvr_studio.sources import image_size, import_collection, import_sources


def png(path: Path, width: int = 8, height: int = 4, seed: int = 0) -> Path:
    raw = b"".join(
        b"\0" + bytes([(seed + x + y) % 256 for x in range(width * 3)]) for y in range(height)
    )

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )
    return path


def jpeg_header(path: Path, width: int, height: int) -> Path:
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, height, width, 1) + b"\x01\x11\x00"
    path.write_bytes(b"\xff\xd8" + b"\xff\xe0" + struct.pack(">H", 4) + b"JF" + sof + b"\xff\xd9")
    return path


def test_reads_png_and_jpeg_dimensions(tmp_path: Path) -> None:
    assert image_size(png(tmp_path / "a.png", 12, 6)) == (12, 6)
    assert image_size(jpeg_header(tmp_path / "b.jpg", 3840, 1920)) == (3840, 1920)
    (tmp_path / "c.jpg").write_bytes(b"not an image")
    with pytest.raises(ValueError, match="Not a readable"):
        image_size(tmp_path / "c.jpg")


def test_photos_and_folder_become_verified_image_sets(tmp_path: Path) -> None:
    folder = tmp_path / "Hallway"
    for index in range(3):
        png(folder / f"f{index}.png", seed=index)
    png(folder / "sub" / "deep.png", seed=40)
    loose = [png(tmp_path / "loose" / f"IMG_{index}.png", seed=10 + index) for index in range(2)]
    original = loose[0].read_bytes()
    created = import_sources([folder, *loose], tmp_path / "project")
    manifest = json.loads(created.read_text("utf-8"))
    assert manifest["schemaVersion"] == 3
    assert [row["label"] for row in manifest["sources"]] == ["Hallway", "photos"]
    assert [len(row["images"]) for row in manifest["sources"]] == [3, 2]  # not recursive
    assert loose[0].read_bytes() == original  # originals untouched
    sources = project_sources(tmp_path / "project")
    assert all(path.is_dir() for path, _ in sources)
    assert len(sources) == 2


def test_recursive_folder_and_content_duplicates_are_reported(tmp_path: Path) -> None:
    folder = tmp_path / "Room"
    png(folder / "a.png", seed=1)
    png(folder / "b.png", seed=2)
    png(folder / "sub" / "a.png", seed=3)  # same name, other bytes
    (folder / "copy.png").write_bytes((folder / "a.png").read_bytes())  # same bytes
    created = import_sources([folder], tmp_path / "project", recursive=True)
    manifest = json.loads(created.read_text("utf-8"))
    names = [row["name"] for row in manifest["sources"][0]["images"]]
    assert len(names) == 3
    assert len({name.lower() for name in names}) == 3
    assert manifest["skippedDuplicates"] == [{"name": "copy.png", "duplicateOf": "Room/a.png"}]


def test_changed_photo_is_detected_before_reconstruction(tmp_path: Path) -> None:
    folder = tmp_path / "Set"
    png(folder / "a.png", seed=1)
    png(folder / "b.png", seed=2)
    import_sources([folder], tmp_path / "project")
    png(tmp_path / "project" / "source" / "0001" / "Set" / "a.png", seed=99)
    with pytest.raises(ValueError, match="checksum differs"):
        project_sources(tmp_path / "project")


@pytest.mark.parametrize(
    ("make", "message"),
    [
        (lambda d: [png(d / "one" / "a.png")], "needs 2"),
        (lambda d: [d / "missing.png"], "Unsupported or missing"),
        (
            lambda d: [png(d / "x.png"), (d / "bad.jpg").write_bytes(b"x") and d / "bad.jpg"],
            "Not a readable",
        ),
    ],
)
def test_rejects_invalid_selections_without_creating_a_project(
    tmp_path: Path, make: object, message: str
) -> None:
    paths = make(tmp_path)  # type: ignore[operator]
    with pytest.raises(ValueError, match=message):
        import_sources([Path(p) for p in paths], tmp_path / "project")
    assert not (tmp_path / "project").exists()


def test_unicode_and_long_names(tmp_path: Path) -> None:
    folder = tmp_path / "Zaal één \u2013 北"
    png(folder / ("ä" * 60 + ".png"), seed=1)
    png(folder / "b.png", seed=2)
    created = import_sources([folder], tmp_path / "projéct")
    assert project_sources(created.parent)


def test_video_only_selection_keeps_the_preview18_format(tmp_path: Path) -> None:
    calls: list[list[Path]] = []

    def fake(files: list[Path], project: Path, *, executable: str | None = None) -> Path:
        calls.append(files)
        return project / "project.json"

    import splatvr_studio.projects as projects

    original = projects.import_videos
    projects.import_videos = fake  # type: ignore[assignment]
    try:
        clip = tmp_path / "a.mp4"
        clip.write_bytes(b"")
        import_collection([clip], tmp_path / "p")
    finally:
        projects.import_videos = original
    assert calls == [[clip]]


def test_mixed_resolutions_are_split_into_engine_compatible_sets(tmp_path: Path) -> None:
    """Regression: the engine rejects one image set with two resolutions (proj-mixed run)."""
    folder = tmp_path / "Mixed"
    for index in range(3):
        png(folder / f"big{index}.png", 16, 8, seed=index)
    png(folder / "small0.png", 8, 4, seed=10)
    png(folder / "small1.png", 8, 4, seed=11)
    png(folder / "odd.png", 6, 6, seed=12)
    created = import_sources([folder], tmp_path / "project")
    manifest = json.loads(created.read_text("utf-8"))
    assert [(row["label"], len(row["images"])) for row in manifest["sources"]] == [
        ("Mixed-16x8", 3),
        ("Mixed-8x4", 2),
    ]
    assert manifest["skippedImages"] == [
        {"name": "odd.png", "reason": "only photo at 6x6 in Mixed"}
    ]
    assert len(project_sources(tmp_path / "project")) == 2


def test_desktop_summary_mentions_photos_left_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A photo dropped by the resolution split must be visible to the operator."""
    import importlib

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    desktop = importlib.import_module("desktop")
    folder = tmp_path / "Set"
    png(folder / "a.png", 16, 8, seed=1)
    png(folder / "b.png", 16, 8, seed=2)
    png(folder / "odd.png", 6, 6, seed=3)
    import_sources([folder], tmp_path / "project")
    _, _, detail, _, sets = desktop.CaseWorkspace.read_project(tmp_path / "project")
    assert sets == 1
    assert "2 photos in 1 set(s)" in detail
    assert "1 photo(s) left out" in detail
