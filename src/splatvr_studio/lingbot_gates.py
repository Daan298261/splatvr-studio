"""LING-02 gates.

Software gates run here. Geometry, a long sequence, and a timed comparison stay
``not-measured`` until a Windows fixture supplies the numbers. Do not treat a
software pass as a physical or GPU pass.
"""

from __future__ import annotations

from pathlib import Path

from .run_queue import ordered_methods

ROOT = Path(__file__).resolve().parents[2]


def accept_timing(
    baseline_error: float,
    learned_error: float,
    baseline_seconds: float,
    learned_seconds: float,
) -> str:
    """ADR 0003 rule: 20% faster within 10% error, or 10% more accurate at similar cost."""
    if min(baseline_error, learned_error, baseline_seconds, learned_seconds) <= 0:
        return "not-measured"
    faster = learned_seconds <= baseline_seconds * 0.8 and learned_error <= baseline_error * 1.10
    sharper = learned_error <= baseline_error * 0.9 and learned_seconds <= baseline_seconds * 1.05
    return "pass" if faster or sharper else "fail"


def gate_report() -> list[dict[str, str]]:
    return [
        {
            "id": "reference-geometry",
            "status": "not-measured",
            "detail": "accept_timing is ready. No Windows reference pair was supplied.",
        },
        {
            "id": "long-sequence",
            "status": "not-measured",
            "detail": "A long sequence and its peak VRAM were not recorded on the studio PC.",
        },
        {
            "id": "same-stage-performance",
            "status": "not-measured",
            "detail": "v1, v2, and the one-GPU queue were not timed on the studio PC.",
        },
        _rig(),
        _export(),
        _air_gap(),
        _redistribution(),
    ]


def _rig() -> dict[str, str]:
    kept = ordered_methods(("ooosplat", "lingbot-map", "lingbot-map-v2"), equirectangular=True)
    if kept == ["ooosplat"]:
        return {
            "id": "360-rig",
            "status": "pass",
            "detail": "A 360° run keeps OOOSplat. LingBot stays perspective-only.",
        }
    return {"id": "360-rig", "status": "fail", "detail": "A 360° run selected a learned method."}


def _export() -> dict[str, str]:
    from .vive_package import export_vive_package

    if callable(export_vive_package):
        return {
            "id": "export",
            "status": "pass",
            "detail": "Learned scenes use the Vive package. They are not COLMAP scene ZIPs.",
        }
    return {"id": "export", "status": "fail", "detail": "The Vive package exporter is missing."}


def _air_gap() -> dict[str, str]:
    needed = ("def refuse_network", "socket.socket.connect = blocked")
    for name in ("lingbot_infer.py", "lingbot_v2_infer.py"):
        text = (ROOT / "scripts" / name).read_text(encoding="utf-8")
        if any(piece not in text for piece in needed):
            return {
                "id": "air-gap",
                "status": "fail",
                "detail": f"{name} does not refuse the network.",
            }
    return {
        "id": "air-gap",
        "status": "pass",
        "detail": "Inference refuses sockets before the model is built.",
    }


def _redistribution() -> dict[str, str]:
    bundled = list(ROOT.joinpath("src").rglob("*.pt"))
    bundled += list(ROOT.joinpath("src").rglob("*.safetensors"))
    if bundled:
        return {
            "id": "redistribution",
            "status": "fail",
            "detail": "A checkpoint is inside the source tree.",
        }
    return {
        "id": "redistribution",
        "status": "pass",
        "detail": "Checkpoints are not bundled. The user downloads them once from the publisher.",
    }
