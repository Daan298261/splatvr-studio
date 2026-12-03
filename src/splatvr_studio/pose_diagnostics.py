"""Turn a finished registration report into an actionable grade and next step.

PIPE-01: low overlap, a disconnected clip, or too few views should say what to
recapture. This does not re-run COLMAP.
"""

from __future__ import annotations


def outcome_grade(registered: int, candidate: int, unaligned: int) -> str:
    """``good``, ``fair`` or ``bad`` for this result, separate from the method card."""
    if candidate <= 0 or registered < 2 or unaligned > 0:
        return "bad"
    ratio = registered / candidate
    if ratio < 0.5:
        return "bad"
    if ratio < 0.8:
        return "fair"
    return "good"


def explain(registered: int, candidate: int, unaligned: int) -> list[str]:
    """Short instructions. Empty only when the registration looks usable."""
    grade = outcome_grade(registered, candidate, unaligned)
    if grade == "good":
        return ["Registration covers most of the views."]
    notes: list[str] = []
    if registered < 2:
        notes.append(
            "Not enough views registered to train a room. Add overlapping photos or a longer clip."
        )
    elif candidate > 0 and registered / candidate < 0.5:
        notes.append(
            "Fewer than half the views registered. Recapture with slower motion and more overlap."
        )
    elif candidate > 0 and registered / candidate < 0.8:
        notes.append("Coverage is thin. Walk the missing parts of the room and run again.")
    if unaligned:
        notes.append(
            f"{unaligned} clip(s) did not join the scene. Each clip needs overlap with the others."
        )
    return notes
