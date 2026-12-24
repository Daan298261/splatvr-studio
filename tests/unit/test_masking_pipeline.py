import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from PIL import Image

from splatvr_studio import masking
from splatvr_studio.frame_budget import ClipSpec, allocate_frame_budget
from splatvr_studio.masking import MaskMode, MaskSettings


def rgba_fixture(path: Path) -> None:
    Image.new("RGB", (20, 10), (30, 60, 90)).save(path)


def torch_unavailable(name: str) -> Any:
    assert name.startswith("torch")
    raise ImportError("intentional optional runtime boundary")


def test_mask_preparation_routes_photos_and_budgeted_video(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    photos = tmp_path / "input photos"
    photos.mkdir()
    rgba_fixture(photos / "00.png")
    video = tmp_path / "input clip.mp4"
    video.write_bytes(b"untouched source")
    work = tmp_path / "work"
    work.mkdir()
    engine = tmp_path / "extractor.exe"
    extractor_args: list[str] = []
    messages: list[str] = []

    def extraction(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        extractor_args[:] = args
        assert kwargs["check"] is True and kwargs["env"]["SPLATVR_TEST"] == "1"
        target = Path(args[5])
        rgba_fixture(target / "processed.png")
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(subprocess, "run", extraction)
    monkeypatch.setattr(masking, "import_module", torch_unavailable)
    settings = MaskSettings(mode=MaskMode.FILMER_CONE, nadir_degrees=42, dilation_px=1)
    specs = [ClipSpec(index=1, name=video.name, duration_s=10, fps=30)]
    plan = allocate_frame_budget(specs, quality="fast")
    sources = [str(photos), str(video)]
    payload: dict[str, Any] = {
        "work": work,
        "cli": engine,
        "engines": tmp_path,
        "projection": "equirectangular",
        "quality": "fast",
        "fps": 17,
        "budget_plan": plan,
        "env": {"SPLATVR_TEST": "1"},
        "log": work / "run.log",
        "on_progress": messages.append,
    }
    assert (
        masking.prepare_sources_for_masking(
            sources, specs, settings=MaskSettings(mode=MaskMode.OFF), **payload
        )
        == sources
    )
    prepared = masking.prepare_sources_for_masking(sources, specs, settings=settings, **payload)
    assert prepared == [str(photos), str(work / "mask-prep/0001/frames")]
    assert Path(extractor_args[0]) == engine and extractor_args[3] == "extract"
    assert extractor_args[-1] == str(plan.allocations[0].target_fps)
    assert video.read_bytes() == b"untouched source"
    assert len(messages) == 3
    assert messages[1] == "Extracting frames for masking: input clip.mp4"
    for target in (
        photos / "00.png",
        work / "mask-prep/0001/frames/processed.png",
    ):
        with Image.open(target) as image:
            mask = np.asarray(image)[..., 3]
            assert image.mode == "RGBA" and np.all(mask[0] == 255) and np.all(mask[-1] == 0)
    assert (tmp_path / "input photos-colmap-masks/00.png").exists()
    assert (work / "mask-prep/0001/masks/processed.png").exists()


@pytest.mark.parametrize("projection", ["perspective", "equirectangular"])
def test_neural_mask_boundary_controls_alpha_and_excludes_occluded_frames(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, projection: str
) -> None:
    frames = tmp_path / "frames"
    frames.mkdir()
    source = frames / "person.png"
    rgba_fixture(source)
    model_calls: list[tuple[str, bool]] = []
    settings = MaskSettings(mode=MaskMode.BOTH, dilation_px=0, nadir_degrees=30)

    def perspective(rgb: np.ndarray, settings: MaskSettings, device: str) -> np.ndarray:
        model_calls.append((device, False))
        mask = np.full(rgb.shape[:2], 255, dtype=np.uint8)
        mask[-2:, :] = 0
        return mask

    def panoramic(
        rgb: np.ndarray, settings: MaskSettings, device: str, geometry: np.ndarray | None
    ) -> np.ndarray:
        assert geometry is not None
        return perspective(rgb, settings, device)

    monkeypatch.setattr(masking, "_segment_people", perspective)
    monkeypatch.setattr(masking, "_erp_people_mask", panoramic)
    monkeypatch.setattr(
        masking,
        "import_module",
        lambda name: SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: False)),
    )
    lines: list[str] = []
    stats = masking.apply_masks_to_directory(
        frames,
        tmp_path / "alpha",
        settings=settings,
        projection=projection,
        on_progress=lines.append,
    )
    assert model_calls == [("cpu", False)]
    assert stats.frames == 1 and stats.excluded_frames == 1
    assert "excluded" in stats.summary() and "excluding" in lines[1]
    with Image.open(source) as image:
        assert np.all(np.asarray(image)[..., 3] == 0)


def test_neural_delegation_uses_known_interpreter_and_reports_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    frames = tmp_path / "frames"
    frames.mkdir()
    masks = tmp_path / "masks"
    settings = MaskSettings(mode=MaskMode.PEOPLE)
    monkeypatch.setattr(masking, "import_module", torch_unavailable)
    monkeypatch.setattr(masking, "vision_python", lambda: None)
    with pytest.raises(RuntimeError, match="Install LingBot-Map"):
        masking.apply_masks_to_directory(frames, masks, settings=settings, projection="perspective")
    with pytest.raises(RuntimeError, match="LingBot-Map"):
        masking._resolve_device(settings)

    python = tmp_path / "venv with spaces/Scripts/python.exe"
    monkeypatch.setattr(masking, "vision_python", lambda: python)

    def local_python(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert cmd[0] == str(python)
        if cmd[1] == "-c":
            return subprocess.CompletedProcess(cmd, 0, stdout="")
        assert Path(cmd[1]).name == "auto_mask.py"
        assert "--frames-dir" in cmd and "--dilation" in cmd and kwargs["check"] is True
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout='progress\n{"frames":2,"maskedMeanFraction":0.2,"excludedFrames":0,"msPerFrame":1.5}\n',
        )

    monkeypatch.setattr(subprocess, "run", local_python)
    assert masking._resolve_device(settings) == "cpu"
    stats = masking.apply_masks_to_directory(
        frames, masks, settings=settings, projection="perspective"
    )
    assert stats == masking.MaskRunStats(2, 0.2, 0, 1.5)
    assert "1.5 ms/frame GPU" in stats.summary()


def test_mask_inputs_refuse_invalid_controls_and_missing_frames(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(masking, "import_module", torch_unavailable)
    with pytest.raises(ValueError, match="Choose auto-mask mode"):
        MaskMode.parse("invalid")
    with pytest.raises(ValueError, match="must be fast"):
        MaskSettings(mode=MaskMode.PEOPLE, model="unknown").validate()
    with pytest.raises(ValueError, match="between 0 and 128"):
        MaskSettings(mode=MaskMode.PEOPLE, dilation_px=-1).validate()
    with pytest.raises(ValueError, match="No frames"):
        masking.apply_masks_to_directory(
            tmp_path,
            tmp_path / "masks",
            settings=MaskSettings(mode=MaskMode.FILMER_CONE),
            projection="perspective",
        )
    with pytest.raises(ValueError, match="is off"):
        masking.apply_masks_to_directory(
            tmp_path,
            tmp_path / "masks",
            settings=MaskSettings(mode=MaskMode.OFF),
            projection="perspective",
        )


def test_extracted_jpeg_is_staged_as_png_with_alpha(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(masking, "import_module", torch_unavailable)
    frames = tmp_path / "frames"
    frames.mkdir()
    frame = frames / "000001.jpg"
    rgba_fixture(frame)
    masks = tmp_path / "masks"
    masking.apply_masks_to_directory(
        frames,
        masks,
        settings=MaskSettings(mode=MaskMode.FILMER_CONE),
        projection="equirectangular",
    )
    assert not frame.exists()
    with Image.open(frame.with_suffix(".png")) as image:
        assert image.mode == "RGBA"
        assert np.any(np.asarray(image)[..., 3] == 0)
