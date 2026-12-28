"""Locate and verify the Builder dock cart on touch screens."""

from __future__ import annotations

import logging

import numpy as np

from farmbot.builderparts.timings import (CART_FLY_WAIT, DRAG_SETTLE, GLIDE_SETTLE,
                                         SHORT_DRAG_SETTLE, WINDOW_TIMEOUT)
from farmbot.builderparts.walls import _is_green
from farmbot.game import Game, T
from farmbot.geometry import Rect
from farmbot.vision import Match

log = logging.getLogger(__name__)


def _phone_cart_button(game: Game) -> Match | None:
    """Only trust Collect inside the cart. The grey button scores about
    0.82 on the POCO, and a size learned mid-animation can miss it entirely."""
    if not game.has(T.BB_CART_TITLE) or not game.find(T.BB_CART_TITLE):
        return None
    button = game.find(T.BB_CART_COLLECT, threshold=0.8)
    if button is None:
        # The title confirms the window is open: remeasure at phone sizes
        # even if adaptive matching is resting after an earlier miss.
        matches = game.find_any_size(T.BB_CART_COLLECT, (1.1, 1.05, 1.0, 0.95), 0.8)
        if matches:
            button = matches[0]
            log.debug("Elixir cart: found Collect after remeasuring (match %.2f)", button.score)
    return button


def _open_phone_cart(game: Game, point: tuple[int, int]) -> Match | None:
    """Wait for the cart title before trusting a Collect button on a phone."""
    if not game.has(T.BB_CART_TITLE):
        log.warning("Elixir cart: missing title picture; leaving Collect alone")
        return None
    from farmbot.tasks import builder

    for attempt in range(2):  # (a tap gets lost now and then)
        if attempt:
            cart = builder._dock_cart(game)
            if cart is None:
                return None  # the view moved or another window opened
            point = cart.point
        game.tap(*point, jitter=3)
        if game.wait_for(T.BB_CART_TITLE, timeout=WINDOW_TIMEOUT):
            game.wait(GLIDE_SETTLE)  # let the window finish opening
            game.refresh()
            button = builder._phone_cart_button(game)
            if not button:
                log.warning("Elixir cart: couldn't confirm both the title and Collect; leaving it alone")
            return button
        log.warning("Elixir cart: its title didn't appear")
        if game.find(T.BB_CART_COLLECT, threshold=0.8):
            break  # a different Collect window
    return None


def _empty_cart(game: Game, point: tuple[int, int]) -> bool | None:
    from farmbot.tasks import builder

    button = _open_phone_cart(game, point)
    if button is None:
        return None
    if not _is_green(game.screen, button):
        return False
    game.tap_match(button)
    game.wait(CART_FLY_WAIT)
    game.refresh()
    again = builder._phone_cart_button(game)
    if not again or _is_green(game.screen, again):
        log.warning("Elixir cart: couldn't confirm Collect turned grey; trying again next visit")
        return None
    log.info("Collected the elixir cart")
    return True


CART_SIZES = (1.0, 0.86, 0.94, 1.07)  # of its pictures, taken on a phone with the view zoomed out
CART_THRESHOLD = 0.7  # (snow falling over it takes it down to 0.79; nothing else on 80 screens got past 0.4)


CART_DRAGS = 3
CART_SHORT_DRAG = (500, 250, 450, 425, 600)  # half the distance, so the glide can't skip the dock


def cart_world(game: Game, sizes: tuple[float, ...] = CART_SIZES) -> Match | None:
    """The elixir cart itself on the current screenshot, whatever its tag shows."""
    w, h = game.size
    region = game.region([w // 6, 0, w - 2 * (w // 6), h * 4 // 5])  # (down to the row of buttons)
    matches = game.find_any_size(T.BB_CART_WORLD, sizes, CART_THRESHOLD, region)
    return matches[0] if matches else None


def _dock_cart(game: Game) -> Match | None:
    """Look for a partly covered cart only where the boat puts the dock.
    The offset scales with zoom: about 230 px left and 75 down at a boat
    width of 86. Never tap a position inferred from the boat alone."""
    from farmbot.tasks import builder

    cart = builder.cart_world(game)
    if cart or not game.has(T.BB_BUILDER_BOAT):
        return cart
    boat = builder._sized_match(game, T.BB_BUILDER_BOAT, builder.BOAT_SIZES + (1.7, 1.8, 1.9, 2.0), builder.BOAT_THRESHOLD)
    if boat is None:
        return None
    x, y = boat.x - round(2.7 * boat.w), boat.y + round(0.85 * boat.w)
    w, h = game.size
    r = round(0.7 * boat.w)
    if not (w // 6 < x < w * 5 // 6 and r < y < h * 4 // 5 - r):
        return None
    region = Rect(x - r, y - r, 2 * r, 2 * r)
    for match in game.find_any_size(T.BB_CART_WORLD, CART_SIZES + (1.15, 1.25, 1.33), 0.60, region):
        if abs(match.x - x) <= r // 2 and abs(match.y - y) <= r // 2:
            log.info("Elixir cart: found by the boat (match %.2f)", match.score)
            return match
    return None


def _drag_to_cart(game: Game, drag=None, limit: int = CART_DRAGS) -> tuple[Match | None, int]:
    """Drag the dock down into view until the cart shows: the cart, and how many drags it took."""
    from farmbot.tasks import builder

    drag = drag or builder.BOAT_DRAG
    for drags in range(limit + 1):
        cart = builder._dock_cart(game)
        if cart is not None:
            # The map may still be gliding. Only use fresh coordinates.
            game.wait(GLIDE_SETTLE)
            game.refresh()
            cart = builder._dock_cart(game)
            if cart is not None:
                return cart, drags
        if drags == limit:
            break
        game.swipe(*drag)
        game.wait(DRAG_SETTLE)
        game.refresh()
    return None, limit


def _collect_by_the_dock(game: Game, view: np.ndarray) -> bool | None:
    """On a phone's wide screen the zoomed-out view stops short of the dock: drag it down into view,
    empty the cart there, and put the view back as it was in ``view``. True if it was collected."""
    from farmbot.tasks import builder

    drag = builder.BOAT_DRAG
    cart, drags = _drag_to_cart(game)
    if cart is None:
        # The map was left with the dock below the screen, so those drags took it further away. One
        # drag up from the first base's corner is about the view the builder base opens on.
        log.info("Elixir cart: not in view; looking again in shorter steps from the first base")
        game.zoom_out(force=True)  # a battle can leave the view closer than the remembered zoom
        builder._to_first_base(game)
        game.swipe(*builder.BOAT_DRAG)
        game.wait(DRAG_SETTLE)
        view = game.refresh().copy()
        drag = CART_SHORT_DRAG
        cart, drags = _drag_to_cart(game, drag, 2 * CART_DRAGS)
    collected = None
    if cart is None:
        log.warning("Elixir cart: not found by the dock")
    else:
        collected = _empty_cart(game, cart.point)
        builder._close_window(game)  # (still open with its Collect button not seen: the drags back would scroll it)
        if collected is False:
            log.info("Elixir cart: nothing to collect")
    x1, y1, x2, y2, ms = drag
    for _ in range(drags):  # (the dock and the base share too little for builder.restore_view alone)
        game.swipe(x2, y2, x1, y1, ms)
        game.wait(SHORT_DRAG_SETTLE)
    builder.restore_view(game, view)
    return collected
