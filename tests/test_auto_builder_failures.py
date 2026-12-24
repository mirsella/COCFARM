"""Mode "auto": a builder base round that fails is the extra's failure, not
the farm's. It never counts toward the rounds in a row that stop the bot,
but an emulator that's gone (a DeviceError) still does."""

import pytest

from farmbot import bot as botmodule
from farmbot.device import DeviceError

from test_farm_cap import make_bot


def _farm(monkeypatch, problem, fails):
    bot = make_bot(monkeypatch, attacks=1)
    bot.config.bot.mode = "auto"
    bot.playing = lambda: "builder"
    bot._extra_fails, bot._hand_off, bot._moved_on = {}, None, False
    failed, recovered, calls = [], [], [0]
    bot._extra_failed = lambda name, exc: failed.append(name)
    bot.recover = lambda: recovered.append(1)
    bot._idle_wait = lambda seconds: seconds

    def cycle():
        calls[0] += 1
        if calls[0] <= fails:
            raise problem
        bot.attacks += 1
        return True
    bot.cycle = cycle
    return bot, failed, recovered


def test_builder_base_failures_never_stop_the_farm(monkeypatch):
    fails = botmodule.MAX_CONSECUTIVE_ERRORS + 2
    bot, failed, recovered = _farm(monkeypatch, RuntimeError("the boat didn't sail"), fails)
    bot.run()
    assert failed == ["builder"] * fails and len(recovered) == fails
    assert bot.errors == 0 and bot.attacks == 1


def test_a_lost_emulator_on_the_builder_base_still_stops_it(monkeypatch):
    bot, failed, _ = _farm(monkeypatch, DeviceError("adb: device offline"), 99)
    with pytest.raises(botmodule.RoundsFailed):
        bot.run()
    assert failed == [] and bot.errors == botmodule.MAX_CONSECUTIVE_ERRORS
