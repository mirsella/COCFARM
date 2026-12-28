"""Discord suggestion: when the account is opened on another device (your
phone), the game here says "Another device is connecting to this Village"
with a Reload that would log the phone out. bot.other_device leaves it to
the phone a while ("wait") or until Resume ("pause") instead."""
import pytest

from farmbot import wordbuttons
from farmbot.config import Config
from farmbot.game import T
from farmbot.vision import Rect
from farmbot.tasks import village
from conftest import blank_screen
from test_reload_popups import _reloading_game

OTHER = ["Connection lost", "Another device is connecting to this", "Village.", "RELOAD"]
IDLE = ["Anyone there?", "You have been disconnected due to", "inactivity.", "RELOAD GAME"]


def _words(monkeypatch, lines):
    monkeypatch.setattr(wordbuttons, "read", lambda image: [(None, t) for t in lines])


@pytest.mark.parametrize("lines, other", [(OTHER, True), (IDLE, False), ([], False)])
def test_the_other_device_window_is_told_from_the_idle_one(make_game, monkeypatch, lines, other):
    game, _ = make_game(lambda d: blank_screen())
    game.refresh()
    monkeypatch.setattr(game, "find", lambda name, *a, **k: object() if name == T.RELOAD else None)
    monkeypatch.setattr(game, "has", lambda name: True)
    _words(monkeypatch, lines)
    assert village.another_device(game) is other


def test_its_reload_is_left_alone_when_the_account_is_left_to_the_other_device(make_game, monkeypatch):
    game, clicked = _reloading_game(make_game, monkeypatch)
    _words(monkeypatch, OTHER)
    game.leave_to_other_device = True
    with pytest.raises(village.OtherDevice):
        village.clear_popups(game)
    assert T.RELOAD not in clicked


def test_the_idle_window_is_reloaded_as_before(make_game, monkeypatch):
    game, clicked = _reloading_game(make_game, monkeypatch)
    _words(monkeypatch, IDLE)
    game.leave_to_other_device = True
    village.clear_popups(game)
    assert clicked[0] == T.RELOAD


def test_set_to_take_it_back_its_reload_word_is_tapped(make_game, monkeypatch):
    # (18 Dec, live: its "Reload" is too short for the "Reload Game" picture's click: the
    # window was taken for the village under it, and never closed.)
    game, _ = make_game(lambda d: blank_screen())
    game.refresh()
    up = [True]
    monkeypatch.setattr(game, "find", lambda name, *a, **k: object() if name == T.RELOAD and up[0] else None)
    monkeypatch.setattr(game, "click", lambda name, *a, **k: False)
    monkeypatch.setattr(game, "has", lambda name: True)
    monkeypatch.setattr(wordbuttons, "read", lambda image: [(Rect(0, 0, 200, 20), OTHER[0]), (Rect(0, 30, 300, 20), OTHER[1]),
                                                            (Rect(150, 150, 100, 30), "RELOAD")] if up[0] else [])
    taps = []

    def tap(x, y, *a, **k):
        taps.append((x, y))
        up[0] = False

    monkeypatch.setattr(game, "tap", tap)
    for name in ("close_ad", "pick_reward", "close_rate_dialog"):
        monkeypatch.setattr(village, name, lambda g: False)
    monkeypatch.setattr(village, "in_chest_room", lambda g, *a, **k: False)
    from farmbot.tasks import search
    monkeypatch.setattr(search, "refresh_for_new_content", lambda g: False)
    village.clear_popups(game)
    h, w = game.screen.shape[:2] if game.screen is not None else blank_screen().shape[:2]
    assert taps == [(int(w * 0.2) + 200, int(h * 0.3) + 165)]


def test_an_unknown_choice_is_refused():
    cfg = Config()
    cfg.bot.other_device = "ignore"
    with pytest.raises(ValueError, match="other_device"):
        cfg.validate()


def _bot(make_game, choice):
    from farmbot.bot import Bot

    game, _ = make_game(lambda d: blank_screen())
    cfg = Config()
    cfg.bot.other_device = choice
    cfg.bot.other_device_wait = 20
    bot = Bot(game, cfg)
    sent = []
    bot.notifier.send = lambda title, *a, **k: sent.append(title)
    return bot, sent


def test_wait_leaves_it_the_minutes_set_then_takes_it_back_once(make_game):
    bot, sent = _bot(make_game, "wait")
    bot._leave_to_other_device()
    assert bot.game.leave_to_other_device  # (the window's Reload is left alone)
    start = bot.game.clock()
    bot._wait_for_other_device()
    assert bot.game.clock() - start >= 20 * 60 and sent == ["Playing on another device"]
    bot._leave_to_other_device()
    assert not bot.game.leave_to_other_device  # the next round reloads: the account taken back
    bot._leave_to_other_device()
    assert bot.game.leave_to_other_device  # and left to the phone again if it opens it again


def test_pause_waits_for_resume(make_game, monkeypatch):
    bot, _ = _bot(make_game, "pause")
    waits = []

    def wait(seconds, *a, **k):
        waits.append(seconds)
        if len(waits) == 3:
            bot.pause_event.clear()  # Resume pressed

    monkeypatch.setattr(bot.game, "rest", wait)
    said = []
    bot._on_status = said.append
    bot._wait_for_other_device()
    assert len(waits) == 3 and said == ["Paused: you're playing on another device", "Resuming"]


def test_take_back_reloads_at_once_as_before(make_game):
    bot, _ = _bot(make_game, "reload")
    bot._leave_to_other_device()
    assert not bot.game.leave_to_other_device and not bot._other_device_shown()


def test_a_round_that_failed_on_the_window_is_left_to_the_other_device(make_game, monkeypatch):
    bot, _ = _bot(make_game, "wait")
    bot._leave_to_other_device()
    monkeypatch.setattr(village, "another_device", lambda g: True)
    assert bot._other_device_shown()


def test_through_the_run_loop_one_wait_then_the_account_taken_back(make_game, monkeypatch):
    bot, sent = _bot(make_game, "wait")
    left = []

    def cycle():
        left.append(bot.game.leave_to_other_device)
        if len(left) == 1:
            raise village.OtherDevice()
        bot.attacks += 1
        return True

    monkeypatch.setattr(bot, "cycle", cycle)
    monkeypatch.setattr(bot, "_rest_after_round", lambda *a, **k: None)
    bot.config.bot.max_attacks = 1
    start = bot.game.clock()
    bot.run()
    assert left == [True, False]  # the second round reloads the window: the account taken back
    assert bot.game.clock() - start >= 20 * 60 and sent.count("Playing on another device") == 1
    assert bot.errors == 0  # (not counted as a failed round)


def test_a_restart_onto_the_window_leaves_it_to_you(make_game, monkeypatch):
    bot, sent = _bot(make_game, "wait")
    bot._leave_to_other_device()

    def restart():
        raise village.OtherDevice()

    monkeypatch.setattr(bot, "restart_game", restart)
    monkeypatch.setattr(bot, "_save_error_screen", lambda: None)
    bot._round_failed(RuntimeError("a tap missed"))
    assert "Playing on another device" in sent and bot._device_reload_next
