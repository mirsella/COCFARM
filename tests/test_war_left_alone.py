"""A war this account can make no attack in (not in its line-up, or its attacks used) is looked at once, not walked
through every half hour."""

from datetime import datetime, timedelta

import pytest

from farmbot.bot import Bot
from farmbot.config import Config
from farmbot.tasks import war

from conftest import fixture
from test_war_screens import FakeWar, _game, _war

HALF_HOUR = timedelta(minutes=30)


def _arrows(device):
    return sum(abs(y - war.NEXT[1]) < 40 and min(abs(x - war.NEXT[0]), abs(x - war.PREVIOUS[0])) < 40
               for x, y in device.taps)


def _watched(fake):
    """``fake``'s battle day as an account outside the war would see it: "War Spectator" (from a real preparation day)
    where a member's attacks remaining are."""
    fake.map = fake.map.copy()
    fake.map[165:225, 495:690] = fixture("war_donate_spectator.png")[165:225, 495:690]
    return fake


def test_a_war_spectator_walks_no_map(monkeypatch):
    fake = _watched(FakeWar([0] * 12, at=6, greyed=range(1, 13)))
    game, device = _war(monkeypatch, fake)
    assert war.attacks(game, Config()) == 0
    assert fake.where == "home" and _arrows(device) == 0 and len(device.taps) == 2  # in, and out again
    assert game.war_out == war.SPECTATOR


@pytest.mark.parametrize("at", [1, 6, 12])
def test_two_grey_buttons_say_it_before_the_map_is_walked(monkeypatch, at):
    fake = FakeWar([0] * 12, at=at, greyed=range(1, 13))
    game, device = _war(monkeypatch, fake)
    assert war.attacks(game, Config()) == 0
    assert _arrows(device) <= 3 and fake.where == "home"
    assert game.war_out == war.ALL_GREY


@pytest.mark.parametrize("at", [2, 4])
def test_one_grey_button_doesnt(monkeypatch, at):
    # This account's first attack was on the base showing: the other attack is still made, on the right base.
    fake = FakeWar([3, 0, 0, 0], at=at, greyed={at})
    game, _ = _war(monkeypatch, fake, attacks_left=1)
    assert war.attacks(game, Config()) == 1
    assert fake.attacked == [3]


def test_no_button_seen_is_no_grey_one(monkeypatch):
    # (a panel read before it was drawn, or a map that isn't the enemy's: looked at again as ever)
    fake = FakeWar([0, 0, 0, 0], at=2)
    shown = fake.screen

    def without(device):
        screen = shown(device)
        if fake.where == "panel":
            screen[700:790, 560:860] = 60
        return screen

    fake.screen = without
    game, _ = _war(monkeypatch, fake)
    game.war_out = None
    assert war.attacks(game, Config()) == 0 and fake.attacked == []
    assert game.war_out is None


def test_the_real_grey_button_is_seen_as_one():
    for name, grey in (("war_panel_no_attacks.png", True), ("war_panel_new.png", False), ("war_panel_3stars.png", False),
                       ("war_donate_spectator.png", False), ("war_enemy_map.png", False)):
        game, _ = _game(lambda d, screen=fixture(name): screen)
        game.refresh()
        assert war.greyed_out(game) is grey, name


def test_both_attacks_made_says_it_too(monkeypatch):
    game, _ = _war(monkeypatch, FakeWar([3, 0, 0, 0], at=2))
    assert war.attacks(game, Config()) == 2 and game.war_out == war.ATTACKS_USED


def test_no_member_of_a_war_is_taken_for_a_spectator():
    for name in ("war_enemy_map.png", "war_home_map.png", "war_panel_new.png", "war_panel_1star.png",
                 "war_panel_2stars.png", "war_panel_3stars.png", "war_panel_no_attacks.png"):
        screen = fixture(name)
        game, _ = _game(lambda d, screen=screen: screen)
        game.refresh()
        assert war.battle_day(game) and not war.spectating(game), name


# -- the bot's looks ----------------------------------------------------------
class Looks:
    """A bot whose looks at the war say ``out``, on an account in a war that ends at ``ends``."""

    def __init__(self, make_game, monkeypatch, out):
        game, _ = make_game(lambda d: None)
        self.now, self.out, self.looks = datetime(2026, 12, 25, 12), out, 0
        self.ends, self.read = self.now + timedelta(hours=20), True
        cfg = Config()
        cfg.war.enabled = True
        self.bot = Bot(game, cfg, now=lambda: self.now)
        self.bot._account = "Ava"
        monkeypatch.setattr(game, "refresh", lambda: None)
        monkeypatch.setattr(game, "zoom_out", lambda **k: None)
        monkeypatch.setattr(war, "war_button", lambda g: "button")
        monkeypatch.setattr(war, "time_left", lambda g, b: max(self.ends - self.now, timedelta())
                            if self.read else None)
        monkeypatch.setattr(war, "attacks", self.attacks)
        monkeypatch.setattr(war, "attacks_to_make", lambda g: False)  # (the look at the army: tests/test_ready.py)

    def attacks(self, game, cfg):
        self.looks += 1
        game.war_out = self.out
        return 0

    def after(self, wait=HALF_HOUR):
        """The looks made by the round that comes ``wait`` later."""
        self.now += wait
        before = self.looks
        self.bot.war_attacks()
        return self.looks - before


def test_a_war_without_this_account_is_opened_once(make_game, monkeypatch):
    farm = Looks(make_game, monkeypatch, war.SPECTATOR)
    assert farm.after() == 1
    assert [farm.after() for _ in range(38)] == [0] * 38  # to the end of the war (19 hours)
    farm.ends += timedelta(hours=47)
    assert farm.after(timedelta(hours=1)) == 1  # the next one


def test_grey_buttons_are_looked_at_twice(make_game, monkeypatch):
    farm = Looks(make_game, monkeypatch, war.ALL_GREY)
    assert [farm.after() for _ in range(5)] == [1, 1, 0, 0, 0]


def test_a_war_with_attacks_to_make_is_looked_at_as_before(make_game, monkeypatch):
    farm = Looks(make_game, monkeypatch, None)
    assert [farm.after() for _ in range(5)] == [1] * 5
    farm = Looks(make_game, monkeypatch, war.ALL_GREY)  # grey once, then not: from the start again
    farm.after()
    farm.out = None
    farm.after()
    farm.out = war.ALL_GREY
    assert [farm.after() for _ in range(3)] == [1, 1, 0]


def test_in_doubt_the_war_is_looked_at(make_game, monkeypatch):
    farm = Looks(make_game, monkeypatch, war.SPECTATOR)
    farm.read = False  # the war's clock: when it ends isn't known
    assert [farm.after(), farm.after()] == [1, 1]
    farm.read = True
    assert [farm.after(), farm.after()] == [1, 0]
    farm.read = False  # (it can't be told for the same war)
    assert farm.after() == 1
    farm.read = True
    farm.ends -= timedelta(hours=2)  # another war: a new clan's
    assert farm.after() == 1


def test_each_account_has_its_own(make_game, monkeypatch):
    farm = Looks(make_game, monkeypatch, war.SPECTATOR)
    farm.after()
    farm.bot._account, farm.bot._war_after, farm.out = "Max", None, None
    assert farm.after() == 1 and farm.after() == 1
    farm.bot._account, farm.bot._war_after = "Ava", None
    assert farm.after() == 0


def test_a_builder_base_farm_doesnt_sail_for_it(make_game, monkeypatch):
    farm = Looks(make_game, monkeypatch, war.SPECTATOR)
    farm.after()
    sailed = []
    monkeypatch.setattr(farm.bot, "_home_from_builder", lambda why: sailed.append(why))
    farm.now += HALF_HOUR
    farm.bot._war_from_builder()
    assert not sailed
    farm.now = farm.ends + timedelta(minutes=6)
    farm.bot._war_from_builder()
    assert sailed
