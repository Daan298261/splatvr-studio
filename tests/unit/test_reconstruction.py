import hashlib
import json
from pathlib import Path

import pytest

from splatvr_studio.media import VideoMetadata
from splatvr_studio.reconstruction import (
    clips_support_erp,
    project_source,
    read_native_result,
    validate_clip_projection,
    validate_erp_video,
)


@pytest.mark.parametrize(
    ("name", "width", "rotation", "valid"),
    [
        ("stitched.mp4", 3840, 0, True),
        ("inverted.MP4", 3840, 180, True),
        ("portrait.mp4", 3840, -90, False),
        ("phone.mp4", 1920, 0, False),
        ("container.mov", 3840, 0, False),
    ],
)
def test_erp_requires_explicit_usable_layout(
    name: str, width: int, rotation: int, valid: bool
) -> None:
    metadata = VideoMetadata(width, 1920, "h264", 8.0, "50/1", rotation, "test")
    if valid:
        validate_erp_video(Path(name), metadata)
    else:
        with pytest.raises(ValueError, match="stitched"):
            validate_erp_video(Path(name), metadata)


def test_source_is_local_and_matches_manifest(tmp_path: Path) -> None:
    source = tmp_path / "source" / "clip.mp4"
    source.parent.mkdir()
    source.write_bytes(b"source")
    manifest = tmp_path / "project.json"
    source_entry = {
        "type": "video",
        "relativePath": "source/clip.mp4",
        "sha256": hashlib.sha256(b"source").hexdigest(),
    }
    entry = {"schemaVersion": 1, "source": source_entry}
    manifest.write_text(json.dumps(entry), encoding="utf-8")
    assert project_source(tmp_path) == (source, source_entry["sha256"])
    source.write_bytes(b"edited")
    with pytest.raises(ValueError, match="checksum"):
        project_source(tmp_path)
    source_entry["relativePath"] = "source/../../outside.mp4"
    manifest.write_text(json.dumps(entry), encoding="utf-8")
    with pytest.raises(ValueError, match="relative"):
        project_source(tmp_path)


def test_reads_native_summary_and_checks_scope(tmp_path: Path) -> None:
    run = tmp_path / "run"
    run.mkdir()
    log = tmp_path / "native.log"
    report = {
        "projectPath": str(run),
        "inputImages": 430,
        "registeredImages": 61,
        "splatCount": 129577,
        "points3d": 3388,
        "durationMs": 183064,
        "warning": None,
    }
    log.write_text("66% Training\n" + json.dumps(report, indent=2) + "\n", encoding="utf-8")
    result = read_native_result(log, tmp_path)
    assert result.run == run
    assert result.registered_images == 61
    assert result.limited_coverage
    assert result.registered_ratio == 61 / 430
    report["projectPath"] = str(tmp_path.parent)
    log.write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ValueError, match="job"):
        read_native_result(log, tmp_path)
    report["projectPath"] = str(run)
    report["registeredImages"] = 431
    log.write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ValueError, match="registered"):
        read_native_result(log, tmp_path)
    log.write_text("No successful result", encoding="utf-8")
    with pytest.raises(ValueError, match="summary"):
        read_native_result(log, tmp_path)


@pytest.mark.parametrize(
    ("manifest", "message"),
    [
        ([], "version 1"),
        ({"schemaVersion": 4}, "version 1"),
        ({"schemaVersion": 2}, "2 to 128 sources"),
        ({"schemaVersion": 1, "source": {"type": "images"}}, "local video"),
        ({"schemaVersion": 1, "source": {"type": "video"}}, "relative source path"),
        (
            {"schemaVersion": 1, "source": {"type": "video", "relativePath": "source/a.mp4"}},
            "missing",
        ),
    ],
)
def test_rejects_projects_before_launch(tmp_path: Path, manifest: object, message: str) -> None:
    (tmp_path / "project.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises((ValueError, TypeError), match=message):
        project_source(tmp_path)


def test_rejects_relative_and_malformed_native_results(tmp_path: Path) -> None:
    log = tmp_path / "native.log"
    for report, message in [
        ({}, "invalid reconstruction summary"),
        ({"projectPath": "a relative project"}, "relative job path"),
        ({"projectPath": str(tmp_path / "missing")}, "outside"),
    ]:
        log.write_text(json.dumps(report), encoding="utf-8")
        with pytest.raises((TypeError, ValueError), match=message):
            read_native_result(log, tmp_path)
    run = tmp_path / "native"
    run.mkdir()
    log.write_text(json.dumps({"projectPath": str(run), "inputImages": True}), encoding="utf-8")
    with pytest.raises(ValueError, match="invalid reconstruction counts"):
        read_native_result(log, tmp_path)


def test_multi_clip_projects_allow_360_only_for_all_panorama_clips() -> None:
    """P1 multi-clip 360°: every clip must be a stitched 2:1 MP4."""
    erp = {"width": 3840, "height": 1920, "rotationDegrees": 0}
    phone = {"width": 1920, "height": 1080, "rotationDegrees": 90}
    a, b = Path("a.mp4"), Path("b.mp4")
    assert clips_support_erp([a, b], [erp, erp])
    assert not clips_support_erp([a, b], [erp, phone])
    assert not clips_support_erp([a, Path("b.mov")], [erp, erp])
    assert not clips_support_erp([a], [erp])  # Single clips use supports_erp.
    assert not clips_support_erp([a, b], [erp])  # Missing capture metadata.


def test_sources_support_erp_handles_schema3_videos_and_2to1_photo_sets(tmp_path: Path) -> None:
    from splatvr_studio.reconstruction import sources_support_erp

    erp_vid = {"width": 3840, "height": 1920, "rotationDegrees": 0}
    erp_photos = {"imageCount": 4, "resolutions": ["3840x1920"]}
    persp_photos = {"imageCount": 4, "resolutions": ["1920x1080"]}
    photos_dir = tmp_path / "pano-photos"
    photos_dir.mkdir()
    a, b = tmp_path / "a.mp4", tmp_path / "b.mp4"
    assert sources_support_erp([a, b], [erp_vid, erp_vid])
    assert sources_support_erp([a, photos_dir], [erp_vid, erp_photos])
    assert not sources_support_erp([a, photos_dir], [erp_vid, persp_photos])
    assert not sources_support_erp([], [])
    validate_clip_projection(2, "perspective")
    validate_clip_projection(2, "equirectangular")
    validate_clip_projection(1, "auto")
    with pytest.raises(ValueError, match="Multi-clip projects use Perspective, or 360"):
        validate_clip_projection(2, "auto")


def test_file_sha256_caches_and_invalidates_on_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hashlib

    from splatvr_studio.reconstruction import clear_sha256_cache, file_sha256

    clear_sha256_cache()
    target = tmp_path / "sample.bin"
    target.write_bytes(b"first-payload")
    calls = 0
    real_digest = hashlib.file_digest

    def counted_digest(*args: object, **kwargs: object) -> object:
        nonlocal calls
        calls += 1
        return real_digest(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(hashlib, "file_digest", counted_digest)
    first = file_sha256(target)
    second = file_sha256(target)
    assert first == second and calls == 1

    target.write_bytes(b"changed-payload-longer")
    third = file_sha256(target)
    assert third != first and calls == 2
