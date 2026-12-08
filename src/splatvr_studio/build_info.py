"""Read the build identity from the app bundle, independent of its install name."""

import plistlib
import re
from pathlib import Path

BUILD_NUMBER = re.compile(r"[0-9]{1,4}(?:\.[0-9]{1,2}){0,2}")
VERSION = re.compile(r"[0-9]{1,5}(?:\.[0-9]{1,5}){0,2}")


def bundle_build(script: Path) -> str | None:
    """Load CFBundleVersion for a desktop script embedded in a macOS app."""
    script = script.resolve()
    if len(script.parents) < 4:
        return None
    scripts, resources, contents, app = script.parents[:4]
    if (
        scripts.name != "scripts"
        or resources.name != "Resources"
        or contents.name != "Contents"
        or app.suffix != ".app"
    ):
        return None
    try:
        with (contents / "Info.plist").open("rb") as stream:
            meta = plistlib.load(stream)
    except (OSError, ValueError, plistlib.InvalidFileException):
        return None
    if not isinstance(meta, dict):
        return None
    number, version = meta.get("CFBundleVersion"), meta.get("CFBundleShortVersionString")
    if not isinstance(number, str) or not BUILD_NUMBER.fullmatch(number):
        return None
    if isinstance(version, str) and VERSION.fullmatch(version):
        return f"{number} · v{version}"
    return number
