"""Planning card for each reconstruction method.

Grades come from the LING-01 comparison, not from the clip that is about to run.
Times are scaled from one measured Brush run so the desktop can show an estimate
before a job starts. A longer clip takes longer than that estimate.
"""

from __future__ import annotations

from .lingbot import QUALITY_PRESETS

# Preview22, 30-second 360° clip, balanced preset: Brush took about 7573 seconds.
MEASURED_BRUSH_SECONDS = 7573.0
MEASURED_STEPS = 15_000
MEASURED_NOTE = (
    "Time is an estimate scaled from the Preview22 30-second 360° balanced run "
    "(Brush about 7573 s). A longer clip takes longer."
)

METHODS: dict[str, dict[str, str]] = {
    "ooosplat": {
        "label": "OOOSplat",
        "grade": "good",
        "reason": "Reference COLMAP poses. LING-01 found this more consistent than LingBot-Map.",
        "inference": "native frames",
    },
    "lingbot-map": {
        "label": "LingBot-Map",
        "grade": "fair",
        "reason": "Learned poses have no SfM evidence. Inspect the scene before trusting it.",
        "inference": "518 px",
    },
    "spirula": {
        "label": "Spirulae-Splat",
        "grade": "experimental",
        "reason": "COLMAP poses and point cloud, local Vulkan splat trainer.",
        "inference": "native frames",
    },
    "lingbot-map-v2": {
        "label": "LingBot-Map v2",
        "grade": "fair",
        "reason": "Separate learned model. It has not been timed on this machine yet.",
        "inference": "512x288",
    },
}


def format_duration(seconds: float) -> str:
    minutes = max(1, round(seconds / 60))
    if minutes < 90:
        return f"about {minutes} min"
    return f"about {minutes / 60:.1f} h"


def estimate_seconds(method: str, quality: str) -> float:
    """Brush time scaled by training steps, plus a small inference allowance."""
    steps = QUALITY_PRESETS[quality].total_steps
    brush = MEASURED_BRUSH_SECONDS * steps / MEASURED_STEPS
    if method == "lingbot-map":
        return brush + 6.0
    if method == "lingbot-map-v2":
        # TODO: replace this allowance once a v2 run has been timed on the studio PC.
        return brush + 30.0
    return brush


def card(method: str, quality: str) -> dict[str, object]:
    spec = METHODS[method]
    preset = QUALITY_PRESETS[quality]
    if method == "spirula":
        return {
            "method": method,
            "label": spec["label"],
            "grade": spec["grade"],
            "reason": spec["reason"],
            "resolution": "COLMAP frames",
            "aiEnhancement": "off",
            "estimate": "no general estimate",
            "estimateSeconds": None,
        }
    seconds = estimate_seconds(method, quality)
    return {
        "method": method,
        "label": spec["label"],
        "grade": spec["grade"],
        "reason": spec["reason"],
        "resolution": f"Brush up to {preset.max_resolution} px; inference {spec['inference']}",
        "aiEnhancement": "off",
        "estimate": format_duration(seconds),
        "estimateSeconds": seconds,
    }


def describe(methods: list[str], quality: str) -> str:
    """One block the desktop can show for every selected method."""
    lines: list[str] = []
    for method in methods:
        row = card(method, quality)
        lines.append(
            f"{row['label']}: {str(row['grade']).capitalize()} · {row['resolution']} · "
            f"AI enhancement {row['aiEnhancement']} · {row['estimate']}"
        )
        lines.append(str(row["reason"]))
    if not lines:
        lines.append("Select a reconstruction method.")
    lines.append("AI enhancement is off. Ultra is the highest training preset.")
    lines.append(MEASURED_NOTE)
    return "\n".join(lines)
