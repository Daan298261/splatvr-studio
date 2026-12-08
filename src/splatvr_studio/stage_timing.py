"""Stage durations measured locally, with no guesses for a first reconstruction."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

from .checkpoints import write_json_atomic
from .local_files import local_path
from .progress import STAGES, duration, timing_history_path

BEFORE_ENGINE = {
    "verify_sources": "Verify source files",
    "verify_engine": "Verify engine files",
    "check_checkpoint": "Check checkpoint compatibility",
    "stage_sources": "Prepare source media",
    "prepare_engine": "Prepare engine and settings",
    "start_engine": "Start engine",
}
AFTER_ENGINE = {"publish_outputs": "Validate and publish outputs"}
NATIVE_PHASES = {
    **STAGES,
    "Created": "Engine input validation",
    "Exporting": "Engine export",
}


def profile_path(project: Path, settings: tuple[object, ...]) -> Path | None:
    """Compare only this project's current manifest, location and run settings."""
    try:
        project = local_path(project)
        content = local_path(project / "project.json").read_bytes()
    except (OSError, ValueError):
        return None
    h = hashlib.sha256(repr((str(project), settings)).encode("utf-8"))
    h.update(content)
    return timing_history_path().with_name("stage-timings-v1") / f"{h.hexdigest()}.json"


def _clean(value: object) -> dict[str, float]:
    if not isinstance(value, dict):
        return {}
    allowed = BEFORE_ENGINE.keys() | NATIVE_PHASES.keys() | AFTER_ENGINE.keys()
    return {
        key: float(seconds)
        for key, seconds in value.items()
        if key in allowed
        and type(seconds) in (float, int)
        and math.isfinite(seconds)
        and seconds > 0
    }


def read_measurements(path: Path | None) -> dict[str, float]:
    if path is None:
        return {}
    try:
        return _clean(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {}


def save_measurements(path: Path | None, seconds: dict[str, float]) -> None:
    if path is not None and (valid := _clean(seconds)):
        write_json_atomic(path, valid)


@dataclass
class StageTimings:
    previous: dict[str, float] = field(default_factory=dict)
    observed: dict[str, float] = field(default_factory=dict)
    current: str = ""
    started: float = 0.0
    resumed: bool = False
    stopped: tuple[str, float] | None = None
    output: str = "both"

    def begin(self, name: str, now: float) -> None:
        if name != self.current:
            self.finish(now)
            self.current, self.started = name, now

    def finish(self, now: float) -> None:
        if self.current and now >= self.started:
            elapsed = now - self.started
            self.observed[self.current] = self.observed.get(self.current, 0) + elapsed
        self.current = ""

    def interrupt(self, now: float) -> None:
        if self.current:
            self.stopped = (self.current, max(0.0, now - self.started))
            self.current = ""

    def lines(self, now: float, *, live_remaining: float | None = None) -> str:
        lines = ["Step times (estimates are from the last matching run)"]
        steps = {**BEFORE_ENGINE, **NATIVE_PHASES, **AFTER_ENGINE}
        for key, default_label in steps.items():
            label = default_label
            if key == "check_checkpoint" and not self.resumed:
                continue
            if key == "TrainingSplats" and self.output == "cloud":
                if key not in self.previous and key not in self.observed and key != self.current:
                    continue
                label = "Training image preparation"
            historical = self.previous.get(key)
            if key == self.current:
                elapsed = max(0.0, now - self.started)
                if live_remaining is not None:
                    estimate = f"~{duration(live_remaining)} remaining (live)"
                elif historical is None:
                    estimate = "no estimate yet"
                elif elapsed >= historical:
                    estimate = f"past previous {duration(historical)}"
                else:
                    estimate = f"~{duration(historical - elapsed)} remaining"
                text = f"{duration(elapsed)} elapsed · {estimate}"
            elif self.stopped and self.stopped[0] == key:
                text = f"interrupted after {duration(self.stopped[1])}"
            elif key in self.observed:
                text = f"{duration(self.observed[key])} measured"
            elif historical is not None:
                text = f"~{duration(historical)} estimated"
            else:
                text = "not measured yet"
            lines.append(f"{label}: {text}")
        return "\n".join(lines)
