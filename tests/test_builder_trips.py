"""Trips the builder base round saves: the Build list with nothing free,
heroes with nothing to upgrade, the second base with nothing to collect."""

from types import SimpleNamespace

from farmbot.config import BuilderConfig
from farmbot.tasks import builder, upgrade
from farmbot.tasks.build_list import BUILDER


def test_the_build_list_stays_shut_with_no_builder_and_the_lab_busy(monkeypatch):
    game = SimpleNamespace(has=lambda name: True)
    opened = []
    monkeypatch.setattr(upgrade, "_open", lambda g, r, full: {"gold": 9_000_000, "elixir": 9_000_000})
    monkeypatch.setattr(upgrade, "_open_list", lambda g: opened.append(1) or True)
    monkeypatch.setattr(upgrade, "forget_filters", lambda g: None)
    monkeypatch.setattr(upgrade, "close_all_windows", lambda g: None)
    monkeypatch.setattr(upgrade, "free_builders", lambda g: 0)
    monkeypatch.setattr(upgrade, "free_lab", lambda g: 0)
    report = {}
    cfg = BuilderConfig(upgrade=True)
    assert upgrade.upgrade_builder_base(game, cfg, None, {"gold", "elixir"}, last=True, total=2, report=report) == 0
    assert not opened and report == {"lab_free": 0, "builders_left": 0}


def test_the_build_list_opens_for_the_lab_alone(monkeypatch):
    game = SimpleNamespace(has=lambda name: True)
    went = []
    monkeypatch.setattr(upgrade, "_open", lambda g, r, full: {"gold": 9_000_000, "elixir": 9_000_000})
    monkeypatch.setattr(upgrade, "_open_list", lambda g: True)
    monkeypatch.setattr(upgrade, "forget_filters", lambda g: None)
    monkeypatch.setattr(upgrade, "close_all_windows", lambda g: None)
    monkeypatch.setattr(upgrade, "free_builders", lambda g: 0)
    monkeypatch.setattr(upgrade, "free_lab", lambda g: 1)
    monkeypatch.setattr(upgrade, "_in_order", lambda g, kinds, *a, **k: went.append(list(kinds)) or 0)
    monkeypatch.setattr(upgrade, "tab_free", lambda *a: 1)
    monkeypatch.setattr(upgrade, "_list_open", lambda g, lst: True)
    upgrade.upgrade_builder_base(game, BuilderConfig(upgrade=True), None, {"gold", "elixir"}, last=True, total=2)
    assert went == [["research"]]


def test_no_hero_upgrade_isnt_looked_for_again_soon(monkeypatch):
    now = [0.0]
    game = SimpleNamespace(has=lambda name: True, clock=lambda: now[0], unupgradable={})
    filters = []
    monkeypatch.setattr(upgrade, "set_filter", lambda g, r, k, sort, lst: filters.append(k) and False)
    monkeypatch.setattr(upgrade, "open_tab", lambda g, tab, lst=None: None)
    monkeypatch.setattr(upgrade, "_list_open", lambda g, lst: True)
    for _ in range(2):
        upgrade._buildings(game, ["hero"], ["elixir"], {"elixir": 1_000_000}, 1, None, BUILDER)
    assert len(filters) == 1  # the second round didn't open the filter
    now[0] += upgrade.PICKED_NONE_FOR
    upgrade._buildings(game, ["hero"], ["elixir"], {"elixir": 1_000_000}, 1, None, BUILDER)
    assert len(filters) == 2


class _Base:
    def __init__(self):
        self.now = 0.0
        self.trips = 0

    def clock(self):
        return self.now

    def zoom_out(self):
        pass

    def refresh(self):
        import numpy as np
        return np.zeros((4, 4, 3), np.uint8)


def test_an_empty_second_base_rests_a_while(monkeypatch):
    game = _Base()
    second = iter([[], ["gold"], []])
    monkeypatch.setattr(builder, "_to_second_base", lambda g: (setattr(g, "trips", g.trips + 1), None)[1])
    monkeypatch.setattr(builder, "_back_from_second_base", lambda g: None)
    monkeypatch.setattr(builder, "_collect_in_view", lambda g, tries, kinds, view:
                        next(second) if "gems" not in kinds else [])
    builder.collect_resources(game, restore=False)  # nothing there
    builder.collect_resources(game, restore=False)  # not gone back
    assert game.trips == 1
    builder.collect_resources(game, kinds=("gold", "elixir", "gems", "extra"), restore=False)  # more wanted: gone
    assert game.trips == 2
    game.now += builder.SECOND_BASE_REST
    builder.collect_resources(game, restore=False)
    assert game.trips == 3


def test_the_sort_is_the_end_the_row_was_fewer_pages_from():
    from farmbot.game import T

    game = SimpleNamespace(has=lambda name: True)
    key = (True, None, "gold")
    assert upgrade._sort_for(game, key, 1_000_000) == T.SORT_COST_MAX  # nothing known
    upgrade._sorted_pages(game, key, T.SORT_COST_MAX, 6, 1_000_000)
    assert upgrade._sort_for(game, key, 1_000_000) == T.SORT_COST_MIN  # 6 pages: the other end tried
    upgrade._sorted_pages(game, key, T.SORT_COST_MIN, 1, 1_000_000)
    assert upgrade._sort_for(game, key, 1_100_000) == T.SORT_COST_MIN
    upgrade._sorted_pages(game, key, T.SORT_COST_MIN, 9, 1_000_000)
    assert upgrade._sort_for(game, key, 1_000_000) == T.SORT_COST_MAX
    assert upgrade._sort_for(game, key, 5_000_000) == T.SORT_COST_MAX  # a budget unlike those: not known
    upgrade._sorted_pages(game, key, T.SORT_COST_MAX, 1, 3_000_000)
    assert upgrade._sort_for(game, key, 3_000_000) == T.SORT_COST_MAX  # found at once: kept


def test_left_on_the_second_base_the_next_round_starts_back_on_the_first(monkeypatch):
    game = _Base()
    back = []
    monkeypatch.setattr(builder, "_to_second_base", lambda g: None)
    monkeypatch.setattr(builder, "_back_from_second_base", lambda g: back.append(1))
    monkeypatch.setattr(builder, "_collect_in_view", lambda g, tries, kinds, view: ["gold"])
    builder.collect_resources(game, restore=False)
    assert not back  # not dragged back for the upgrades and walls: the Build list works from there
    builder.back_to_first_base(game)  # no battle since
    assert back == [1]
    builder.back_to_first_base(game)
    assert back == [1]  # once


def test_home_isnt_taken_as_loaded_while_the_builder_base_still_shows(monkeypatch):
    # The home Battle button's picture is found on the builder base's too.
    from farmbot.game import T
    shown = {"builder": True}
    game = _Base()
    game.find = lambda name, **k: object() if name == T.BATTLE else None
    game.wait = lambda s, exact=False: setattr(game, "now", game.now + s)
    monkeypatch.setattr(builder, "in_builder_base", lambda g, refresh=True: shown["builder"])
    assert not builder._home_loaded(game, 2.0)
    shown["builder"] = False
    assert builder._home_loaded(game, 2.0)
