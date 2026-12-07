import json
from pathlib import Path

import pytest

from splatvr_studio import lingbot, lingbot_v2
from tests.unit.test_lingbot import installed

REPO = Path(__file__).resolve().parents[2]


def test_v1_marker_stays_valid_when_v2_is_absent_or_different(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    installed(tmp_path / "v1", monkeypatch)
    monkeypatch.setenv("SPLATVR_LINGBOT_HOME", str(tmp_path / "v1"))
    monkeypatch.setenv("SPLATVR_LINGBOT_V2_HOME", str(tmp_path / "missing-v2"))
    assert lingbot.status() == ""
    assert "not installed" in lingbot_v2.status().lower()

    foreign = lingbot_v2.installation(tmp_path / "v2")
    foreign.root.mkdir()
    foreign.marker.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "sourceCommit": "not-the-pinned-commit",
                "checkpointSha256": "ab" * 32,
                "configSha256": "cd" * 32,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("SPLATVR_LINGBOT_V2_HOME", str(foreign.root))
    assert lingbot.status() == ""
    assert "another version" in lingbot_v2.status()


def test_opencv_c2w_matches_the_opengl_camera() -> None:
    identity = [
        [1.0, 0.0, 0.0, 0.0],
        [0.0, 1.0, 0.0, 0.0],
        [0.0, 0.0, 1.0, 0.0],
        [0.0, 0.0, 0.0, 1.0],
    ]
    w2c = lingbot_v2.opencv_c2w_to_w2c(identity)
    assert lingbot.opengl_c2w(w2c) == [
        [1, 0, 0, 0],
        [0, -1, 0, 0],
        [0, 0, -1, 0],
        [0, 0, 0, 1],
    ]


def test_cover_intrinsics_divide_by_the_cover_scale() -> None:
    intrinsic = [[256.0, 0.0, 256.0], [0.0, 144.0, 144.0], [0.0, 0.0, 1.0]]
    scaled = lingbot_v2.cover_intrinsics(intrinsic, (1920, 1080))
    scale = 512 / 1920
    assert scaled[0][0] == pytest.approx(256.0 / scale)
    assert scaled[0][2] == pytest.approx(1920 / 2)
    left, top, right, bottom = lingbot_v2.cover_crop_box((1920, 1080))
    assert (left, top, right, bottom) == (0, 0, 1920, 1080)


def test_infer_script_is_the_real_offline_stream() -> None:
    text = (REPO / "scripts/lingbot_v2_infer.py").read_text(encoding="utf-8")
    assert "load_model" in text
    assert "compile=False" in text
    assert "create_stream" in text
    assert "poses_c2w" in text
    assert "socket.socket.connect" in text
    assert lingbot_v2.WEIGHTS_SHA256.startswith("9dcd4797")
    assert lingbot_v2.SOURCE_COMMIT.startswith("6d38be3")


def test_v2_installer_is_invoked_as_a_script() -> None:
    import subprocess
    import sys

    result = subprocess.run(
        [sys.executable, str(REPO / "scripts/lingbot_v2_install.py"), "--help"],
        check=True,
        text=True,
        capture_output=True,
        timeout=30,
    )
    assert "--accept-license" in result.stdout
    assert "--root" in result.stdout


def test_safetensors_manifest_distinguishes_checkpoint_formats() -> None:
    expected: dict[str, str] = {}
    for line in lingbot_v2.checkpoint_manifest().splitlines():
        digest, filename = line.split()
        expected[filename] = digest
    assert expected["model_weights.pt"].startswith("d3ae62a0")
    assert expected["model.safetensors"].startswith("9dcd4797")
    assert lingbot_v2.CHECKPOINT_BYTES == 4_627_343_400
    assert lingbot_v2.MODEL_REVISION in lingbot_v2.CHECKPOINT_URL
    assert expected["model.safetensors"] == lingbot_v2.WEIGHTS_SHA256


def test_cache_retains_prefix_recent_window_and_all_specials() -> None:
    assert lingbot_v2.cache_patch_indices(0, 3, 2) == (0,)
    assert lingbot_v2.cache_patch_indices(3, 3, 2) == (0, 1, 2, 3)
    assert lingbot_v2.cache_patch_indices(5, 3, 2) == (0, 1, 2, 4, 5)
    assert lingbot_v2.cache_patch_indices(60, 8, 3) == (0, 1, 2, 3, 4, 5, 6, 7, 58, 59, 60)
