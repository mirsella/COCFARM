"""The upgrades' parts (farmbot/upgradeparts), moved out of
farmbot/tasks/upgrade.py: what tests and live test scripts replace on
farmbot.tasks.upgrade still reaches the code that reads it."""

import ast
from pathlib import Path

import pytest

from farmbot.tasks import upgrade

PARTS = sorted(p for p in (Path(__file__).parent.parent / "farmbot" / "upgradeparts").glob("*.py")
               if p.stem != "__init__")
# Replaced on farmbot.tasks.upgrade itself: code reading one stays in upgrade.py (add to these when a test replaces
# another).
REPLACED = {
    "_buildings", "_free_buildings", "_in_order", "_leave", "_list_open", "_none_picked", "_none_picked_lately",
    "_open", "_open_list", "_pets", "_research", "_spend", "busy", "close_all_windows", "deselect", "equipment",
    "find_row", "first_affordable", "forget_filters", "free_builders", "free_lab", "free_rows", "goblins",
    "list_shown", "open_tab", "picked_rows", "place_free", "set_filter", "tab_free", "top_row_affordable",
    "town_hall_row", "upgradable_names", "upgrade", "upgrade_builder_base"}


@pytest.mark.parametrize("path", PARTS, ids=lambda p: p.stem)
def test_a_part_reads_no_name_replaced_on_the_upgrade_module(path):
    read = {n.id for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    assert not read & REPLACED, f"upgrade.{read & REPLACED} replaced in a test wouldn't reach {path.name}"


def test_every_name_replaced_is_still_on_the_upgrade_module():
    assert not [name for name in REPLACED if not hasattr(upgrade, name)]
