"""notify.on_upgrade_done: a message once an upgrade seen under way is done."""

from datetime import datetime

from farmbot.bot import Bot, upgrade_name
from farmbot.config import Config
from farmbot.notify import Notifier
from farmbot.townhall import Village

from conftest import blank_screen

T0 = datetime(2026, 11, 28, 12, 0)


def _bot(make_game, on=True):
    cfg = Config()
    cfg.notify.desktop, cfg.notify.on_upgrade_done = True, on
    shown = []
    game, _ = make_game(lambda d: blank_screen())
    clock = {"now": T0}
    bot = Bot(game, cfg, now=lambda: clock["now"],
              notifier=Notifier(cfg.notify, background=False, desktop=lambda *a: shown.append(a)))
    at = T0.timestamp()
    bot.village = Village(town_hall=12, finishing={1000000: (at + 3600,), 4000000: (at + 7200,), 1000002: (at - 60,)},
                          builder_finishing={"lab": (at + 3600,)})
    return bot, clock, shown


def test_each_finished_upgrade_is_announced_once(make_game):
    bot, clock, shown = _bot(make_game)
    bot.pause_reason()
    assert shown == []  # still under way (and the one already done isn't news)
    clock["now"] = datetime(2026, 11, 28, 13, 1)
    bot.pause_reason()
    assert shown == [("2 upgrades done", "Finished: Army Camp, Star Laboratory research.")]
    bot.pause_reason()
    assert len(shown) == 1
    clock["now"] = datetime(2026, 11, 28, 14, 1)
    bot.pause_reason()
    assert shown[-1] == ("Upgrade done", "Finished: Barbarian research.")


def test_turned_off_says_nothing(make_game):
    bot, clock, shown = _bot(make_game, on=False)
    bot.pause_reason()
    clock["now"] = datetime(2026, 11, 29, 12, 0)
    bot.pause_reason()
    assert all("upgrade" not in title.lower() for title, _ in shown)


def test_names():
    assert upgrade_name("home", 1000001) == "Town Hall"
    assert upgrade_name("home", 4000001) == "Archer research"
    assert upgrade_name("builder", "builders") == "a builder base upgrade"
    assert upgrade_name("home", 1) == "an upgrade"
