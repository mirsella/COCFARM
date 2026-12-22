"""A pinch the game doesn't take at all: the view doesn't change, and a
view that doesn't change looked just like one already all the way out, so
the village stayed zoomed in from then on (issue #29)."""

import cv2
import numpy as np
import pytest

from farmbot.game import ZOOMED_IN, Game, view_scale
from farmbot.vision import TemplateLibrary, Vision

from conftest import REPO_TEMPLATES, FakeClock, fixture


def _out() -> np.ndarray:
    screen = fixture("home_centred_bob.webp")
    return np.ascontiguousarray(cv2.resize(screen, (1177, 920)))


def _zoomed(screen: np.ndarray, by: float) -> np.ndarray:
    h, w = screen.shape[:2]
    fit = cv2.getRotationMatrix2D((w / 2, h * 0.45), 0, by)
    return cv2.warpAffine(screen, fit, (w, h))


@pytest.mark.parametrize("by", [1.0, 1.04, 1.3, 1.6])
def test_how_far_in_the_village_shows_is_measured(by):
    scale = view_scale(_out(), _zoomed(_out(), by))
    assert scale is not None and abs(scale - by) < 0.03
    assert (scale >= ZOOMED_IN) is (by > 1.1)  # back from a battle (1.04x) is no zoomed-in view


def test_another_picture_is_not_measured():
    rng = np.random.default_rng(1)
    assert view_scale(_out(), rng.integers(0, 255, (920, 1177, 3), np.uint8)) is None


class DeadPinch:
    """The game takes no pinch: the view stays as it is."""

    def __init__(self, screen):
        self.screen, self.pinches = screen, 0

    def screenshot(self):
        return self.screen.copy()

    def zoom_out(self):
        self.pinches += 1
        return True

    def tap(self, x, y):
        pass

    def swipe(self, *args):
        pass


def _game(device):
    clock = FakeClock()
    game = Game(device, Vision(TemplateLibrary(REPO_TEMPLATES)), sleep=clock.sleep, clock=clock, reference_height=920)
    game.deselect = lambda always=False: False
    return game


def test_a_pinch_that_changes_nothing_on_a_zoomed_in_village_is_told(caplog):
    game = _game(DeadPinch(_zoomed(_out(), 1.4)))
    game.zoom_reference = _out()
    assert game.zoom_out()
    assert game.pinch_pans  # the bot mends it (the game to the background and back)
    assert game._zoomed_view is None  # not kept as "all the way out": the next zoom-out pinches again
    assert "didn't zoom" in caplog.text


@pytest.mark.parametrize("reference", [True, False])
def test_a_village_already_all_the_way_out_is_left_be(reference):
    game = _game(DeadPinch(_zoomed(_out(), 1.03)))
    game.zoom_reference = _out() if reference else None
    assert game.zoom_out()
    assert not game.pinch_pans and game._zoomed_view is not None


def test_the_reference_is_the_village_zoomed_out_at_load(make_game, monkeypatch):
    from farmbot.bot import Bot
    from farmbot.config import Config

    screen = _out()
    game, _ = make_game([screen])
    bot = Bot(game, Config())
    monkeypatch.setattr(game, "zoom_out", lambda force=False: True)
    monkeypatch.setattr(game, "refresh", lambda: screen)
    monkeypatch.setattr(game, "recentre", lambda view: None)
    bot._zoom_due = bot._centre_due = bot._home_fresh = True
    bot._centred()
    assert game.zoom_reference is not None and game.zoom_reference.shape == screen.shape
