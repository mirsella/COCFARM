"""Looking around the game, as a person does between battles ("Look around
the game", farmbot/human.py): the clan chat opened and read a moment, the
Build list opened and scrolled, or a drag around the village. Nothing in
them is ever tapped: each is opened by its own button, looked at, and
closed again."""

from __future__ import annotations

import logging

from farmbot import human
from farmbot.game import Game, T
from farmbot.tasks import clan
from farmbot.tasks.build_list import LIST_STEP, LIST_SWIPE_FROM_BOTTOM, LIST_SWIPE_X, SLOW_SWIPE_MS
from farmbot.tasks.village import close_all_windows

log = logging.getLogger(__name__)

WANDER_DRAG = (90, 220)  # px a drag around the village moves the view, each way
WANDER_DRAGS = (1, 3)
WANDER_Y = 0.45  # the drags go through the middle of the village

# Timings, in seconds.
BUILD_LIST_TIMEOUT = 4  # for the Build list to open
BUILD_LIST_WAIT = 1.0  # after it opens


def _read(game: Game) -> None:
    game.wait(game.rng.uniform(*human.BROWSE_READ), exact=True)


def chat(game: Game) -> bool:
    """The clan chat: opened, looked at, closed."""
    if not (game.has(T.OPEN_CHAT) and game.has(T.CLOSE_CHAT)) or not clan._open_chat(game):
        return False
    _read(game)
    clan.close_chat(game)
    return True


def build_list(game: Game) -> bool:
    """The Build list: opened, scrolled a little, closed (which also drops
    anything selected)."""
    if not (game.has(T.BUILD) and game.has(T.CLOSE)):
        return False
    game.refresh()
    if not game.click(T.BUILD) or not game.wait_for(T.CLOSE, timeout=BUILD_LIST_TIMEOUT):
        return False
    game.wait(BUILD_LIST_WAIT)
    w, h = game.size
    x, y = w - LIST_SWIPE_X, h - LIST_SWIPE_FROM_BOTTOM
    game.swipe(x, y, x, y - LIST_STEP, duration_ms=SLOW_SWIPE_MS)
    _read(game)
    close_all_windows(game)
    return True


def wander(game: Game) -> bool:
    """A drag or a few around the village, then the view zoomed out again.
    Nothing may be selected (a finger on a selected building moves it): the
    Build list is opened and closed first, which drops whatever is, even a
    building being upgraded (it shows no Upgrade button to tell by)."""
    if getattr(game.device, "zoom_out", None) is None:
        return False  # (no way to put the view back)
    game.deselect(always=True)
    w, h = game.size
    cx, cy = w // 2, round(h * WANDER_Y)
    for _ in range(game.rng.randint(*WANDER_DRAGS)):
        dx = game.rng.randint(*WANDER_DRAG) * game.rng.choice((-1, 1))
        dy = game.rng.randint(*WANDER_DRAG) * game.rng.choice((-1, 1)) // 2
        game._drag_view(cx, cy, dx, dy)
        game.wait(game.rng.uniform(0.8, 2.5), exact=True)
    game.zoom_out(force=True)
    return True


KINDS = (("the clan chat", chat), ("the Build list", build_list), ("the village", wander))


def look_around(game: Game) -> str | None:
    """One of them, picked at random; the next if that one can't be done
    here. What was looked at, or None."""
    for name, look in human.order(game.rng, list(KINDS)):
        if look(game):
            return name
    return None

NUDGE_DRAG = (40, 110)  # px: an idle drag of the village, smaller than wander's


def nudge(game: Game) -> bool:
    """One small drag of the village, then the view zoomed out again (what
    a person waiting does with a thumb). Nothing selected first, as in
    :func:`wander`."""
    if getattr(game.device, "zoom_out", None) is None:
        return False
    game.deselect(always=True)
    w, h = game.size
    dx = game.rng.randint(*NUDGE_DRAG) * game.rng.choice((-1, 1))
    dy = game.rng.randint(*NUDGE_DRAG) * game.rng.choice((-1, 1)) // 2
    game._drag_view(w // 2, round(h * WANDER_Y), dx, dy)
    game.wait(game.rng.uniform(0.8, 2.0), exact=True)
    game.zoom_out(force=True)
    return True


def gaze(game: Game) -> bool:
    """Only looking at the village a while: nothing touched."""
    _read(game)
    return True


# Waiting between clan chat checks with attacking off (clan.idle_actions):
# light looks only. Each opens a window by its own button and closes it with
# its own Close (never Back), or drags the village; none taps the map.
IDLE_KINDS = (("the clan chat", chat), ("the Build list", build_list), ("a drag of the village", nudge),
              ("the village", gaze))


def idle(game: Game) -> str | None:
    """One idle look, picked at random; the next if that one can't be done
    here. What it was, or None."""
    for name, look in human.order(game.rng, list(IDLE_KINDS)):
        if look(game):
            return name
    return None
