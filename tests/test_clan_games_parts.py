"""The Clan Games' parts (farmbot/clangamesparts), moved out of
farmbot/tasks/clan_games.py: what tests and live test scripts replace on
farmbot.tasks.clan_games still reaches the code that reads it."""

import dis
import types
from pathlib import Path

import pytest

from farmbot.tasks import clan_games

PARTS = sorted(p for p in (Path(__file__).parent.parent / "farmbot" / "clangamesparts").glob("*.py")
               if p.stem != "__init__")
# Replaced on farmbot.tasks.clan_games itself: code reading one stays in clan_games.py (add to these when a test
# replaces another).
REPLACED = {
    "_choose", "_close_popup", "_glyph_fraction", "_green", "_ocr", "_open_tile", "_show_page", "_title",
    "catch_note", "close_board", "collect_rewards", "going", "note_says", "open_board", "phase", "play",
    "read_board", "read_going", "read_popup", "read_progress", "read_score", "read_tiles", "ready", "stuck_after",
    "tell"}


def _read(code):
    """The module's names ``code`` reads (not a local of the same name: Memory.load has its own ``going``)."""
    for i in dis.get_instructions(code):
        if i.opname in ("LOAD_GLOBAL", "LOAD_NAME"):
            yield i.argval
    for part in code.co_consts:
        if isinstance(part, types.CodeType):
            yield from _read(part)


@pytest.mark.parametrize("path", PARTS, ids=lambda p: p.stem)
def test_a_part_reads_no_name_replaced_on_the_clan_games_module(path):
    read = set(_read(compile(path.read_text(encoding="utf-8"), str(path), "exec")))
    assert not read & REPLACED, f"clan_games.{read & REPLACED} replaced in a test wouldn't reach {path.name}"


def test_every_name_replaced_is_still_on_the_clan_games_module():
    assert not [name for name in REPLACED if not hasattr(clan_games, name)]
