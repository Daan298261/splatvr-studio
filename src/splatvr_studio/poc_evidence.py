"""Local record of what a headset session still has to prove.

# TODO: AT-20 is a person's go/no-go. This file must not invent that signature.
# TODO: POC-03 stays open until the physical Vive pass is recorded.
"""

from __future__ import annotations

import json
from pathlib import Path


def evidence() -> dict[str, object]:
    return {
        "schemaVersion": 1,
        "stakeholderDecision": None,
        "headsetPass": False,
        "software": {
            "vivePackage": "unit-tested",
            "steamvrDropin": "unit-tested",
            "godotBinary": "not bundled",
            "gdgsRaster": "todo",
        },
        "open": ["POC-03", "AT-03", "AT-12", "AT-19", "AT-20", "VR-01"],
    }


def write_evidence(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(evidence(), indent=2) + "\n", encoding="utf-8")
    return path
