"""Walls in the Build list and in the village: found, their price read, more of them selected."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import cv2
import numpy as np

from farmbot.game import looked_late
from farmbot.game import Game, T
from farmbot.geometry import Rect
from farmbot.tasks.build_list import (LIST_BOTTOM_FROM_BOTTOM, LIST_PAGE, LIST_STEP, list_still, LIST_SWIPE_FROM_BOTTOM,
                                      LIST_SWIPE_X, LIST_TOP, MAX_SORTED_SCROLLS, SLOW_SWIPE_MS)
from farmbot.tasks.search import Loot
from farmbot.villageparts.timings import (ADD_WALL_SETTLE, ADD_WALL_TAP_GAP, ADD_WALL_TIMEOUT, ANY_POLL,
                                          UPGRADE_MORE_TIMEOUT, WALL_BUTTON_TIMEOUT, WALL_VIEW_POLL)

if TYPE_CHECKING:
    from farmbot.vision import Match

log = logging.getLogger("farmbot.tasks.village")  # (its lines keep the name they had in village.py)

WALL_ICON_OFFSET = (30, -50)  # cost icon (coin or drop) relative to an Upgrade button's text
UPGRADE_TEXT_HEIGHT = 14  # the Upgrade text's height that offset goes with (phones draw it bigger)


def _icon_offset(match, offset: tuple[int, int] = WALL_ICON_OFFSET, height: int = UPGRADE_TEXT_HEIGHT) -> tuple[int, int]:
    """``offset`` scaled to the size the Upgrade button was found at."""
    size = match.h / height
    return round(offset[0] * size), round(offset[1] * size)


GOLD_HUE, ELIXIR_HUE = (15, 35), (135, 165)


def cost_kind(screen: np.ndarray, x: int, y: int, offset: tuple[int, int] = WALL_ICON_OFFSET) -> str | None:
    """"gold" or "elixir": the colour of the cost icon above an Upgrade button."""
    dx, dy = offset
    patch = screen[max(y + dy - 5, 0):y + dy + 5, max(x + dx - 5, 0):x + dx + 5]
    if patch.size == 0:
        return None
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    hue, sat, val = (float(np.median(hsv[:, :, i])) for i in range(3))
    if sat < 120 or val < 150:
        return None  # pale: a button's background, not a coin or drop ("Upgrade More" has no price)
    if GOLD_HUE[0] <= hue <= GOLD_HUE[1]:
        return "gold"
    if ELIXIR_HUE[0] <= hue <= ELIXIR_HUE[1]:
        return "elixir"
    return None


def wall_budget(use: str, loot: Loot, keep: dict[str, int]) -> list[str]:
    """Resources that may go on walls (``use``), the one with most to spare
    above what's kept first; one without an amount to keep is left alone."""
    spare = {k: getattr(loot, k) - keep[k] for k in ("gold", "elixir") if k in keep}
    allowed = [k for k in spare if use in (k, "both") and spare[k] > 0]
    return sorted(allowed, key=lambda k: -spare[k])


# The walls in the Buildings & Heroes list (its geometry is in build_list.py).
# Unsorted, they're one block in it, dearest first ("Wall x 10 3 000 000" ...
# "Wall x 85 1 000 000"), with other buildings above and below.
PRICE_RECHECK = 10  # rounds skipped for the price last seen before the list is looked at again
MAX_WALLS = 100  # selected at once at most (as many as the spare covers, up to this)
ROW_PITCH = 4.1  # rows are this many "Wall x" heights apart (82 px at 860 x 672)
MAX_STEPS = 6  # short swipes to reach the block's first or last wall
ROW_BELOW = 1.6  # a row's price ends this many "Wall x" heights below its text
# A row's price, in "Wall x" heights from the middle of its "Wall x" text.
PRICE_X, PRICE_Y, PRICE_W, PRICE_H = 9.5, 0.4, 7, 1.4


def _walls_in_view(game: Game) -> list:
    """The "Wall x N" rows on show once the list has stopped gliding, top
    to bottom (two looks a moment apart agree)."""
    game.refresh()
    before = sorted(game.find_all(T.WALL_SUGGESTION), key=lambda m: m.y)
    for _ in range(5):
        game.wait(WALL_VIEW_POLL)
        game.refresh()
        walls = sorted(game.find_all(T.WALL_SUGGESTION), key=lambda m: m.y)
        if [m.y // 4 for m in walls] == [m.y // 4 for m in before]:
            return walls
        before = walls
    return before


def find_wall_entry(game: Game) -> Match | None:
    """Scroll the Buildings & Heroes list to the walls and return the row to
    tap: the block's last wall, the cheapest. ``None`` if there are no walls
    or the block's end couldn't be brought into view."""
    w, h = game.size
    x, y = w - LIST_SWIPE_X, h - LIST_SWIPE_FROM_BOTTOM
    bottom = h - LIST_BOTTOM_FROM_BOTTOM
    walls = _walls_in_view(game)
    for _ in range(MAX_SORTED_SCROLLS):
        if walls:
            break
        before = game.screen.copy()
        # Overlapping, slow pages keep a short wall block from being skipped.
        distance = min(LIST_PAGE, max(1, y - LIST_TOP))
        game.swipe(x, y, x, y - distance, duration_ms=SLOW_SWIPE_MS)
        walls = _walls_in_view(game)
        if walls:
            break
        if list_still(before, game.screen):
            return None
    else:
        return None
    for _ in range(MAX_STEPS):
        pitch = ROW_PITCH * walls[0].h
        # A whole row below the bottom wall that isn't a wall: it's the last.
        if walls[-1].y + pitch + walls[-1].h < bottom:
            return walls[-1]
        before = game.screen.copy()
        game.swipe(x, y, x, y - LIST_STEP, duration_ms=SLOW_SWIPE_MS)
        moved = _walls_in_view(game)
        if not moved:
            return None  # went past the block: never tap where a wall used to be
        if list_still(before, game.screen):
            # In the builder base the cheapest wall can be the final row.
            # No row below it will appear, even after another swipe.
            last = moved[-1]
            return last if last.y + round(ROW_BELOW * last.h) < bottom else None
        walls = moved
    return None


def first_wall(game: Game) -> Match | None:
    """In a sorted list, scroll down to the first "Wall x N" row and return
    it once its whole row shows; ``None`` if the list ends without one."""
    w, h = game.size
    x, y = w - LIST_SWIPE_X, h - LIST_SWIPE_FROM_BOTTOM
    bottom = h - LIST_BOTTOM_FROM_BOTTOM
    walls = _walls_in_view(game)
    for _ in range(MAX_SORTED_SCROLLS):
        if walls and walls[0].y + round(ROW_BELOW * walls[0].h) < bottom:
            return walls[0]
        before = game.screen
        # Short swipes, slow enough not to glide: a single wall row can't be skipped.
        game.swipe(x, y, x, y - (LIST_STEP if walls else LIST_PAGE), duration_ms=SLOW_SWIPE_MS)
        walls = _walls_in_view(game)
        if list_still(before, game.screen):
            return walls[0] if walls else None  # the list's end
    return None


def _price_rect(entry) -> Rect:
    h = entry.h
    return Rect(entry.x + round(PRICE_X * h), entry.y + round(PRICE_Y * h), round(PRICE_W * h), round(PRICE_H * h))


def wall_price(game: Game, entry: Match) -> int | None:
    """The price on a "Wall x N" row of the list (right of it, a little lower),
    white or red (the game's red: short of one resource; the builder base's
    walls take either, so the other may pay)."""
    r = _price_rect(entry)
    price = game.read_number(r, T.LOOT_FONT)
    if price is None and game.screen is not None:
        whitened = game.screen.copy()
        box = whitened[max(r.y, 0):r.y + r.h, max(r.x, 0):r.x + r.w]
        box[_red_digits(box)] = 255
        price = game.vision.read_number(whitened, r, T.LOOT_FONT)
    return price


def _red_digits(box: np.ndarray) -> np.ndarray:
    """The pixels of a price box in the game's red digits."""
    b, g, red = (box[..., i].astype(np.int16) for i in range(3))
    return (red > 150) & (red - g > 60) & (red - b > 60)


RED_PRICE_SHARE = 0.05  # of the price's box in red digits: more than there is to pay with


def price_is_red(game: Game, entry: Match) -> bool:
    """True if the row's price shows in the game's red: there isn't enough
    to pay it (the digits are white when there is)."""
    r = _price_rect(entry)
    box = game.screen[max(r.y, 0):r.y + r.h, max(r.x, 0):r.x + r.w].astype(np.int16)
    if box.size == 0:
        return False
    b, g, red = box[..., 0], box[..., 1], box[..., 2]
    return float(((red > 200) & (red - g > 80) & (red - b > 80)).mean()) > RED_PRICE_SHARE


def walls_done(before: Loot, after: Loot | None, upgraded: dict[str, tuple[int, int | None]],
                what: str = "wall") -> int:
    """Log the walls upgraded with each resource (``upgraded``: how many
    were selected, at what price), from what the storages lost once the
    list was closed; if that can't be read, or doesn't add up, as many as
    were selected. Returns how many."""
    spent = {k: getattr(before, k) - getattr(after, k) for k in upgraded} if after else {}
    believable = bool(spent) and all(0 <= spent[k] <= count * (price or spent[k]) * 1.05
                                     for k, (count, price) in upgraded.items())
    done = 0
    for kind, (count, price) in upgraded.items():
        if not believable:
            log.info("Upgraded %d %s%s with %s (couldn't read what was spent)", count, what,
                     "" if count == 1 else "s", kind)
        elif spent[kind] == 0:
            log.info("%s upgrade with %s didn't go through (no free builder?)", what.capitalize(), kind)
            count = 0
        else:
            count = round(spent[kind] / price) if price else count
            log.info("Upgraded %d %s%s with %s (%s)", count, what, "" if count == 1 else "s", kind,
                     f"{spent[kind]:,}")
        done += count
    return done


def payable(loot: Loot | None, budget: list[str], keep: dict[str, int], known: dict,
             what: str = "Walls") -> bool:
    """Whether one of ``budget``'s resources pays for a wall at the price
    last seen (not seen yet: it may). Every PRICE_RECHECK rounds skipped,
    the list is looked at anyway: new walls can be cheaper."""
    if loot is None:
        return False
    price = known.get("price")
    spare = {k: getattr(loot, k) - keep[k] for k in budget}
    if not price or any(v >= price for v in spare.values()) or known.get("skips", 0) >= PRICE_RECHECK:
        known["skips"] = 0
        return any(v > 0 for v in spare.values())
    known["skips"] = known.get("skips", 0) + 1
    log.info("%s: %s spare, a wall costs %s", what,
             " and ".join(f"{v:,} {k}" for k, v in spare.items()), f"{price:,}")
    return False


def _wait_for_any(game: Game, names: str | tuple[str, ...], timeout: float):
    """The first of ``names`` to show within ``timeout`` (one name: ``game.wait_for``)."""
    if isinstance(names, str):
        return game.wait_for(names, timeout=timeout)
    names = [n for n in names if game.has(n)]
    deadline = game.clock() + timeout
    while True:
        started = game.clock()
        game.refresh()
        match = next((m for n in names if (m := game.find(n)) is not None), None)
        if match is not None or (game.clock() >= deadline and looked_late(started, deadline, timeout)):
            return match
        game.wait(ANY_POLL, exact=True)


def select_wall(game: Game, entry: Match, button: str | tuple[str, ...] = T.UPGRADE) -> bool:
    """Tap a "Wall x N" row: the game selects one of those walls, its
    Upgrade button (``button``, or any of several looks) under it. A tap the
    list took as the end of a glide shows no button: the row is tapped once more."""
    game.tap_match(entry)
    if _wait_for_any(game, button, timeout=WALL_BUTTON_TIMEOUT):
        return True
    rows = game.find_all(T.WALL_SUGGESTION)
    row = min(rows, key=lambda m: abs(m.y - entry.y), default=None)
    if row is None or abs(row.y - entry.y) > row.h:
        return False  # the list closed (or moved): not some other row
    log.info("Walls: the list stayed open; tapping the wall again")
    game.tap_match(row)
    return _wait_for_any(game, button, timeout=WALL_BUTTON_TIMEOUT) is not None


def select_more(game: Game, count: int) -> int:
    """Upgrade More switches to picking more walls of the same level: Add
    Wall +10 (left; only while ten more are left) and +1 each add that
    many to the selection. Returns how many are selected (1 if the Add Wall
    buttons didn't show: Upgrade then upgrades the one selected)."""
    if not game.click_when_visible(T.UPGRADE_MORE, timeout=UPGRADE_MORE_TIMEOUT):
        log.info("Walls: no Upgrade More button (%.2f alike); upgrading one wall", game.likeness(T.UPGRADE_MORE))
        return 1
    if not game.wait_for(T.ADD_WALL, timeout=ADD_WALL_TIMEOUT):
        log.info("Walls: the Add Wall buttons didn't show after Upgrade More (%.2f alike); upgrading one wall",
                 game.likeness(T.ADD_WALL))
        return 1
    game.wait(ADD_WALL_SETTLE)
    selected = 1
    while selected < count:
        game.refresh()
        # In reading order (row by row): the buttons come after Remove Wall, +10 then +1,
        # in one row at home and over two rows in the builder base (+10 above, +1 below).
        buttons = _reading_order(game.find_all(T.ADD_WALL))
        if not buttons:
            break
        # Two buttons: +10 first, +1 last; one: +1 (fewer than ten left).
        ten = len(buttons) > 1 and count - selected >= 10
        game.tap_match(buttons[0] if ten else buttons[-1])
        selected += 10 if ten else 1
        log.debug("Walls: +%d (%d of %d selected)", 10 if ten else 1, selected, count)
        game.wait(ADD_WALL_TAP_GAP)
    return selected


def _reading_order(matches: list) -> list:
    """Row by row (matches less than a height apart share a row), left to right."""
    rows: list[list] = []
    for m in sorted(matches, key=lambda m: m.y):
        if rows and m.y - rows[-1][0].y < m.h:
            rows[-1].append(m)
        else:
            rows.append([m])
    return [m for row in rows for m in sorted(row, key=lambda m: m.x)]
