"""A phone's own dialog over the game: found by its words, whatever font the phone draws it in."""

import cv2
import numpy as np
import pytest

from conftest import patch
from farmbot import wordbuttons
from farmbot.game import T
from farmbot.geometry import Rect
from farmbot.tasks import village


@pytest.fixture
def dialog(template_root, make_game, monkeypatch):
    """A game under a dialog whose words are ``said``."""
    cv2.imwrite(str(template_root / f"{T.RELOAD}.png"), patch(77))  # (the PC's, not what this phone draws)

    def show(*said: str, plain: bool = True):
        rng = np.random.default_rng(1)
        screen = rng.integers(0, 255, (773, 1718, 3), np.uint8)
        if plain:
            screen[200:570, 330:1450] = 0
        monkeypatch.setattr(wordbuttons, "read", lambda image: [
            (Rect(200, 60 + 80 * n, 150, 30), text) for n, text in enumerate(said)])
        game, _ = make_game(lambda _: screen)
        game.refresh()
        game.dialog_scale = 1.5
        return game

    return show


def test_the_idle_dialog_is_found_by_its_words(dialog):
    game = dialog("Anyone there?", "You have been disconnected due to inactivity.", "Reload game")
    found = game.find(T.RELOAD)
    h, w = game.screen.shape[:2]
    assert found is not None and found.point == (int(w * 0.1) + 275, int(h * 0.2) + 235)
    assert village.disconnected(game) and not village.another_device(game)


def test_another_device_is_not_taken_for_the_idle_dialog(dialog):
    game = dialog("Connection lost", "Another device is connecting to this Village.", "Reload")
    assert not village.disconnected(game) and village.another_device(game)


def test_a_village_is_not_read(dialog):
    assert not village.disconnected(dialog("Reload game", plain=False))
