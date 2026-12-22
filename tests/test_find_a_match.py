"""Find a Match: the regular Battle's, never Ranked Battle's (which spends
a ranked attack), and the lockout's countdown in the battle menu. Real
MuMu screenshots (860x672)."""

from pathlib import Path

import pytest

from farmbot.game import Game, T
from farmbot.tasks import search
from farmbot.vision import TemplateLibrary, Vision

from conftest import FakeClock, FakeDevice, fixture

REPO = Path(__file__).resolve().parents[1]
TEMPLATES = Path(search.__file__).resolve().parents[2] / "templates"  # the bot's own pictures


def _game(name):
    screen = fixture(name)
    device, clock = FakeDevice(lambda d: screen), FakeClock()
    game = Game(device, Vision(TemplateLibrary(TEMPLATES), default_threshold=0.85), sleep=clock.sleep, clock=clock)
    return game, device


def test_the_regular_find_a_match_is_tapped():
    game, device = _game("menu_both.png")
    assert search._find_a_match(game, timeout=5)
    assert len(device.taps) == 1 and device.taps[0][0] < 300  # the left card, not Ranked Battle (x ~430)


def test_ranked_battles_find_a_match_is_never_tapped():
    # Only Ranked Battle's Find a Match on show, the countdown not recognised
    # (a game update, say): nothing is tapped.
    game, device = _game("menu_countdown.png")
    real_has = game.has
    game.has = lambda name: name != T.ATTACK_COOLDOWN and real_has(name)
    assert game.find(T.FIND_MATCH) is not None  # Ranked Battle's
    assert not search._find_a_match(game, timeout=5)
    assert device.taps == []


def test_the_countdown_is_the_lockout():
    game, device = _game("menu_countdown.png")  # "Attack available in: 1m 20s", only Ranked's Find a Match
    with pytest.raises(search.SearchBlocked, match="attack countdown"):
        search._find_a_match(game, timeout=5)
    assert device.taps == []


def test_the_lockout_screens_return_home_is_pressed():
    game, device = _game("lockout_white.png")
    game.refresh()
    assert search._unable_to_attack(game)
    search._blocked(game, "its words")
    assert len(device.taps) == 1 and device.taps[0][0] < 120 and device.taps[0][1] > 580  # bottom left


def test_the_searching_screen_is_not_a_lockout():
    game, device = _game("searching.png")  # white, with a faded Return Home
    game.refresh()
    assert not search._unable_to_attack(game)
    assert game.find(T.LOCKOUT_RETURN_HOME) is None
    assert game.find(T.ATTACK_COOLDOWN) is None


def test_a_low_town_halls_find_a_match_is_tapped():
    # Below Town Hall 7 the Battle card is wider, its button shows the cost
    # under the words on a darker orange, and Ranked Battle is locked.
    game, device = _game("menu_low_th.png")
    assert search._find_a_match(game, timeout=5)
    assert len(device.taps) == 1 and device.taps[0][0] < 300
