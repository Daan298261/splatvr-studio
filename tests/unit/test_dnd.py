import sys
import tkinter
from pathlib import Path

from splatvr_studio import dnd


def test_split_sources_accepts_videos_photos_and_folders(tmp_path: Path) -> None:
    folder = tmp_path / "set"
    folder.mkdir()
    files = [tmp_path / name for name in ("a.MP4", "b.mov", "c.jpg", "d.PNG", "e.txt", "f.heic")]
    for path in files:
        path.write_bytes(b"x")
    usable, refused = dnd.split_sources([*files, folder, tmp_path / "missing.mp4"])
    assert usable == [*files[:4], folder]
    assert refused == [files[4], files[5], tmp_path / "missing.mp4"]


def test_refusal_text_names_the_first_files() -> None:
    text = dnd.refusal_text([Path(f"x{index}.txt") for index in range(7)])
    assert "x0.txt" in text and "x4.txt" in text and "x5.txt" not in text
    assert "and 2 more" in text and "MP4 or MOV" in text


def test_enable_is_false_without_tkdnd(tmp_path: Path) -> None:
    interpreter = tkinter.Tcl()
    assert dnd.enable(interpreter, folders=[tmp_path / "nothing"]) is False


def test_installed_layout_is_searched_first() -> None:
    folders = dnd.tkdnd_folders()
    assert folders[0].parts[-2:] == ("vendor", "tkdnd")
    if sys.platform == "darwin":
        assert any(folder.name.startswith("osx-") for folder in folders)
