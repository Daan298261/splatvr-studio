import importlib.util
import math
from pathlib import Path
from types import ModuleType

import pytest


@pytest.fixture
def runner() -> ModuleType:
    script = Path(__file__).resolve().parents[2] / "scripts/lingbot_v2_infer.py"
    spec = importlib.util.spec_from_file_location("lingbot_v2_cache_runner", script)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    ("opt_in", "frames", "free_gib", "platform", "expected_mode", "expected_reason"),
    [
        (False, 59, 12.0, "win32", "cpu", "default_cpu"),
        (True, 64, 10.0, "win32", "device", "device_kv_gate_passed"),
        (True, 65, 24.0, "win32", "cpu", "frame_count_exceeds_limit"),
        (True, 59, 9.99, "win32", "cpu", "insufficient_free_vram"),
        (True, 59, None, "win32", "cpu", "free_vram_unavailable"),
        (True, 59, math.nan, "win32", "cpu", "free_vram_unavailable"),
        (True, 59, math.inf, "win32", "cpu", "free_vram_unavailable"),
        (True, 59, 20.0, "linux", "cpu", "unsupported_platform"),
    ],
)
def test_cache_placement_is_opt_in_and_aborts_to_cpu_when_bounds_are_unproven(
    runner: ModuleType,
    opt_in: bool,
    frames: int,
    free_gib: float | None,
    platform: str,
    expected_mode: str,
    expected_reason: str,
) -> None:
    offload, info = runner.select_kv_cache_mode(
        opt_in=opt_in,
        frame_count=frames,
        free_cuda_gib=free_gib,
        platform=platform,
    )
    assert offload is (expected_mode == "cpu")
    assert info["mode"] == expected_mode
    assert info["reason"].split(":")[0] == expected_reason
    assert info["fallback"] is (opt_in and offload)
    assert info["requested"] == ("device" if opt_in else "cpu")
    if free_gib is None or not math.isfinite(free_gib):
        assert info["freeCudaGiB"] is None
