"""bot.stop_at_*: the farm stops once every amount set is held."""

from farmbot.bot import targets_reached
from farmbot.config import BotConfig
from farmbot.form import BY_PATH, _display, _parse
from farmbot.tasks.search import Loot


def test_no_target_never_stops():
    assert targets_reached(BotConfig(), Loot(99_000_000, 99_000_000, 999_999)) == []


def test_every_target_set_must_be_reached():
    cfg = BotConfig(stop_at_gold=8_000_000, stop_at_dark=200_000)
    assert targets_reached(cfg, Loot(8_000_000, 0, 199_999)) == []
    assert targets_reached(cfg, Loot(8_000_000, 0, 200_000)) == ["gold", "dark"]
    assert targets_reached(cfg, None) == []  # nothing read: farm on


def test_an_empty_field_is_no_target():
    field = BY_PATH["bot.stop_at_gold"]
    assert _display(field, 0) == ""
    assert _parse(field, "8m") == 8_000_000 and _parse(field, "") == 0
