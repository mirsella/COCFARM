"""The Build list's parts (farmbot/buildlistparts), moved out of
farmbot/tasks/build_list.py: what tests and live test scripts replace on
farmbot.tasks.build_list still reaches the code that reads it."""

import ast
from pathlib import Path

import pytest

from farmbot.tasks import build_list

PARTS = sorted(p for p in (Path(__file__).parent.parent / "farmbot" / "buildlistparts").glob("*.py")
               if p.stem != "__init__")
# Replaced on farmbot.tasks.build_list itself: code reading one stays in build_list.py (add to these when a test replaces
# another).
REPLACED = {
    "LIST_SCREENS", "_set_filter", "list_ends_here", "list_still", "price_affordable", "priced", "rows",
    "set_filter", "settle_list"}


@pytest.mark.parametrize("path", PARTS, ids=lambda p: p.stem)
def test_a_part_reads_no_name_replaced_on_the_build_list_module(path):
    read = {n.id for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    assert not read & REPLACED, f"build_list.{read & REPLACED} replaced in a test wouldn't reach {path.name}"


def test_every_name_replaced_is_still_on_the_build_list_module():
    assert not [name for name in REPLACED if not hasattr(build_list, name)]
