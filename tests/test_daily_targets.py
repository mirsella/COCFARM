from dataclasses import replace

import pytest

from farmbot.config import SearchConfig, town_hall_minimums
from farmbot.tasks.search import DailyTargets, Loot, daily_targets

AUTO = SearchConfig(
    **{"min_" + name: amount for name, amount in town_hall_minimums(15).items()}
)
SIZES = {"gold": 21_500_000, "elixir": 23_000_000, "dark": 360_000}
SPACE = Loot(5_000_000, 5_000_000, 20_000)


@pytest.mark.parametrize(
    "changes",
    [
        dict(minimums_by_hand=True),
        dict(match_any=True),
        dict(min_dark=5000),
        dict(min_gold=900_000),
    ],
)
def test_manual_and_other_searches_keep_their_own_rules(changes):
    assert daily_targets(replace(AUTO, **changes), SPACE, SIZES, 1, lambda: 100) is None


def test_no_assumption_of_empty_or_full_storages_when_an_amount_is_missing():
    assert daily_targets(AUTO, None, SIZES, 1, lambda: 100) is None
    assert daily_targets(AUTO, SPACE, {"gold": 1}, 1, lambda: 100) is None


def test_balances_both_storages_and_only_counts_dark_that_fits():
    daily = DailyTargets(SPACE, 3, lambda: None)
    rich = Loot(1_600_000, 800_000, 10_000)
    assert daily.accepts(rich, AUTO, 1)
    assert not daily.accepts(replace(rich, dark=9999), AUTO, 1)
    assert not replace(daily, room=replace(SPACE, dark=9000)).accepts(rich, AUTO, 1)
    assert not replace(daily, room=replace(SPACE, gold=1_500_000)).accepts(
        rich, AUTO, 1
    )
    assert daily.accepts(Loot(1_200_000, 1_200_000, 0), AUTO, 1)


def test_ignore_full_and_overflowing_storages_and_bound_dark_only_search():
    daily = daily_targets(AUTO, Loot(22_000_000, 0, 0), SIZES, 2, lambda: None)
    assert daily.room.gold == 0
    assert daily.accepts(Loot(0, 1_200_000, 0), AUTO, 1)
    assert not daily.accepts(Loot(5_000_000, 300_000, 20_000), AUTO, 1)
    assert replace(daily, room=Loot(800_000, 0, 0)).accepts(
        Loot(800_000, 0, 0), AUTO, 1
    )
    dark = replace(daily, room=Loot(0, 0, 12_000))
    poor = Loot(0, 0, 4000)
    assert not dark.accepts(poor, AUTO, 1)
    assert dark.accepts(poor, AUTO, 4)
    assert replace(dark, room=Loot(0, 0, 0)).accepts(poor, AUTO, 1)


def test_last_star_can_trade_some_loot_for_an_exposed_hall_without_chasing_it():
    daily = DailyTargets(SPACE, 2, lambda: 310)
    offer = Loot(900_000, 900_000, 0)
    assert not daily.accepts(offer, AUTO, 1)
    assert replace(daily, stars_left=1).accepts(offer, AUTO, 1)
    deep = replace(daily, approach=lambda: 600)
    marginal = Loot(1_200_000, 1_200_000, 0)
    assert not deep.accepts(marginal, AUTO, 2)
    assert deep.accepts(marginal, AUTO, 3)
    assert deep.accepts(marginal, replace(AUTO, max_searches=1), 1)
    assert deep.accepts(Loot(1_500_000, 1_500_000, 0), AUTO, 1)


def test_exposed_buildings_help_only_the_last_star_and_full_stores_prefer_a_short_route():
    daily = DailyTargets(SPACE, 1, lambda: None, lambda: True)
    offer = Loot(1_100_000, 1_200_000, 0)
    assert daily.accepts(offer, AUTO, 1)
    assert not replace(daily, stars_left=2).accepts(offer, AUTO, 1)
    empty = Loot(0, 0, 0)
    full = DailyTargets(empty, 1, lambda: 450)
    assert not full.accepts(empty, AUTO, 1)
    assert full.accepts(empty, AUTO, 2)


def test_daily_boost_is_partial_and_only_after_three_offers():
    daily = DailyTargets(SPACE, 3, lambda: None)
    balanced = Loot(965_765, 971_887, 7119)
    assert not daily.accepts(balanced, AUTO, 3, boost=2)
    assert not daily.accepts(balanced, AUTO, 4)
    assert daily.accepts(balanced, AUTO, 4, boost=2)
    assert not daily.accepts(Loot(700_000, 700_000, 0), AUTO, 4, boost=4)


def test_long_daily_search_eases_only_the_useful_resources():
    daily = DailyTargets(Loot(0, 5_000_000, 20_000), 3, lambda: None)
    offer = Loot(1_795_100, 1_069_712, 12_233)
    assert not daily.accepts(offer, AUTO, 7)
    assert daily.accepts(offer, AUTO, 8)
    less = Loot(5_000_000, 915_000, 0)
    assert not daily.accepts(less, AUTO, 8)
    assert replace(daily, stars_left=1).accepts(less, AUTO, 8)
    assert daily.accepts(less, AUTO, 16)
    assert not daily.accepts(replace(less, elixir=899_999), AUTO, 50)


def test_last_star_takes_good_elixir_on_a_deep_base_when_gold_is_full():
    daily = DailyTargets(Loot(0, 7_058_781, 216_853), 1, lambda: 480)
    offer = Loot(610_386, 1_128_417, 8425)
    assert not daily.accepts(offer, AUTO, 2)
    assert daily.accepts(offer, AUTO, 3)
    assert not replace(daily, stars_left=2).accepts(offer, AUTO, 3)
    assert not replace(daily, room=SPACE).accepts(offer, AUTO, 3)
    smaller = replace(offer, elixir=720_000)
    assert not daily.accepts(smaller, AUTO, 15)
    assert daily.accepts(smaller, AUTO, 16)
    assert not daily.accepts(replace(smaller, elixir=719_999), AUTO, 30)
