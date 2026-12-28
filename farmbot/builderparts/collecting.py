"""The bubbles, red tags and elixir cart's tag on the builder base, found and told apart."""

from __future__ import annotations

import logging

import cv2
import numpy as np

from farmbot.builderparts.timings import WINDOW_CLOSE_WAIT
from farmbot.game import Game, T
from farmbot.geometry import Rect

log = logging.getLogger("farmbot.tasks.builder")  # (its lines keep the name they had in builder.py)

# The elixir cart sits by the dock (zoomed-out builder base, bot coordinates);
# its tag looks just like an elixir collector's bubble.
CART_AREA = (690, 90, 830, 200)  # x0, y0, x1, y1
BUBBLE_THRESHOLD = 0.8


# A full collector (or the full elixir cart) wears a red tag with its
# resource's icon on it, gold coin or elixir drop, rather than the usual
# bubble: found by its colours, as gold collectors' coins vary.
TAG_RED = ((3, 150, 120), (12, 255, 230))  # HSV
TAG_SIZE = (18, 48)  # px, either side
TAG_FILL = (0.25, 0.8)  # share of the tag's box that's red (the icon fills the rest)
TAG_ICON = {"gold": ((18, 120, 150), (35, 255, 255)), "elixir": ((125, 100, 100), (155, 255, 255))}
TAG_ICON_SHARE = 0.3  # of the middle of the tag


def full_tags(screen: np.ndarray) -> list[tuple[str, int, int]]:
    """``(kind, x, y)`` of each red "full" tag on the builder base, its
    icon's resource as ``kind``."""
    hsv = cv2.cvtColor(screen, cv2.COLOR_BGR2HSV)
    red = cv2.inRange(hsv, *TAG_RED)
    count, _, stats, _ = cv2.connectedComponentsWithStats(red)
    tags = []
    for i in range(1, count):
        x, y, w, h, area = (int(v) for v in stats[i])
        if not (TAG_SIZE[0] <= w <= TAG_SIZE[1] and TAG_SIZE[0] <= h <= TAG_SIZE[1] and 0.7 <= w / h <= 1.5):
            continue
        if not TAG_FILL[0] <= area / (w * h) <= TAG_FILL[1]:
            continue
        middle = hsv[y + h // 4:y + 3 * h // 4, x + w // 4:x + 3 * w // 4]
        for kind, (low, high) in TAG_ICON.items():
            if np.count_nonzero(cv2.inRange(middle, low, high)) >= TAG_ICON_SHARE * middle.shape[0] * middle.shape[1]:
                tags.append((kind, x + w // 2, y + h // 2))
                break
    return tags


def _in_cart_area(x: int, y: int) -> bool:
    x0, y0, x1, y1 = CART_AREA
    return x0 <= x <= x1 and y0 <= y <= y1


BUBBLE_NAMES = (("gold", T.BB_COLLECT_GOLD), ("elixir", T.BB_COLLECT_ELIXIR), ("gems", T.BB_COLLECT_GEMS))
# The elixir cart's tag can show outside CART_AREA (the view isn't always
# where the boat left it): an elixir bubble up here, by the dock, may be the
# cart, so it's tapped last, on its own (its window would catch other taps).
DOCK_AREA = (600, 0, 1060, 420)  # x0, y0, x1, y1
SAME_SPOT = 20  # px: two finds this close are one bubble (seen by two of its pictures)


def bubbles(game: Game, kinds: tuple[str, ...], screen: np.ndarray | None = None) -> list[tuple[str, int, int]]:
    """``(kind, x, y)`` of every bubble or red "full" tag of ``kinds`` on
    one screenshot (the current one, or a fresh one if there's none), one
    per collector, clear of the elixir cart's usual spot."""
    if screen is None:
        screen = game.screen if game.screen is not None else game.refresh()
    from farmbot.game import find_pool

    # Each picture on its own thread (OpenCV lets go of Python's lock while
    # matching), the red tags meanwhile.
    pool = find_pool()
    looks = [(kind, [pool.submit(game.vision.find_all, screen, tname, BUBBLE_THRESHOLD)
                     for tname, _ in game.vision.library.get(name)])
             for kind, name in BUBBLE_NAMES if kind in kinds and game.has(name)]
    found: list[tuple[str, int, int]] = []
    tags = full_tags(screen) if {"gold", "elixir"} & set(kinds) else []
    for kind, futures in looks:
        matches = sorted((m for f in futures for m in f.result()), key=lambda m: -m.score)
        spots = [m.point for m in matches]
        spots += [(x, y) for tag, x, y in tags if tag == kind]  # full: a red tag
        for x, y in spots:
            if _in_cart_area(x, y) or any(np.hypot(x - fx, y - fy) <= SAME_SPOT for _, fx, fy in found):
                continue
            found.append((kind, x, y))
    return found


def _by_the_dock(kind: str, x: int, y: int) -> bool:
    x0, y0, x1, y1 = DOCK_AREA
    return kind == "elixir" and x0 <= x <= x1 and y0 <= y <= y1


def _near(point: tuple[int, int], points: list[tuple[int, int]], distance: float) -> bool:
    return any(np.hypot(point[0] - x, point[1] - y) <= distance for x, y in points)


def _tap_order(spots: list[tuple[str, int, int]]) -> list[tuple[str, int, int]]:
    """The bubbles in an order that keeps the finger's path short (nearest
    next, from the left), one that may be the elixir cart last, alone."""
    plain = [s for s in spots if not _by_the_dock(*s)]
    order: list[tuple[str, int, int]] = []
    while plain:
        last = order[-1][1:] if order else (0, 0)
        nxt = min(plain, key=lambda s: np.hypot(s[1] - last[0], s[2] - last[1]))
        plain.remove(nxt)
        order.append(nxt)
    return order or [s for s in spots if _by_the_dock(*s)][:1]


def _cart_open(game: Game) -> bool:
    """The elixir cart's window is open (its Collect button shows)."""
    return game.has(T.BB_CART_COLLECT) and game.find(T.BB_CART_COLLECT, threshold=0.8) is not None


def _close_window(game: Game, look: bool = True) -> bool:
    """Close a window a tap opened over the map (the elixir cart's, when
    the second base's view brings it out of its usual place): drags under
    it would only scroll it. True if one was. ``look``: on a fresh
    screenshot (else the one just taken)."""
    if not game.has(T.CLOSE):
        return False
    if look or game.screen is None:
        game.refresh()
    if not game.click(T.CLOSE):
        return False
    log.info("Closed a window over the builder base")
    game.wait(WINDOW_CLOSE_WAIT)
    return True


CART_FRAME_THRESHOLD = 0.75  # the cart's bubble scores 0.86 and up, what isn't a bubble 0.65 at most
OTHER_ICON_THRESHOLD = 0.7  # a bubble with one of these icons isn't the cart's
OTHER_ICONS = (T.BB_COLLECT_GOLD, T.BB_COLLECT_GEMS, T.BB_CLOCK_READY)


def _around(point: tuple[int, int], margin: int) -> tuple[int, int, int, int]:
    return point[0] - margin, point[1] - margin, point[0] + margin, point[1] + margin


def _area_rect(area: tuple[int, int, int, int], pad: int = 0) -> Rect:
    x0, y0, x1, y1 = area
    return Rect(x0 - pad, y0 - pad, x1 - x0 + 2 * pad, y1 - y0 + 2 * pad)


def _cart_frames(game: Game, area: tuple[int, int, int, int]) -> list[tuple[int, int]]:
    """The bubbles in ``area`` by their frame alone, whatever the icon (the
    cart's isn't always the drop: issue 59), but for the icons known to be
    another building's."""
    if not game.has(T.BB_CART_BUBBLE):
        return []
    region = _area_rect(area, 40)
    x0, y0, x1, y1 = area
    frames = [m.point for m in game.find_all(T.BB_CART_BUBBLE, threshold=CART_FRAME_THRESHOLD, region=region)
              if x0 <= m.x <= x1 and y0 <= m.y <= y1]
    if not frames:
        return []
    others = [m.point for name in OTHER_ICONS if game.has(name)
              for m in game.find_all(name, threshold=OTHER_ICON_THRESHOLD, region=region)]
    return [p for p in frames if not _near(p, others, SAME_SPOT)]


def _cart_tags(game: Game, screen: np.ndarray, area: tuple[int, int, int, int],
               full_only: bool = False) -> list[tuple[int, int]]:
    """The cart's tag in ``area`` (x0, y0, x1, y1): an elixir drop, or the
    drop on red once it's full (only that, ``full_only``). Only that area
    (and a margin for the pictures' size) is looked at."""
    x0, y0, x1, y1 = area
    region = _area_rect(area, 40)
    inside = (lambda x, y: x0 <= x <= x1 and y0 <= y <= y1)
    tags = [] if full_only else [m.point for m in game.find_all(T.BB_COLLECT_ELIXIR, threshold=0.75, region=region)
                                 if inside(m.x, m.y)]
    rx, ry = max(region.x, 0), max(region.y, 0)
    part = screen[ry:region.y + region.h, rx:region.x + region.w]
    tags += [(x + rx, y + ry) for kind, x, y in full_tags(part) if kind == "elixir" and inside(x + rx, y + ry)]
    return tags
