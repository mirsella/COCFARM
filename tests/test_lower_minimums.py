"""A long search lowers the minimums, never under half of them."""

from farmbot.config import SearchConfig
from farmbot.form import BY_PATH, _display, _parse
from farmbot.tasks.search import Loot, eased, is_worth_attacking


def wants(**kw):
    return SearchConfig(min_gold=500_000, min_elixir=400_000, min_dark=0, **kw)


def test_off_by_default():
    criteria = wants()
    assert criteria.lower_after == 0 and eased(criteria, 140) is criteria


def test_lowered_after_each_lot_of_bases():
    criteria = wants(lower_after=20, lower_by=0.1)
    assert eased(criteria, 1) is criteria and eased(criteria, 20) is criteria
    at_21 = eased(criteria, 21)
    assert (at_21.min_gold, at_21.min_elixir, at_21.min_dark) == (450_000, 360_000, 0)
    assert eased(criteria, 41).min_gold == 400_000
    assert eased(criteria, 1000).min_gold == 250_000  # half at most


def test_a_base_turned_down_early_is_taken_later():
    criteria = wants(lower_after=10, lower_by=0.2)
    base = Loot(gold=420_000, elixir=330_000, dark=0)
    assert not is_worth_attacking(base, eased(criteria, 5))
    assert is_worth_attacking(base, eased(criteria, 11))


def test_the_share_is_shown_as_a_percent():
    field = BY_PATH["search.lower_by"]
    assert _display(field, 0.1) == "10" and _parse(field, "15") == 0.15


def test_the_search_takes_a_base_once_the_minimums_are_lowered(make_game, caplog):
    import logging
    from dataclasses import replace

    from farmbot.config import Config
    from farmbot.tasks import search

    from test_flow import next_presses, scout_screen

    def screens(device):
        screen = scout_screen((420_000, 330_000, 0))
        screen[300:700, 0:1600] = 60 + 50 * next_presses(device)  # another base each time (the same loot)
        return screen

    criteria = replace(Config().search, min_gold=500_000, min_elixir=400_000, min_dark=0, lower_after=3,
                       lower_by=0.2)
    game, device = make_game(screens)
    with caplog.at_level(logging.INFO):
        assert search.search(game, criteria, Config().regions) == search.Loot(420_000, 330_000, 0)
    assert next_presses(device) == 3  # bases 1-3 passed over, base 4 taken at 80%
    assert "3 bases without a match: now taking gold 400,000, elixir 320,000" in caplog.text
