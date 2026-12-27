"""LingBot-Map resume: stage reuse and Brush training checkpoints."""

from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from splatvr_studio import brush_checkpoints, lingbot
from splatvr_studio.checkpoints import attempts
from splatvr_studio.native_process import NativeStopped, SupervisionReport

REPO = Path(__file__).resolve().parents[2]


GAUSSIAN = (
    "x",
    "y",
    "z",
    "opacity",
    "scale_0",
    "scale_1",
    "scale_2",
    "rot_0",
    "rot_1",
    "rot_2",
    "rot_3",
    "f_dc_0",
    "f_dc_1",
    "f_dc_2",
)


def ply(vertices: int = 1) -> bytes:
    fields = "".join(f"property float {name}\n" for name in GAUSSIAN)
    header = (
        f"ply\nformat binary_little_endian 1.0\nelement vertex {vertices}\n{fields}end_header\n"
    ).encode("ascii")
    return header + struct.pack("<14f", *([0.5] * 14)) * vertices


def sparse() -> bytes:
    header = (
        "ply\nformat binary_little_endian 1.0\nelement vertex 1\n"
        "property float x\nproperty float y\nproperty float z\n"
        "property uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n"
    ).encode("ascii")
    return header + struct.pack("<3f3B", 1, 2, 3, 10, 20, 30)


def prepared(tmp_path: Path) -> Path:
    frames = tmp_path / "prepared"
    frames.mkdir()
    for name in ("01.jpg", "02.jpg", "03.jpg"):
        Image.new("RGB", (18, 18), (13, 57, 91)).save(frames / name)
    return frames


def write_dataset(dataset: Path) -> None:
    (dataset / "images").mkdir(parents=True)
    Image.new("RGB", (18, 18), (1, 2, 3)).save(dataset / "images" / "000000.jpg")
    (dataset / "points.ply").write_bytes(sparse())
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
    (dataset.parent / "lingbot.json").write_text('{"cameras":3}', encoding="utf-8")


class Engine:
    """Fake LingBot inference and Brush; records every command."""

    def __init__(self, log_exports: list[int] | None = None, stop_in_training: bool = False):
        self.calls: list[list[str]] = []
        self.log_exports = log_exports or []
        self.stop_in_training = stop_in_training
        self.init_bytes: bytes | None = None

    def __call__(self, command: list[str], **kwargs: Any) -> SupervisionReport:
        self.calls.append(list(command))
        log: Path = kwargs["log"]
        if any(str(part).endswith("lingbot_infer.py") for part in command):
            write_dataset(Path(command[command.index("--dataset") + 1]))
            return SupervisionReport(0, "completed", 0.1, 0.0, 1)
        output = Path(command[command.index("--export-path") + 1])
        dataset_arg = Path(command[-1])
        if (dataset_arg / "init.ply").is_file():
            self.init_bytes = (dataset_arg / "init.ply").read_bytes()
        with log.open("a", encoding="utf-8") as stream:
            for iteration in self.log_exports:
                (output / "scene.ply").write_bytes(ply(2))
                stream.write(
                    "[INFO brush_process::train_stream] Export succeeded in 0.1s: "
                    f"iteration {iteration}, scene.ply\n"
                )
        if self.stop_in_training:
            raise NativeStopped("stopped")
        (output / "scene.ply").write_bytes(ply(3))
        return SupervisionReport(0, "completed", 0.1, 0.0, 1)

    def kinds(self) -> list[str]:
        result = []
        for call in self.calls:
            result.append(
                "infer" if any(str(p).endswith("lingbot_infer.py") for p in call) else "brush"
            )
        return result


def run(project: Path, frames: Path, engine: Engine, **extra: Any) -> Path:
    return lingbot.run(
        project,
        [(frames, "a" * 64)],
        {"brush": Path("brush_app.exe")},
        3.0,
        "fast",
        scripts=REPO / "scripts",
        package=REPO / "src",
        status_check=lambda _: "",
        prepared_frames=frames,
        vram_warning_probe=lambda: None,
        vram_mib_probe=lambda: None,
        supervise=engine,
        **extra,
    )


def test_interval_and_export_parsing() -> None:
    assert brush_checkpoints.interval(8000) == 1600
    assert brush_checkpoints.interval(15000) == 3000
    assert brush_checkpoints.interval(7001) is None
    assert brush_checkpoints.interval(4000) is None
    line = "[INFO] Export succeeded in 0.11s: iteration 1600, scene.ply"
    assert brush_checkpoints.export_succeeded_iteration(line) == 1600
    assert brush_checkpoints.export_succeeded_iteration(line, "final.ply.tmp") is None
    assert brush_checkpoints.export_succeeded_iteration("nothing") is None
    command = ["brush", "--export-every", "8000", "dataset"]
    assert brush_checkpoints.with_checkpoints(command, 8000)[2] == "1600"
    assert command[2] == "8000"


def test_resume_arguments_continue_the_learning_rate_schedule(tmp_path: Path) -> None:
    command = ["brush", "--total-train-iters", "8000", "resume-source"]
    args = brush_checkpoints.resume_args(command, 1600, 8000, tmp_path / "shadow")
    assert args[0] == "brush"
    assert args[1:3] == ["--start-iter", "1600"]
    assert args[-1] == str(tmp_path / "shadow")
    lr = float(args[args.index("--lr-mean") + 1])
    end = float(args[args.index("--lr-mean-end") + 1])
    decay = (2e-7 / 2e-5) ** (1 / 8000)
    assert lr == pytest.approx(2e-5 * decay**1600)
    assert end == pytest.approx(2e-5 * decay ** (1600 + 8000))


def test_checkpoint_is_bound_to_its_plan(tmp_path: Path) -> None:
    output = tmp_path / "out"
    output.mkdir()
    (output / "scene.ply").write_bytes(ply(2))
    brush_checkpoints.record(output, "plan-a", 1600, 8000, output / "scene.ply")
    assert brush_checkpoints.latest(output, "plan-a", 8000) is not None
    assert brush_checkpoints.latest(output, "plan-b", 8000) is None
    (output / "scene.ply").write_bytes(ply(2)[:-3])
    with pytest.raises(OSError, match="incomplete"):
        brush_checkpoints.record(output, "plan-a", 3200, 8000, output / "scene.ply")
    assert brush_checkpoints.latest(output, "plan-a", 8000) is not None


def test_stopped_training_keeps_checkpoint_and_resume_continues_from_it(tmp_path: Path) -> None:
    frames = prepared(tmp_path)
    project = tmp_path / "project"
    stopped = Engine(log_exports=[1600, 3200], stop_in_training=True)
    with pytest.raises(lingbot.LingBotInterrupted):
        run(project, frames, stopped)
    rows = attempts(project)
    assert rows[0]["status"] == "stopped" and rows[0]["backend"] == "lingbot-map"
    job = Path(rows[0]["workRoot"])
    manifest = json.loads(
        (job / "result.partial" / "checkpoints" / "checkpoint.json").read_text("utf-8")
    )
    assert manifest["iteration"] == 3200 and manifest["total"] == 8000
    brush = stopped.calls[-1]
    assert brush[brush.index("--export-every") + 1] == "1600"

    resumed = Engine()
    result = run(project, frames, resumed, resume=True)
    assert result.is_file()
    assert resumed.kinds() == ["brush"]
    call = resumed.calls[0]
    assert call[0] == "brush_app.exe"
    assert call[1:3] == ["--start-iter", "3200"]
    assert Path(call[-1]).name == "resume-dataset"
    assert resumed.init_bytes == ply(2)
    statuses = {row["runId"]: row["status"] for row in attempts(project)}
    assert statuses[rows[0]["runId"]] == "resumed"
    assert "completed" in statuses.values()
    assert not (job / "result" / "checkpoints").exists()
    log = (job / "native.log").read_text("utf-8")
    assert "Reusing 3 frames" in log
    assert "Reusing the LingBot-Map poses" in log
    assert "Continuing Brush training from checkpoint at step 3200/8000" in log


def test_resume_without_a_checkpoint_reuses_inference_and_retrains(tmp_path: Path) -> None:
    frames = prepared(tmp_path)
    project = tmp_path / "project"
    with pytest.raises(lingbot.LingBotInterrupted):
        run(project, frames, Engine(stop_in_training=True))
    resumed = Engine()
    run(project, frames, resumed, resume=True)
    assert resumed.kinds() == ["brush"]
    assert "--start-iter" not in resumed.calls[0]


def test_resume_after_partial_inference_sets_it_aside_and_reruns_it(tmp_path: Path) -> None:
    frames = prepared(tmp_path)
    project = tmp_path / "project"

    class StopInInference(Engine):
        def __call__(self, command: list[str], **kwargs: Any) -> SupervisionReport:
            if any(str(part).endswith("lingbot_infer.py") for part in command):
                self.calls.append(list(command))
                dataset = Path(command[command.index("--dataset") + 1])
                (dataset / "images").mkdir(parents=True)
                raise NativeStopped("stopped")
            return super().__call__(command, **kwargs)

    with pytest.raises(lingbot.LingBotInterrupted):
        run(project, frames, StopInInference())
    resumed = Engine()
    run(project, frames, resumed, resume=True)
    assert resumed.kinds() == ["infer", "brush"]
    job = Path(attempts(project)[-1]["workRoot"])
    assert any(p.name.startswith("dataset.incomplete-") for p in (job / "work").iterdir())


def test_resume_rejects_changed_sources_and_missing_runs(tmp_path: Path) -> None:
    frames = prepared(tmp_path)
    project = tmp_path / "project"
    with pytest.raises(ValueError, match="no stopped, paused or failed LingBot-Map run"):
        run(project, frames, Engine(), resume=True)
    with pytest.raises(lingbot.LingBotInterrupted):
        run(project, frames, Engine(stop_in_training=True))
    with pytest.raises(ValueError, match="Source files changed"):
        lingbot.run(
            project,
            [(frames, "b" * 64)],
            {"brush": Path("brush_app.exe")},
            3.0,
            "fast",
            scripts=REPO / "scripts",
            package=REPO / "src",
            status_check=lambda _: "",
            supervise=Engine(),
            resume=True,
        )


def test_completed_training_is_reused_when_export_failed(tmp_path: Path) -> None:
    frames = prepared(tmp_path)
    project = tmp_path / "project"

    class BadExport(Engine):
        def __call__(self, command: list[str], **kwargs: Any) -> SupervisionReport:
            report = super().__call__(command, **kwargs)
            dataset_arg = Path(command[-1])
            if (dataset_arg / "init.ply").is_file():
                self.init_bytes = (dataset_arg / "init.ply").read_bytes()
            if "--export-path" in command:
                output = Path(command[command.index("--export-path") + 1])
                with kwargs["log"].open("a", encoding="utf-8") as stream:
                    stream.write("Export succeeded in 0.1s: iteration 8000, scene.ply\n")
                (output / "scene.ply").write_bytes(b"broken")
            return report

    with pytest.raises(ValueError, match="PLY"):
        run(project, frames, BadExport(log_exports=[1600]))
    job = Path(attempts(project)[0]["workRoot"])
    assert attempts(project)[0]["status"] == "failed"
    (job / "result.partial" / "scene.ply").write_bytes(ply(3))
    resumed = Engine()
    run(project, frames, resumed, resume=True)
    assert resumed.calls == []


def test_checkpoint_helpers_reject_bad_inputs(tmp_path: Path) -> None:
    assert brush_checkpoints.with_checkpoints(["brush", "data"], 8000) == ["brush", "data"]
    assert (
        brush_checkpoints.with_checkpoints(["b", "--export-every", "8000", "d"], 3000)[2] == "8000"
    )
    assert (
        brush_checkpoints.export_succeeded_iteration("Export succeeded in 1s: no iteration") is None
    )
    assert (
        brush_checkpoints.export_succeeded_iteration(
            "Export succeeded in 1s: iteration , scene.ply"
        )
        is None
    )
    assert (
        brush_checkpoints.export_succeeded_iteration(
            "Export succeeded in 1s: iteration 12x, scene.ply"
        )
        is None
    )
    missing = tmp_path / "missing.ply"
    assert not brush_checkpoints.complete_ply(missing)
    bad = tmp_path / "bad.ply"
    bad.write_bytes(b"nope\n")
    assert not brush_checkpoints.complete_ply(bad)
    ascii_ply = tmp_path / "ascii.ply"
    ascii_ply.write_bytes(b"ply\nformat ascii 1.0\nelement vertex 1\nend_header\n")
    assert not brush_checkpoints.complete_ply(ascii_ply)
    listed = tmp_path / "list.ply"
    listed.write_bytes(
        b"ply\nformat binary_little_endian 1.0\nelement vertex 1\n"
        b"property list uchar int x\nend_header\n"
    )
    assert not brush_checkpoints.complete_ply(listed)
    unknown = tmp_path / "unknown.ply"
    unknown.write_bytes(
        b"ply\nformat binary_little_endian 1.0\nelement vertex 1\nproperty weird x\nend_header\n"
    )
    assert not brush_checkpoints.complete_ply(unknown)
    truncated = tmp_path / "truncated.ply"
    truncated.write_bytes(b"ply\nformat binary_little_endian 1.0\n")
    assert not brush_checkpoints.complete_ply(truncated)
    out = tmp_path / "out"
    out.mkdir()
    assert brush_checkpoints.latest(out, "x", 8000) is None
    assert not brush_checkpoints.training_complete(out, "x", 8000)
    brush_checkpoints.mark_complete(out, "x", 8000)
    assert not brush_checkpoints.training_complete(out, "x", 8000)
    (out / "scene.ply").write_bytes(ply(1))
    assert brush_checkpoints.training_complete(out, "x", 8000)
    assert not brush_checkpoints.training_complete(out, "y", 8000)


def test_resume_arguments_replace_existing_learning_rates(tmp_path: Path) -> None:
    command = ["brush", "--lr-mean", "0.001", "--lr-mean-end", "0.0001", "dataset"]
    args = brush_checkpoints.resume_args(command, 100, 1000, tmp_path)
    assert args[0] == "brush"
    assert float(args[args.index("--lr-mean") + 1]) < 0.001
    assert args[-1] == str(tmp_path)


def test_resume_dataset_replaces_existing_shadow(tmp_path: Path) -> None:
    dataset = tmp_path / "dataset"
    (dataset / "images").mkdir(parents=True)
    (dataset / "images" / "a.jpg").write_bytes(b"a")
    (dataset / "init.ply").write_bytes(b"old")
    output = tmp_path / "out"
    (output / "resume-dataset").mkdir(parents=True)
    checkpoint = tmp_path / "step.ply"
    checkpoint.write_bytes(ply(2))
    shadow = brush_checkpoints.resume_dataset(output, dataset, checkpoint)
    assert (shadow / "init.ply").read_bytes() == ply(2)
    assert (shadow / "images" / "a.jpg").read_bytes() == b"a"
    again = brush_checkpoints.resume_dataset(output, dataset, checkpoint)
    assert (again / "init.ply").read_bytes() == ply(2)


def test_watcher_ignores_missing_logs_and_duplicate_exports(tmp_path: Path) -> None:
    output = tmp_path / "out"
    output.mkdir()
    watcher = brush_checkpoints.ExportWatcher(tmp_path / "absent.log", output, "p", 8000)
    watcher.poll()
    log = tmp_path / "run.log"
    (output / "scene.ply").write_bytes(ply(2))
    log.write_text(
        "Export succeeded in 0.1s: iteration 1600, scene.ply\n"
        "Export succeeded in 0.1s: iteration 1600, scene.ply\n"
        "Export succeeded in 0.1s: iteration 8000, scene.ply\npartial",
        encoding="utf-8",
    )
    watcher = brush_checkpoints.ExportWatcher(log, output, "p", 8000)
    watcher.start()
    watcher.stop()
    assert watcher.recorded == [1600]
    assert brush_checkpoints.training_complete(output, "p", 8000)


def test_lingbot_resume_checks_report_engine_and_folder_problems(tmp_path: Path) -> None:
    frames = prepared(tmp_path)
    project = tmp_path / "project"
    with pytest.raises(lingbot.LingBotInterrupted):
        run(project, frames, Engine(log_exports=[1600, 3200], stop_in_training=True))
    row = attempts(project)[0]
    checked = lingbot.resume_attempt(
        project, sources=[(frames, "a" * 64)], engines={"brush": "different"}
    )
    assert checked is not None
    assert "engine changed" in " ".join(checked[1])
    checkpoint = lingbot.lingbot_training_checkpoint(row)
    assert checkpoint is not None and checkpoint[1] == 8000
    assert lingbot.lingbot_training_checkpoint({"brushPlan": None}) is None
    job = Path(row["workRoot"])
    (job / "work").rename(job / "work-away")
    checked = lingbot.resume_attempt(project, sources=[(frames, "a" * 64)])
    assert checked is not None and "work folder is missing" in " ".join(checked[1])
