"""Playing hours over a whole run: Start outside them waits, they begin and it
plays, they end and it waits again, they come back and it plays again; only
Stop ends the run."""

from datetime import datetime, timedelta

from farmbot.bot import Bot
from farmbot.config import Config
from farmbot.game import Stopped


def test_start_outside_the_hours_waits_plays_in_them_and_only_stop_ends(make_game, monkeypatch):
    cfg = Config()
    cfg.schedule.enabled = True
    cfg.schedule.active_hours = [10, 14]
    cfg.human.enabled = False  # (no off-the-hour minutes: whole hours)
    clock = {"now": datetime(2026, 1, 5, 9, 0)}
    game, _ = make_game(lambda d: None)
    bot = Bot(game, cfg, now=lambda: clock["now"])
    played, paused = [], []

    def cycle():
        played.append(clock["now"].hour)
        clock["now"] += timedelta(minutes=30)
        return False

    def wait_offline(seconds):
        paused.append(clock["now"].hour)
        clock["now"] += timedelta(minutes=30)
        if clock["now"] >= datetime(2026, 1, 5, 16, 0):
            raise Stopped()  # Stop pressed

    monkeypatch.setattr(bot, "cycle", cycle)
    monkeypatch.setattr(bot, "_wait_offline", wait_offline)
    monkeypatch.setattr(bot, "_rest_after_round", lambda s: None)
    monkeypatch.setattr(bot, "_check_display", lambda: None)
    monkeypatch.setattr(bot, "_log_device", lambda: None)
    try:
        bot.run()
    except Stopped:
        pass
    assert played == [10, 10, 14, 14]  # started at 9: waited, then played its hours only
    assert set(paused) == {9, 11, 12, 13, 15}  # paused between them, never stopped by itself


def test_close_the_emulator_outside_the_hours_sleeps_through_the_schedules_pauses(make_game, monkeypatch):
    cfg = Config()
    cfg.schedule.enabled, cfg.schedule.close_emulator = True, True
    game, _ = make_game(lambda d: None)
    reasons = iter(["outside active hours (resumes 10:00)", "playing hours start at 10:12 today", None,
                    "a day off today (plays again tomorrow)", None])
    seen = []
    bot = Bot(game, cfg, sleep_device=lambda: seen.append("slept"))
    monkeypatch.setattr(bot, "pause_reason", lambda: next(reasons))
    monkeypatch.setattr(bot, "_wait_offline", lambda s: seen.append("waited"))
    monkeypatch.setattr(bot, "_go_offline", lambda why, always=False: seen.append("game closed"))

    def cycle():
        seen.append("played")
        if len([s for s in seen if s == "played"]) == 2:
            raise Stopped()
        return False

    monkeypatch.setattr(bot, "cycle", cycle)
    for name in ("_rest_after_round", "_check_display", "_log_device"):
        monkeypatch.setattr(bot, name, lambda *a: None)
    try:
        bot.run()
    except Stopped:
        pass
    # closed for the hours and the day off; the few minutes into the first hour wait with it open
    assert seen == ["slept", "game closed", "waited", "played", "slept", "played"]


def test_with_the_option_off_or_no_emulator_to_open_it_only_waits(make_game):
    cfg = Config()
    game, _ = make_game(lambda d: None)
    assert not Bot(game, cfg, sleep_device=lambda: None)._sleeps_through("outside active hours")
    cfg.schedule.close_emulator = True
    assert not Bot(game, cfg)._sleeps_through("outside active hours")  # (an ADB address: nothing to reopen)
    assert Bot(game, cfg, sleep_device=lambda: None)._sleeps_through("daily limit of 5 attacks reached")


def test_closed_reason_needs_only_the_settings():
    from farmbot.botparts.schedule import closed_reason

    cfg = Config()
    assert closed_reason(cfg, datetime(2026, 1, 5, 3, 0)) is None  # (no hours set: always)
    cfg.schedule.enabled, cfg.schedule.active_hours = True, [10, 14]
    assert closed_reason(cfg, datetime(2026, 1, 5, 11, 30)) == "outside active hours (resumes 14:00)"
    assert closed_reason(cfg, datetime(2026, 1, 5, 14, 59)) is None
    assert closed_reason(cfg, datetime(2026, 1, 5, 15, 0)) == "outside active hours (resumes 10:00)"
