"""Closed or paused between upgrades, COCFARM is back for the clan war: when battle day begins, and for the war's last
hours with an attack left."""

from datetime import datetime, timedelta

import pytest

from farmbot import wakeup
from farmbot.botparts import schedule, wars
from farmbot.config import Config
from farmbot.tasks import war

from test_wakeup import _bot, _busy_village, _reads
from test_war_screens import FakeWar, _war

NOW = datetime(2026, 11, 12, 12)
HOUR = timedelta(hours=1)


class Farm:
    """A farm with war attacks on whose upgrades end in ``upgrade`` hours, and whose war's day in ``day`` hours; its
    looks at the war leave ``left`` to come back for."""

    def __init__(self, tmp_path, monkeypatch, upgrade=20, day=5.0, left=war.NONE_SHOWN, begun=False, closes=True):
        self.now, self.scheduled, self.said, self.looks, self.opened = NOW, [], [], 0, 0
        self.bot, self.stopped, self.rests = _bot(tmp_path, self.scheduled if closes else None, NOW)
        bot = self.bot
        bot._now = lambda: self.now
        bot.config.upgrade.wake_up, bot.config.upgrade.pause_when_idle = closes, not closes
        bot.config.war.enabled = True
        bot.status = self.said.append
        self.left, self.out, self.begun, self.ends = left, None, begun, NOW + day * HOUR
        game = bot.game
        game.refresh = game.zoom_out = lambda **k: None
        game.ledger = type("Ledger", (), {"begin": lambda *a: None})()
        monkeypatch.setattr(war, "attacks", self.attacks)
        monkeypatch.setattr(war, "attacks_to_make", lambda g: False)  # (the look at the army: tests/test_ready.py)
        monkeypatch.setattr(war, "begun", self.open)
        monkeypatch.setattr(war, "war_button", lambda g: "button")
        monkeypatch.setattr(war, "time_left", lambda g, b: max(self.ends - self.now, timedelta()))
        t = NOW.timestamp()
        self.busy = lambda: _busy_village(t + upgrade * 3600, t + 90 * 3600, self.now.timestamp())
        _reads(bot, monkeypatch, self.busy)

    def attacks(self, game, cfg):
        self.looks += 1
        if isinstance(self.left, Exception):
            raise self.left
        game.war_next, game.war_out = self.left, self.out
        return 0

    def open(self, game):
        self.opened += 1
        return self.begun

    def leave(self, look=True):
        """A round's look at the war and its decision to close, with every builder busy."""
        if look:
            try:
                self.bot.war_attacks()
            except RuntimeError:
                pass  # (an extra: the round goes on)
        self.bot._upgrade_report = ({"builders_left": 0, "lab_free": 0}, 0)
        return self.bot._leave_for_upgrades()


def test_it_opens_again_when_battle_day_begins(tmp_path, monkeypatch):
    farm = Farm(tmp_path, monkeypatch)
    assert farm.leave()
    assert farm.scheduled == [NOW + 5 * HOUR + wars.WAR_BEGUN + wakeup.AFTER] == [farm.bot.left_until]
    assert farm.bot.left_for == wars.BATTLE_DAY and "battle day" in farm.said[-1]


def test_the_next_upgrade_sooner_comes_first(tmp_path, monkeypatch):
    farm = Farm(tmp_path, monkeypatch, upgrade=2)
    assert farm.leave() and farm.scheduled == [NOW + 2 * HOUR + wakeup.AFTER]
    assert farm.bot.left_for == "" and "next upgrade" in farm.said[-1]


def test_with_war_attacks_off_only_upgrades_wake_it(tmp_path, monkeypatch):
    farm = Farm(tmp_path, monkeypatch)
    farm.bot.config.war.enabled = False
    assert farm.leave() and farm.looks == 0 and farm.scheduled == [NOW + 20 * HOUR + wakeup.AFTER]
    farm = Farm(tmp_path, monkeypatch)
    farm.bot.war_attacks()
    farm.bot.config.war.enabled = False  # (switched off since)
    assert farm.leave() and farm.scheduled == [NOW + 20 * HOUR + wakeup.AFTER]


def test_a_battle_day_with_nothing_to_make_is_opened_once_and_not_waited_for(tmp_path, monkeypatch):
    farm = Farm(tmp_path, monkeypatch, begun=True)
    assert farm.leave() and farm.scheduled == [NOW + 20 * HOUR + wakeup.AFTER]
    farm.now += HOUR
    assert farm.leave() and farm.opened == 1 and farm.scheduled[-1] == farm.scheduled[0]


def test_a_war_that_couldnt_be_opened_is_come_back_for(tmp_path, monkeypatch):
    farm = Farm(tmp_path, monkeypatch, begun=None)
    assert farm.leave() and farm.bot.left_for == wars.BATTLE_DAY


@pytest.mark.parametrize("out", [war.SPECTATOR, war.ATTACKS_USED, war.ALL_GREY])
def test_a_war_without_an_attack_to_make_wakes_nobody(tmp_path, monkeypatch, out):
    farm = Farm(tmp_path, monkeypatch, left=war.ATTACKS_LEFT, day=15)
    farm.out = out
    assert farm.leave() and farm.scheduled == [NOW + 20 * HOUR + wakeup.AFTER]


def test_an_attack_left_brings_it_back_for_the_wars_last_hours(tmp_path, monkeypatch):
    farm = Farm(tmp_path, monkeypatch, left=war.ATTACKS_LEFT, day=15)
    assert farm.leave() and farm.bot.left_for == wars.LAST_HOURS
    assert farm.scheduled == [NOW + 15 * HOUR - war.LATE + wars.WAR_INTO_LATE + wakeup.AFTER]
    # Back then: that look takes any base there is, so nothing more is waited for.
    farm.now = farm.scheduled[0]
    farm.bot._war_after = None
    assert farm.leave() and farm.scheduled[-1] == NOW + 20 * HOUR + wakeup.AFTER


def test_the_last_hours_are_those_it_may_play(tmp_path, monkeypatch):
    farm = Farm(tmp_path, monkeypatch, left=war.ATTACKS_LEFT, day=21, upgrade=60)  # (the war ends at 9:00)
    sched = farm.bot.config.schedule
    sched.enabled, sched.active_hours = True, list(range(8, 22))
    assert farm.leave()
    back = farm.scheduled[0]
    assert back == datetime(2026, 11, 12, 20, 15) + wakeup.AFTER
    assert schedule.playing_time(farm.bot.config, back, farm.ends - back) <= war.LATE


def test_battle_day_begun_since_the_last_look_is_looked_at_before_closing(tmp_path, monkeypatch):
    farm = Farm(tmp_path, monkeypatch, day=0.25)
    farm.bot.war_attacks()
    farm.now += timedelta(minutes=20)
    farm.ends += 24 * HOUR
    farm.left = war.ATTACKS_LEFT
    assert farm.leave() and farm.looks == 1  # (the last look was 20 minutes ago)
    assert not farm.scheduled and not farm.stopped  # nothing closed: the next round looks first
    assert farm.leave() and farm.looks == 2 and farm.scheduled


def test_a_look_that_failed_is_tried_again_first(tmp_path, monkeypatch):
    farm = Farm(tmp_path, monkeypatch, left=RuntimeError("no enemy base's panel opened"))
    for tries in range(1, wars.WAR_MISSES + 1):
        assert farm.leave() and farm.looks == tries and not farm.scheduled
        assert farm.rests[-1] == (wars.WAR_AGAIN + wakeup.AFTER).total_seconds()  # waited out, the game closed
        farm.now += timedelta(seconds=farm.rests[-1])
    assert farm.leave() and farm.looks == wars.WAR_MISSES + 1
    assert farm.scheduled == [NOW + 20 * HOUR + wakeup.AFTER]  # not for ever


def test_after_failing_again_and_again_the_wars_last_hours_get_one_more_try(tmp_path, monkeypatch):
    farm = Farm(tmp_path, monkeypatch, day=15)

    def fails(game, cfg):
        game.war_next, game.war_left = war.ATTACKS_LEFT, farm.ends - farm.now
        raise RuntimeError("no enemy base's panel opened")

    monkeypatch.setattr(war, "attacks", fails)
    farm.bot._war_misses = wars.WAR_MISSES
    assert farm.leave() and farm.bot.left_for == wars.LAST_HOURS
    farm.now = farm.scheduled[0]
    farm.bot._war_after = None
    assert farm.leave() and farm.scheduled[-1] == NOW + 20 * HOUR + wakeup.AFTER


def test_a_look_just_made_is_never_asked_for_again_at_once(tmp_path, monkeypatch):
    # (playing hours in pieces: what's left to play is counted a little differently from each end)
    farm = Farm(tmp_path, monkeypatch, left=war.ATTACKS_LEFT, upgrade=60)
    sched = farm.bot.config.schedule
    sched.enabled, sched.active_hours = True, [12, 14, 16, 18, 20]
    for minutes in range(0, 60, 7):
        farm.now, farm.ends = NOW + timedelta(minutes=minutes), NOW + timedelta(hours=6, minutes=30)
        farm.bot._war_after = None
        farm.bot.war_attacks()
        wake = farm.bot._war_wake()
        assert wake is None or wake >= farm.now + wars.WAR_LOOK


def test_paused_it_carries_on_for_the_war_and_pauses_again(tmp_path, monkeypatch):
    farm = Farm(tmp_path, monkeypatch, closes=False)
    farm.bot._upgrades_busy["home"], farm.bot._bb_sent_home = {"at": 1}, True
    assert farm.leave() and farm.bot.left_until is None
    assert farm.rests == [(5 * HOUR + wars.WAR_BEGUN + wakeup.AFTER).total_seconds()]
    assert "battle day" in farm.said[-1]
    assert farm.bot._war_attacks_due() and not farm.bot._upgrades_busy and not farm.bot._bb_sent_home
    farm.now += timedelta(seconds=farm.rests[0])
    farm.ends += 24 * HOUR
    farm.out = war.ATTACKS_USED
    assert farm.leave() and farm.looks == 2  # the attacks made, and closed again till the upgrade: no farming between
    assert farm.now + timedelta(seconds=farm.rests[1]) == NOW + 20 * HOUR + wakeup.AFTER


def test_the_account_left_for_another_is_gone_back_to_for_its_war(tmp_path, monkeypatch):
    farm = Farm(tmp_path, monkeypatch)
    bot = farm.bot
    bot._account = "Ava"
    monkeypatch.setattr(bot, "_switching", lambda: True)
    monkeypatch.setattr(bot, "_switch_when_full", lambda reason="full": True)
    assert farm.leave()
    due = NOW + 5 * HOUR + wars.WAR_BEGUN
    assert bot._busy_until == {"Ava": due.timestamp()}
    asked = []
    bot._account, farm.now = "Max", due
    monkeypatch.setattr(bot, "_switch_to", lambda want, status: asked.append((want, status)))
    bot._switch_back_when_free()
    assert asked == [("Ava", "Ava's clan war is due: switching accounts")]


# -- what a look at the war leaves -------------------------------------------------
def test_a_look_says_what_it_leaves(monkeypatch):
    fake = FakeWar([0, 0, 0], at=2, battle_day=False)
    game, _ = _war(monkeypatch, fake)
    war.attacks(game, Config())
    assert game.war_next == war.NONE_SHOWN  # preparation day
    game, _ = _war(monkeypatch, FakeWar([3, 2, 1], at=2))
    war.attacks(game, Config())
    assert game.war_next == war.ATTACKS_LEFT  # no base without stars
    game, _ = _war(monkeypatch, FakeWar([0, 0, 0], at=2))
    monkeypatch.setattr(war, "attacks_waiting", lambda g, b: False)
    war.attacks(game, Config())
    assert game.war_next == war.NONE_SHOWN


def test_one_attack_made_and_none_left_leaves_nothing(monkeypatch):
    fake = FakeWar([0, 0, 0], at=2)
    game, _ = _war(monkeypatch, fake, attacks_left=1)
    monkeypatch.setattr(war, "attacks_waiting", lambda g, b: not fake.attacked)  # (the badge goes with the last)
    assert war.attacks(game, Config()) == 1 and game.war_next is None


@pytest.mark.parametrize("day", [True, False])
def test_the_war_is_opened_to_see_which_day_it_is(monkeypatch, day):
    fake = FakeWar([0, 0, 0], at=2, battle_day=day)
    game, device = _war(monkeypatch, fake)
    monkeypatch.setattr(war, "attacks_waiting", lambda g, b: False)
    assert war.begun(game) is day
    assert fake.where == "home" and fake.attacked == [] and len(device.taps) == 2  # in, and out again


def test_no_war_has_no_day(monkeypatch):
    game, _ = _war(monkeypatch, FakeWar([0], at=1))
    monkeypatch.setattr(war, "war_button", lambda g: None)
    monkeypatch.setattr(war.screens, "settle", lambda g: None)
    assert war.begun(game) is None
