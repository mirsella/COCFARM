"""Found going through everything new since 1.15: Resume after you played in the emulator, a broken line in the
attack log, and the Town Hall's rest during a Clan Games challenge."""

from datetime import date, datetime, timedelta

import pytest

from farmbot import history
from farmbot.tasks import clan_games
from test_manual import _bot
from test_village_data import _resting_bot, _upgrading


def test_pause_resume_while_it_waits_for_you(make_game, monkeypatch, caplog):
    """The documented way out of the wait: Pause, then Resume (cleared while the bot sleeps)."""
    caplog.set_level("INFO")
    bot, you, said = _bot(make_game, monkeypatch)
    game = bot.game
    rounds = []

    def cycle():
        rounds.append(game.clock())
        if len(rounds) == 1:
            you.last = game.clock()
            game.wait(5)
        game.stop_event.set()
        return False

    monkeypatch.setattr(bot, "cycle", cycle)
    rested = []
    rest = game.rest

    def pause_pressed(seconds):
        rest(seconds)
        rested.append(seconds)
        if len(rested) == 1:
            bot.pause_event.set()

    monkeypatch.setattr(game, "rest", pause_pressed)
    sleep = game._sleep

    def resume_in_sleep(s):
        sleep(s)
        if bot.pause_event.is_set() and rested and said and said[-1].startswith("Paused by you"):
            bot.pause_event.clear()  # the window's Resume, from its own thread
    monkeypatch.setattr(game, "_sleep", resume_in_sleep)
    bot.run()
    assert len(rounds) == 2


def test_resume_after_playing_during_a_pause(make_game, monkeypatch):
    """Pause pressed, you play, Resume."""
    bot, you, said = _bot(make_game, monkeypatch)
    game = bot.game
    began = game.clock()
    rounds = []

    def cycle():
        rounds.append(game.clock())
        game.stop_event.set()
        return False

    monkeypatch.setattr(bot, "cycle", cycle)
    bot.pause_event.set()
    sleep = game._sleep

    def s_(s):
        sleep(s)
        if bot.pause_event.is_set():
            you.last = game.clock()
            bot.pause_event.clear()
    monkeypatch.setattr(game, "_sleep", s_)
    bot.run()
    assert rounds and rounds[0] - began < 10


@pytest.mark.parametrize("junk", ["", "\n", "broken,line\n"])
def test_book_with_a_junk_line(tmp_path, junk):
    log = tmp_path / "attacks.csv"
    line = lambda d: f"{d.isoformat()},1,1,1,0,0,0,1,1,1,1,1,50,Ava\n"
    today = date(2026, 12, 25)
    old = [line(datetime(2026, 9, 1) + timedelta(hours=i)) for i in range(5)]
    new = [line(datetime(2026, 12, 1) + timedelta(hours=i)) for i in range(4)]
    log.write_text(",".join(history.COLUMNS) + "\n" + "".join(old + new) + junk + "".join(new), encoding="utf-8")
    first = history.book(log, today).attacks
    history._BOOKS.clear()
    assert (first, history.book(log, today).attacks) == (13, 13)


def test_town_hall_rest_waits_for_a_challenge(tmp_path, monkeypatch):
    bot, cfg, round_, rests, sent, clock = _resting_bot(tmp_path, _upgrading(left=5 * 3600))
    cfg.clan_games.enabled = cfg.clan_games.fight_on = True
    bot._games_going, bot._games_after = ("Star Collector", "stars"), clock[0] + timedelta(hours=3)
    monkeypatch.setattr(clan_games, "phase", lambda now: ("games", now))
    assert bot._games_at_home()
    for _ in range(3):
        round_()
    assert not bot.game.closed
