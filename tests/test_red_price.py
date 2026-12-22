"""A wall price in the game's red (not enough to pay) is told from one unread."""
from types import SimpleNamespace

import numpy as np

from farmbot.tasks import village


def _game(colour):
    screen = np.full((400, 600, 3), (90, 121, 160), np.uint8)  # the row's brown (BGR)
    entry = SimpleNamespace(x=100, y=100, h=20)
    r = village._price_rect(entry)
    screen[r.y + 5:r.y + r.h - 5, r.x + 10:r.x + r.w - 10] = colour
    return SimpleNamespace(screen=screen), entry


def test_red_digits_mean_too_dear():
    assert village.price_is_red(*_game((113, 125, 245)))


def test_white_digits_and_bare_rows_are_not_red():
    assert not village.price_is_red(*_game((251, 254, 255)))
    assert not village.price_is_red(*_game((90, 121, 160)))
