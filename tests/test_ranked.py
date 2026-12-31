"""Ranked battles: Ranked Battle's Find a Match (only from farmbot/tasks/ranked.py), and
battles fought for stars. Real MuMu screenshots of the battle menu."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from farmbot import screens
from farmbot.bot import Bot
from farmbot.config import Config
from farmbot.game import Game
from farmbot.tasks import attack, ranked, search
from farmbot.vision import TemplateLibrary, Vision

from conftest import FakeClock, FakeDevice, draw_button, fixture
from test_flow import near, scout_screen

TEMPLATES = Path(search.__file__).resolve().parents[2] / "templates"  # the bot's own pictures


def _game(name):
    screen = fixture(name)
    device, clock = FakeDevice(lambda d: screen), FakeClock()
    game = Game(device, Vision(TemplateLibrary(TEMPLATES), default_threshold=0.85), sleep=clock.sleep, clock=clock)
    return game, device


def test_ranked_battles_find_a_match_is_the_one_on_the_right():
    game, _ = _game("menu_both.png")
    game.refresh()
    button = ranked.ranked_button(game)
    assert button is not None and button.x > search.REGULAR_MATCH_RIGHT
    # The farming search still takes the other one.
    from farmbot.geometry import Rect

    regular = game.find(search.T.FIND_MATCH, region=Rect(0, 0, search.REGULAR_MATCH_RIGHT, game.size[1]))
    assert regular is not None and regular.x < button.x


def test_not_signed_up_for_the_tournament_starts_nothing(monkeypatch, caplog):
    # The card shows Join Tournament where Find a Match goes: the bot doesn't sign up.
    game, device = _game("menu_join_tournament.png")
    monkeypatch.setattr(ranked.screens, "settle", lambda g: screens.Screen.HOME)
    with caplog.at_level("INFO"):
        assert ranked.attacks(game, Config()) == 0
    assert device.taps == [] and "not signed up" in caplog.text


def test_ranked_attacks_go_on_until_there_are_none(monkeypatch):
    game, device = _game("menu_both.png")
    monkeypatch.setattr(ranked.screens, "settle", lambda g: screens.Screen.HOME)
    fought = []
    left = [3]

    def battle(g, cfg, for_stars=False):
        fought.append(for_stars)
        left[0] -= 1

    monkeypatch.setattr(ranked.attack, "attack", battle)
    monkeypatch.setattr(ranked, "_to_battle", lambda g: left[0] > 0)  # (the fourth tap leads nowhere: none left)
    assert ranked.attacks(game, Config()) == 3
    assert fought == [True, True, True]  # each for stars
    assert len(device.taps) == 4 and all(x > 300 for x, _ in device.taps)  # Ranked Battle's button each time


def test_a_battle_for_stars_is_not_left_over_loot(make_game):
    # The loot stops coming and the storages would be full: a ranked or war
    # battle is still left to end by itself.
    state = {"looks": 0}

    def screen_of(device):
        state["looks"] += 1
        screen = scout_screen((20_000, 20_000))  # nothing more to take
        draw_button(screen, "buttons/end_battle", 100, 700)
        if state["looks"] > 60 and not state.get("home"):
            draw_button(screen, "buttons/return_home", 900, 300)  # the game ended it
        return screen

    def on_tap(x, y):
        if near((x, y), 130, 720):
            state["ended_early"] = True
        if near((x, y), 930, 320):
            state["home"] = True

    game, _ = make_game(screen_of, on_tap=on_tap)
    cfg = Config()
    cfg.attack.no_loot_seconds, cfg.attack.end_at_loot_share = 5, 0.5
    start = game.clock()
    attack.finish_battle(game, cfg, target=search.Loot(500_000, 500_000, 0), room={"gold": 1}, for_stars=True)
    assert not state.get("ended_early") and state.get("home")
    assert game.clock() - start > 60


def test_the_bot_makes_ranked_attacks_before_farming_and_not_again_for_an_hour(make_game, monkeypatch):
    from datetime import datetime, timedelta

    game, _ = make_game(lambda d: None)
    cfg = Config()
    now = [datetime(2026, 11, 10, 12)]
    bot = Bot(game, cfg, now=lambda: now[0])
    calls = []
    monkeypatch.setattr(ranked, "attacks", lambda g, c, back, **k: calls.append(1) or back(True) or back(False) or 2)
    monkeypatch.setattr(game, "zoom_out", lambda **k: None)
    bot.ranked_attacks()
    assert not calls  # off unless switched on
    cfg.ranked.enabled = True
    bot.ranked_attacks()
    bot.ranked_attacks()
    assert len(calls) == 1 and bot.session["ranked"] == 2
    now[0] += timedelta(minutes=61)
    bot.ranked_attacks()
    assert len(calls) == 2


def test_ranked_confirm_attack_is_answered_on_its_own_attack(monkeypatch):
    # Seen live: Ranked Battle's Find a Match leads to the army's window, then
    # the war's own "Confirm Attack" question (a real ranked screen). Its
    # green Attack! is tapped, not the army window's under it, and the
    # battle follows.
    state = {"at": "confirm"}
    shots = {"confirm": fixture("ranked_confirm.png"), "battle": fixture("scout.webp")}

    def tap(x, y):
        state["at"] = "battle" if 606 < x < 826 and 532 < y < 628 else "confirm"

    device, clock = FakeDevice(lambda d: shots[state["at"]], tap), FakeClock()
    game = Game(device, Vision(TemplateLibrary(TEMPLATES), default_threshold=0.85), sleep=clock.sleep, clock=clock)
    assert ranked._to_battle(game)
    assert len(device.taps) == 1


@pytest.mark.parametrize("left", [True, False])
def test_the_ranked_army_is_made_once_and_only_with_an_attack_to_make(make_game, monkeypatch, left):
    # Discord suggestion: ranked battles with an army of their own.
    game, _ = make_game(lambda d: None)
    made, tapped = [], []
    monkeypatch.setattr(ranked, "open_menu", lambda g: True)
    monkeypatch.setattr(ranked, "ranked_button", lambda g: SimpleNamespace(x=1, y=2) if left and not tapped else None)
    monkeypatch.setattr(ranked.screens, "settle", lambda g: ranked.screens.Screen.HOME)
    monkeypatch.setattr(game, "tap", lambda x, y: tapped.append((x, y)))
    monkeypatch.setattr(ranked, "_to_battle", lambda g: True)
    monkeypatch.setattr(ranked.attack, "attack", lambda *a, **k: None)
    monkeypatch.setattr(ranked.starlog, "record", lambda *a, **k: None)
    done = ranked.attacks(game, Config(), prepare=lambda: made.append(len(tapped)))
    assert made == ([0] if left else []) and done == (1 if left else 0)  # (made before the first battle)


@pytest.mark.parametrize("clears", [True, False])
def test_a_reward_over_battle_is_closed_and_the_menu_tried_again(make_game, monkeypatch, clears):
    # Seen live: the Star Bonus opened over Battle after a ranked battle, and the attacks left waited an hour.
    game, _ = make_game(lambda d: None)
    covered = [True]
    monkeypatch.setattr(ranked, "open_menu", lambda g: not covered[0])
    monkeypatch.setattr(ranked, "ranked_button", lambda g: None)

    def settle(g):
        covered[0] = not clears
        return screens.Screen.HOME

    monkeypatch.setattr(ranked.screens, "settle", settle)
    if clears:
        assert ranked.attacks(game, Config()) == 0
    else:
        with pytest.raises(ranked.RankedError):
            ranked.attacks(game, Config())


def test_a_failed_look_is_tried_again_and_loot_joins_the_run_totals(make_game, monkeypatch):
    game, _ = make_game(lambda d: None)
    cfg, moved = Config(), []
    cfg.ranked.enabled = True
    bot = Bot(game, cfg)
    game.mobile = SimpleNamespace(before_collection=lambda: "before", transfer=lambda *a: moved.append(a))
    monkeypatch.setattr(bot, "_settled_resources", lambda: "after")

    def one_then_stuck(g, c, back, **k):
        back(True)
        raise ranked.RankedError("covered")

    monkeypatch.setattr(ranked, "attacks", one_then_stuck)
    for n in (1, 2):
        with pytest.raises(ranked.RankedError):
            bot.ranked_attacks()
        assert bot.session["ranked"] == len(moved) == n
    assert moved[0] == ("Ranked battle", "before", "after")
