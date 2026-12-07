import hashlib
import json
import os
import struct
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from splatvr_studio import lingbot, lingbot_v2
from splatvr_studio.native_process import NativeHung, SupervisionReport

REPO = Path(__file__).resolve().parents[2]


def image(path: Path) -> None:
    Image.new("RGB", (18, 18), (13, 57, 91)).save(path)


def test_v2_status_rejects_partial_installs_and_accepts_complete_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SPLATVR_LINGBOT_V2_HOME", str(tmp_path))
    inst = lingbot_v2.installation()
    inst.marker.write_text(
        json.dumps(
            {
                "schemaVersion": lingbot_v2.MARKER_SCHEMA,
                "sourceCommit": lingbot_v2.SOURCE_COMMIT,
                "checkpointSha256": lingbot_v2.WEIGHTS_SHA256,
                "configSha256": lingbot_v2.CONFIG_SHA256,
                "attention": lingbot_v2.ATTENTION_NAME,
                "checkpointBytes": 3,
            }
        )
    )
    package = inst.source / "lingbot_map2/__init__.py"
    config = inst.source / lingbot_v2.CONFIG_FILE
    for target in (inst.python, package, config):
        assert "installation is incomplete" in lingbot_v2.status()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.touch()
    monkeypatch.setattr(lingbot_v2, "CHECKPOINT_BYTES", 3)
    assert "checkpoint is missing or incomplete" in lingbot_v2.status()
    inst.checkpoint.parent.mkdir(parents=True, exist_ok=True)
    inst.checkpoint.write_bytes(b"xx")
    assert "checkpoint is missing or incomplete" in lingbot_v2.status()
    inst.checkpoint.write_bytes(b"abc")
    assert "missing the checkpoint manifest" in lingbot_v2.status()
    manifest = inst.checkpoint.with_name("SHA256SUMS")
    manifest.write_text("arbitrary")
    assert "manifest is invalid" in lingbot_v2.status()
    manifest.write_text(lingbot_v2.checkpoint_manifest())
    assert lingbot_v2.status() == ""


def test_prepared_multi_clip_cloud_preserves_provenance_and_skips_brush(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_hardlinks(*_: object) -> None:
        raise OSError("cross-volume")

    monkeypatch.setattr(os, "link", no_hardlinks)
    frames = tmp_path / "prepared"
    frames.mkdir()
    names = ["c000_000001.jpg", "c000_000002.jpg", "c001_000001.JPG"]
    for name in names:
        image(frames / name)
    (frames / "notes.txt").write_text("not a frame")
    calls: list[list[str]] = []

    def supervise(command: list[str], **kwargs: Any) -> SupervisionReport:
        assert kwargs["env"]["HF_HUB_OFFLINE"] == "1"
        calls.append(command)
        assert [p.name for p in sorted((kwargs["cwd"] / "frames").iterdir())] == names
        dataset = Path(command[command.index("--dataset") + 1])
        dataset.mkdir()
        (dataset / "points.ply").write_bytes(
            b"ply\nformat binary_little_endian 1.0\nelement vertex 1\n"
            b"property float x\nproperty float y\nproperty float z\n"
            b"property uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n"
            + struct.pack("<3f3B", 1, 2, 3, 10, 20, 30)
        )
        (dataset / "transforms.json").write_text(
            json.dumps(
                {
                    "frames": [
                        {
                            "transform_matrix": [
                                [1, 0, 0, index],
                                [0, 1, 0, -2],
                                [0, 0, 1, 0],
                                [0, 0, 0, 1],
                            ]
                        }
                        for index in range(2)
                    ]
                }
            ),
            encoding="utf-8",
        )
        (dataset.parent / "lingbot.json").write_text('{"cameras":2,"checkpointSha256":"v2-pin"}')
        return SupervisionReport(0, "completed", 0.1, 0.0, 1)

    sources = [(tmp_path / "first.mp4", "a" * 64), (tmp_path / "second.mp4", "b" * 64)]
    path = lingbot.run(
        tmp_path / "project",
        sources,
        {},
        2,
        "fast",
        scripts=REPO / "scripts",
        package=REPO / "src",
        installation=lingbot_v2.installation(tmp_path / "install"),
        status_check=lambda _: "",
        backend_name=lingbot_v2.BACKEND,
        coordinate_world=lingbot_v2.COORDINATES,
        infer_script="lingbot_v2_infer.py",
        prepared_frames=frames,
        outputs="cloud",
        vram_warning_probe=lambda: "test warning",
        supervise=supervise,
    )
    result = json.loads(path.read_text())
    exports = json.loads(path.with_name("exports.json").read_text())
    transforms = json.loads((path.parents[1] / "work/dataset/transforms.json").read_text())
    assert len(calls) == 1 and calls[0][2].endswith("lingbot_v2_infer.py")
    assert result["requestedOutputs"] == "cloud" and "scene" not in exports
    assert result["lingbot"]["checkpointSha256"] == "v2-pin"
    assert result["registrationRatio"] == pytest.approx(2 / 3)
    assert (
        result["clipRanges"]
        == transforms["clipRanges"]
        == [
            {"clipIndex": 0, "start": 0, "count": 2},
            {"clipIndex": 1, "start": 2, "count": 1},
        ]
    )
    assert [entry["clip"] for entry in result["sources"]] == ["first.mp4", "second.mp4"]
    points = path.with_name("points_predicted.ply")
    assert exports["points"]["sha256"] == hashlib.sha256(points.read_bytes()).hexdigest()
    assert "Preflight warning: test warning" in (path.parents[1] / "native.log").read_text()
    assert not (path.parents[1] / "result.partial").exists()


@pytest.mark.parametrize("names", [["01.jpg"], ["01.jpg", "02.jpg"]])
def test_prepared_frames_require_two_images_and_do_not_override_staged_frames(
    tmp_path: Path, names: list[str]
) -> None:
    prepared = tmp_path / "prepared"
    prepared.mkdir()
    target = tmp_path / "target"
    target.mkdir()
    for name in names:
        image(prepared / name)
    (target / "01.jpg").write_bytes(b"existing")
    if len(names) == 1:
        with pytest.raises(ValueError, match="incomplete"):
            lingbot._adopt_frames(prepared, target)
    else:
        selected, ranges = lingbot._adopt_frames(prepared, target)
        assert selected == names and ranges == [{"clipIndex": 0, "start": 0, "count": 2}]
    assert (target / "01.jpg").read_bytes() == b"existing"


@pytest.mark.parametrize("state", ["failed", "hung"])
def test_failed_engine_does_not_publish(tmp_path: Path, state: str) -> None:
    frames = tmp_path / "frames"
    frames.mkdir()
    for name in ("01.jpg", "02.jpg"):
        image(frames / name)

    def engine(_: list[str], **__: Any) -> SupervisionReport:
        if state == "hung":
            raise NativeHung("simulated stall")
        return SupervisionReport(7, state, 0.1, 0.0, 1)

    with pytest.raises(ValueError, match="Log:"):
        lingbot.run(
            tmp_path / "project",
            [(frames, "a" * 64)],
            {},
            4,
            "fast",
            scripts=REPO / "scripts",
            package=REPO / "src",
            status_check=lambda _: "",
            prepared_frames=frames,
            vram_warning_probe=lambda: None,
            supervise=engine,
        )
    (job,) = (tmp_path / "project/runs").iterdir()
    assert (job / "native.log").is_file() and not (job / "result").exists()


def test_combined_photo_cap_keeps_ends_and_removes_only_staged_outliers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lingbot, "MAX_FRAMES", 3)
    sources = []
    for clip in ("left", "right"):
        folder = tmp_path / clip
        folder.mkdir()
        for index in range(2):
            image(folder / f"{index}.jpg")
        sources.append((folder, "a" * 64))

    def unexpected(_: list[str]) -> None:
        pytest.fail("photographs do not require extraction")

    frames = tmp_path / "frames"
    names, ranges = lingbot.stage_sources_frames(
        sources,
        frames,
        2,
        Path("ffmpeg.exe"),
        unexpected,
        max_total_frames=3,
    )
    assert names == ["c000_000001.jpg", "c001_000001.jpg", "c001_000002.jpg"]
    assert sorted(p.name for p in frames.iterdir()) == names
    assert [row["count"] for row in ranges] == [1, 2]
    assert all(len(list(source.glob("*.jpg"))) == 2 for source, _ in sources)
    assert not (tmp_path / ".clip-frames").exists()
