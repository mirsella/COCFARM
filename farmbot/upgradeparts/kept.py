"""What's kept between rounds: rows passed over, picks not found, and how a list is best sorted."""

from __future__ import annotations

import logging

from farmbot.game import Game, T
from farmbot.tasks.build_list import Row, skip_key

log = logging.getLogger("farmbot.tasks.upgrade")  # (its lines keep the name they had in upgrade.py)

PASS_OVER_FOR = 3600.0  # seconds a row that wouldn't upgrade is passed over (not tapped again every round)
# After a whole list in a resource had none of the buildings picked that it
# covered, that list isn't looked through again (a page of names read at a
# time) for this long, unless the resource has grown by PICKED_MORE.
PICKED_NONE_FOR = 1800.0
PICKED_MORE = 1.25


def _none_picked(game: Game, looked_for: tuple, budget: dict[str, int]) -> None:
    """A whole list had none of the buildings picked that ``budget`` covered."""
    lately = game.__dict__.setdefault("none_picked", {})
    lately[looked_for] = (game.clock() + PICKED_NONE_FOR, sum(budget[r] for r in looked_for[1]))


def _none_picked_lately(game: Game, looked_for: tuple, budget: dict[str, int]) -> bool:
    """Whether that list had none lately, with about as much to spend."""
    lately = game.__dict__.get("none_picked", {})
    if looked_for not in lately:
        return False
    until, had = lately[looked_for]
    if game.clock() >= until or sum(budget[r] for r in looked_for[1]) >= had * PICKED_MORE:
        lately.pop(looked_for, None)
        return False
    return True


def _passed_over(game: Game) -> set[tuple]:
    """The rows that wouldn't upgrade in the last PASS_OVER_FOR seconds:
    (resource, price, look) each (see build_list.passed_over)."""
    rows_out = getattr(game, "unupgradable", None)
    if rows_out is None:
        return set()
    now = game.clock()
    for key in [k for k, until in rows_out.items() if until <= now]:
        del rows_out[key]
    return set(rows_out)


def _pass_over(game: Game, row: Row) -> None:
    rows_out = getattr(game, "unupgradable", None)
    if rows_out is not None:
        rows_out[skip_key(row)] = game.clock() + PASS_OVER_FOR


# A list's pages to the row last time, by sort, kept for a budget within
# this factor of the one then (the storages are full each time: about the same).
SORT_BUDGET_NEAR = 1.5


def _sort_for(game: Game, key: tuple, amount: int) -> str:
    """Cost Max or Cost Min for a list (``key``: village, kind, resource)
    and ``amount`` to spend: the end the row was fewer pages from last time.
    Nothing known: Cost Max (the row is at the top when most can be paid
    for); known only for one end, and that took 2 pages or more: the other
    end is tried once."""
    if not game.has(T.SORT_COST_MIN):
        return T.SORT_COST_MAX
    known = {sort: pages for sort, (pages, had) in game.__dict__.get("sort_pages", {}).get(key, {}).items()
             if had / SORT_BUDGET_NEAR <= amount <= had * SORT_BUDGET_NEAR}
    most, least = known.get(T.SORT_COST_MAX), known.get(T.SORT_COST_MIN)
    if most is None and least is None:
        choice = T.SORT_COST_MAX
    elif least is None:
        choice = T.SORT_COST_MIN if most >= 2 else T.SORT_COST_MAX
    elif most is None:
        choice = T.SORT_COST_MAX if least >= 2 else T.SORT_COST_MIN
    else:
        choice = T.SORT_COST_MIN if least < most else T.SORT_COST_MAX
    if choice == T.SORT_COST_MIN:
        log.info("Upgrades: %s %s; sorted Cost Min (pages to the row last time: Cost Max %s, Cost Min %s)",
                 f"{amount:,}", key[2], "?" if most is None else most, "?" if least is None else least)
    return choice


def _sorted_pages(game: Game, key: tuple, sort: str, pages: int, amount: int) -> None:
    game.__dict__.setdefault("sort_pages", {}).setdefault(key, {})[sort] = (pages, amount)
