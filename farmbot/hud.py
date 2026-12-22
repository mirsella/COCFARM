"""A camera hole's HUD inset: a phone with a hole in its screen has the game
draw its whole HUD in from both sides by the hole's safe inset (Samsung A16:
~58 px in a 773-px-tall frame). Everything placed from a screen edge moves
in with it: the loot numbers and the profile badge further right, the
resource bars and the battle's damage further left, the battle menu's cards.
It's measured from the resource bars' right ends: the gold coin's and the
elixir drop's, which sit at the same place (~2.6% of the height from the
right edge without a hole)."""

from __future__ import annotations

import logging

import cv2

from farmbot.geometry import Rect

log = logging.getLogger(__name__)

HUD_EDGE = 0.026  # the bars' right ends, from the screen's right edge, as a share of its height
HUD_AGREE = 0.008  # the coin's and the drop's right ends agree this closely (share of the height)
HUD_MOST = 0.3  # an inset more than this (share of the height) is something else
HUD_LEAST = 0.01  # less than this is no inset (the edges move a little between screens)
GOLD_HSV = ((18, 120, 180), (35, 255, 255))
ELIXIR_HSV = ((135, 80, 120), (170, 255, 255))


def _right_end(mask, need: int) -> int | None:
    xs = (mask > 0).sum(0) >= need
    found = xs.nonzero()[0]
    return int(found[-1]) if len(found) else None


def measure(screen) -> int | None:
    """How far in the HUD is drawn (pixels), from the resource bars' right
    ends; ``None`` when they aren't both on the screen."""
    h, w = screen.shape[:2]
    half = w // 2
    hsv = cv2.cvtColor(screen[: int(h * 0.17), half:], cv2.COLOR_BGR2HSV)
    need = max(int(h * 0.025), 3)
    gold = _right_end(cv2.inRange(hsv[: int(h * 0.09)], *GOLD_HSV), need)
    elixir = _right_end(cv2.inRange(hsv[int(h * 0.07):], *ELIXIR_HSV), need)
    if gold is None or elixir is None or abs(gold - elixir) > HUD_AGREE * h:
        return None
    gap = w - half - max(gold, elixir)
    inset = gap - HUD_EDGE * h
    if inset > HUD_MOST * h:
        return None
    return round(inset) if inset >= HUD_LEAST * h else 0


def on_phone(game) -> bool:
    """Whether the bot runs on the phone itself (its device knows the phone's name).
    Only there: the phone's places are set for no inset, the PC's (made on a
    wider window, its HUD already drawn in) where it is."""
    return isinstance(getattr(getattr(game, "device", None), "phone_name", None), str)


def inset(game, measure_now: bool = True) -> int:
    """The HUD's inset on this screen size (0 without a camera hole): measured
    the first time the resource bars show, then remembered for that size."""
    if not on_phone(game):
        return 0
    known = game.__dict__.setdefault("_hud_insets", {})
    if game.size not in known and measure_now:
        remeasure(game)
    return known.get(game.size, 0)


def remeasure(game) -> bool:
    """Measure the HUD's inset on this screen and remember it: whether it
    changed (a first measurement of an inset counts)."""
    if not on_phone(game):
        return False
    known = game.__dict__.setdefault("_hud_insets", {})
    found = measure(game._current())
    if found is None or found == known.get(game.size, 0) and game.size in known:
        return False
    before = known.get(game.size)
    known[game.size] = found
    if found or before:
        log.info("The game's HUD is drawn %d px in from each side (a camera hole; %s before): "
                 "what's placed from a screen edge is looked for there", found, "?" if before is None else before)
    return before is not None or found != 0


def from_left(game, rect: Rect) -> Rect:
    """An area placed from the left edge, moved right by the inset."""
    return Rect(rect.x + inset(game), rect.y, rect.w, rect.h)


def from_right(game, rect: Rect) -> Rect:
    """An area placed from the right edge, moved left by the inset."""
    return Rect(rect.x - inset(game), rect.y, rect.w, rect.h)
