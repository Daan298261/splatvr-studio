"""LING-02 gates that still have to be run on the reference machine.

# TODO: none of these gates are executed here. A row must stay ``todo`` until
# the named measurement exists. Do not mark LING-02 verified from this module.
"""

from __future__ import annotations

GATES: tuple[tuple[str, str], ...] = (
    (
        "reference-geometry",
        "Compare learned poses and points with the COLMAP reference on the Windows fixture.",
    ),
    (
        "long-sequence",
        "Run a long sequence to completion and record peak VRAM.",
    ),
    (
        "same-stage-performance",
        "Time v1 and v2 alone, then in the one-GPU queue, on the studio PC.",
    ),
    (
        "360-rig",
        "LingBot stays perspective-only until a 360° path is validated. 360° runs use OOOSplat.",
    ),
    (
        "export",
        "Learned scenes ship in the Vive package. They are not COLMAP-aligned scene ZIPs.",
    ),
    (
        "air-gap",
        "After install, repeat a run with the network disconnected.",
    ),
    (
        "redistribution",
        "Finish the checkpoint licence review before any copy leaves this machine.",
    ),
)


def gate_report() -> list[dict[str, str]]:
    """Every gate is still to do."""
    return [{"id": name, "status": "todo", "detail": detail} for name, detail in GATES]
