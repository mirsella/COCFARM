"""Clan war attacks: which enemy base is picked, and what an error in a battle does."""

import pytest

from farmbot.config import Config
from farmbot.tasks.war import Base, pick_target


def bases(*stars):
    return [Base(i, s) for i, s in enumerate(stars, 1)]


def test_the_mirror_is_taken_then_the_nearest_to_it():
    war = bases(3, 0, 0, 0, 0, 0, 0)
    assert pick_target(war, mine=4).number == 4
    war = bases(0, 0, 0, 2, 0, 0, 0)  # the mirror already has stars: the one below, then the one above
    assert pick_target(war, mine=4).number == 5
    war = bases(0, 0, 0, 2, 1, 0, 0)
    assert pick_target(war, mine=4).number == 3
    war = bases(0, 1, 1, 2, 1, 1, 1)
    assert pick_target(war, mine=4).number == 1


def test_bottom_takes_the_lowest_base_that_qualifies():
    war = bases(0, 0, 0, 0, 0, 0, 3)
    assert pick_target(war, mine=1, target="bottom").number == 6
    assert pick_target(bases(0, 0, 0), mine=1, target="bottom").number == 3


def test_only_bases_with_few_enough_stars_are_attacked():
    war = bases(3, 2, 1, 0)
    assert pick_target(war, mine=1, max_stars=0).number == 4  # the default: ones not starred yet
    assert pick_target(war, mine=1, max_stars=1).number == 3
    assert pick_target(war, mine=1, max_stars=2).number == 2
    assert pick_target(war, mine=1, max_stars=3).number == 1
    assert pick_target(bases(3, 2, 1), mine=1, max_stars=0) is None  # nothing left to attack


def test_a_base_this_account_attacked_is_never_picked_again():
    war = bases(1, 1, 1)
    assert pick_target(war, mine=2, max_stars=2, attacked={2}).number == 3
    assert pick_target(war, mine=2, max_stars=2, attacked={1, 2, 3}) is None


def test_war_is_off_by_default_on_the_mirror_and_unstarred_bases():
    war = Config().war
    assert (war.enabled, war.target, war.max_stars) == (False, "mirror", 0)


# -- "gain": the base where the most new stars are likely ---------------------
def test_gain_counts_stars_by_place_on_the_map():
    from farmbot.tasks.war import likely_stars
    assert [likely_stars(n, mine=10) for n in (6, 7, 8, 10, 12, 13, 20)] == [1, 1, 2, 2, 2, 3, 3]


def test_gain_goes_below_the_mirror_on_a_fresh_war():
    war = bases(*[0] * 15)
    assert pick_target(war, mine=8, target="gain").number in (11, 12, 13, 14, 15)  # 3 likely below


def test_gain_prefers_a_three_star_below_to_a_two_star_near():
    war = bases(*[0] * 15)
    assert pick_target(war, mine=8, target="gain").number == 11  # the nearest of the likely 3-stars


def test_gain_cleans_up_where_stars_are_left():
    # Everything below the mirror is already tripled; the mirror was taken for 1.
    stars = [0] * 7 + [1] + [0, 0] + [3] * 5
    war = bases(*stars)
    assert pick_target(war, mine=8, target="gain").number == 9  # 2 likely, none taken yet
    stars = [1] * 6 + [2, 1, 2, 2] + [3] * 5
    assert pick_target(bases(*stars), mine=8, target="gain").number == 8  # 2 likely, 1 taken


def test_gain_ignores_max_stars_and_skips_what_was_attacked():
    war = bases(*([3] * 10 + [1] * 5))
    assert pick_target(war, mine=8, target="gain", max_stars=0).number == 11
    assert pick_target(war, mine=8, target="gain", attacked={11}).number == 12


def test_gain_finds_nothing_once_no_star_is_likely():
    assert pick_target(bases(3, 3, 3, 3), mine=2, target="gain") is None
    assert pick_target(bases(1, 1, 3, 3, 3, 3, 3, 3), mine=7, target="gain") is None  # 1 likely up there, taken


def test_war_target_must_be_known(tmp_path):
    import pytest
    from farmbot.config import load_config
    path = tmp_path / "farmbot.toml"
    path.write_text('[war]\ntarget = "weakest"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="war.target"):
        load_config(path)


def _keeps(make_game, monkeypatch, fails, showing="buttons/end_battle", finish=None):
    """attack_for_keeps with a battle whose steps raise ``fails`` in turn; what was called, in order."""
    from conftest import blank_screen, draw_button
    from farmbot.config import Config
    from farmbot.tasks import attack

    def screen_of(device):
        screen = blank_screen()
        if showing:
            draw_button(screen, showing, 100, 700)
        return screen

    game, device = make_game(screen_of)
    called, left = [], list(fails)

    def fight(g, cfg, **how):
        called.append(("attack", how))
        if left:
            raise left.pop(0)
        return 0.5

    def wait_out(g, cfg, for_stars=False):
        called.append(("finish", for_stars))
        if finish:
            raise finish.pop(0)

    monkeypatch.setattr(attack, "attack", fight)
    monkeypatch.setattr(attack, "finish_battle", wait_out)
    return (lambda: attack.attack_for_keeps(game, Config(), war_map=True)), called, device


def test_an_error_in_a_war_battle_sends_whats_left_and_never_ends_it(make_game, monkeypatch):
    how = {"for_stars": True, "war_map": True}
    go, called, device = _keeps(make_game, monkeypatch, [RuntimeError("a lost look")])
    assert go() == 0.5
    assert called == [("attack", how), ("attack", how)]
    go, called, device = _keeps(make_game, monkeypatch, [RuntimeError("one"), RuntimeError("two")])
    go()
    assert called == [("attack", how), ("attack", how), ("finish", True)]  # the units out fight on
    assert device.taps == []  # (End Battle was on screen all along)


def test_a_wait_that_fails_too_is_gone_back_to(make_game, monkeypatch):
    go, called, device = _keeps(make_game, monkeypatch, [RuntimeError("one"), RuntimeError("two")],
                                finish=[RuntimeError("three")])
    go()
    assert [c for c, _ in called] == ["attack", "attack", "finish", "finish"] and device.taps == []


@pytest.mark.parametrize("showing", ["buttons/return_home", None])
def test_an_error_once_the_battle_is_over_is_passed_on(make_game, monkeypatch, showing):
    go, called, _ = _keeps(make_game, monkeypatch, [RuntimeError("over")], showing)
    with pytest.raises(RuntimeError, match="over"):
        go()
    assert len(called) == 1


def test_stopping_in_a_war_battle_leaves_it_as_it_is(make_game, monkeypatch):
    from farmbot.config import Config
    from farmbot.game import Stopped, TakenOver
    from farmbot.tasks import war

    for stop in (Stopped, TakenOver):
        go, called, _ = _keeps(make_game, monkeypatch, [stop()])
        with pytest.raises(stop):
            go()
        assert len(called) == 1
        left = []
        monkeypatch.setattr(war, "_attacks", lambda *a, stop=stop: (_ for _ in ()).throw(stop()))
        monkeypatch.setattr(war, "leave", lambda g: left.append(1))
        with pytest.raises(stop):
            war.attacks(None, Config())
        assert left == []  # (it ends a battle on screen)
    monkeypatch.setattr(war, "_attacks", lambda *a: (_ for _ in ()).throw(war.WarError("lost")))
    with pytest.raises(war.WarError):
        war.attacks(None, Config())
    assert left == [1]


@pytest.mark.parametrize("hours, taken", [(2, 3), (3, 3), (5, None), (None, None)])
def test_in_the_wars_last_hours_any_base_with_stars_left_will_do(monkeypatch, hours, taken):
    from datetime import timedelta
    from types import SimpleNamespace

    from farmbot.config import Config
    from farmbot.tasks import war

    game = SimpleNamespace(refresh=lambda: None, screen=None)
    monkeypatch.setattr(war, "war_button", lambda g: "button")
    monkeypatch.setattr(war, "time_left", lambda g, b: None if hours is None else timedelta(hours=hours))
    for name, value in {"open_war": True, "battle_day": True, "spectating": False, "greyed_out": False,
                        "show_enemy_map": None, "open_panel": "recommended",
                        "survey": (bases(3, 3, 1, 2, 3), 3), "attack_button": "Attack!", "leave": None}.items():
        monkeypatch.setattr(war, name, lambda *a, value=value: value)
    went = []
    monkeypatch.setattr(war, "go_to", lambda g, at, number: went.append(number))
    monkeypatch.setattr(war, "stars", lambda screen: (3, 3, 1, 2, 3)[went[-1] - 1])
    assert war.attacks(game, Config(), dry_run=True) == 0  # (mirror, and only bases without a star: none left)
    assert went == ([taken] if taken else [])


def _builder_farm(monkeypatch, tmp_path, on=True, donate=False, sails=True, after=None):
    """A farm playing the Builder Base; what its round does, in order."""
    from datetime import datetime
    from types import SimpleNamespace

    from farmbot import screens
    from farmbot.bot import Bot
    from farmbot.config import Config
    from farmbot.tasks import builder

    bot = Bot.__new__(Bot)
    bot.config = Config()
    bot.config.war.enabled, bot.config.war.donate, bot.config.war.strategy = on, donate, "off"
    now = [datetime(2026, 12, 24, 20)]
    bot._now = lambda: now[0]
    bot._account, bot._war_after, bot._war_donate_after = "Ava", after and now[0] + after, {}
    bot._extra_paused, bot._extra_fails = {}, {"war_attacks": 0, "war_donations": 0}
    bot.game, did, at = SimpleNamespace(), [], [screens.Screen.BUILDER]
    bot.status, bot.village = lambda *a: None, "known"
    bot.check_account = lambda: False
    monkeypatch.setattr(screens, "settle", lambda g: at[0])

    def sail(g):
        did.append("sail home")
        at[0] = screens.Screen.HOME if sails else at[0]
        return sails

    monkeypatch.setattr(builder, "go_to_home_village", sail)
    for name in ("war_attacks", "war_donations"):
        job = lambda name=name: did.append(name)  # noqa: E731
        job.__name__ = name
        monkeypatch.setattr(bot, name, job, raising=False)
    return bot, did, now


def test_a_builder_base_farm_sails_home_for_the_war(monkeypatch, tmp_path):
    from datetime import timedelta

    bot, did, _ = _builder_farm(monkeypatch, tmp_path)
    bot._war_from_builder()
    assert did == ["sail home", "war_donations", "war_attacks"]
    for off in ({"on": False}, {"after": timedelta(minutes=20)}):  # not wanted, or looked at just now
        bot, did, _ = _builder_farm(monkeypatch, tmp_path, **off)
        bot._war_from_builder()
        assert did == []
    bot, did, _ = _builder_farm(monkeypatch, tmp_path, on=False, donate=True)
    bot._war_from_builder()
    assert did[0] == "sail home"


def test_no_way_home_for_the_war_isnt_tried_every_round(monkeypatch, tmp_path):
    from datetime import timedelta

    bot, did, now = _builder_farm(monkeypatch, tmp_path, donate=True, sails=False)
    bot._war_from_builder()
    bot._war_from_builder()
    assert did == ["sail home"]
    now[0] += timedelta(minutes=31)
    bot._war_from_builder()
    assert did == ["sail home"] * 2


def test_failed_war_attacks_are_tried_again_at_the_next_look(monkeypatch, tmp_path):
    from collections import Counter

    from farmbot import diag
    from farmbot.bot import EXTRA_TRIES

    bot, _, _ = _builder_farm(monkeypatch, tmp_path)
    bot._extra_fails = Counter()
    bot._diagnostics, bot._save_error_screen = lambda: "", lambda: None
    monkeypatch.setattr(diag, "traceback_to_file", lambda *a: None)
    for _ in range(EXTRA_TRIES + 1):
        bot._extra_failed("war_attacks", RuntimeError("lost"))
        bot._extra_failed("war_donations", RuntimeError("lost"))
    assert not bot._extra_off("war_attacks") and bot._extra_off("war_donations")  # (attacks are lost for good)


def _last_hours(monkeypatch, stars, left, target="mirror", opened="recommended", plays_for=None):
    """The base a look at the war with ``left`` hours to go goes for, if any."""
    from datetime import timedelta
    from types import SimpleNamespace

    from farmbot.config import Config
    from farmbot.tasks import war

    game = SimpleNamespace(refresh=lambda: None, screen=None)
    if plays_for is not None:
        game.plays_for = plays_for
    monkeypatch.setattr(war, "war_button", lambda g: "button")
    monkeypatch.setattr(war, "time_left", lambda g, b: timedelta(hours=left))
    went = []
    for name, value in {"open_war": True, "battle_day": True, "spectating": False, "greyed_out": False,
                        "show_enemy_map": None, "open_panel": opened,
                        "survey": (bases(*stars), 5), "attack_button": "Attack!", "leave": None}.items():
        monkeypatch.setattr(war, name, lambda *a, value=value: value)
    monkeypatch.setattr(war, "go_to", lambda g, at, number: went.append(number))
    monkeypatch.setattr(war, "stars", lambda screen: stars[went[-1] - 1])
    cfg = Config()
    cfg.war.target = target
    war.attacks(game, cfg, dry_run=True)
    return went[-1] if went else None


@pytest.mark.parametrize("target", ["mirror", "bottom", "gain"])
@pytest.mark.parametrize("opened", ["recommended", "any"])
def test_the_last_hours_leave_no_attack_unused_while_a_star_can_be_won(monkeypatch, target, opened):
    # Only hard ones are left: one star taken well above the recommended target, two near it.
    odd = [3, 1, 3, 3, 2, 3, 3, 3]
    assert _last_hours(monkeypatch, odd, 2, target, opened) in (2, 5)
    assert _last_hours(monkeypatch, [3] * 8, 2, target, opened) is None  # nothing to win anywhere


def test_a_war_that_ends_while_the_farm_sleeps_has_its_last_hours_before(monkeypatch):
    from datetime import timedelta

    stars = [3, 3, 3, 3, 1, 3, 3, 3]
    plays = lambda hours: lambda left: min(left, timedelta(hours=hours))  # noqa: E731
    assert _last_hours(monkeypatch, stars, 9) is None
    assert _last_hours(monkeypatch, stars, 9, plays_for=plays(8)) is None
    assert _last_hours(monkeypatch, stars, 9, plays_for=plays(2)) == 5


def test_how_much_of_the_wars_time_the_farm_plays(monkeypatch, tmp_path):
    from datetime import datetime, timedelta

    from farmbot.config import Config
    from farmbot.botparts.schedule import playing_time

    cfg = Config()
    now, hours = datetime(2026, 12, 24, 21), lambda h: timedelta(hours=h)  # noqa: E731
    assert playing_time(cfg, now, hours(9)) == hours(9)  # no playing hours set
    cfg.schedule.enabled, cfg.schedule.active_hours = True, list(range(8, 23))
    assert playing_time(cfg, now, hours(9)) == hours(2)
    assert playing_time(cfg, now, hours(13)) == hours(4)  # this evening's, and tomorrow's first
    assert playing_time(cfg, now, timedelta(minutes=40)) == timedelta(minutes=40)


def test_the_war_comes_before_closing_until_the_next_upgrade(make_game, monkeypatch):
    # "Close between upgrades" closed the game for hours before the war was looked at.
    from farmbot import screens
    from farmbot.bot import Bot
    from farmbot.config import Config

    game, _ = make_game(lambda d: None)
    bot, did = Bot(game, Config()), []
    monkeypatch.setattr(screens, "settle", lambda g: screens.Screen.HOME)
    for name in ("ensure_game_running", "_mend_pinch", "maintain_village", "war_donations", "war_attacks",
                 "ranked_attacks"):
        monkeypatch.setattr(bot, name, lambda name=name: did.append(name))
        getattr(bot, name).__name__ = name
    for name in ("_check_account_first", "check_account", "_look_after_update"):
        monkeypatch.setattr(bot, name, lambda **k: False)
    monkeypatch.setattr(bot, "_leave_for_upgrades", lambda: did.append("closed") or True)
    assert bot.cycle() is False
    assert did[-4:] == ["war_donations", "war_attacks", "ranked_attacks", "closed"]


def test_a_builder_base_farm_knows_its_town_hall_before_the_war(monkeypatch, tmp_path):
    # Its first round: "auto" picked no war strategy for a village not read yet.
    bot, did, _ = _builder_farm(monkeypatch, tmp_path)
    bot.village = None
    monkeypatch.setattr(bot, "know_village", lambda: did.append("read"))
    bot._war_from_builder()
    assert did == ["sail home", "read", "war_donations", "war_attacks"]


def test_a_failed_look_at_the_war_is_tried_again_soon_but_not_for_ever(make_game, monkeypatch):
    from datetime import datetime, timedelta

    from farmbot.bot import Bot
    from farmbot.botparts import wars
    from farmbot.config import Config

    game, _ = make_game(lambda d: None)
    bot, now, looks = Bot(game, Config()), datetime(2026, 12, 25, 9), []
    bot.config.war.enabled = True
    monkeypatch.setattr(bot, "_now", lambda: now)
    monkeypatch.setattr(bot, "_war_config", Config)
    monkeypatch.setattr(wars.war, "attacks_to_make", lambda g: False)
    monkeypatch.setattr(game, "zoom_out", lambda: None)
    works = [False]

    def attacks(*a):
        looks.append(now)
        if not works[0]:
            raise wars.war.WarError("no map")
        return 0

    monkeypatch.setattr(wars.war, "attacks", attacks)
    waits = []
    for good in (False, False, False, False, True, False):
        works[0] = good
        try:
            bot.war_attacks()
        except wars.war.WarError:
            assert not good
        waits.append((bot._war_after - now) // timedelta(minutes=1))
        now = bot._war_after
    assert waits == [5, 5, 5, 30, 30, 5] and len(looks) == 6
