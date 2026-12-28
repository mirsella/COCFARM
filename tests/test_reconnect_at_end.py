"""A "Connection lost" over the battle's end (1 Dec): Try Again is tapped,
and a battle still on once the game is back is ended again, instead of
waiting out the result screen and failing the round."""
import random

from farmbot.config import Config
from farmbot.game import T
from farmbot.tasks import attack


class _Game:
    """Shows each screen of ``screens`` (the names on show) in turn, one per refresh."""

    def __init__(self, screens):
        self.screens, self.shown, self.now, self.clicked = list(screens), set(), 0.0, []

    def clock(self):
        return self.now

    def wait(self, seconds, exact=False):
        self.now += seconds

    def check_in_front(self):
        pass

    def refresh(self):
        self.shown = self.screens.pop(0) if self.screens else self.shown
        self.now += 0.5

    def has(self, name):
        return True

    def find(self, name):
        return name in self.shown

    def click(self, name):
        self.clicked.append(name)
        return name in self.shown

    def click_when_visible(self, name, timeout=0):
        self.clicked.append(name)
        return True


def test_try_again_then_the_battle_is_ended_again(monkeypatch):
    monkeypatch.setattr(attack, "pick_reward", lambda game: False)
    game = _Game([{T.TRY_AGAIN, T.END_BATTLE}, {T.END_BATTLE}, set(), {T.RETURN_HOME}])
    assert attack._wait_for_result(game, timeout=25)
    assert game.clicked == [T.TRY_AGAIN, T.END_BATTLE, T.SURRENDER_OK]


def test_without_a_lost_connection_a_battle_on_show_is_not_ended_again(monkeypatch):
    # (End Battle can still show a moment after it was pressed: no second press without a reconnect)
    monkeypatch.setattr(attack, "pick_reward", lambda game: False)
    game = _Game([{T.END_BATTLE}, {T.RETURN_HOME}])
    assert attack._wait_for_result(game, timeout=25)
    assert game.clicked == []


def test_a_reconnect_gives_the_result_screen_more_time(monkeypatch):
    monkeypatch.setattr(attack, "pick_reward", lambda game: False)
    # 15 s of nothing after the reconnect: past the first 5 s, within the reconnect's own wait.
    game = _Game([{T.TRY_AGAIN}] + [set()] * 10 + [{T.RETURN_HOME}])
    assert attack._wait_for_result(game, timeout=5)


def test_without_the_try_again_picture_the_wait_goes_on_as_before(monkeypatch):
    monkeypatch.setattr(attack, "pick_reward", lambda game: False)
    game = _Game([set(), {T.RETURN_HOME}])
    game.has = lambda name: name != T.TRY_AGAIN
    shown = game.find

    def find(name):
        if name == T.TRY_AGAIN:
            raise FileNotFoundError(name)  # (as Game.find does for a picture that isn't there)
        return shown(name)

    game.find = find
    assert attack._wait_for_result(game, timeout=25)


def test_the_village_instead_of_a_result_screen_ends_the_wait(monkeypatch):
    # (11 Dec, live: the game reloaded into the village after the battle; the round failed and the game restarted)
    game = _Game([set(), set(), {T.BATTLE, T.BUILD}])
    monkeypatch.setattr(attack, "pick_reward", lambda game: False)
    assert attack._wait_for_result(game, timeout=25) == attack.HOME
    assert game.now < 25 and not game.clicked


def test_a_reward_popup_that_never_closes_does_not_outlast_the_wait(monkeypatch):
    # (pick_reward says True while its taps miss: the choice is kept for the next look)
    monkeypatch.setattr(attack, "pick_reward", lambda game: True)
    game = _Game([set()])
    assert attack._wait_for_result(game, timeout=25) is False
    assert game.now < 30


def test_try_again_that_stays_is_tapped_a_few_times_not_for_ever(monkeypatch):
    # (the network down: the button stays, each tap answered by nothing)
    monkeypatch.setattr(attack, "pick_reward", lambda game: False)
    game = _Game([{T.TRY_AGAIN}])
    assert attack._wait_for_result(game, timeout=5) is False
    assert game.clicked.count(T.TRY_AGAIN) == attack.TRY_AGAIN_TAPS


def test_a_connection_lost_in_a_war_battle_is_mended_and_the_attack_made_again(monkeypatch):
    """Live (24 Dec): the box over the battle just before the army went in. End Battle still shows behind it, so
    the battle would have been waited out with nobody sent."""
    box, battle = {T.TRY_AGAIN, T.END_BATTLE}, {T.END_BATTLE}
    game, tries = _Game([]), []
    game.shown = box

    def fight(g, cfg, **how):
        tries.append(set(g.shown))
        if T.TRY_AGAIN in g.shown:
            game.screens = [box, battle]
            raise RuntimeError("no cards found in the troop bar")
        return 0.5

    monkeypatch.setattr(attack, "attack", fight)
    monkeypatch.setattr(attack, "finish_battle", lambda *a, **k: tries.append("waited out"))
    assert attack.attack_for_keeps(game, Config()) == 0.5
    assert tries == [box, battle] and game.clicked == [T.TRY_AGAIN]


def test_connections_lost_dont_use_up_the_goes_at_sending_the_army(monkeypatch):
    box, battle = {T.TRY_AGAIN, T.END_BATTLE}, {T.END_BATTLE}
    game, tries = _Game([]), []

    def fight(g, cfg, **how):
        tries.append(1)
        if len(tries) <= attack.KEPT_TRIES:
            game.screens = [box, battle]
            raise RuntimeError("no cards found in the troop bar")
        return 0.5

    monkeypatch.setattr(attack, "attack", fight)
    monkeypatch.setattr(attack, "finish_battle", lambda *a, **k: tries.append("waited out"))
    assert attack.attack_for_keeps(game, Config()) == 0.5 and "waited out" not in tries


def _watched(monkeypatch, screens, cfg=None, **how):
    """A battle watched to its end over ``screens``; the game after."""
    for name, value in {"took_reward": False, "cast_due": None, "ability_again": None, "speed_up": False,
                        "loot_left": None, "read_result": None, "look_at_result": None, "return_home": True,
                        "open_event_chests": None, "pick_reward": False}.items():
        monkeypatch.setattr(attack, name, lambda *a, value=value, **k: value)
    game = _Game(screens)
    game.star_plan, game.rng = {}, random.Random(1)
    game.uses = lambda habit: False
    game.note = lambda *a: None
    cfg = cfg or Config()
    cfg.human.enabled = False
    attack.finish_battle(game, cfg, **how)
    return game


def test_a_connection_lost_while_the_battle_is_watched_gets_its_try_again(monkeypatch):
    battle = {T.END_BATTLE}
    game = _watched(monkeypatch, [battle, {T.TRY_AGAIN, T.END_BATTLE}, battle, battle, {T.RETURN_HOME}], for_stars=True)
    assert game.clicked == [T.TRY_AGAIN] and game.now < 30


def test_a_battle_reloaded_into_the_village_isnt_watched_to_its_time_limit(monkeypatch):
    battle = {T.END_BATTLE}
    game = _watched(monkeypatch, [battle, {T.TRY_AGAIN, T.END_BATTLE}, set(), set(), {T.BATTLE, T.BUILD}], for_stars=True)
    assert game.clicked == [T.TRY_AGAIN] and game.now < 30


def test_a_network_that_stays_down_doesnt_hold_a_watched_battle_past_its_time(monkeypatch):
    cfg = Config()
    monkeypatch.setattr(attack, "_wait_for_result", lambda game, timeout: attack.HOME)
    game = _watched(monkeypatch, [{T.TRY_AGAIN, T.END_BATTLE}], cfg, for_stars=True)
    assert game.now < max(cfg.attack.battle_timeout, attack.STAR_BATTLE) + 60
