from pathlib import Path

import pytest

from splatvr_studio.clip_alignment import alignment_report, clip_index


def test_reports_connected_clips_and_excludes_missing_clip(tmp_path: Path) -> None:
    frames = tmp_path / "frames"
    frames.mkdir()
    names = [f"b{'a' * 32}_s{index:04d}_0001.jpg" for index in range(3)]
    for name in names:
        (frames / name).touch()
    (frames / "metadata.json").touch()
    (tmp_path / "images.txt").write_text(
        "# Image list\n"
        + "".join(f"{i} 1 0 0 0 0 0 0 1 {name}\n\n" for i, name in enumerate(names[:2], 1)),
        encoding="utf-8",
    )
    points = tmp_path / "points3D.txt"
    points.write_text("# Tracks\n1 0 0 0 255 128 0 0.1 1 0 2 0\n", encoding="utf-8")
    clips = ["first.mp4", "second.mov", "excluded.mp4"]
    rows = alignment_report(tmp_path, frames, clips)
    assert [row["clip"] for row in rows] == clips
    assert [row["status"] for row in rows] == ["registered", "registered", "unaligned"]
    assert [row["candidateViews"] for row in rows] == [1, 1, 1]
    assert [row["registeredViews"] for row in rows] == [1, 1, 0]
    assert [row["crossClipTracks"] for row in rows] == [1, 1, 0]
    points.write_text("1 0 0 0 255 128 0 0.1 1 0\n", encoding="utf-8")
    with pytest.raises(ValueError, match="connected model"):
        alignment_report(tmp_path, frames, clips)
    assert clip_index(f"folder/{names[0]}", 1) == 0
    with pytest.raises(ValueError, match="source clip"):
        clip_index(names[2], 2)
