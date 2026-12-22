"""The builder base's walls: the cheapest found, its button, the upgrade confirmed."""

from __future__ import annotations

import logging
from dataclasses import replace

import cv2
import numpy as np

from farmbot.game import looked_late
from farmbot.builderparts.timings import BUILD_LIST_WAIT, BUTTONS_FADE_IN, COUNTERS_SETTLE, POLL, WINDOW_TIMEOUT
from farmbot.game import Game, T
from farmbot.tasks import village
from farmbot.tasks.build_list import asks_for_gems
from farmbot.tasks.search import Loot
from farmbot.vision import Match

log = logging.getLogger("farmbot.tasks.builder")  # (its lines keep the name they had in builder.py)

BB_ICON_OFFSET = (39, -65)  # cost icon relative to the builder Upgrade button's text
# A selected builder base wall's Upgrade button: the old builder base look,
# and the home village look the game draws there since its November 2026 update.
BB_WALL_BUTTONS = (T.BB_UPGRADE, T.UPGRADE)


def _wall_buttons(game: Game) -> dict[str | None, Match]:
    """The Upgrade buttons under a selected builder base wall, by what they
    cost ("gold", "elixir"; None: no price, like Upgrade More), in either look."""
    from farmbot.tasks.village import _icon_offset, cost_kind

    buttons = {}
    for name in BB_WALL_BUTTONS:
        if not game.has(name):
            continue
        for m in game.find_all(name):
            offset = BB_ICON_OFFSET if name == T.BB_UPGRADE else _icon_offset(m)
            buttons.setdefault(cost_kind(game.screen, m.x, m.y, offset), m)
    return buttons


def _green_button(screen: np.ndarray, region: tuple[int, int, int, int]) -> tuple[int, int] | None:
    """Centre of the biggest bright green area in ``region`` (x0, y0, x1, y1):
    the price button of the builder base upgrade window."""
    x0, y0, x1, y1 = region
    hsv = cv2.cvtColor(screen[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (35, 150, 170), (50, 255, 255))
    count, _, stats, centres = cv2.connectedComponentsWithStats(mask)
    if count < 2:
        return None
    i = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    if stats[i, cv2.CC_STAT_AREA] < 2000:
        return None
    cx, cy = centres[i]
    return round(x0 + cx), round(y0 + cy)


def _drop(game: Game) -> None:
    """Drop what's selected (see ``village.deselect``) and zoom out."""
    from farmbot.tasks.village import deselect

    deselect(game)
    game.zoom_out()


def _cheapest_wall(game: Game, kind: str):
    """The cheapest "Wall x N" row that ``kind`` ("gold", "elixir") can pay
    for: the list filtered to that resource and sorted Cost Min, its first
    wall. (Unfiltered, the list's walls are spread through it by price, and
    a low wall level takes gold only.) Without the filter's pictures, the
    walls found by scrolling."""
    from farmbot.tasks import build_list
    from farmbot.tasks.village import find_wall_entry, first_wall

    lst = build_list.BUILDER
    if all(game.has(n) for n in (T.LIST_FILTER, T.SORT_COST_MIN, lst.resource_filter[kind])):
        build_list.open_tab(game, "buildings", lst)
        if build_list.set_filter(game, lst.resource_filter[kind], None, T.SORT_COST_MIN, lst):
            return first_wall(game)
        log.info("Builder walls: the list's %s filter didn't set; looking through it unfiltered", kind)
    return find_wall_entry(game)


def _upgrade_walls(game: Game, loot: Loot, budget: list[str], keep: dict[str, int],
                   known: dict) -> tuple[int, int | None, Loot]:
    """One resource's walls (see ``village._upgrade_walls``). Returns how
    many walls were selected and paid for, at what price, and the
    resources left after (as paid)."""
    from farmbot.tasks.village import (MAX_WALLS, WALL_SCREENS, _keep_screen, select_more,
                                       select_wall, wall_price, price_is_red)

    # The list doesn't stay open after an upgrade, as it does at home.
    village.close_all_windows(game)
    game.refresh()
    if not game.click(T.BUILD) or not game.wait_for(T.CLOSE, timeout=WINDOW_TIMEOUT):
        log.info("Builder walls: the Build list didn't open")
        return 0, None, loot
    game.wait(BUILD_LIST_WAIT)
    entry = _cheapest_wall(game, budget[0])
    if entry is None:
        log.info("No builder base wall to upgrade in the list")
        return 0, None, loot
    price = wall_price(game, entry)
    red = not price and price_is_red(game, entry)
    if price:
        known["price"] = price
        # The list is filtered to this resource: its price, so the wall
        # needn't be selected only to find one can't be paid for.
        spare = getattr(loot, budget[0]) - keep[budget[0]]
        if spare < price:
            log.info("Builder walls: %s %s spare, a wall costs %s", f"{spare:,}", budget[0], f"{price:,}")
            return 0, None, loot
    if not select_wall(game, entry, BB_WALL_BUTTONS):
        alike = max(game.likeness(n) for n in BB_WALL_BUTTONS)
        log.info("Builder walls: no Upgrade button under the wall (%.2f alike)", alike)
        _keep_screen(WALL_SCREENS, game.screen)
        return 0, None, loot
    game.wait(BUTTONS_FADE_IN)
    game.refresh()
    buttons = _wall_buttons(game)
    kind = next((k for k in budget if k in buttons), None)
    if kind is None:
        log.info("Builder walls: no upgrade payable with %s (buttons cost %s)", budget, list(buttons))
        return 0, None, loot
    spare = getattr(loot, kind) - keep[kind]
    if not price:
        # Unread: the price last seen. Never tap Upgrade without knowing it's
        # paid for (short of loot, the game offers to make it up in gems).
        price = known.get("price")
        if not price:
            log.info("Builder walls: %s", "not enough to pay for one (its price shows red)" if red
                     else "couldn't read the price; trying again next round")
            return 0, None, loot
        log.info("Builder walls: couldn't read the price; it was %s", f"{price:,}")
    count = min(MAX_WALLS, spare // price)
    if count < 1:
        log.info("Builder walls: %s %s spare, a wall costs %s", f"{spare:,}", kind, f"{price:,}")
        return 0, None, loot
    if count > 1 and not (game.has(T.UPGRADE_MORE) and game.has(T.ADD_WALL)):
        count = 1
    if count > 1:
        count = select_more(game, count)
    game.refresh()
    buttons = _wall_buttons(game)
    if kind not in buttons:
        log.info("Builder walls: the %s Upgrade button went away", kind)
        return 0, None, loot
    game.tap_match(buttons[kind])
    if not _confirm_walls(game):
        log.info("Builder walls: the upgrade window didn't open")
        return 0, None, loot
    game.wait(COUNTERS_SETTLE)
    left = getattr(loot, kind) - count * price
    return count, price, replace(loot, **{kind: left})


def _confirm_walls(game: Game, timeout: float = WINDOW_TIMEOUT) -> bool:
    """Accept the window Upgrade opened: after Upgrade More, an "Upgrade
    Walls" question with Okay; for one wall, the upgrade window's green
    price button."""
    deadline = game.clock() + timeout
    while True:
        started = game.clock()
        game.refresh()
        okay = game.find(T.OKAY) if game.has(T.OKAY) else None
        button = (okay.x, okay.y) if okay else None
        title = game.find(T.BB_UPGRADE_TITLE) if button is None else None
        if title is not None:
            button = _green_button(game.screen, (title.x - 360, title.y + 450, title.x + 600, title.y + 720))
        if button is not None:
            if asks_for_gems(game, button[1]):
                log.warning("Builder walls: the upgrade asks for gems; leaving it alone")
                return False
            game.tap(*button)
            return True
        if game.clock() >= deadline and looked_late(started, deadline, timeout):
            return False
        game.wait(POLL)


def _is_green(screen: np.ndarray, match) -> bool:
    x0, y0 = match.x - match.w // 2, match.y - match.h // 2
    patch = cv2.cvtColor(screen[y0:y0 + match.h, x0:x0 + match.w], cv2.COLOR_BGR2HSV)
    return float(np.median(patch[:, :, 1])) > 60 and 30 <= float(np.median(patch[:, :, 0])) <= 70
