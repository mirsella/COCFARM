"""walls.save_minutes: walls leave the loot while a builder is about to be free."""

from datetime import datetime

from farmbot import advice
from farmbot.bot import Bot
from farmbot.config import Config
from farmbot.townhall import Village

from conftest import blank_screen

T0 = datetime(2026, 11, 28, 12, 0)
AT = T0.timestamp()
CANNON, BARBARIAN_RESEARCH = 1000008, 4000000


def test_the_first_builder_free():
    v = Village(town_hall=12, finishing={CANNON: (AT + 1800, AT + 600, AT - 60), BARBARIAN_RESEARCH: (AT + 60,)})
    assert advice.builder_free_in(v, AT) == 600  # (research isn't a builder's; one done already doesn't count)
    assert advice.builder_free_in(Village(town_hall=12), AT) is None
    assert advice.builder_free_in(None, AT) is None


def _bot(make_game, minutes=30, ends_in=600, upgrades=True):
    cfg = Config()
    cfg.walls.enabled, cfg.walls.save_minutes = True, minutes
    cfg.upgrade.enabled = upgrades
    game, _ = make_game(lambda d: blank_screen())
    bot = Bot(game, cfg, now=lambda: T0)
    bot.village = Village(town_hall=12, finishing={CANNON: (AT + ends_in,)})
    return bot


def test_walls_save_while_a_builder_is_nearly_free(make_game):
    assert _bot(make_game)._saving_for_builder()
    assert not _bot(make_game, ends_in=3600)._saving_for_builder()  # (an hour away: walls as usual)
    assert not _bot(make_game, minutes=0)._saving_for_builder()  # (off)
    assert not _bot(make_game, upgrades=False)._saving_for_builder()  # (nothing would use the loot saved)


def test_older_settings_files_save_nothing():
    assert Config().walls.save_minutes == 0
