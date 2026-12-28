"""How many builders a round may use."""

from __future__ import annotations

import logging

log = logging.getLogger("farmbot.tasks.upgrade")  # (its lines keep the name they had in upgrade.py)


def builder_limit(total: int, chosen: int) -> int:
    """How many of ``total`` builders upgrades may keep busy: ``chosen``
    (``upgrade.builders``), or all but one when it's 0; none when it's
    negative (the slider at 0)."""
    if chosen < 0:
        return 0
    return min(chosen, total) if chosen > 0 else max(total - 1, 1)


def _within(free: int | None, total: int, chosen: int) -> int:
    """The free builders upgrades may use, keeping the ones over the limit
    free (for the walls, or for you): with 6 builders and a limit of 5, 3
    free -> 2."""
    if free is None:
        log.info("Upgrades: couldn't read the free builders")
        return 0
    limit = builder_limit(total, chosen)
    use = max(min(free, total) - (total - limit), 0)
    working = max(total - free, 0)
    kept = min(free, total) - use  # free, but over the limit
    log.info("Upgrades: %d of %d builders already working, %d free: %s%s", working, total, free,
             f"{use} more can start" if use else "none can start",
             f" ({kept} kept free: the limit is {limit} working)" if kept else
             f" (the limit is {limit} working)" if not use and free else "")
    return use


def _spare(builders: int | None, walls: bool) -> int:
    if builders is None:
        log.info("Upgrades: couldn't read the free builders")
        return 0
    if walls:
        builders -= 1  # one for the walls
    builders = max(builders, 0)
    log.info("Upgrades: %d builder%s to use", builders, "" if builders == 1 else "s")
    return builders
