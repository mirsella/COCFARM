"""How far out a base's loot sits (farmbot/basescore.py), and the search
skipping bases whose loot sits deep."""

from dataclasses import replace

import numpy as np

from farmbot import basescore
from farmbot.config import Config, SearchConfig
from farmbot.tasks import search
from farmbot.tasks.search import Loot

from conftest import fixture


def score(name: str) -> float | None:
    found = basescore.reach(fixture(name), Config().zone)
    return None if found is None else found.share


def test_storages_behind_the_core_walls_sit_deep():
    assert score("loot_four_storages.png") < 0.5
    assert score("scout_bar_quake.webp") < 0.55


def test_storages_in_the_outer_rings_and_collectors_on_the_grass_sit_out():
    assert score("scout_bar.webp") > 0.6
    assert score("loot_2x_dirt.png") > 0.7


def test_the_same_picture_always_scores_the_same():
    assert score("scout_bar.webp") == score("scout_bar.webp")


def test_loot_not_seen_plainly_isnt_judged():
    assert score("loot_pale_storages.png") is None  # (no pink seen)
    assert basescore.reach(np.zeros((672, 860, 3), np.uint8), Config().zone) is None  # (no base)


def test_a_base_whose_loot_sits_deep_is_passed_over():
    wants = SearchConfig(min_gold=0, min_elixir=0, min_dark=0, min_loot_reach=0.55)
    loot = Loot(500_000, 500_000, 0)
    assert search.too_deep(lambda _: 0.45, loot, wants) == 0.45
    assert search.too_deep(lambda _: 0.7, loot, wants) is None
    assert search.too_deep(lambda _: None, loot, wants) is None  # (can't be told: the minimums decide)
    assert search.too_deep(lambda _: 0.1, loot, replace(wants, min_loot_reach=0.0)) is None  # (off)
    assert search.too_deep(None, loot, wants) is None

    def broken(_):
        raise RuntimeError("no screen")

    assert search.too_deep(broken, loot, wants) is None  # (never stops the search)


def test_a_long_search_asks_for_less_reach_too():
    wants = SearchConfig(min_gold=100_000, min_loot_reach=0.6, lower_after=10, lower_by=0.2)
    assert search.eased(wants, 11).min_loot_reach == 0.6 * 0.8
    assert search.eased(wants, 100).min_loot_reach == 0.3  # (half at most)


def test_off_by_default():
    assert Config().search.min_loot_reach == 0
