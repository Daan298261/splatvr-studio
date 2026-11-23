import sys
from pathlib import Path

import pytest

from splatvr_studio.local_files import local_path


@pytest.mark.skipif(sys.platform != "win32", reason="Alternate streams are Windows-specific")
def test_rejects_alternate_data_stream_before_access(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="ordinary local filename"):
        local_path(tmp_path / "base.mp4:clip.mov")


def test_rejects_symlink_before_access(tmp_path: Path) -> None:
    link = tmp_path / "link"
    try:
        link.symlink_to(tmp_path, target_is_directory=True)
    except OSError as error:
        pytest.skip(f"Creating symlinks is unavailable: {error}")
    with pytest.raises(ValueError, match="without links"):
        local_path(link / "never-opened.mp4")
