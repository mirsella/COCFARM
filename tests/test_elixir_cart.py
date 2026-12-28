"""The builder base's elixir cart is found wherever the view left it, and
whatever icon its bubble shows (issue 59)."""

import random

import cv2
import numpy as np
import pytest

from conftest import FakeClock, fixture
from farmbot.game import Game, T, normalize
from farmbot.tasks import builder

REACH = 26  # px: a tap this close to the cart's bubble opens its window


class CartWorld:
    """A builder base that stands still: a tap on the cart opens its window,
    Collect empties it, the X closes it. Other taps are kept in ``missed``."""

    def __init__(self, village, cart, full_window, empty_window):
        self.village, self.cart = village, cart
        self.windows = {False: full_window, True: empty_window}
        self.open = self.collected = False
        self.missed = []

    def screenshot(self):
        return (self.windows[self.collected] if self.open else self.village).copy()

    def tap(self, x, y):
        if self.open:
            if np.hypot(x - 895, y - 713) < 60:
                self.collected = True
            elif np.hypot(x - 1027, y - 167) < 40:
                self.open = False
        elif self.cart is not None and np.hypot(x - self.cart[0], y - self.cart[1]) <= REACH:
            self.open = True
        else:
            self.missed.append((x, y))

    def swipe(self, *_):
        pass

    def foreground_package(self):
        return ""


@pytest.fixture
def play(real_vision, monkeypatch):
    monkeypatch.setattr(Game, "zoom_out", lambda self, *a, **k: True)
    monkeypatch.setattr(Game, "deselect", lambda self, *a, **k: False)

    def start(village, cart):
        world = CartWorld(village, cart, normalize(fixture("bb_cart_window.png")),
                          normalize(fixture("bb_cart_window_empty.png")))
        clock = FakeClock()
        game = Game(world, real_vision, sleep=clock.sleep, clock=clock, reference_height=920, ui_scale=1.0,
                    rng=random.Random(0))
        game.refresh()
        return game, world

    return start


def moved(screen, dx, dy):
    """``screen`` as if the map lay (dx, dy) further on."""
    return cv2.warpAffine(screen, np.float32([[1, 0, dx], [0, 1, dy]]), screen.shape[1::-1],
                          borderMode=cv2.BORDER_REFLECT)


def other_icon(screen, x, y):
    """The bubble at (x, y) with the Battle button's crossed axes for its icon."""
    axes = cv2.resize(normalize(fixture("bb_cart_none.png"))[792:864, 36:136], (24, 20), interpolation=cv2.INTER_AREA)
    out = screen.copy()
    out[y - 12:y + 13, x - 12:x + 13] = (152, 176, 170)  # the drop, painted over in the bubble's own colour
    out[y - 10:y + 10, x - 12:x + 12] = axes
    return out


@pytest.mark.parametrize("name, cart", [
    ("bb_cart_partial.png", (755, 139)),  # after a battle: its usual spot
    ("bb_village.webp", (778, 79)),  # higher up
    ("bb_start_attack.webp", (780, 76)),
])
def test_a_part_full_cart_is_collected_wherever_the_view_left_it(play, name, cart):
    game, world = play(normalize(fixture(name)), cart)
    assert builder.collect_elixir_cart(game)
    assert world.collected and not world.open and world.missed == []


@pytest.mark.parametrize("dx, dy", [(0, 0), (0, 40), (-120, 60), (20, -130)])
def test_a_full_cart_is_collected_before_its_turn_wherever_the_view_left_it(play, dx, dy):
    game, world = play(moved(normalize(fixture("bb_cart_full.png")), dx, dy), (794 + dx, 182 + dy))
    assert builder.collect_elixir_cart(game, full_only=True)
    assert world.collected and world.missed == []


def test_the_carts_bubble_is_known_by_its_frame_whatever_its_icon(play):
    village = other_icon(normalize(fixture("bb_cart_partial.png")), 755, 139)
    game, world = play(village, (755, 139))
    assert game.find(T.BB_COLLECT_ELIXIR, threshold=0.75, region=builder._area_rect(builder.CART_AREA)) is None
    assert builder.collect_elixir_cart(game)
    assert world.collected and world.missed == []


def test_a_part_full_cart_waits_for_its_turn(play):
    game, world = play(normalize(fixture("bb_cart_partial.png")), (755, 139))
    assert not builder.collect_elixir_cart(game, full_only=True)
    assert not world.collected and world.missed == []


def test_an_empty_cart_taps_nothing(play):
    game, world = play(normalize(fixture("bb_cart_none.png")), None)
    assert not builder.collect_elixir_cart(game)
    assert world.missed == []  # the Clock Tower's bubble, by the dock too, least of all


def test_a_bubble_that_isnt_the_cart_doesnt_count_as_collected(play):
    game, world = play(normalize(fixture("bb_village.webp")), None)
    assert not builder.collect_elixir_cart(game)
    assert len(world.missed) == 1 and builder.memory(game).cart is None
