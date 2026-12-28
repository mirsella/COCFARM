"""The battle's parts (farmbot/attackparts), moved out of
farmbot/tasks/attack.py: what tests and live test scripts replace on
farmbot.tasks.attack still reaches the code that reads it."""

import ast
from pathlib import Path

import pytest

from farmbot.tasks import attack

PARTS = sorted(p for p in (Path(__file__).parent.parent / "farmbot" / "attackparts").glob("*.py") if p.stem != "__init__")
# Replaced on farmbot.tasks.attack itself: code reading one stays in attack.py (add to these when a test replaces
# another).
REPLACED = {
    "BASE_SCREENS", "HERO_LEAD_WAIT", "LOOT_SCREENS", "RESULT_SCREENS", "_bar_cards", "_cards_like",
    "_placed_on_show", "_raw_bar", "_wait", "_wait_for_result", "army_kind", "attack", "bar_fits",
    "button_row_top", "cast_at", "cast_one", "cast_quakes", "cast_round_rim", "damage_font", "deploy_edges",
    "finish_battle", "fixed_lines", "hero_likeness", "hero_pictures", "loot_front", "loot_left",
    "name_heroes", "pick_reward", "place_reward_troops", "place_single", "place_singles", "quake_cards",
    "read_army_and_base", "read_count", "refind_card", "scroll_bar", "speed_up", "took_reward", "totem_cards",
    "view_change", "warden_card"}


@pytest.mark.parametrize("path", PARTS, ids=lambda p: p.stem)
def test_a_part_reads_no_name_replaced_on_the_attack_module(path):
    read = {n.id for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    assert not read & REPLACED, f"attack.{read & REPLACED} replaced in a test wouldn't reach {path.name}"


def test_every_name_replaced_is_still_on_the_attack_module():
    assert not [name for name in REPLACED if not hasattr(attack, name)]
