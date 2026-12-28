"""Donating with attacking off: how often the chat is looked at, collecting
by time (and on Start, and after a break), breaks by minutes of play, and
the idle looks while it waits."""

from __future__ import annotations

import pytest

from farmbot import bot as bot_module
from farmbot.bot import IDLE_MOST, IDLE_WAIT, Bot
from farmbot.config import Config, load_config
from farmbot.form import validate
from farmbot.tasks import browse, clan, village


def donor() -> Config:
    cfg = Config()
    cfg.search.maintain_only = True
    cfg.clan.donate = True
    return cfg


# -- settings ----------------------------------------------------------
def test_an_older_settings_file_loads_with_the_old_behaviour(tmp_path):
    path = tmp_path / "farmbot.toml"
    path.write_text("[schedule]\nbreaks = true\nbreak_every_min = 4\nbreak_every_max = 9\n"
                    "[bot]\ncollect_every = 3\n[clan]\ndonate = true\n", encoding="utf-8")
    cfg = load_config(path)
    assert cfg.schedule.break_by == "attacks" and (cfg.schedule.break_every_min, cfg.schedule.break_every_max) == (4, 9)
    assert cfg.bot.collect_every == 3 and cfg.bot.collect_on_start and cfg.bot.collect_after_break
    assert (cfg.bot.collect_minutes_min, cfg.bot.collect_minutes_max) == (0, 0)  # not by time
    assert (cfg.clan.donate_every_min, cfg.clan.donate_every_max) == (0, 0)  # every round, as before
    assert not cfg.clan.idle_actions


@pytest.mark.parametrize("section, low, high", [("schedule", "break_play_min", "break_play_max"),
                                               ("clan", "donate_every_min", "donate_every_max"),
                                               ("bot", "collect_minutes_min", "collect_minutes_max")])
def test_a_range_upside_down_is_refused(section, low, high):
    cfg = Config()
    setattr(getattr(cfg, section), low, 9)
    setattr(getattr(cfg, section), high, 3)
    with pytest.raises(ValueError, match=low):
        cfg.validate()
    _, errors = validate({f"{section}.{low}": "9", f"{section}.{high}": "3"})
    assert f"{section}.{high}" in errors


def test_break_by_must_be_attacks_or_minutes():
    cfg = Config()
    cfg.schedule.break_by = "hours"
    with pytest.raises(ValueError, match="break_by"):
        cfg.validate()


# -- looking at the chat -----------------------------------------------
def test_the_chat_is_looked_at_every_n_to_m_minutes(make_game, monkeypatch):
    looks = []
    monkeypatch.setattr(clan, "donate", lambda game, cfg, close=True, further=True: looks.append(game.clock()) or 0)
    cfg = donor()
    cfg.clan.donate_every_min = cfg.clan.donate_every_max = 5
    game, _ = make_game(lambda d: None)
    bot = Bot(game, cfg)
    for _ in range(12):  # a round a minute
        bot._donate()
        game.wait(60, exact=True)
    assert looks == [0.0, 300.0, 600.0]


def test_with_no_interval_it_looks_every_round(make_game, monkeypatch):
    looks = []
    monkeypatch.setattr(clan, "donate", lambda game, cfg, close=True, further=True: looks.append(1) or 0)
    game, _ = make_game(lambda d: None)
    bot = Bot(game, donor())
    for _ in range(4):
        bot._donate()
    assert len(looks) == 4


# -- collecting --------------------------------------------------------
@pytest.fixture
def collecting(make_game, monkeypatch):
    def make(cfg: Config):
        game, _ = make_game(lambda d: None)
        bot = Bot(game, cfg)
        emptied = []
        monkeypatch.setattr(village, "collect_resources", lambda g, kinds: emptied.append(g.clock()))
        monkeypatch.setattr(bot, "_centred", lambda zoom=False: None)
        monkeypatch.setattr(bot, "_storage_sizes", lambda v="home": {})
        return game, bot, emptied
    return make


def test_collecting_by_time_as_well_as_by_rounds(collecting):
    cfg = donor()
    cfg.bot.collect_every = 100  # (rounds say nothing here)
    cfg.bot.collect_minutes_min = cfg.bot.collect_minutes_max = 10
    game, bot, emptied = collecting(cfg)
    for _ in range(25):
        bot._collect()
        game.wait(60, exact=True)
    assert emptied == [0.0, 600.0, 1200.0]  # on Start, then every 10 minutes


def test_collecting_on_start_can_be_turned_off(collecting):
    cfg = donor()
    cfg.bot.collect_on_start = False
    cfg.bot.collect_every = 3
    game, bot, emptied = collecting(cfg)
    for _ in range(5):
        bot._collect()
        game.wait(60, exact=True)
    assert emptied == [120.0]  # the third round (0, 60, 120 s), not the first


def test_collecting_after_a_break(collecting):
    cfg = donor()
    cfg.bot.collect_every = 100
    cfg.schedule.breaks, cfg.schedule.break_by = True, "minutes"
    cfg.schedule.break_play_min = cfg.schedule.break_play_max = 1
    cfg.schedule.break_minutes_min = cfg.schedule.break_minutes_max = 2
    game, bot, emptied = collecting(cfg)
    bot._collect()  # Start
    bot.take_break()  # (picks the time of the next break)
    game.wait(61, exact=True)
    bot.take_break()
    bot._collect()
    bot._collect()
    assert len(emptied) == 2  # on Start, and once back from the break
    cfg.bot.collect_after_break = False
    game.wait(61, exact=True)
    bot.take_break()
    bot._collect()
    assert len(emptied) == 2


# -- breaks by minutes of play -----------------------------------------
def test_breaks_by_minutes_of_play(make_game):
    cfg = Config()
    cfg.schedule.breaks, cfg.schedule.break_by = True, "minutes"
    cfg.schedule.break_play_min = cfg.schedule.break_play_max = 5
    cfg.schedule.break_minutes_min = cfg.schedule.break_minutes_max = 3
    game, _ = make_game(lambda d: None)
    bot = Bot(game, cfg)
    bot.take_break()
    assert game.clock() == 0  # not yet: the time to the next break is picked now
    game.wait(299, exact=True)
    bot.take_break()
    assert game.clock() == 299
    game.wait(1, exact=True)
    bot.take_break()
    assert game.clock() == 300 + 180  # a 3-minute break
    assert bot._break_at is None and not bot._break_now()  # a new stretch of play from here
    assert bot._break_at == game.clock() + 300


def test_breaks_by_attacks_still_count_attacks(make_game):
    cfg = Config()
    cfg.schedule.breaks = True
    cfg.schedule.break_every_min = cfg.schedule.break_every_max = 2
    cfg.schedule.break_minutes_min = cfg.schedule.break_minutes_max = 1
    game, _ = make_game(lambda d: None)
    bot = Bot(game, cfg)
    game.wait(10_000, exact=True)
    bot.take_break()
    assert game.clock() == 10_000 and not bot._break_now()  # time says nothing
    bot._since_break = 2
    bot.take_break()
    assert game.clock() == 10_060


# -- waiting with attacking off ----------------------------------------
def test_the_wait_lasts_until_the_next_thing_due(make_game):
    cfg = donor()
    cfg.clan.donate_every_min = cfg.clan.donate_every_max = 5
    game, _ = make_game(lambda d: None)
    bot = Bot(game, cfg)
    assert bot._idle_wait(IDLE_WAIT) == IDLE_WAIT  # nothing due known yet
    bot._donate_at = game.clock() + 280
    assert bot._idle_wait(IDLE_WAIT) == 280
    bot._donate_at = game.clock() + 10
    assert bot._idle_wait(IDLE_WAIT) == IDLE_WAIT  # never shorter than the round's rest
    bot._donate_at = game.clock() + 5000
    assert bot._idle_wait(IDLE_WAIT) == IDLE_MOST
    cfg.search.maintain_only = False  # attacking: the rest as it was
    assert bot._idle_wait(IDLE_WAIT) == IDLE_WAIT


def test_idle_looks_while_waiting(make_game, monkeypatch):
    cfg = donor()
    cfg.clan.idle_actions = True
    game, _ = make_game(lambda d: None)
    bot = Bot(game, cfg)
    looks = []
    monkeypatch.setattr(bot, "_idle_look", lambda: looks.append(game.clock()) or True)
    bot._idle_rest(600)
    assert 600 <= game.clock() < 602
    assert 4 <= len(looks) <= 15 and all(b - a >= bot_module.IDLE_LOOK[0] for a, b in zip(looks, looks[1:]))
    cfg.clan.idle_actions = False
    looks.clear()
    bot._idle_rest(600)
    assert not looks  # the switch off: only waiting


def test_the_wait_stops_for_a_break_pause_and_the_playing_hours(make_game, monkeypatch):
    cfg = donor()
    cfg.clan.idle_actions = True
    cfg.schedule.breaks, cfg.schedule.break_by = True, "minutes"
    cfg.schedule.break_play_min = cfg.schedule.break_play_max = 2
    game, _ = make_game(lambda d: None)
    bot = Bot(game, cfg)
    monkeypatch.setattr(bot, "_idle_look", lambda: True)
    breaks = []
    monkeypatch.setattr(bot, "take_break", lambda: breaks.append(game.clock()))
    bot._idle_rest(600)
    assert breaks and 120 <= breaks[0] < 122 and game.clock() < 122  # the break taken where it came due
    cfg.schedule.breaks = False
    began = game.clock()
    monkeypatch.setattr(bot, "pause_reason", lambda: "outside active hours")
    bot._idle_rest(600)
    assert game.clock() - began <= bot_module.IDLE_CHECK + 1  # the playing hours ended: back to the round loop
    bot.pause_event.set()
    began = game.clock()
    bot._idle_rest(600)
    assert game.clock() == began  # Pause: straight away


def test_an_idle_look_only_starts_on_the_village_and_a_failure_ends_them(make_game, monkeypatch):
    game, device = make_game(lambda d: None)
    bot = Bot(game, donor())
    picked = []
    monkeypatch.setattr(browse, "idle", lambda g: picked.append(1) or "the village")
    monkeypatch.setattr(game, "refresh", lambda: None)
    monkeypatch.setattr(game, "find", lambda name, **kw: None)  # no Battle button: not the village
    assert not bot._idle_look() and not picked
    monkeypatch.setattr(game, "find", lambda name, **kw: object())
    assert bot._idle_look() and picked

    def broken(g):
        raise RuntimeError("a window that wouldn't close")

    monkeypatch.setattr(browse, "idle", broken)
    assert not bot._idle_look()
    assert not device.taps


def test_idle_looks_are_light_ones():
    names = {name for name, _ in browse.IDLE_KINDS}
    assert names == {"the clan chat", "the Build list", "a drag of the village", "the village"}


def test_idle_picks_another_look_when_one_cant_be_done(make_game, monkeypatch):
    game, device = make_game(lambda d: None)
    monkeypatch.setattr(browse, "IDLE_KINDS", (("a", lambda g: False), ("b", lambda g: True)))
    assert browse.idle(game) == "b"
    assert browse.gaze(game) and not device.taps


def test_idle_looks_keep_their_pace_across_short_waits(make_game, monkeypatch):
    cfg = donor()
    cfg.clan.idle_actions = True
    game, _ = make_game(lambda d: None)
    bot = Bot(game, cfg)
    looks = []
    monkeypatch.setattr(bot, "_idle_look", lambda: looks.append(game.clock()) or True)
    for _ in range(20):  # waits of a minute, a round of 10 s between them
        bot._idle_rest(60)
        game.wait(10, exact=True)
    assert len(looks) >= 6  # (one every 40 to 120 s, though no wait is that long)
