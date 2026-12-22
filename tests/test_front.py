"""When the game crashes to the emulator's home screen, the bot stops
tapping (its taps would open the apps and ads there)."""

import numpy as np
import pytest

from farmbot.game import FRONT_CHECK, Game, GameNotInFront

from conftest import FakeClock, FakeDevice

PACKAGE = "com.supercell.clashofclans"


def _game(real_vision):
    device, clock = FakeDevice(lambda d: np.zeros((672, 860, 3), np.uint8)), FakeClock()
    game = Game(device, real_vision, sleep=clock.sleep, clock=clock)
    game.package = PACKAGE
    return game, device, clock


def test_no_taps_once_another_app_is_in_front(real_vision):
    game, device, clock = _game(real_vision)
    game.tap(100, 100)
    device.package = "com.android.launcher3"  # the game crashed
    clock.now += FRONT_CHECK
    for tap in (lambda: game.tap(200, 200), lambda: game.tap_many([(1, 1), (2, 2)]),
                lambda: game.swipe(1, 1, 50, 50)):
        with pytest.raises(GameNotInFront):
            tap()
    assert device.taps == [(100, 100)]


def test_looked_at_only_every_few_seconds(real_vision):
    game, device, clock = _game(real_vision)
    calls = []
    real = device.foreground_package
    device.foreground_package = lambda: calls.append(1) or real()
    for _ in range(10):
        game.tap(1, 1)
    clock.now += FRONT_CHECK
    game.tap(1, 1)
    assert len(calls) == 2


def test_no_package_no_check(real_vision):
    game, device, _ = _game(real_vision)
    game.package = ""
    device.package = "com.android.launcher3"
    game.tap(1, 1)
    assert device.taps


def test_a_battle_whose_game_closed_is_noticed_in_seconds(real_vision):
    """Nothing is tapped while a battle plays out: the game closing must
    still be noticed, not watched to the 3-minute time limit and then
    reported as a missing result screen."""
    from farmbot.config import Config
    from farmbot.tasks import attack

    game, device, clock = _game(real_vision)
    device.package = "com.android.launcher3"  # closed mid-battle
    start = clock.now
    with pytest.raises(GameNotInFront):
        attack.finish_battle(game, Config())
    assert clock.now - start < 10
    assert not device.taps


def test_the_wait_for_the_result_notices_a_closed_game(real_vision):
    from farmbot.tasks import attack

    game, device, clock = _game(real_vision)
    device.package = "com.android.launcher3"
    with pytest.raises(GameNotInFront):
        attack._wait_for_result(game, attack.RESULT_TIMEOUT)


def test_google_play_asking_for_the_games_update_is_said_so(real_vision, monkeypatch):
    """The game opens Play's "Update available" screen: the bot says the
    game wants its update, not that it crashed."""
    from farmbot import wordbuttons
    from farmbot.geometry import Rect

    game, device, clock = _game(real_vision)
    monkeypatch.setattr(wordbuttons, "read", lambda image: [(Rect(80, 200, 280, 30), "Update available"),
                                                            (Rect(80, 290, 580, 30), "To use this app, download "
                                                             "the latest version.")])
    device.package = "com.android.vending"
    clock.now += FRONT_CHECK
    with pytest.raises(GameNotInFront, match="Google Play is asking to update Clash of Clans"):
        game.tap(1, 1)
    assert not device.taps


def test_google_play_in_front_for_something_else_is_said_as_before(real_vision, monkeypatch):
    from farmbot import wordbuttons

    game, device, clock = _game(real_vision)
    monkeypatch.setattr(wordbuttons, "read", lambda image: [])
    device.package = "com.android.vending"
    clock.now += FRONT_CHECK
    with pytest.raises(GameNotInFront, match="com.android.vending is in front instead of the game"):
        game.tap(1, 1)
