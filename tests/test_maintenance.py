"""The game on its maintenance break: the bot waits it out (looking every
few minutes) instead of restarting the game over and over."""

from datetime import datetime, timedelta

import pytest

from farmbot import friendly, screens

from conftest import fixture
from test_login import _bot


def test_the_maintenance_break_is_recognised(real_vision):
    _, game, _, _ = _bot(real_vision, fixture("maintenance.png"))
    assert screens.identify(game) is screens.Screen.MAINTENANCE


def test_a_maintenance_break_is_waited_out(real_vision, caplog):
    from farmbot import bot as botmod

    bot, game, device, sent = _bot(real_vision, fixture("maintenance.png"))
    start = datetime(2026, 11, 8, 3, 0)
    bot._now = lambda: start + timedelta(seconds=game.clock())
    with caplog.at_level("INFO"), pytest.raises(screens.MaintenanceBreak):
        bot.run()  # (never over here: it stops after MAINTENANCE_MOST)
    assert device.taps == []  # nothing tapped: not even the news
    assert caplog.text.count("waiting it out") == 1  # said once, not every look
    assert game.clock() >= botmod.MAINTENANCE_MOST.total_seconds()
    assert [s[0] for s in sent] == ["Maintenance break", "Stopped by a problem"]


def test_the_farm_carries_on_after_the_maintenance_break(real_vision, caplog):
    bot, game, device, sent = _bot(real_vision, fixture("maintenance.png"))
    start = datetime(2026, 11, 8, 3, 0)
    bot._now = lambda: start + timedelta(seconds=game.clock())
    looks = []

    def cycle():
        looks.append(game.clock())
        if len(looks) < 3:
            raise screens.MaintenanceBreak()
        bot.storage_full = True  # (ends the run)
        return False

    bot.cycle = cycle
    with caplog.at_level("INFO"):
        bot.run()
    assert len(looks) == 3 and looks[1] - looks[0] >= 300
    assert "The maintenance break is over" in caplog.text
    assert [s[0] for s in sent] == ["Maintenance break", "Back after the maintenance break"]
    assert friendly.explain(str(screens.MaintenanceBreak())).title == "Clash of Clans is on a maintenance break"


@pytest.mark.parametrize("name", ["home.webp", "login.png"])
def test_other_screens_arent_the_maintenance_break(real_vision, name):
    _, game, _, _ = _bot(real_vision, fixture(name))
    assert screens.identify(game) is not screens.Screen.MAINTENANCE
