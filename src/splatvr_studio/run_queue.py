"""Run reconstruction methods one at a time on a single GPU.

Each job is a callable that receives the shared ``RunControl``. A published result
stays published when a later job fails. A stop request does not start the next job.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from .native_process import RunControl

Job = Callable[[RunControl], object]
ORDER = ("ooosplat", "lingbot-map", "lingbot-map-v2", "spirula")


def ordered_methods(selected: Sequence[str], *, equirectangular: bool) -> list[str]:
    """OOOSplat, then LingBot-Map, then LingBot-Map v2. A 360° run keeps only OOOSplat."""
    names = set(selected)
    if equirectangular:
        names = {"ooosplat"}
    return [name for name in ORDER if name in names]


def run_queue(
    jobs: Sequence[Job],
    control: RunControl,
    on_published: Callable[[object], None],
) -> tuple[list[object], BaseException | None]:
    published: list[object] = []
    failure: BaseException | None = None
    for job in jobs:
        if control.stop.is_set():
            break
        try:
            report = job(control)
        except Exception as error:  # noqa: BLE001 - the caller decides how to surface it
            failure = error
            break
        published.append(report)
        on_published(report)
    return published, failure
