"""Report source membership in the pinned native multi-input COLMAP model."""

import re
from collections import Counter
from pathlib import Path

_CLIP_FRAME = re.compile(r"^b[0-9a-f]{32}_s(\d{4})_")


def clip_index(name: str, limit: int) -> int:
    match = _CLIP_FRAME.match(Path(name).name)
    if not match or int(match[1]) >= limit:
        raise ValueError("Could not associate a prepared frame with its source clip.")
    return int(match[1])


def alignment_report(model: Path, frames: Path, clip_names: list[str]) -> list[dict[str, object]]:
    limit = len(clip_names)
    candidates = Counter(
        clip_index(path.name, limit)
        for path in frames.rglob("*")
        if path.is_file() and path.suffix.lower() in {".jpg", ".jpeg", ".png"}
    )
    with (model / "images.txt").open(encoding="utf-8") as stream:
        records = (line for line in stream if not line.startswith("#"))
        sources = {
            int(fields[0]): clip_index(fields[9], limit)
            for row, _ in zip(records, records, strict=True)
            for fields in (row.split(maxsplit=9),)
        }
    registered = Counter(sources.values())
    connections: dict[int, set[int]] = {index: set() for index in registered}
    shared: Counter[int] = Counter()
    with (model / "points3D.txt").open(encoding="utf-8") as stream:
        for row in stream:
            if not row.strip() or row.startswith("#"):
                continue
            members = {sources[int(identifier)] for identifier in row.split()[8::2]}
            if len(members) > 1:
                shared.update(members)
                for member in members:
                    connections[member].update(members - {member})
    if registered:
        pending = {next(iter(registered))}
        linked: set[int] = set()
        while pending:
            member = pending.pop()
            linked.add(member)
            pending.update(connections[member] - linked)
        if linked != registered.keys():
            raise ValueError("Registered clips lack shared feature tracks in one connected model.")
    return [
        {
            "clip": name,
            "candidateViews": candidates[index],
            "registeredViews": registered[index],
            "crossClipTracks": shared[index],
            "status": "registered" if registered[index] else "unaligned",
        }
        for index, name in enumerate(clip_names)
    ]
