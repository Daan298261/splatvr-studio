"""Linked source projects preserve originals and isolate reconstructors from Finder sidecars."""

import importlib
import json
import os
import shutil
from pathlib import Path

import pytest

from splatvr_studio import lingbot
from splatvr_studio.reconstruction import project_sources
from splatvr_studio.sources import import_collection, revise_sources, source_inventory
from tests.unit.test_sources import png

REPO = Path(__file__).resolve().parents[2]
APPLEDOUBLE = b"\x00\x05\x16\x07\x00\x02\x00\x00" + bytes(18)


def _reconstruct(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.syspath_prepend(str(REPO / "scripts"))
    return importlib.import_module("reconstruct")


def test_linked_video_stores_relative_reference_and_independent_snapshot(
    tmp_path: Path, video: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "linked"
    manifest = json.loads(import_collection([video], project, copy_sources=False).read_text())
    row = manifest["sources"][0]
    assert manifest["schemaVersion"] == 4
    assert row["referencePath"] == f"../{video.name}"
    assert row["storage"] == "reference"
    assert not list((project / "source").iterdir())
    originals = project_sources(project)
    assert originals == [(video, row["sha256"])]
    tool = shutil.which("ffprobe")
    assert tool is not None
    reconstruct = _reconstruct(monkeypatch)
    paths, _, _ = reconstruct.stage_sources_with_specs(
        originals, tmp_path / "run", Path(tool), "perspective", project=project
    )
    staged = Path(paths[0])
    assert not os.path.samefile(staged, video)
    assert staged.read_bytes() == video.read_bytes()
    staged.write_bytes(b"engine scratch mutation")
    assert project_sources(project) == originals


def test_linked_video_rechecks_sha_even_if_size_and_mtime_preserved(
    tmp_path: Path, video: Path
) -> None:
    project = tmp_path / "linked"
    import_collection([video], project, copy_sources=False)
    assert project_sources(project)[0][0] == video
    stat = video.stat()
    with video.open("r+b") as output:
        first = output.read(1)
        output.seek(0)
        output.write(bytes([first[0] ^ 1]))
    os.utime(video, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    with pytest.raises(ValueError, match="checksum differs"):
        project_sources(project)
    video.unlink()
    with pytest.raises(ValueError, match="Linked original is missing"):
        project_sources(project)


@pytest.mark.parametrize("copy_sources", [True, False])
def test_appledouble_ignored_in_import_inventory_and_erp_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, copy_sources: bool
) -> None:
    folder = tmp_path / "pictures"
    first = png(folder / "first.png", 32, 16, seed=2)
    second = png(folder / "nested" / "second.png", 32, 16, seed=3)
    input_sidecar = folder / "._first.png"
    input_sidecar.write_bytes(APPLEDOUBLE)
    project = tmp_path / "project"
    import_collection([folder], project, recursive=True, copy_sources=copy_sources)
    source, _ = project_sources(project)[0]
    # Finder deposits metadata beside existing imported media on external filesystems.
    sidecar = source / "._._first.png"
    sidecar.write_bytes(APPLEDOUBLE)
    reconstruction = _reconstruct(monkeypatch)
    work = tmp_path / "work"
    staged = work / "sources" / f"0001-{source.name}"
    staged.mkdir(parents=True)
    (staged / "._.first.png").write_bytes(APPLEDOUBLE)
    paths, _, count = reconstruction.stage_sources_with_specs(
        project_sources(project), work, Path("ffprobe"), "equirectangular", project=project
    )
    assert paths == [str(staged)]
    assert count == 2
    assert sorted(p.name for p in staged.iterdir()) == ["first.png", "second.png"]
    assert source_inventory(project)[0]["detail"].startswith("2 photos")
    assert input_sidecar.read_bytes() == sidecar.read_bytes() == APPLEDOUBLE
    if not copy_sources:
        assert not os.path.samefile(first, staged / "first.png")
        assert not os.path.samefile(second, staged / "second.png")
        assert not list(source.glob("*.png")) or all(
            path.name.startswith("._") for path in source.glob("*.png")
        )
    frames = tmp_path / "lingbot-frames"
    assert lingbot.stage_frames(source, frames, 2.0, Path("ffmpeg"), lambda _: None) == [
        "000001.png",
        "000002.png",
    ]


def test_revise_keeps_storage_modes_and_never_touches_linked_originals(
    tmp_path: Path, video: Path
) -> None:
    project = tmp_path / "mixed"
    import_collection([video], project, copy_sources=False)
    a = png(tmp_path / "photos" / "a.png", seed=1)
    b = png(tmp_path / "photos" / "b.png", seed=2)
    revise_sources(project, add=[a.parent], copy_sources=True)
    assert [row["storage"] for row in source_inventory(project)] == ["Linked", "Copied"]
    revise_sources(project, remove={2})
    assert project_sources(project)[0][0] == video
    assert a.is_file() and b.is_file() and video.is_file()


def test_linked_reference_rejects_absolute_unc_and_replaced_symlink(
    tmp_path: Path, video: Path
) -> None:
    project = tmp_path / "linked"
    manifest_path = import_collection([video], project, copy_sources=False)
    manifest = json.loads(manifest_path.read_text())
    row = manifest["sources"][0]
    expected = row["referencePath"]
    for path in (str(video), "//server/share/clip.mp4", "../else/../" + video.name):
        row["referencePath"] = path
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with pytest.raises(ValueError, match="Invalid relative linked source"):
            project_sources(project)
    row["referencePath"] = expected
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    replacement = video.with_name("replacement.mp4")
    video.rename(replacement)
    try:
        video.symlink_to(replacement)
    except OSError:
        pytest.skip("File symlinks are not permitted on this host")
    with pytest.raises(ValueError, match="regular file on a local drive"):
        project_sources(project)
