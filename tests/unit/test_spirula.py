"""Contract tests for the optional, locally configured Spirula trainer."""

import importlib
import json
import struct
from pathlib import Path

import pytest

from splatvr_studio import spirula
from splatvr_studio.native_process import SupervisionReport
from splatvr_studio.ply import validate_ply_header
from splatvr_studio.sparse_only import MODEL_FILES


def _scene(path: Path, normals: tuple[str, ...] = ("nx", "ny", "nz")) -> None:
    fields = (*"xyz", *normals, "opacity")
    fields += tuple(
        f"{name}_{i}"
        for name, count in (("scale", 3), ("rot", 4), ("f_dc", 3))
        for i in range(count)
    )
    header = ["ply", "format binary_little_endian 1.0", "element vertex 1"]
    header += [f"property float {name}" for name in fields]
    path.write_bytes(
        ("\n".join([*header, "end_header"]) + "\n").encode()
        + struct.pack(f"<{len(fields)}f", *range(len(fields)))
    )


@pytest.mark.parametrize("flat", [False, True])
def test_trainer_publishes_only_valid_final_ply(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    flat: bool,
) -> None:
    run = tmp_path / "engine project"
    model = run / "work/colmap/authoritative"
    model.mkdir(parents=True)
    (run / "work/colmap_frames").mkdir()
    for name in MODEL_FILES:
        (model / name).touch()
    binary, output = tmp_path / "spirula.exe", tmp_path / "output" / "spirula"
    binary.touch()
    output.parent.mkdir()
    log = tmp_path / "native.log"

    def fake_supervisor(args: list[str], **_kwargs: object) -> SupervisionReport:
        assert args[:3] == [str(binary), "train", "3dgs"]
        assert args[args.index("--colmap-recon-dir") + 1] == str(model)
        assert args[args.index("--disable-viewer") + 1] == "true"
        assert args[args.index("--auto-scale-poses") + 1] == "false"
        if flat:
            output.mkdir()
            _scene(output / "spirula.ply")
            (output / "run.json").write_text(
                json.dumps(
                    {
                        "status": "completed",
                        "final_step": 3000,
                    }
                ),
                encoding="utf-8",
            )
            (output / "scene_transform.json").write_text(
                json.dumps(
                    {
                        "train_from_world": {
                            "matrix_4x4": [[int(i == j) for j in range(4)] for i in range(4)]
                        },
                    }
                ),
                encoding="utf-8",
            )
        else:
            checkpoint = output / "step-000003000.ckpt"
            checkpoint.mkdir(parents=True)
            _scene(checkpoint / "splat.ply")
        return SupervisionReport(0, "completed", 1.0, 0.0, 1)

    monkeypatch.setattr(spirula, "run_supervised", fake_supervisor)
    scene, count = spirula.train(binary, run, output, "fast", env={}, log=log, control=None)
    assert scene.is_file() and count == 1
    assert "TrainingSplats" in log.read_text(encoding="utf-8")
    if flat:
        (output / "scene_transform.json").write_text("{}", encoding="utf-8")
        with pytest.raises(ValueError, match="coordinate frame"):
            spirula.check_flat_output(output, 3000)


def test_partial_normals_and_implicit_executable_are_refused(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SPLATVR_SPIRULA_EXE", "spirula.exe")
    assert "absolute path" in spirula.status()
    binary = tmp_path / "spirula.exe"
    binary.touch()
    monkeypatch.setenv("SPLATVR_SPIRULA_EXE", str(binary))
    assert spirula.executable() == binary
    scene = tmp_path / "partial-normals.ply"
    _scene(scene, ("nx",))
    with pytest.raises(ValueError, match="Gaussian splat fields"):
        validate_ply_header(scene, "gaussian")


def test_registry_dispatches_cloud_without_requiring_spirula(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    monkeypatch.setenv("SPLATVR_SPIRULA_EXE", str(tmp_path / "not-installed.exe"))
    module = importlib.import_module("reconstruct")
    monkeypatch.setattr(module, "supported_backends", lambda: tuple(module.BACKENDS))
    observed: list[object] = []

    def record(*_args: object, **kwargs: object) -> Path:
        observed.append(kwargs["trainer"])
        return tmp_path / "result.json"

    monkeypatch.setattr(module, "reconstruct", record)
    request = module.BackendRequest(tmp_path, tmp_path, 3.0, "fast", outputs="cloud")
    assert module.run_backend("spirula", request) == tmp_path / "result.json"
    assert observed == [None]
    splats = module.BackendRequest(tmp_path, tmp_path, 3.0, "fast")
    with pytest.raises(FileNotFoundError, match="SPLATVR_SPIRULA_EXE"):
        module.run_backend("spirula", splats)
    erp = module.BackendRequest(tmp_path, tmp_path, 3.0, "fast", projection="equirectangular")
    with pytest.raises(ValueError, match="use OOOSplat"):
        module.run_backend("spirula", erp)
    assert observed == [None]
