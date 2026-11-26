"""INST-02: the uninstaller clears Python bytecode but never user files."""

from __future__ import annotations

import re
from pathlib import Path

ISS = Path(__file__).resolve().parents[2] / "installer" / "windows" / "SplatVR.iss"


def test_uninstall_removes_only_bytecode_folders_then_empty_folders() -> None:
    script = ISS.read_text("utf-8")
    assert "procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);" in script
    assert "if CurUninstallStep = usPostUninstall then" in script
    assert "RemoveBytecode(ExpandConstant('{app}'));" in script
    # DelTree is reached only for __pycache__ folders that hold nothing but .pyc files.
    deltrees = re.findall(r"^.*DelTree\(.*$", script, re.MULTILINE)
    assert deltrees == ["            DelTree(Child, True, True, False)"]
    guard = script[: script.index("DelTree(Child")].rsplit("if ", 1)[1]
    assert "'__pycache__'" in guard and "OnlyBytecode(Child)" in guard
    assert "CompareText(ExtractFileExt(Item.Name), '.pyc') <> 0" in script
    # Junctions are never followed and folders are only removed when already empty.
    assert "(Item.Attributes and $400) = 0" in script
    assert "RemoveDir(Directory);" in script
    assert "[UninstallDelete]" not in script
