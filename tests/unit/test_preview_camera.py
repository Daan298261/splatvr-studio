from pathlib import Path

import pytest

from splatvr_studio.preview_camera import camera_view


def test_uses_best_registered_camera_and_positive_depth(tmp_path: Path) -> None:
    (tmp_path / "cameras.txt").write_text(
        "# Cameras\n1 SIMPLE_RADIAL 800 600 300 400 300 0\n", encoding="utf-8"
    )
    (tmp_path / "images.txt").write_text(
        "# Images\n"
        "1 1 0 0 0 0 0 0 1 few.jpg\n0 0 1\n"
        "2 1 0 0 0 1 0 0 1 best.jpg\n0 0 1 1 2 2 3 4 -1\n",
        encoding="utf-8",
    )
    (tmp_path / "points3D.txt").write_text(
        "1 0 0 3 0 0 0 0\n2 0 0 5 0 0 0 0\n3 0 0 -9 0 0 0 0\n", encoding="utf-8"
    )
    view = camera_view(tmp_path)
    assert view["target"] == [1, 0, 4]
    assert view["distance"] == 4
    assert view["fov"] == pytest.approx(90)
    assert view["yaw"] in (-180, 180)


def test_rejects_empty_registered_model(tmp_path: Path) -> None:
    (tmp_path / "images.txt").write_text("# Empty\n", encoding="utf-8")
    with pytest.raises(ValueError, match="registered camera"):
        camera_view(tmp_path)
    with pytest.raises(ValueError, match="registered front cube face"):
        camera_view(tmp_path, panorama=True)


def test_preserves_roll_and_uses_vertical_focal_length(tmp_path: Path) -> None:
    (tmp_path / "cameras.txt").write_text("2 PINHOLE 800 600 700 300 400 300\n", encoding="utf-8")
    (tmp_path / "images.txt").write_text(
        "1 0.7071067811865476 0 0 0.7071067811865476 0 0 0 2 tilted.jpg\n0 0 1\n",
        encoding="utf-8",
    )
    (tmp_path / "points3D.txt").write_text("1 0 0 4 0 0 0 0\n", encoding="utf-8")
    view = camera_view(tmp_path)
    assert view["target"] == pytest.approx([0, 0, 4])
    assert view["roll"] == pytest.approx(-90)
    assert view["fov"] == pytest.approx(90)


def test_rejects_geometry_behind_registered_camera(tmp_path: Path) -> None:
    (tmp_path / "images.txt").write_text("1 1 0 0 0 0 0 0 1 image.jpg\n0 0 1\n", encoding="utf-8")
    (tmp_path / "points3D.txt").write_text("1 0 0 -1 0 0 0 0\n", encoding="utf-8")
    with pytest.raises(ValueError, match="No visible sparse geometry"):
        camera_view(tmp_path)


def test_panorama_preview_uses_front_face_without_training_tracks(tmp_path: Path) -> None:
    (tmp_path / "cameras.txt").write_text("2 PINHOLE 512 512 256 256 256 256\n", encoding="utf-8")
    (tmp_path / "images.txt").write_text(
        "1 0 0 1 0 0 0 0 2 frame_0000000000/back.png\n\n"
        "2 1 0 0 0 1 0 0 2 frame_0000000000/front.png\n\n"
        "3 1 0 0 0 2 0 0 2 frame_0000000001/front.png\n\n",
        encoding="utf-8",
    )
    (tmp_path / "points3D.txt").write_text("1 0 0 4 0 0 0 0\n", encoding="utf-8")
    assert camera_view(tmp_path, panorama=True)["target"] == [1, 0, 4]
    with pytest.raises(ValueError, match="sparse tracks"):
        camera_view(tmp_path)


def test_panorama_preview_uses_another_face_if_front_has_no_visible_points(tmp_path: Path) -> None:
    (tmp_path / "cameras.txt").write_text("2 PINHOLE 512 512 256 256 256 256\n", encoding="utf-8")
    (tmp_path / "images.txt").write_text(
        "1 1 0 0 0 0 0 0 2 frame_0000000000/front.png\n\n"
        "2 0 0 1 0 0 0 0 2 frame_0000000000/back.png\n\n",
        encoding="utf-8",
    )
    (tmp_path / "points3D.txt").write_text("1 0 0 -4 0 0 0 0\n", encoding="utf-8")
    assert camera_view(tmp_path, panorama=True)["target"] == [0, 0, -4]
