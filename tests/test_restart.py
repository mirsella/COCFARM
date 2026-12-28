"""A farm stopped by a problem starts again by itself after a wait (10,
20, 40 minutes, then an hour each time), unless restarting can't help or Stop was pressed."""

import threading
from datetime import datetime

from farmbot import bot, friendly, gui, screens
from farmbot.device import DeviceError, GameNotInstalled, GaveUp


def test_waits_grow_to_an_hour():
    exc = bot.RoundsFailed("3 rounds in a row failed")
    assert gui.restart_wait(exc, [], 0) == 600
    assert gui.restart_wait(exc, [0], 100) == 1200
    assert gui.restart_wait(exc, [0, 100], 200) == 2400
    assert gui.restart_wait(exc, [0, 100, 200], 300) == 3600  # three lately: once an hour from then on
    assert gui.restart_wait(exc, [0, 100, 200], 2 * 3600 + 150) == 1200  # the old ones count no more


def test_emulator_problems_are_restarted_too():
    assert gui.restart_wait(GaveUp("the emulator was started 3 times"), [], 0) == 600
    assert gui.restart_wait(DeviceError("adb failed: device offline"), [], 0) == 600


def test_what_restarting_cant_fix_stays_stopped():
    for exc in (screens.NotLoggedIn(), screens.MaintenanceBreak(), bot.SameAccount("farm 2 plays it"),
                GameNotInstalled("com.supercell.clashofclans", "emulator-5554"),
                DeviceError("MuMu Player is not running. Start it, or turn on 'Open the emulator automatically'"),
                DeviceError("MuMu Player was not found. Install MuMu Player"),
                DeviceError("LDPlayer 9 has no instance 4"),
                DeviceError("BlueStacks instance 'Rvc64' not found (have: BlueStacks App Player)."),
                DeviceError("adb not found: 'adb'. Install Android platform-tools."),
                DeviceError("ldconsole failed: [WinError 740] The requested operation requires elevation"),
                DeviceError("LDPlayer 9 instance 2 is played by farm 1 in another COCFARM window: stop it")):
        assert gui.restart_wait(exc, [], 0) is None, exc


def test_a_game_never_seen_in_english_waits_for_you():
    """A new player's French game: changed by them, not by starting it again every hour. One that did show
    a village since Start is in English, whatever Android's language: an outage, waited out."""
    exc = bot.RoundsFailed("3 rounds in a row failed, though the game was restarted after each: couldn't get back to "
                           "a village (saw: unknown screen). The emulator's Android is in French, so Clash of Clans "
                           "probably isn't in English: ...")
    assert gui.restart_wait(exc, [], 0, played=False) is None
    assert gui.restart_wait(exc, [], 0, played=True) == 600
    assert gui.restart_wait(bot.RoundsFailed("3 rounds in a row failed"), [], 0, played=False) == 600


def test_the_countdown_is_said_plainly():
    status = friendly.describe_status("Starting again in 10 min after a problem: The game kept failing",
                                      now=datetime(2026, 11, 8, 17, 38))
    assert status.state == "waiting"
    assert status.headline == "Starting again at 17:48"
    assert "The game kept failing" in status.detail



def test_a_missing_game_is_said_plainly():
    problem = friendly.explain(str(GameNotInstalled("com.supercell.clashofclans", "emulator-5554")))
    assert problem.title == "Clash of Clans isn't on this emulator instance"


def test_a_missing_game_doesnt_restart_the_emulator():
    import pytest
    from types import SimpleNamespace

    reopened = []

    def restart_game():
        raise GameNotInstalled("com.supercell.clashofclans", "emulator-5554")

    fake = SimpleNamespace(restart_game=restart_game, _reopen_device=lambda: reopened.append(1))
    with pytest.raises(GameNotInstalled):
        bot.Bot.recover(fake)
    assert not reopened  # a new emulator start won't install the game


def test_a_long_outage_is_waited_out():
    now, restarts = 0.0, []
    while now < 8 * 3600:  # no internet all night
        wait = gui.restart_wait(bot.RoundsFailed("3 rounds in a row failed"), restarts, now)
        assert wait is not None and wait <= 3600
        now += wait
        restarts.append(now)
        now += 300  # (the rounds that fail)
    assert 8 <= len(restarts) <= 16
