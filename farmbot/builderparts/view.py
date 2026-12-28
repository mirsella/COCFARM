"""Whether the builder base shows, and its map dragged."""

from __future__ import annotations

import numpy as np

from farmbot import hud
from farmbot.builderparts.timings import DRAG_SETTLE, SHORT_DRAG_SETTLE
from farmbot.game import Game, T, view_change, VIEW_STILL

BATTLE_AREA = [0, -200, 220, 200]  # [x, y, w, h]: the Battle button, bottom left


def in_builder_base(game: Game, refresh: bool = True) -> bool:
    """Whether the screen shows the builder base (``refresh``: looks again first)."""
    if not game.has(T.BB_BATTLE):
        return False
    if refresh:
        game.refresh()
    return game.find(T.BB_BATTLE, region=hud.from_left(game, game.region(BATTLE_AREA))) is not None


# The map holds two bases; the second lies up and left of the first (whose
# dock the boat home is at). Upgrading something on the second leaves the
# camera there: drag the map up and left (the view goes down and right)
# until it stops moving, at the first base, then pull the dock into view.
# Drags stay clear of the buttons a selected building shows at the bottom.
FIRST_BASE_DRAG = (725, 580, 425, 280, 700)
BATTLE_BUTTON = (3.0, 12.0, 1.5)  # around the Battle label, in its heights (either side, above, below): the
# button and the margin its touch reaches past it (a boat 45 px above it opened the battle menu)
FIRST_BASE_DRAGS = 8


def _behind_battle(game: Game, point: tuple[int, int]) -> bool:
    if not game.has(T.BATTLE):
        return False
    label = game.find(T.BATTLE)  # the button's "Battle" label, at its bottom
    if label is None:
        return False
    if point[1] >= label.y - BOTTOM_ROW * label.h:
        return True  # behind the bottom row of buttons
    side, above, below = (round(k * label.h) for k in BATTLE_BUTTON)
    return (abs(point[0] - label.x) <= label.w // 2 + side
            and label.y - above <= point[1] <= label.y + below)


# Shorter drags read as taps in the game: they select (and a drag starting on
# a selected building moves it). A smaller move goes out and back.
VIEW_LEAST_DRAG = 80
VIEW_MS = 900


def _to_first_base(game: Game) -> None:
    """Drag the view down and right until it stops: the first base."""
    before = game.refresh().copy()
    for _ in range(FIRST_BASE_DRAGS):
        game.swipe(*FIRST_BASE_DRAG)
        game.wait(DRAG_SETTLE)
        if view_change(before, game.refresh()) < VIEW_STILL:
            break
        before = game.screen.copy()


def _drag(game: Game, cx: int, cy: int, dx: int, dy: int) -> None:
    """Move the map by (dx, dy) with drags around (cx, cy), none short
    enough to count as a tap."""
    moves = [(dx, dy)]
    if np.hypot(dx, dy) < VIEW_LEAST_DRAG:
        moves = [(dx + VIEW_LEAST_DRAG, dy), (-VIEW_LEAST_DRAG, 0)]
    for mx, my in moves:
        game.swipe(cx - mx // 2, cy - my // 2, cx + mx // 2, cy + my // 2, VIEW_MS)
        game.wait(SHORT_DRAG_SETTLE)


BOTTOM_ROW = 3.0
