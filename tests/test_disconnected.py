"""A "Reload Game" window over a chest room (the game was idle too long, or
lost its connection): the bot presses Reload Game instead of tapping the
chest under it, which takes no taps, for minutes on end."""

from farmbot import screens
from farmbot.game import T
from farmbot.tasks import village

from conftest import fixture
from test_login import _bot


def _after_reload(real_vision):
    """A game on the chest room with the window over it, until Reload Game is tapped."""
    shown = {"screen": fixture("chest_room_disconnected.png")}
    bot, game, device, _ = _bot(real_vision, shown["screen"])
    device.screens = lambda d: shown["screen"]
    game.refresh()
    reload_at = game.find(T.RELOAD)
    assert reload_at is not None  # (the picture knows this look of the window)

    def tap(x, y):
        if abs(x - reload_at.x) < 60 and abs(y - reload_at.y) < 20:
            shown["screen"] = fixture("chest_room.webp")  # (reloaded: the chest room on its own)

    device.on_tap = tap
    return game, device, shown, reload_at


def test_a_reload_window_over_a_chest_room_is_a_popup_not_the_chest(real_vision):
    game, _, _, _ = _after_reload(real_vision)
    assert village.in_chest_room(game, refresh=True)  # (the chest room's Skip shows under the window)
    assert screens.identify(game) is screens.Screen.POPUP


def test_the_chest_isnt_tapped_under_a_reload_window(real_vision):
    game, device, _, _ = _after_reload(real_vision)
    game.refresh()
    assert village.open_event_chests(game) == 0
    assert device.taps == []


def test_clearing_popups_presses_reload_game_first(real_vision):
    game, device, _, reload_at = _after_reload(real_vision)
    village.clear_popups(game, rounds=1)
    assert device.taps, "nothing was tapped"
    x, y = device.taps[0]
    assert abs(x - reload_at.x) < 60 and abs(y - reload_at.y) < 20  # Reload Game, not the chest


def test_home_after_a_battle_gives_up_on_a_chest_that_never_opens(monkeypatch):
    # A chest room that stays whatever is tapped (a window over it the bot has no picture for):
    # the wait for the village after a battle ends, instead of opening "chests" for good.
    from types import SimpleNamespace

    from farmbot.bot import Bot
    from conftest import FakeClock

    clock = FakeClock()
    game = SimpleNamespace(refresh=lambda: None, find=lambda name: None, clock=clock, wait=lambda s, exact=False:
                           clock.sleep(s))
    opened = []

    def open_chests(g):
        opened.append(clock())
        assert len(opened) < 10, "still opening chests after 10 tries"  # (the bug: for good)
        clock.sleep(19)  # (taps, Skip and a wait for Continue: about this long each time)
        return 1

    monkeypatch.setattr(village, "in_chest_room", lambda g, refresh=False: True)
    monkeypatch.setattr(village, "open_event_chests", open_chests)
    bot = SimpleNamespace(game=game)
    assert Bot._home_after_battle(bot, timeout=20) is False
    assert len(opened) <= 3 and clock() < 120
