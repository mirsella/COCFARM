"""The village chores' parts (farmbot/villageparts), moved out of
farmbot/tasks/village.py: what tests and live test scripts replace on
farmbot.tasks.village still reaches the code that reads it."""

import ast
from pathlib import Path

import pytest

from farmbot.tasks import village

PARTS = sorted(p for p in (Path(__file__).parent.parent / "farmbot" / "villageparts").glob("*.py") if p.stem != "__init__")
# Replaced on farmbot.tasks.village itself: code reading one stays in village.py (add to these when a test replaces
# another).
REPLACED = {
    "OBSTACLE_LOOKS", "REWARD_SCREENS", "WALL_SCREENS", "_keep_reward_screen", "_obstacle_payment",
    "_obstacle_view_offset", "_upgrade_walls", "another_device", "attack_despite_obstructed_layout", "chest_room",
    "clear_gravestones", "clear_popups", "close_ad", "close_all_windows", "close_rate_dialog", "collect_loot_cart",
    "collect_resources", "collect_treasury", "deselect", "free_builders", "in_chest_room", "leave_battle",
    "obstacles_on_map", "open_event_chests", "open_tab", "pick_reward", "recommended_card", "remove_home_obstacle",
    "reward_cards", "set_filter", "upgrade_walls"}


@pytest.mark.parametrize("path", PARTS, ids=lambda p: p.stem)
def test_a_part_reads_no_name_replaced_on_the_village_module(path):
    read = {n.id for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    assert not read & REPLACED, f"village.{read & REPLACED} replaced in a test wouldn't reach {path.name}"


def test_every_name_replaced_is_still_on_the_village_module():
    assert not [name for name in REPLACED if not hasattr(village, name)]
