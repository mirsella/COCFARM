"""Totem Spells (and Earthquakes with `quake_aim` "ring") round the base at
`attack.totem_reach`; along the troops' sides when they go in from fewer
than all four (a Discord suggestion, 12 Dec)."""
import math
import random
from types import SimpleNamespace

import numpy as np
import pytest

from farmbot.config import Config
from farmbot.tasks import attack

from conftest import SimulatedBattle, draw_button
from test_flow import scout_screen

# A diamond: corners left (100, 400) and right (700, 400), so its middle is (400, 400).
EDGES = {"nw": [(100 + i * 30, 400 - i * 22) for i in range(10)], "ne": [(400 + i * 30, 180 + i * 22) for i in range(11)],
         "sw": [(100 + i * 30, 400 + i * 22) for i in range(10)], "se": [(700 - i * 30, 400 + i * 22) for i in range(10)]}
RX, RY = 300, 300 * attack.RIM_ISO
ALL = ["nw", "ne", "sw", "se"]


def _reach(spot):  # 0: the middle, 1: on the deploy diamond
    x, y = spot
    return abs(x - 400) / RX + abs(y - 400) / RY


def test_all_four_sides_are_the_ring_as_before():
    for seed in range(5):
        assert attack.rim_points(EDGES, None, 7, random.Random(seed), sides=ALL) == \
            attack.rim_points(EDGES, None, 7, random.Random(seed))


def test_the_reach_sets_how_far_out():
    near = attack.rim_points(EDGES, None, 8, random.Random(1), reach=0.3)
    far = attack.rim_points(EDGES, None, 8, random.Random(1), reach=0.8)
    assert all(0.25 < _reach(s) < 0.35 for s in near)
    assert all(0.7 < _reach(s) < 0.9 for s in far)


def test_one_side_puts_them_in_a_line_along_it():
    for seed in range(10):
        spots = attack.rim_points(EDGES, None, 4, random.Random(seed), reach=0.6, sides=["ne"])
        assert len(spots) == 4
        assert all(x > 400 and y < 400 for x, y in spots)  # the top-right side only
        assert all(0.5 < _reach(s) < 0.7 for s in spots)  # on a line that far out
        xs = sorted(x for x, _ in spots)
        assert xs[-1] - xs[0] > 0.5 * 0.6 * RX  # spread along it, not bunched


def test_two_sides_share_them_out():
    spots = attack.rim_points(EDGES, None, 5, random.Random(2), reach=0.5, sides=["se", "ne"])
    top = [s for s in spots if s[1] < 400]
    assert all(x > 400 for x, _ in spots)
    assert sorted([len(top), 5 - len(top)]) == [2, 3]


def test_many_on_one_side_go_in_two_rows():
    spots = attack.rim_points(EDGES, None, 8, random.Random(4), reach=0.6, sides=["nw"])
    reach = sorted(_reach(s) for s in spots)
    assert reach[3] < 0.6 * (1 - attack.SIDE_STAGGER / 2) < reach[4]  # four nearer, four further out
    gaps = [math.dist(a, b) for i, a in enumerate(spots) for b in spots[i + 1:]]
    assert min(gaps) > 15


def test_the_sides_followed():
    assert attack.ring_sides(ALL, league=False) is None
    assert attack.ring_sides(["se", "ne"], league=False) == ["se", "ne"]
    assert attack.ring_sides(["ne"], league=True) is None  # (a league battle: round the whole base)


def test_spots_stay_off_the_troop_bar():
    cfg = Config()
    game = SimpleNamespace(screen=np.zeros((720, 1280, 3), np.uint8), bar_top=None)
    bar = 720 - 160  # (cfg.bar.band's top)
    kept = attack.clear_of_bar([(640, 700), (5, 300), (640, 300)], game, cfg)
    assert kept[0][1] <= bar - attack.BAR_CLEAR and kept[1][0] >= attack.BAR_CLEAR and kept[2] == (640, 300)


def _battle(make_game, monkeypatch, sides, quake_aim=None):
    battle = SimulatedBattle([("troop", 11), ("spell", 3)])
    rings = []
    monkeypatch.setattr(attack.human, "fewer_sides", lambda rng, s: list(s))  # (the sides as set, every battle)
    monkeypatch.setattr(attack, "cast_round_rim", lambda game, card, edges, center, count, cfg, reach=None,
                        sides=None: rings.append((reach, sides)))
    if quake_aim:
        monkeypatch.setattr(attack, "quake_cards", lambda game, spells: list(spells))
        monkeypatch.setattr(attack, "totem_cards", lambda game, spells: [])
    else:
        monkeypatch.setattr(attack, "totem_cards", lambda game, spells: list(spells))

    def screens(device):
        screen = scout_screen((1, 1), battle)
        draw_button(screen, "buttons/return_home", 900, 300)
        return screen

    game, _ = make_game(screens, on_tap=battle.tap)
    cfg = Config()
    cfg.attack.spells = "all"
    cfg.attack.sides = sides
    cfg.attack.totem_reach = 0.6
    if quake_aim:
        cfg.attack.quake_aim = quake_aim
    attack.attack(game, cfg)
    return rings


def test_totems_follow_the_troops_one_side(make_game, monkeypatch):
    assert _battle(make_game, monkeypatch, ["ne"]) == [(0.6, ["ne"])]


def test_totems_go_all_round_with_every_side(make_game, monkeypatch):
    assert _battle(make_game, monkeypatch, ALL) == [(0.6, None)]


def test_ring_earthquakes_go_one_a_spot_where_the_totems_would(make_game, monkeypatch):
    stacked = []
    monkeypatch.setattr(attack, "cast_quakes", lambda *a, **k: stacked.append(a))
    assert _battle(make_game, monkeypatch, ["sw"], quake_aim="ring") == [(0.6, ["sw"])]
    assert not stacked


def test_the_settings_are_checked():
    cfg = Config()
    assert cfg.attack.totem_reach == attack.RIM_REACH  # (as before by default)
    cfg.attack.quake_aim = "ring"
    cfg.validate()
    for bad in (0.25, 0.95):
        cfg.attack.totem_reach = bad
        with pytest.raises(ValueError):
            cfg.validate()
