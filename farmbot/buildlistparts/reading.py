"""The list read: the tab open, the rows' prices, their colour, and whether it moved or ended."""

from __future__ import annotations

from farmbot import hud

from typing import TYPE_CHECKING

import cv2
import numpy as np

from farmbot.buildlistparts.layout import (COST_THRESHOLD, HOME, ICON_COLUMN, LIST_BOTTOM_FROM_BOTTOM, LIST_PANEL_W,
                                           LIST_TOP, PRICE_LEFT, PRICE_WIDTH, Row, WALL_ROW_BAND)
from farmbot.buildlistparts.looks import row_look
from farmbot.game import Game, T
from farmbot.geometry import Rect
from farmbot.vision import Match

if TYPE_CHECKING:
    from farmbot.buildlistparts.layout import BuildList

LIST_STILL = 4  # mean change in the panel under this: it didn't scroll (a scroll: 40+;
                # its own shimmer, ~1; the village beside it animates, so it's left out)
LIT_SATURATION, LIT_VALUE = 180, 190  # on (yellow): 218, 234; off (brown): 125, 148
GREY_SATURATION = 40  # a grey button: nothing of that type to upgrade, so it can't be picked

# The first row of a tab, on its own: a dark grey bar (an upgrade or research
# under way) or a brown heading/row.
BUSY_STRIP = (277, 117, 92, 108)  # x from the right edge (from, to), y (from, to)
BUSY_SATURATION = (50, 100)  # under way: 74; a heading: 118
BUSY_VALUE = (85, 125)  # under way: 103; a heading: 78
# The open tab is lighter than the others (V ~155 to ~114, ~100 if locked;
# a window over the list dims them all alike), in a strip beside its picture:
TAB_STRIP = (52, 42, 100, 20)  # x left of the tab's middle (from, to), y above the bottom (from, to)
TAB_LIGHTER = 15  # brighter than every other tab by at least this (seen: 21 dimmed, 41 or more)
TABS_ALIKE = 25  # ...which differ by less than this (seen: 14, a locked tab beside an open one)


def _median_hsv(screen: np.ndarray, x0: int, y0: int, x1: int, y1: int) -> tuple[float, float, float] | None:
    patch = screen[max(y0, 0):max(y1, 1), max(x0, 0):max(x1, 1)]
    if patch.size == 0:
        return None
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    return tuple(float(np.median(hsv[:, :, i])) for i in range(3))


def _lit(screen: np.ndarray, match) -> bool:
    """Whether a filter menu button is on (yellow): the strip of button
    just above its text, or (the builder base's resource buttons, whose
    icons fill them nearly to the top) just left of it."""
    left = match.x - match.w // 2
    for hsv in (_median_hsv(screen, left, match.y - match.h, match.x + match.w // 2, match.y - match.h // 2 - 2),
                _median_hsv(screen, left - 14, match.y - 4, left - 4, match.y + 4)):
        if hsv is not None and hsv[1] >= LIT_SATURATION and hsv[2] >= LIT_VALUE:
            return True
    return False


def _grey(screen: np.ndarray, match) -> bool:
    hsv = _median_hsv(screen, match.x - match.w // 2, match.y - match.h, match.x + match.w // 2,
                      match.y - match.h // 2 - 2)
    return hsv is not None and hsv[1] < GREY_SATURATION


TAB_SCALES = np.arange(0.85, 1.101, 0.005)  # tab strips as drawn: 1.0 on Windows, 0.92 on a wide phone


TAB_BORDER_DARK = 60  # a border between two tabs: a dark column (tabs themselves: 100+)


def tab_scale(screen: np.ndarray, lst: BuildList = HOME) -> float:
    """How wide the list's tabs are drawn, against ``lst.tabs`` (measured on
    Windows). A wide phone's are narrower (borders at 455/342/228 px from the
    right, not 494/371/247), so each is found by the dark borders between
    them; 1.0 if they can't be seen (no list)."""
    h, w = screen.shape[:2]
    centres = sorted(lst.tabs.values())
    borders = [(a + b) / 2 for a, b in zip(centres, centres[1:])]
    reach = round(max(borders) * TAB_SCALES[-1]) + 3
    if not borders or reach >= w:
        return 1.0
    band = cv2.cvtColor(screen[h - 100:h - 20, w - reach:], cv2.COLOR_BGR2HSV)[..., 2]
    column = np.median(band, axis=0)[::-1]  # [i]: i px from the right edge
    best, scale = None, 1.0
    for s in TAB_SCALES:
        dark = max(float(column[round(b * s) - 2:round(b * s) + 3].min()) for b in borders)
        if dark < TAB_BORDER_DARK and (best is None or dark < best - 1 or (dark <= best + 1 and abs(s - 1) < abs(scale - 1))):
            best, scale = dark, float(s)
    return scale


def _tab_strip(game: Game, lst: BuildList) -> tuple[int, float]:
    # The safe inset stays brown to the right of the tabs on hole-punch
    # phones. Measure their borders from the actual end of the list.
    right = game.size[0] - hud.inset(game, measure_now=False)
    return right, tab_scale(game._current()[:, :right], lst)


def tab_open(game: Game, tab: str, lst: BuildList = HOME) -> bool | None:
    """Whether ``tab`` is the list's open tab, lighter than the others,
    which all look alike; None if that isn't what's seen (no list, say)."""
    w, h = game.size
    x0, x1, y0, y1 = TAB_STRIP
    screen = game._current()
    w, s = _tab_strip(game, lst)
    light = {}
    for name, x in lst.tabs.items():
        hsv = _median_hsv(screen, w - round(s * (x + x0)), h - y0, w - round(s * (x + x1)), h - y1)
        if hsv is None:
            return None
        light[name] = hsv[2]
    brightest = max(light, key=light.get)
    rest = [v for n, v in light.items() if n != brightest]
    if light[brightest] - max(rest) < TAB_LIGHTER or max(rest) - min(rest) >= TABS_ALIKE:
        return None  # none lighter, or the others unalike: not the tabs
    return brightest == tab


def busy(game: Game) -> bool:
    """Whether the open tab's first row is an upgrade under way (the
    laboratory's research, a pet's upgrade): its dark grey bar."""
    w, _ = game.size
    x0, x1, y0, y1 = BUSY_STRIP
    hsv = _median_hsv(game._current(), w - x0, y0, w - x1, y1)
    return (hsv is not None and BUSY_SATURATION[0] <= hsv[1] <= BUSY_SATURATION[1]
            and BUSY_VALUE[0] <= hsv[2] <= BUSY_VALUE[1])


def _left_out(game: Game, lst: BuildList = HOME) -> list[int]:
    """Where the names of the rows ``lst`` leaves alone are. Walls and the
    Town Hall are only ever in the buildings' tab: elsewhere "Wall" is a
    Wall Breaker's research, never left out."""
    if tab_open(game, "buildings", lst) is False:
        return []
    return [m.y for name in lst.left_out if game.has(name) for m in game.find_all(name)]


def priced(game: Game, kinds: tuple[str, ...], lst: BuildList = HOME) -> list:
    """Every cost icon on show, top to bottom, with its row: (icon, Row),
    or (icon, None) when its price couldn't be read (drawn red, mostly;
    see ``price_affordable``)."""
    w, h = game.size
    screen = game._current()
    column = Rect(w - hud.inset(game, False) - ICON_COLUMN, LIST_TOP, ICON_COLUMN, h - LIST_BOTTOM_FROM_BOTTOM - LIST_TOP)
    walls = _left_out(game, lst)
    found = []
    for kind in kinds:
        if not game.has(lst.cost_icons[kind]):
            continue
        for m in game.find_all(lst.cost_icons[kind], threshold=COST_THRESHOLD, region=column):
            if any(WALL_ROW_BAND[0] <= y - m.y <= WALL_ROW_BAND[1] for y in walls):
                continue
            price = game.vision.read_number(screen, Rect(m.x - round(PRICE_LEFT * m.h), m.y - m.h // 2 - 2,
                                                         round(PRICE_WIDTH * m.h), m.h + 4), T.LOOT_FONT)
            found.append((m, Row(kind, price, m.x, m.y, m.h, row_look(screen, m.y, m.h)) if price else None))
    return sorted(found, key=lambda f: f[0].y)


# Under the list's last row is its plain dark brown background: when the
# band just above the tabs is that, the whole list is on show and a swipe
# can't bring more (rows: V p90 ~180, saturation ~109; the background: ~88,
# ~130; a list dimmed by a window over it: 104, 109, so it's still swiped).
END_BAND = (95, 5)  # y above the list's bottom (from, to)
END_BAND_X = (340, 20)  # x from the right edge (from, to)
END_BRIGHTEST = 120  # V's 90th percentile under this...
END_SATURATION = 120  # ...and saturation's median at least this


def list_ends_here(game: Game) -> bool:
    """Whether the list's last row is on show: below it, down to the tabs,
    the list's empty background. Then there's nothing to scroll to."""
    screen = game._current()
    h, w = screen.shape[:2]
    bottom = h - LIST_BOTTOM_FROM_BOTTOM
    band = screen[bottom - END_BAND[0]:bottom - END_BAND[1], w - END_BAND_X[0]:w - END_BAND_X[1]]
    if band.size == 0:
        return False
    hsv = cv2.cvtColor(band, cv2.COLOR_BGR2HSV)
    return (float(np.percentile(hsv[..., 2], 90)) < END_BRIGHTEST
            and float(np.median(hsv[..., 1])) >= END_SATURATION)


def list_still(before: np.ndarray | None, after: np.ndarray | None) -> bool:
    """Whether the list's panel looks the same in both screenshots: a swipe
    didn't move it (its end). Only the panel is compared: the village
    beside it never stops moving."""
    if before is None or after is None or before.shape != after.shape:
        return False
    h, w = after.shape[:2]
    area = (slice(LIST_TOP, h - LIST_BOTTOM_FROM_BOTTOM), slice(max(w - LIST_PANEL_W, 0), w))
    return float(np.abs(after[area].astype(np.int16) - before[area].astype(np.int16)).mean()) < LIST_STILL


RED_PRICE = ((8, 172), 120, 150)  # hue at most / at least, saturation, value: a price drawn red
WHITE_PRICE = (50, 200)  # saturation at most, value at least: a price drawn white
PRICE_PIXELS = 200  # of the one colour, the other next to none (a dimmed list has neither)


def price_affordable(screen: np.ndarray, m: Match) -> bool | None:
    """Whether the price beside cost icon ``m`` is drawn white (can be paid)
    or red (can't); ``None`` if it can't be told."""
    x0, y0 = m.x - round(PRICE_LEFT * m.h), m.y - m.h // 2 - 2
    area = cv2.cvtColor(screen[max(y0, 0):y0 + m.h + 4, max(x0, 0):x0 + round(PRICE_WIDTH * m.h)],
                        cv2.COLOR_BGR2HSV)
    (hue_low, hue_high), sat, val = RED_PRICE
    red = int(np.count_nonzero(((area[..., 0] <= hue_low) | (area[..., 0] >= hue_high))
                               & (area[..., 1] >= sat) & (area[..., 2] >= val)))
    white = int(np.count_nonzero((area[..., 1] <= WHITE_PRICE[0]) & (area[..., 2] >= WHITE_PRICE[1])))
    if red >= PRICE_PIXELS and white < PRICE_PIXELS // 4:
        return False
    if white >= PRICE_PIXELS and red < PRICE_PIXELS // 4:
        return True
    return None
