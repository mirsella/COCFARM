"""The game on its login screen (no account): the bot stops instead of
restarting the game over and over."""

import numpy as np
import pytest

from farmbot import friendly, gamecheck, screens
from farmbot.bot import Bot
from farmbot.config import Config
from farmbot.game import Game

from conftest import FakeClock, FakeDevice, fixture


def _bot(real_vision, screen):
    device, clock = FakeDevice(lambda d: screen), FakeClock()
    game = Game(device, real_vision, sleep=clock.sleep, clock=clock, ui_scale=1.0)
    cfg = Config()
    cfg.bot.error_screens = ""
    sent = []
    bot = Bot(game, cfg)
    bot.notifier.send = lambda *a, **k: sent.append(a)
    return bot, game, device, sent


def test_the_login_screen_is_recognised(real_vision):
    _, game, _, _ = _bot(real_vision, fixture("login.png"))
    assert screens.identify(game) is screens.Screen.LOGIN


def test_not_logged_in_stops_the_bot(real_vision, caplog):
    bot, _, device, sent = _bot(real_vision, fixture("login.png"))
    with caplog.at_level("INFO"), pytest.raises(screens.NotLoggedIn):
        bot.run()
    assert device.taps == []  # never "Play without Supercell ID", or anything else
    assert "isn't logged in" in caplog.text
    assert sent and sent[0][0] == "Stopped by a problem"


def test_the_check_names_the_login_screen(real_vision):
    _, game, _, _ = _bot(real_vision, fixture("login.png"))
    assert gamecheck.why_not(game) == "login"
    assert not getattr(game, "village_seen", False)


def test_a_village_seen_is_remembered(make_game, monkeypatch):
    """(gui.restart_wait: the game is in English, so a stuck one is an outage)"""
    game, _ = make_game(lambda d: np.zeros((920, 1600, 3), np.uint8))
    for screen, seen in ((screens.Screen.UNKNOWN, False), (screens.Screen.HOME, True), (screens.Screen.UNKNOWN, True)):
        monkeypatch.setattr(screens, "_identify", lambda *a: screen)
        screens.identify(game)
        assert getattr(game, "village_seen", False) is seen


def test_the_check_says_why_there_is_no_village(make_game):
    game, _ = make_game(lambda d: np.full((920, 1600, 3), 90, np.uint8))  # nothing known
    answers = {"persist.sys.locale": "en-US", "size": "Physical size: 860x672", "density": "Physical density: 240"}
    game.device.shell = lambda *a: answers.get(a[-1], "")
    assert gamecheck.why_not(game) == ""
    answers["density"] = "Physical density: 160"
    assert gamecheck.why_not(game) == "display"
    game.device._android_language = "fr-FR"
    assert gamecheck.why_not(game) == "language"


def test_said_in_plain_words():
    problem = friendly.explain(str(screens.NotLoggedIn()))
    assert problem.title == "Clash of Clans isn't logged in"


def test_a_village_isnt_the_login_screen(real_vision):
    _, game, _, _ = _bot(real_vision, fixture("home.webp"))
    assert screens.identify(game) is not screens.Screen.LOGIN
