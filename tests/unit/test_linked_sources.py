"""Linked source projects preserve originals and isolate reconstructors from Finder sidecars."""

import importlib
import json
import os
import shutil
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from splatvr_studio import lingbot
from splatvr_studio.reconstruction import project_sources
from splatvr_studio.sources import import_collection, revise_sources, source_inventory
from tests.unit.test_sources import png

REPO = Path(__file__).resolve().parents[2]
APPLEDOUBLE = b"\x00\x05\x16\x07\x00\x02\x00\x00" + bytes(18)


def _reconstruct(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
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
    assert str(source_inventory(project)[0]["detail"]).startswith("2 photos")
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


def test_mac_external_project_moves_only_future_scratch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:

    from splatvr_studio import checkpoints

    project = tmp_path / "external"
    project.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    old_work = project / "cache" / "work" / "old-run"
    old_work.mkdir(parents=True)
    (old_work / "resume-marker").write_bytes(b"past work")
    metadata = project / "checkpoints"
    metadata.mkdir()
    (metadata / "work-root.json").write_text(
        json.dumps({"schemaVersion": 1, "path": str(old_work.parent)}), encoding="utf-8"
    )
    manifest = metadata / "manifest.json"
    manifest.write_text(
        json.dumps({"schemaVersion": 1, "attempts": [{"workRoot": str(old_work)}]}),
        encoding="utf-8",
    )
    before = manifest.read_bytes()
    default_stat = Path.stat

    def fake_stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result | SimpleNamespace:
        real = default_stat(path, follow_symlinks=follow_symlinks)
        return SimpleNamespace(st_mode=real.st_mode, st_dev=-1) if path == project else real

    monkeypatch.setattr(checkpoints, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(Path, "stat", fake_stat)
    work = checkpoints.durable_work_root(project)
    assert work.is_relative_to(home / "Library" / "Application Support" / "SplatVR" / "work")
    assert work.is_dir()
    assert checkpoints.durable_work_root(project) == work
    assert manifest.read_bytes() == before
    assert (old_work / "resume-marker").read_bytes() == b"past work"


def test_external_work_root_setup_does_not_replace_record_on_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from splatvr_studio import checkpoints

    project = tmp_path / "project"
    metadata = project / "checkpoints"
    metadata.mkdir(parents=True)
    old = metadata / "work-root.json"
    old.write_text('{"schemaVersion": 1, "path": "retained"}', encoding="utf-8")
    before = old.read_bytes()
    blocked = tmp_path / "blocked"
    blocked.write_bytes(b"existing file")
    monkeypatch.setattr(checkpoints, "_mac_internal_work_root", lambda project: blocked / "work")
    with pytest.raises(OSError):
        checkpoints.durable_work_root(project)
    assert old.read_bytes() == before
    assert blocked.read_bytes() == b"existing file"


def test_stop_during_staging_does_not_publish_partial(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from splatvr_studio.native_process import NativeStopped, RunControl
    from splatvr_studio.sources import sha256

    reconstruct = _reconstruct(monkeypatch)
    original = tmp_path / "big.mp4"
    original.write_bytes(b"abc" * (1024 * 1024))
    checksum = sha256(original)
    target = tmp_path / "snapshot.mp4"
    target.write_bytes(b"previous")
    control = RunControl()
    calls = 0

    def stop_after_read() -> None:
        nonlocal calls
        calls += 1
        # The previous snapshot consumes two checks; the first block is then copied.
        if calls == 5:
            control.request_stop()
        control.check_preparation()

    with pytest.raises(NativeStopped, match="stopped"):
        reconstruct._stage_file(
            original,
            target,
            checksum,
            check=stop_after_read,
            allow_hardlink=False,
        )
    assert sha256(original) == checksum
    assert target.read_bytes() == b"previous"
    assert not (tmp_path / ".snapshot.mp4.partial").exists()
