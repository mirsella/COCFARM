"""The Builder Base's upgrades, on the phone: for everybody free there, what its own loot covers."""

from __future__ import annotations

import logging
import time
from dataclasses import replace

from farmbot.mobile import progress
from farmbot.mobile.jobs import BUILDER_BUILDINGS, UnverifiedPayment, observe_builders
from farmbot.tasks import build_list, upgrade
from farmbot.tasks.search import Loot
from farmbot.tasks.village import close_all_windows

log = logging.getLogger("farmbot.tasks.upgrade")

LIST = replace(build_list.BUILDER, allow_placement=False)
KINDS = {"building": ("buildings", "upgrade_buildings"), "research": ("army", "upgrade_lab")}


def start(game, cfg, read_resources, total: int) -> int:
    """Starts them from the Builder Base on screen, and returns how many. ``total``: its builders, 0 if not
    known. With nobody free, its list is opened only if no run has seen what comes next there."""
    session = game.mobile
    session.sync()
    if session.key is None or session.unverified:
        log.info("Builder Base upgrades: none, as %s",
                 "a payment couldn't be confirmed" if session.unverified else "the player here isn't known")
        return 0
    wanted = {kind: progress.slot_of(KINDS[kind][0], True)
              for kind in cfg.upgrade_order if kind in KINDS and getattr(cfg, KINDS[kind][1])}
    free = {
        kind: build_list.free_builders(game) if kind == "building" else build_list.free_lab(game) for kind in wanted
    }
    log.info("Upgrades in the Builder Base: free builders %s, Star Laboratory %s", free.get("building", "off"),
             free.get("research", "off"))
    for kind, count in free.items():
        if count is not None:
            session.counted(wanted[kind], count)
    kinds = [kind for kind in wanted if free[kind] != 0]
    seen = {offer[0] for offer in session.prices} | session.unfiltered
    unseen = [kind for kind, slot in wanted.items() if slot not in seen]
    if not kinds and not unseen:
        return 0
    budget = upgrade._open(game, read_resources, set(LIST.resources))
    if budget is None:
        log.warning("Upgrades in the Builder Base: its loot wasn't read")
        return 0
    session.base_balance = Loot(budget["gold"], budget["elixir"], 0)
    verified = len(session.started)
    if not upgrade._open_list(game):
        return 0
    session.base_look = int(time.time())
    try:
        build_list.forget_filters(game)
        builders = 0
        if "building" in wanted:
            build_list.open_tab(game, "buildings", LIST)
            observe_builders(game, LIST)
            counted = build_list.tab_free(game, "buildings", LIST)
            builders = (upgrade._within(counted, total, cfg.upgrade_builders) if total else counted) or 0
        done = 0
        for kind in kinds:
            if not upgrade._list_open(game, LIST):  # (a payment may have closed it)
                return done
            done += upgrade._in_order(game, [kind], upgrade.BUILDER_SPEND, "none", False, budget, builders,
                                      read_resources, LIST, only=BUILDER_BUILDINGS)
        if "research" in unseen and "research" not in kinds and upgrade._list_open(game, LIST):
            build_list.open_tab(game, "army", LIST)  # (read as it opens: what comes next)
        session.unfiltered.update(wanted.values())
        return done
    except UnverifiedPayment as exc:
        log.warning("Upgrades paused: %s", exc)
        return len(session.started) - verified
    finally:
        close_all_windows(game)
        upgrade._leave(game)
