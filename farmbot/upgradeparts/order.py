"""Which kinds of upgrade a round goes for, and in what order."""

from __future__ import annotations

import logging

from farmbot.config import BuilderConfig, UpgradeConfig

log = logging.getLogger("farmbot.tasks.upgrade")  # (its lines keep the name they had in upgrade.py)

BUILDING_KINDS = ("defense", "resource", "army")  # the filter's types, heroes aside


def building_kinds(first: str, heroes: bool) -> list[str | None]:
    """The kinds of building in the order they get builders; ``None``: any
    kind, the dearest of anything (heroes too, so only while heroes are
    upgraded)."""
    if first == "none":
        return [None] if heroes else list(BUILDING_KINDS)
    rest = [k for k in BUILDING_KINDS if k != first]
    return [first, *rest] + ([None] if heroes else [])


def plan(order: list[str], enabled: dict[str, bool]) -> list[str]:
    """The kinds of upgrade that are on, in their order (the walls' place, "walls", left out)."""
    return [k for k in order if k != WALLS and enabled.get(k)]


WALLS = "walls"  # the walls' place in an upgrade order: they're upgraded by the village's own task


def around_walls(order: list[str], enabled: dict[str, bool], walls: bool) -> tuple[list[str], list[str]]:
    """The kinds of upgrade that are on, split at the walls' place in
    ``order``: those before the walls, and those after (none, with the
    walls off or last). The walls take their turn between the two."""
    kinds = plan(order, enabled)
    if not walls or WALLS not in order:
        return kinds, []
    place = order.index(WALLS)
    return [k for k in kinds if order.index(k) < place], [k for k in kinds if order.index(k) > place]


def home_kinds(ucfg: UpgradeConfig) -> dict[str, bool]:
    """The home village's kinds of upgrade, each on or off (``upgrade.*``)."""
    return {"pets": ucfg.pets, "hero": ucfg.heroes, "research": ucfg.lab, "equipment": ucfg.equipment,
            "building": ucfg.buildings}


def builder_kinds(bcfg: BuilderConfig, toward: "bob.Picks | None" = None) -> dict[str, bool]:
    """The builder base's, the same (``builder.upgrade_*``); with B.O.B's
    ``toward`` wanting heroes, heroes are on."""
    return {"hero": bcfg.upgrade_heroes or bool(toward and toward.heroes), "research": bcfg.upgrade_lab,
            "building": bcfg.upgrade_buildings}


def _drop_locked(kinds: list[str], locked: dict[str, str] | None) -> None:
    """Takes the kinds this account hasn't unlocked yet out of ``kinds`` (in place), saying why."""
    for kind, feature in (("pets", "pets"), ("hero", "heroes"), ("research", "research"),
                          ("equipment", "equipment")):
        if kind in kinds and feature in (locked or {}):
            log.info("Upgrades: no %s: %s", "heroes" if kind == "hero" else kind, locked[feature])
            kinds.remove(kind)
