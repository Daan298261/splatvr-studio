"""LingBot-Map optional backend (ADR 0008): math, install state and a fake-engine run."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import struct
from pathlib import Path
from typing import Any

import pytest

from splatvr_studio import lingbot
from splatvr_studio.native_process import NativeStopped, RunControl, SupervisionReport

REPO = Path(__file__).resolve().parents[2]
GAUSSIAN = ("x", "y", "z", "opacity", "scale_0", "scale_1", "scale_2", "rot_0", "rot_1",
            "rot_2", "rot_3", "f_dc_0", "f_dc_1", "f_dc_2")  # fmt: skip


def ply(path: Path, fields: list[str], payload: bytes) -> None:
    header = ["ply", "format binary_little_endian 1.0", "element vertex 1", *fields, "end_header"]
    path.write_bytes(("\n".join(header) + "\n").encode("ascii") + payload)


def installed(root: Path, monkeypatch: pytest.MonkeyPatch) -> lingbot.Installation:
    inst = lingbot.Installation(root)
    inst.python.parent.mkdir(parents=True)
    inst.python.write_bytes(b"")
    (inst.source / "lingbot_map").mkdir(parents=True)
    (inst.source / "lingbot_map/__init__.py").write_text("", encoding="utf-8")
    inst.checkpoint.parent.mkdir(parents=True)
    inst.checkpoint.write_bytes(b"w" * 16)
    monkeypatch.setattr(lingbot, "CHECKPOINT_BYTES", 16)
    inst.marker.write_text(
        json.dumps(
            {
                "schemaVersion": lingbot.MARKER_SCHEMA,
                "sourceCommit": lingbot.SOURCE_COMMIT,
                "checkpointSha256": lingbot.CHECKPOINT_SHA256,
            }
        ),
        encoding="utf-8",
    )
    return inst


def test_w2c_becomes_opengl_c2w() -> None:
    identity = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]]
    assert lingbot.opengl_c2w(identity) == [
        [1, 0, 0, 0],
        [0, -1, 0, 0],
        [0, 0, -1, 0],
        [0, 0, 0, 1],
    ]
    angle = math.radians(30)
    c, s = math.cos(angle), math.sin(angle)
    w2c = [[c, -s, 0, 1.0], [s, c, 0, -2.0], [0, 0, 1, 3.0]]
    c2w = lingbot.opengl_c2w(w2c)
    # The camera centre maps to the origin of the camera frame.
    centre = [row[3] for row in c2w[:3]]
    camera = [sum(w2c[r][k] * centre[k] for k in range(3)) + w2c[r][3] for r in range(3)]
    assert all(abs(value) < 1e-9 for value in camera)
    # A point one unit along OpenCV +Z (forward) lies along OpenGL -Z of the C2W matrix.
    forward = [-c2w[r][2] for r in range(3)]
    point = [centre[r] + forward[r] for r in range(3)]
    projected = [sum(w2c[r][k] * point[k] for k in range(3)) + w2c[r][3] for r in range(3)]
    assert projected == pytest.approx([0, 0, 1])
    with pytest.raises(ValueError, match="non-finite"):
        lingbot.opengl_c2w([[math.nan, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]])


def test_transforms_document_matches_the_pinned_brush_reader() -> None:
    pose: list[list[float]] = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]]
    k: list[list[float]] = [[400.0, 0, 259.0], [0, 410.0, 196.0], [0, 0, 1]]
    document = lingbot.transforms_document(["000000.png", "000001.png"], [pose] * 2, [k] * 2,
                                           (518, 392))  # fmt: skip
    assert document["ply_file_path"] == "points.ply"
    frames = document["frames"]
    assert isinstance(frames, list) and len(frames) == 2
    assert frames[1]["file_path"] == "images/000001.png"
    assert (frames[0]["fl_x"], frames[0]["fl_y"], frames[0]["cx"], frames[0]["w"]) == (
        400.0,
        410.0,
        259.0,
        518,
    )
    with pytest.raises(ValueError, match="mismatched"):
        lingbot.transforms_document(["a.png"], [pose] * 2, [k] * 2, (518, 392))
    with pytest.raises(ValueError, match="intrinsics"):
        lingbot.transforms_document(["a.png"], [pose], [[[0, 0, 1], [0, 1, 1], [0, 0, 1]]],
                                    (518, 392))  # fmt: skip


def test_scale_intrinsics_to_full_res_inverts_landscape_and_portrait_crop() -> None:
    # Landscape 1920x1080 -> 518x294 (no vertical crop, slight patch-14 aspect rounding)
    crop_land, out_land = lingbot.observed_full_res_crop((1920, 1080))
    assert crop_land is None and out_land == (1920, 1080)
    k_land = [[400.0, 0.0, 259.0], [0.0, 405.0, 147.0], [0.0, 0.0, 1.0]]
    scaled_land = lingbot.scale_intrinsics_to_full_res(
        k_land, out_land, (518, 294), original_size=(1920, 1080)
    )
    assert scaled_land[0][0] == pytest.approx(400.0 * (1920 / 518))
    assert scaled_land[1][1] == pytest.approx(405.0 * (1080 / 294))
    assert scaled_land[0][2] == pytest.approx(960.0)
    assert scaled_land[1][2] == pytest.approx(540.0)

    # Portrait 1080x1920 -> 518x924 then center-cropped vertically to 518x518
    crop_port, out_port = lingbot.observed_full_res_crop((1080, 1920))
    assert crop_port is not None
    assert out_port[0] == 1080 and 1070 <= out_port[1] <= 1085
    k_port = [[500.0, 0.0, 259.0], [0.0, 500.0, 259.0], [0.0, 0.0, 1.0]]
    scaled_port = lingbot.scale_intrinsics_to_full_res(
        k_port, out_port, (518, 518), original_size=(1080, 1920)
    )
    assert scaled_port[0][0] == pytest.approx(500.0 * (out_port[0] / 518))
    assert scaled_port[1][1] == pytest.approx(500.0 * (out_port[1] / 518))
    assert scaled_port[0][2] == pytest.approx(out_port[0] / 2)
    assert scaled_port[1][2] == pytest.approx(out_port[1] / 2)

    # Per-frame sizes work in transforms_document
    pose: list[list[float]] = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]]
    doc = lingbot.transforms_document(
        ["000000.jpg", "000001.jpg"],
        [pose, pose],
        [scaled_land, scaled_port],
        [out_land, out_port],
    )
    frames = doc["frames"]
    assert isinstance(frames, list)
    assert (frames[0]["w"], frames[0]["h"]) == out_land
    assert (frames[1]["w"], frames[1]["h"]) == out_port


def test_status_names_what_is_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    empty = lingbot.Installation(tmp_path / "none")
    assert lingbot.status(empty) == lingbot.NOT_INSTALLED
    inst = installed(tmp_path / "lb", monkeypatch)
    assert lingbot.status(inst) == ""
    inst.checkpoint.write_bytes(b"short")
    assert "checkpoint" in lingbot.status(inst)
    marker = json.loads(inst.marker.read_text("utf-8"))
    marker["sourceCommit"] = "0" * 40
    inst.marker.write_text(json.dumps(marker), encoding="utf-8")
    assert "another version" in lingbot.status(inst)
    monkeypatch.setenv("SPLATVR_LINGBOT_HOME", str(tmp_path / "home"))
    assert lingbot.home() == tmp_path / "home"


def test_requests_outside_the_validated_scope_are_refused() -> None:
    one = [(Path("a.mp4"), "0" * 64)]
    lingbot.check_request(one, "perspective", 2)
    lingbot.check_request(one * 3, "perspective", 2)
    with pytest.raises(ValueError, match="360"):
        lingbot.check_request(one, "equirectangular", 2)
    with pytest.raises(ValueError, match="at least one"):
        lingbot.check_request([], "perspective", 2)
    with pytest.raises(ValueError, match="FPS"):
        lingbot.check_request(one, "perspective", 0)


def test_commands_are_offline_and_use_the_native_brush_presets(tmp_path: Path) -> None:
    inst = lingbot.Installation(tmp_path)
    command = lingbot.infer_command(inst, Path("s.py"), Path("pkg"), Path("f"), Path("d"))
    assert command[:3] == [str(inst.python), "-I", "s.py"]
    assert command[command.index("--checkpoint") + 1] == str(inst.checkpoint)
    brush = lingbot.brush_command(Path("brush.exe"), Path("d"), Path("o"), "balanced")
    assert brush[brush.index("--total-train-iters") + 1] == "15000"
    assert brush[brush.index("--sh-degree") + 1] == "2"
    assert brush[brush.index("--max-resolution") + 1] == "1600"
    assert brush[brush.index("--max-splats") + 1] == "1500000"
    assert brush[brush.index("--refine-every") + 1] == "200"
    assert brush[brush.index("--growth-grad-threshold") + 1] == "0.002"
    assert brush[brush.index("--growth-select-fraction") + 1] == "0.12"
    assert brush[brush.index("--growth-stop-iter") + 1] == "11250"
    assert brush[brush.index("--max-scene-batch-cache-size") + 1] == "2GiB"
    assert brush[-1] == "d"
    fast = lingbot.brush_command(Path("brush.exe"), Path("d"), Path("o"), "fast")
    assert fast[fast.index("--sh-degree") + 1] == "1"
    high = lingbot.brush_command(Path("brush.exe"), Path("d"), Path("o"), "high")
    assert high[high.index("--sh-degree") + 1] == "3"
    tight = lingbot.brush_command(
        Path("brush.exe"), Path("d"), Path("o"), "high", available_vram_mib=5000
    )
    assert tight[tight.index("--max-splats") + 1] == "750000"
    medium = lingbot.brush_command(
        Path("brush.exe"), Path("d"), Path("o"), "high", available_vram_mib=9000
    )
    assert medium[medium.index("--max-splats") + 1] == "1250000"
    env = lingbot.offline_env()
    assert env["HF_HUB_OFFLINE"] == "1" and env["PYTHONNOUSERSITE"] == "1"
    assert env["RUST_LOG"] == "info"  # Preview22 GPU run: Brush logged nothing otherwise


class FakeEngines:
    def __init__(self) -> None:
        self.commands: list[list[str]] = []

    def __call__(self, command: list[str], **kwargs: Any) -> SupervisionReport:
        self.commands.append(command)
        if "--dataset" in command:
            dataset = Path(command[command.index("--dataset") + 1])
            (dataset / "images").mkdir(parents=True)
            ply(dataset / "points.ply", [f"property float {a}" for a in "xyz"]
                + [f"property uchar {c}" for c in ("red", "green", "blue")],
                struct.pack("<3f3B", 1, 2, 3, 4, 5, 6))  # fmt: skip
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
                            for index in range(3)
                        ]
                    }
                ),
                encoding="utf-8",
            )
            (dataset.parent / "lingbot.json").write_text(
                json.dumps({"cameras": 3, "predictedPoints": 1}), encoding="utf-8"
            )
        elif "--total-train-iters" in command:
            out = Path(command[command.index("--export-path") + 1])
            ply(out / "scene.ply", [f"property float {name}" for name in GAUSSIAN],
                struct.pack("<14f", *range(14)))  # fmt: skip
        elif any(str(part).endswith("build-poc-preview.py") for part in command):
            preview_index = command.index("--lingbot-dataset") - 1
            Path(command[preview_index]).write_text("<html>preview</html>", encoding="utf-8")
        return SupervisionReport(0, "completed", 1.0, 0.0, 1)


def test_run_publishes_a_learned_result(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    inst = installed(tmp_path / "lb", monkeypatch)
    photos = tmp_path / "photos"
    photos.mkdir()
    for index in range(3):
        (photos / f"IMG {index}.JPG").write_bytes(b"jpeg")
    engines = FakeEngines()
    logs: list[Path] = []
    report_path = lingbot.run(
        tmp_path / "project",
        [(photos, "a" * 64)],
        {"ffmpeg": Path("ffmpeg.exe"), "brush": Path("brush_app.exe")},
        2.0,
        "fast",
        scripts=REPO / "scripts",
        package=REPO / "src",
        installation=inst,
        on_log=logs.append,
        supervise=engines,
    )
    report = json.loads(report_path.read_text("utf-8"))
    exports = json.loads(report_path.with_name("exports.json").read_text("utf-8"))
    assert report["backend"] == exports["backend"] == "lingbot-map"
    assert (report["candidateViews"], report["registeredViews"]) == (3, 3)
    assert report["coverageNeedsReview"] is True
    assert report["lingbot"]["checkpointSha256"] == lingbot.CHECKPOINT_SHA256
    assert exports["coordinateFrame"]["world"] == lingbot.COORDINATES
    assert exports["points"]["format"] == "lingbot-predicted-rgb-ply"
    assert exports["scene"]["vertices"] == 1
    scene = report_path.with_name("scene.ply")
    assert exports["scene"]["sha256"] == hashlib.sha256(scene.read_bytes()).hexdigest()
    assert len(engines.commands) == 2  # photos are copied, never re-encoded
    assert engines.commands[1][engines.commands[1].index("--total-train-iters") + 1] == "8000"
    log = logs[0].read_text("utf-8")
    assert "Reconstructing:" in log and "TrainingSplats:" in log


def test_run_with_preview_builds_lingbot_html_preview(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inst = installed(tmp_path / "lb", monkeypatch)
    photos = tmp_path / "photos"
    photos.mkdir()
    for index in range(2):
        (photos / f"IMG {index}.JPG").write_bytes(b"jpeg")
    upstream = tmp_path / "upstream"
    (upstream / ".cache/html-viewer").mkdir(parents=True)
    (upstream / ".cache/html-viewer/runtime.js").write_text("rt", encoding="utf-8")
    engines = FakeEngines()
    report_path = lingbot.run(
        tmp_path / "project",
        [(photos, "a" * 64)],
        {"ffmpeg": Path("ffmpeg.exe"), "brush": Path("brush_app.exe")},
        2.0,
        "fast",
        preview=True,
        upstream=upstream,
        scripts=REPO / "scripts",
        package=REPO / "src",
        installation=inst,
        supervise=engines,
    )
    report = json.loads(report_path.read_text("utf-8"))
    exports = json.loads(report_path.with_name("exports.json").read_text("utf-8"))
    assert report["preview"] == "preview.html"
    assert exports["preview"]["path"] == "preview.html"
    assert exports["preview"]["format"] == "offline-html"
    preview_file = report_path.with_name("preview.html")
    assert exports["preview"]["sha256"] == hashlib.sha256(preview_file.read_bytes()).hexdigest()
    assert len(engines.commands) == 3
    assert "--lingbot-dataset" in engines.commands[2]
    with pytest.raises(ValueError, match="OOOSplat checkout"):
        lingbot.run(
            tmp_path / "project2",
            [(photos, "a" * 64)],
            {"ffmpeg": Path("ffmpeg.exe"), "brush": Path("brush_app.exe")},
            2.0,
            "fast",
            preview=True,
            scripts=REPO / "scripts",
            package=REPO / "src",
            installation=inst,
            supervise=engines,
        )


def test_run_refuses_without_installation_and_reports_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = [(tmp_path / "v.mp4", "a" * 64)]
    tools = {"ffmpeg": Path("ffmpeg.exe"), "brush": Path("brush.exe")}
    common: dict[str, Any] = {"scripts": REPO / "scripts", "package": REPO / "src"}
    with pytest.raises(ValueError, match="not installed"):
        lingbot.run(tmp_path / "p", source, tools, 2, "fast",
                    installation=lingbot.Installation(tmp_path / "x"), **common)  # fmt: skip
    inst = installed(tmp_path / "lb", monkeypatch)

    def frames(command: list[str], **_: Any) -> SupervisionReport:
        if command[0] == "ffmpeg.exe":
            for index in range(2):
                (Path(command[-1]).parent / f"{index:06d}.jpg").write_bytes(b"j")
            return SupervisionReport(0, "completed", 1, 0, 1)
        raise NativeStopped("stopped")

    with pytest.raises(lingbot.LingBotInterrupted) as stopped:
        lingbot.run(tmp_path / "p", source, tools, 2, "fast", installation=inst,
                    supervise=frames, **common)  # fmt: skip
    assert stopped.value.status == "stopped"

    def pause(command: list[str], **kwargs: Any) -> SupervisionReport:
        if command[0] == "ffmpeg.exe":
            return frames(command)
        assert kwargs["finish_when"]()  # a pause request ends the step
        return SupervisionReport(0, "finished-early", 1, 0, 1)

    control = RunControl()
    control.request_pause()
    with pytest.raises(lingbot.LingBotInterrupted, match="cannot pause"):
        lingbot.run(tmp_path / "p", source, tools, 2, "fast", installation=inst,
                    supervise=pause, control=control, **common)  # fmt: skip


def test_install_download_verifies_the_pinned_hash(tmp_path: Path) -> None:
    spec = importlib.util.spec_from_file_location(
        "lingbot_install", REPO / "scripts/lingbot_install.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    payload = tmp_path / "remote.bin"
    payload.write_bytes(b"checkpoint bytes")
    digest = hashlib.sha256(payload.read_bytes()).hexdigest()
    target = tmp_path / "weights.pt"
    module.download(payload.as_uri(), target, len(b"checkpoint bytes"), digest, "test")
    assert target.read_bytes() == b"checkpoint bytes"
    other = tmp_path / "other.pt"
    with pytest.raises(SystemExit, match="SHA-256"):
        module.download(payload.as_uri(), other, None, "0" * 64, "test")
    assert not other.exists() and not other.with_name("other.pt.part").exists()


def test_install_download_resumes_after_a_dropped_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = importlib.util.spec_from_file_location(
        "lingbot_install_retry", REPO / "scripts/lingbot_install.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    payload = tmp_path / "remote.bin"
    payload.write_bytes(b"0123456789" * 1000)
    digest = hashlib.sha256(payload.read_bytes()).hexdigest()
    real = module.urllib.request.urlopen
    calls: list[int] = []

    def flaky(request: Any, timeout: float) -> Any:
        calls.append(1)
        if len(calls) == 1:
            raise OSError("decryption failed or bad record mac")
        return real(request, timeout=timeout)

    monkeypatch.setattr(module.urllib.request, "urlopen", flaky)
    monkeypatch.setattr(module.time, "sleep", lambda _: None)
    target = tmp_path / "weights.pt"
    module.download(payload.as_uri(), target, 10_000, digest, "test")
    assert target.read_bytes() == payload.read_bytes() and len(calls) == 2


def test_stage_sources_frames_budgets_multiple_clips_with_prefixes(tmp_path: Path) -> None:
    clip_a = tmp_path / "a.mp4"
    clip_b = tmp_path / "b.mp4"
    clip_a.write_bytes(b"a")
    clip_b.write_bytes(b"b")
    photos = tmp_path / "photos"
    photos.mkdir()
    for i in range(4):
        (photos / f"img_{i:02d}.jpg").write_bytes(b"jpg")

    commands: list[list[str]] = []

    def fake_step(cmd: list[str]) -> None:
        commands.append(cmd)
        out_pattern = Path(cmd[-1])
        out_pattern.parent.mkdir(parents=True, exist_ok=True)
        for idx in range(1, 11):
            (out_pattern.parent / f"{idx:06d}.jpg").write_bytes(b"frame")

    names, ranges = lingbot.stage_sources_frames(
        [(clip_a, "1" * 64), (clip_b, "2" * 64), (photos, "3" * 64)],
        tmp_path / "frames",
        3.0,
        Path("ffmpeg.exe"),
        fake_step,
        quality="fast",
        max_total_frames=24,
    )
    assert len(commands) == 2
    assert len(names) <= lingbot.MAX_FRAMES
    assert any(n.startswith("c000_") for n in names)
    assert any(n.startswith("c001_") for n in names)
    assert any(n.startswith("c002_") for n in names)
    assert [row["clip"] for row in ranges] == ["a.mp4", "b.mp4", "photos"]
    assert sum(int(str(row["count"])) for row in ranges) == len(names)
