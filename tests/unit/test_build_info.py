"""Build identity follows the installed app even when the file is renamed."""

import plistlib
from pathlib import Path

from splatvr_studio.build_info import bundle_build


def test_bundle_build_reads_packaged_version(tmp_path: Path) -> None:
    contents = tmp_path / "Renamed studio.app" / "Contents"
    script = contents / "Resources" / "scripts" / "desktop.py"
    script.parent.mkdir(parents=True)
    (contents / "Info.plist").write_bytes(
        plistlib.dumps({"CFBundleVersion": "3", "CFBundleShortVersionString": "0.1.0"})
    )
    assert bundle_build(script) == "3 · v0.1.0"


def test_invalid_or_unbundled_metadata_does_not_invent_version(tmp_path: Path) -> None:
    contents = tmp_path / "SplatVR Studio.app" / "Contents"
    script = contents / "Resources" / "scripts" / "desktop.py"
    script.parent.mkdir(parents=True)
    assert bundle_build(script) is None
    (contents / "Info.plist").write_bytes(plistlib.dumps({"CFBundleVersion": "latest"}))
    assert bundle_build(script) is None
    assert bundle_build(tmp_path / "scripts" / "desktop.py") is None
