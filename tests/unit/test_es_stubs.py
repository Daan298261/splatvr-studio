"""Unit tests for the es_stubs static-analysis gate."""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_ES_STUBS = _REPO_ROOT / "scripts" / "quality" / "es_stubs.py"


def _load_es_stubs() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("es_stubs", _ES_STUBS)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_untracked_work_item_comment_is_stub() -> None:
    es = _load_es_stubs()
    sample = "def f():\n    pass  # TO" + "DO: fix later\n"
    findings = es.scan_file("src/widget.py", sample)
    assert any(f.rule == "untracked-todo" for f in findings)


def test_ticket_referenced_work_item_is_allowed() -> None:
    es = _load_es_stubs()
    keyword = es._WORK_ITEM_KEYWORDS[0]
    sample = f"def f():\n    pass  # {keyword}(#99) tracked\n"
    findings = es.scan_file("src/widget.py", sample)
    assert not any(f.rule == "untracked-todo" for f in findings)


def test_empty_work_item_macro_is_stub() -> None:
    es = _load_es_stubs()
    keyword = es._WORK_ITEM_KEYWORDS[0]
    sample = f"fn main() {{ {keyword}(); }}\n"
    findings = es.scan_file("src/main.rs", sample)
    assert any(f.rule == "not-implemented" for f in findings)
