"""The builder base round's parts (farmbot/builderparts), moved out of
farmbot/tasks/builder.py: what tests and live test scripts replace on
farmbot.tasks.builder still reaches the code that reads it."""

import ast
from pathlib import Path

import pytest

from farmbot.tasks import builder

PARTS = sorted(p for p in (Path(__file__).parent.parent / "farmbot" / "builderparts").glob("*.py") if p.stem != "__init__")
# Replaced on farmbot.tasks.builder itself: code reading one stays in builder.py (add to these when a test replaces
# another).
REPLACED = {
    "_back_from_second_base", "_close_window", "_collect_in_view", "_drag", "_drop", "_find_now", "_find_scaled",
    "_finish", "_fire_abilities", "_home_loaded", "_opponent_found", "_to_second_base", "_upgrade_walls", "attack",
    "back_to_first_base", "base_centre", "boost_clock_tower", "bubbles", "clock_ready", "collect_elixir_cart",
    "collect_resources", "deploy_stage", "end_battle", "go_to_builder_base", "go_to_home_village", "hero_charges",
    "hero_out", "in_builder_base", "pick_corner", "restore_view", "stage_reset", "start_battle", "troop_count",
    "upgrade_walls", "view_shift"}


@pytest.mark.parametrize("path", PARTS, ids=lambda p: p.stem)
def test_a_part_reads_no_name_replaced_on_the_builder_module(path):
    read = {n.id for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    assert not read & REPLACED, f"builder.{read & REPLACED} replaced in a test wouldn't reach {path.name}"


def test_every_name_replaced_is_still_on_the_builder_module():
    assert not [name for name in REPLACED if not hasattr(builder, name)]
