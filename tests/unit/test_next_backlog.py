import json
from pathlib import Path

import pytest

from splatvr_studio.lingbot_gates import gate_report
from splatvr_studio.method_card import card, describe
from splatvr_studio.poc_evidence import evidence, write_evidence
from splatvr_studio.pose_diagnostics import explain, outcome_grade
from splatvr_studio.prerequisites import GODOT_SHA512, verify_godot_archive
from splatvr_studio.sources import plan_sets
from splatvr_studio.steamvr_dropin import write_dropin


def test_method_card_shows_grade_resolution_ai_and_time() -> None:
    ooo = card("ooosplat", "ultra")
    learned = card("lingbot-map", "ultra")
    assert ooo["grade"] == "good"
    assert learned["grade"] == "fair"
    assert "2560" in str(ooo["resolution"])
    assert ooo["aiEnhancement"] == "off"
    assert str(ooo["estimate"]).startswith("about")
    text = describe(["ooosplat", "lingbot-map", "lingbot-map-v2"], "ultra")
    assert "Good" in text and "Fair" in text and "AI enhancement off" in text


def test_registration_grade_tells_the_operator_what_to_recapture() -> None:
    assert outcome_grade(8, 10, 0) == "good"
    assert outcome_grade(7, 10, 0) == "fair"
    assert outcome_grade(1, 10, 0) == "bad"
    assert "overlap" in " ".join(explain(2, 10, 1))


def test_lingbot_gates_and_poc_evidence_stay_open(tmp_path: Path) -> None:
    assert {row["status"] for row in gate_report()} == {"todo"}
    assert len(gate_report()) == 7
    document = evidence()
    assert document["stakeholderDecision"] is None
    assert document["headsetPass"] is False
    path = write_evidence(tmp_path / "evidence.json")
    assert json.loads(path.read_text(encoding="utf-8"))["headsetPass"] is False


def test_steamvr_dropin_is_a_copyable_folder(tmp_path: Path) -> None:
    scene = tmp_path / "scene"
    scene.mkdir()
    (scene / "scene.ply").write_bytes(b"ply-bytes")
    (scene / "vive-scene.json").write_text(
        json.dumps({"captureHeightM": 1.65}), encoding="utf-8"
    )
    folder = write_dropin(scene, tmp_path / "SplatVR-Room")
    manifest = json.loads((folder / "steamvr" / "splatvr.vrmanifest").read_text(encoding="utf-8"))
    app = manifest["applications"][0]
    assert app["app_key"] == "splatvr.studio.room"
    assert app["strings"]["en_us"]["name"] == "SplatVR Room"
    script = (folder / "Open-in-SteamVR.bat").read_text(encoding="utf-8")
    assert "SteamVR" in script and "SPLATVR_GODOT" in script
    readme = (folder / "README.txt").read_text(encoding="utf-8")
    assert "base stations" in readme and "GDGS" in readme
    assert (folder / "viewer" / "project.godot").is_file()
    assert (folder / "viewer" / "scene.ply").read_bytes() == b"ply-bytes"


def test_godot_pin_rejects_a_different_archive(tmp_path: Path) -> None:
    archive = tmp_path / "Godot.zip"
    archive.write_bytes(b"not-the-release")
    with pytest.raises(ValueError, match="SHA-512"):
        verify_godot_archive(archive)
    assert len(GODOT_SHA512) == 128


def test_mixed_folder_plans_videos_and_photos(tmp_path: Path) -> None:
    folder = tmp_path / "capture"
    folder.mkdir()
    (folder / "walk.mp4").write_bytes(b"video")
    (folder / "a.jpg").write_bytes(b"a")
    (folder / "b.jpeg").write_bytes(b"b")
    (folder / "notes.txt").write_text("ignore", encoding="utf-8")
    kinds = [kind for kind, _label, _files in plan_sets([folder], recursive=True)]
    assert kinds == ["video", "images"]
