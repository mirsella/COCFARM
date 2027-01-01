"""An upgrade's window read: its Confirm, its price's button, gems asked for, a new building's tick and cross."""

from __future__ import annotations

import logging

import cv2
import numpy as np

from farmbot.buildlistparts.reading import _median_hsv
from farmbot.game import Game, T
from farmbot.vision import Match, Rect

log = logging.getLogger("farmbot.tasks.build_list")  # (its lines keep the name they had in build_list.py)

# Putting a new building down: the red cross sits left of the green tick, at
# the same height, this many tick widths from it (middle to middle).
PLACE_GAP = (1.2, 3.5)
PLACE_ROW = 0.5  # ...and no more than this many tick heights above or below it
PLACE_GREEN = (35, 85), 100  # the tick's hue (from, to) and saturation at least: it can be built there
PLACE_THRESHOLD = 0.7  # the two together are found at a lower likeness than one alone (the map shows through)

GREEN_HUE, GREEN_SATURATION, GREEN_VALUE = (30, 60), 80, 150  # the resource Confirm (40, 111, 226)

# The builder base's upgrade windows have no Confirm: the price itself is a
# big green button, with the resource's icon in it (a gem button never has
# a gold or elixir icon).
PAY_GREEN = ((35, 150, 170), (50, 255, 255))  # HSV low, high
PAY_SIZE = (150, 5000)  # this wide, and this many pixels, at least
PAY_ICON = {"gold": ((18, 150, 170), (32, 255, 255)), "elixir": ((125, 120, 120), (160, 255, 255))}
PAY_ICON_PIXELS = 500
PAY_HEIGHT = 50  # px at least: the button is ~86 tall, a window's stat bars 13-28


# Sizes the upgrade window's Confirm is looked for at when the window is
# open but it isn't seen: a display at another density than the pictures'
# draws the game's windows bigger or smaller than its HUD says.
CONFIRM_SIZES = (0.8, 0.87, 0.94, 1.08, 1.15, 1.22, 1.29)
CONFIRM_PICTURE_H = 20  # px tall the Confirm picture is: the green looked at goes by it


def green_confirm(game: Game, any_size: bool = False) -> Match | None:
    """The upgrade window's Confirm that pays in resources: green. (The grey
    one next to it spends a Hammer magic item: never pressed.) ``any_size``:
    looked for at CONFIRM_SIZES too (slow: only once the window is open)."""
    found = game.find_all(T.UPGRADE_CONFIRM)
    if not found and any_size:
        found = game.find_any_size(T.UPGRADE_CONFIRM, CONFIRM_SIZES)
        if found:
            log.info("Upgrades: the upgrade window's Confirm is drawn at %.2fx its picture's size",
                     found[0].h / CONFIRM_PICTURE_H)
    for m in found:
        k = m.h / CONFIRM_PICTURE_H  # the green under the word, at the button's size
        hsv = _median_hsv(game.screen, m.x - round(60 * k), m.y + round(20 * k), m.x + round(60 * k),
                          m.y + round(45 * k))
        if (hsv and GREEN_HUE[0] <= hsv[0] <= GREEN_HUE[1] and hsv[1] >= GREEN_SATURATION
                and hsv[2] >= GREEN_VALUE):
            return m
    return None


def _pay_area(game: Game, kind: str) -> tuple[Rect, tuple[int, int]] | None:
    """A builder base upgrade window's price button, if it pays in ``kind``
    (gold or elixir): a wide bright green area, a button's height, with
    that resource's icon in it. (Not just the biggest: a stat bar filled
    green, as a Mine's "Effect tile range", can be bigger than the button.)"""
    if kind not in PAY_ICON:
        return None
    hsv = cv2.cvtColor(game.screen, cv2.COLOR_BGR2HSV)
    count, _, stats, centres = cv2.connectedComponentsWithStats(cv2.inRange(hsv, *PAY_GREEN))
    found = []
    for i in range(1, count):
        x, y, w, h, area = (int(v) for v in stats[i])
        if w >= PAY_SIZE[0] and area >= PAY_SIZE[1] and w >= 2 * h and h >= PAY_HEIGHT:
            found.append((area, x, y, w, h, centres[i]))
    for _, x, y, w, h, (cx, cy) in sorted(found, key=lambda f: -f[0]):
        if np.count_nonzero(cv2.inRange(hsv[y:y + h, x:x + w], *PAY_ICON[kind])) >= PAY_ICON_PIXELS:
            return Rect(x, y, w, h), (round(cx), round(cy))
    return None


def pay_button(game: Game, kind: str) -> tuple[int, int] | None:
    """The middle of :func:`_pay_area`'s button."""
    found = _pay_area(game, kind)
    return found[1] if found else None


def pay_price(game: Game, kind: str) -> int | None:
    """The price on that button, left of its icon."""
    found = _pay_area(game, kind)
    if found is None:
        return None
    x, y, w, h = found[0].x, found[0].y, found[0].w, found[0].h
    hsv = cv2.cvtColor(game.screen[y:y + h, x:x + w], cv2.COLOR_BGR2HSV)
    icon = np.flatnonzero(np.count_nonzero(cv2.inRange(hsv, *PAY_ICON[kind]), axis=0) >= h // 4)
    return game.read_number(Rect(x, y, int(icon[0]), h), T.LOOT_FONT) if icon.size else None


GEM_SCALES = (0.5, 0.6, 0.7, 0.85, 1.0, 1.2)  # gem icons in windows are drawn at many sizes
GEM_LIKENESS = 0.8
POPUP_AREA = (150, 1000)  # x range of a centred window: clear of the resource bar's own gem
GEM_BELOW_BUTTON = 80  # an upgrade window's price is this far below its button's label (home) or middle
# And no further above it: higher up, with Buildings & Heroes open, is the
# resource bar's own gem count (moved left, into the window's x range).
GEM_ABOVE_BUTTON = 250


def shows_gems(screen: np.ndarray, top: int, bottom: int, gem: np.ndarray) -> bool:
    """True if a gem icon is anywhere in the window between ``top`` and
    ``bottom`` (bot px)."""
    shift = screen.shape[1] // 2 - POPUP_CENTRE  # 0 on a 1177-wide screen; a phone's window sits further right
    area = screen[max(top, 0):bottom, POPUP_AREA[0] + shift:POPUP_AREA[1] + shift]
    for scale in GEM_SCALES:
        icon = cv2.resize(gem, None, fx=scale, fy=scale)
        if area.shape[0] < icon.shape[0] or area.shape[1] < icon.shape[1]:
            continue
        if cv2.matchTemplate(area, icon, cv2.TM_CCOEFF_NORMED).max() >= GEM_LIKENESS:
            return True
    return False


def asks_for_gems(game: Game, button_y: int) -> bool:
    """True if the upgrade window whose pay button is at ``button_y`` shows
    a gem near that button (or gems can't be looked for)."""
    if not game.has(T.GEM):
        return True  # can't check, so don't risk it
    [(_, gem)] = game.vision.library.get(T.GEM)[:1]
    return shows_gems(game.screen, max(120, button_y - GEM_ABOVE_BUTTON), button_y + GEM_BELOW_BUTTON, gem)


def placing(game: Game) -> tuple[Match, Match] | None:
    """The green tick and red cross over a building being put down, if one
    is: the tick with the cross just left of it, at the same height (either
    alone could be something else on the map)."""
    if not (game.has(T.PLACE_OK) and game.has(T.PLACE_CANCEL)):
        return None
    crosses = game.find_all(T.PLACE_CANCEL, threshold=PLACE_THRESHOLD)
    for tick in game.find_all(T.PLACE_OK, threshold=PLACE_THRESHOLD):
        for cross in crosses:
            gap = (tick.x - cross.x) / max(tick.w, 1)
            if PLACE_GAP[0] <= gap <= PLACE_GAP[1] and abs(tick.y - cross.y) <= PLACE_ROW * tick.h:
                return tick, cross
    return None


def _green(screen: np.ndarray, m: Match) -> bool:
    hsv = _median_hsv(screen, m.x - m.w // 2, m.y - m.h // 2, m.x + m.w // 2, m.y + m.h // 2)
    (low, high), saturation = PLACE_GREEN
    return hsv is not None and low <= hsv[0] <= high and hsv[1] >= saturation


POPUP_CENTRE = 588
