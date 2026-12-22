"""After Reload the game loads again for a few seconds; clearing popups
waits for it, so the "Welcome Back Chief!" it brings up is dismissed
instead of being left over the Battle button (2 Dec: a search then
failed, "battle button not visible")."""
from farmbot.game import T
from farmbot.tasks import village
from conftest import blank_screen

LOADING = 5.0  # s the game shows its loading screen after Reload


def _reloading_game(make_game, monkeypatch, loading=LOADING):
    game, _ = make_game(lambda d: blank_screen())
    reloaded, clicked = [], []

    def shown():
        if not reloaded:
            return {T.RELOAD}
        if game.clock() < reloaded[0] + loading:
            return set()  # the loading screen
        return {T.BATTLE} | ({T.OKAY} if T.OKAY not in clicked else set())

    def click(name, *a, **k):
        if name not in shown():
            return False
        clicked.append(name)
        if name == T.RELOAD:
            reloaded.append(game.clock())
        return True

    monkeypatch.setattr(game, "find", lambda name, *a, **k: name in shown())
    monkeypatch.setattr(game, "click", click)
    monkeypatch.setattr(game, "has", lambda name: name in (T.RELOAD, T.OKAY, T.BATTLE))
    monkeypatch.setattr(village, "close_ad", lambda g: False)
    monkeypatch.setattr(village, "pick_reward", lambda g: False)
    monkeypatch.setattr(village, "close_rate_dialog", lambda g: False)
    monkeypatch.setattr(village, "in_chest_room", lambda g, *a, **k: False)
    from farmbot.tasks import search
    monkeypatch.setattr(search, "refresh_for_new_content", lambda g: False)
    return game, clicked


def test_the_welcome_back_after_a_reload_is_dismissed(make_game, monkeypatch):
    game, clicked = _reloading_game(make_game, monkeypatch)
    assert village.clear_popups(game) == 2
    assert clicked == [T.RELOAD, T.OKAY]


def test_a_reload_that_never_comes_back_costs_only_the_wait(make_game, monkeypatch):
    game, clicked = _reloading_game(make_game, monkeypatch, loading=1000.0)
    start = game.clock()
    assert village.clear_popups(game) == 1
    assert game.clock() - start <= village.POPUP_SETTLE + village.RELOAD_WAIT + 2
