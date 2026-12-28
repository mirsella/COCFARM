"""Bot's parts (farmbot/botparts), moved out of farmbot/bot.py: what tests
replace on farmbot.bot still reaches the code that reads it, and no method
hides another."""

import ast
from pathlib import Path

import pytest

from farmbot import bot

PARTS = sorted(p for p in (Path(__file__).parent.parent / "farmbot" / "botparts").glob("*.py") if p.stem != "__init__")
# Replaced on farmbot.bot itself by tests: code reading one stays in bot.py (add to these when a test replaces another).
REPLACED = {"ERROR_SCREENS_KEPT", "STARTUP_TIMEOUT", "view_shift", "off_centre"}


@pytest.mark.parametrize("path", PARTS, ids=lambda p: p.stem)
def test_a_part_reads_no_name_replaced_on_the_bot_module(path):
    read = {n.id for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))) if isinstance(n, ast.Name)}
    assert not read & REPLACED, f"farmbot.bot.{read & REPLACED} replaced in a test wouldn't reach {path.name}"


def test_no_two_parts_define_the_same_method():
    seen = {}
    for kind in bot.Bot.__mro__[:-1]:
        for name in vars(kind):
            if not name.startswith("__"):
                assert seen.setdefault(name, kind) is kind, f"{name}: in {seen[name].__name__} and {kind.__name__}"
