"""The window's parts (farmbot/guiparts), moved out of farmbot/gui.py:
farmbot.gui keeps every name, and what tests replace there still reaches the
code that reads it."""

import ast
import importlib
from pathlib import Path

import pytest

PARTS = sorted(p for p in (Path(__file__).parent.parent / "farmbot" / "guiparts").glob("*.py") if p.stem != "__init__")
# Replaced on farmbot.gui itself by tests: code reading one stays in gui.py (add to these when a test replaces another).
REPLACED = {"notice", "undo_notice", "Confirm", "ReviewDialog", "HAND_OFF_POLL"}


@pytest.mark.parametrize("path", PARTS, ids=lambda p: p.stem)
def test_a_part_reads_no_name_replaced_on_the_window_module(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    read = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    assert not read & REPLACED, f"farmbot.gui.{read & REPLACED} replaced in a test wouldn't reach {path.name}"


@pytest.mark.parametrize("path", PARTS, ids=lambda p: p.stem)
def test_every_name_a_part_defines_is_on_the_window_module(path):
    gui = pytest.importorskip("farmbot.gui")  # (needs PySide6)
    part = importlib.import_module(f"farmbot.guiparts.{path.stem}")
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        names = [node.name] if isinstance(node, (ast.ClassDef, ast.FunctionDef)) else \
            [t.id for t in ast.walk(node) if isinstance(t, ast.Name) and isinstance(t.ctx, ast.Store)]
        for name in set(names) - {"log"}:
            assert getattr(gui, name) is getattr(part, name), f"farmbot.gui.{name}"
