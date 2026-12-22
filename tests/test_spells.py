"""Which spells are cast, and where."""

import itertools
import math
import random

import cv2

from farmbot import armybar
from farmbot.config import PROFILE, Config, load_config
from farmbot.tasks import attack

from conftest import REPO_TEMPLATES, fixture


def _bat():
    return cv2.imread(str(REPO_TEMPLATES / "cards" / "bat_spell.png"))


def test_bat_spell_cards_are_told_from_the_rest_of_the_bar():
    cfg = load_config(PROFILE)  # the 860 x 672 screens these were taken on
    for name in ("bar_scroll_2.webp", "battle_live.webp", "scout_bar.webp"):
        screen = fixture(name)
        cards = armybar.find_cards(screen, cfg.bar)
        bats = [c for c in cards if armybar.card_is(screen, c, _bat())]
        assert bats and all(c.kind == "spell" for c in bats), name  # every card it calls a Bat Spell is a spell
        assert all(armybar.card_is(screen, c, _bat()) for c in cards if c.kind == "spell"), name  # all bats here


def test_random_spot_stays_in_the_middle_half_of_the_base():
    centre = (600, 450)
    ring = [(round(600 + 300 * math.cos(a / 20 * math.tau)), round(450 + 220 * math.sin(a / 20 * math.tau)))
            for a in range(20)]
    edges = {"nw": ring[:5], "ne": ring[5:10], "se": ring[10:15], "sw": ring[15:]}
    assert attack.spell_spot(edges, centre, "middle", random.Random(1)) == centre
    rng = random.Random(7)
    spots = [attack.spell_spot(edges, centre, "random", rng) for _ in range(300)]
    # Within a third of the way out to the ring (the middle half of the base), and not always the same spot.
    assert all(((x - 600) / 300) ** 2 + ((y - 450) / 220) ** 2 <= attack.SPOT_REACH ** 2 + 0.01 for x, y in spots)
    assert len(set(spots)) > 100 and max(abs(x - 600) for x, _ in spots) > 60


def test_auto_is_the_default():
    cfg = Config()
    assert cfg.attack.spells == "auto" and cfg.attack.spell_spot == "random"


# Issue #22: "the same spot every single battle"; "Spread just drops all the spells a bit to the
# upper right in a line".

def _ring(cx=600, cy=450, rx=300, ry=220, n=40):
    ring = [(round(cx + rx * math.cos(a / n * math.tau)), round(cy + ry * math.sin(a / n * math.tau)))
            for a in range(n)]
    q = n // 4
    return {"se": ring[:q], "sw": ring[q:2 * q], "nw": ring[2 * q:3 * q], "ne": ring[3 * q:]}


def _out(p, cx=600, cy=450, rx=300, ry=220):
    """How far out ``p`` is: 0 at the centre, 1 on the deploy ring."""
    return math.hypot((p[0] - cx) / rx, (p[1] - cy) / ry)


def test_a_random_spot_is_a_new_one_each_battle_in_the_middle_half():
    edges, rng, last = _ring(), random.Random(3), None
    spots = []
    for _ in range(60):  # one battle each
        last = attack.spell_spot(edges, (600, 450), "random", rng, last)
        spots.append(last)
    assert all(_out(p) <= attack.SPOT_REACH + 0.01 for p in spots)  # never out at the walls
    # Not the same place twice running: each battle's spot is well away from the last one's.
    assert all(math.dist(a, b) >= attack.SPOT_MOVE * 220 * attack.SPOT_REACH for a, b in zip(spots, spots[1:]))
    # And over the battles, all round the middle (not bunched to one side).
    assert {_quadrant(p) for p in spots} == {0, 1, 2, 3}


def _quadrant(p, cx=600, cy=450):
    return (p[0] >= cx) + 2 * (p[1] >= cy)


def test_star_battles_spells_follow_the_push_but_not_to_one_fixed_spot():
    edges = _ring()
    cfg = Config()
    rng, last, spots = random.Random(5), None, set()
    for _ in range(20):
        last = attack.spell_aim(edges, (600, 450), ["nw"], cfg.attack, rng, last)
        spots.add(last)
    push = attack.plan.push_spot(edges, (600, 450), ["nw"], cfg.attack.star_spell_depth)
    assert len(spots) > 10  # "random": a new spot each battle...
    assert all(math.dist(p, push) <= 220 * attack.SPOT_REACH for p in spots)  # ...around the push
    cfg.attack.spell_spot = "middle"
    assert attack.spell_aim(edges, (600, 450), ["nw"], cfg.attack, rng, None) == push  # "middle": the push's own


def test_spread_spells_go_all_round_the_centre_at_the_reach():
    edges = _ring()
    points = attack.spell_points(edges, (600, 450), 0.45, random.Random(2))
    five = [next(points) for _ in range(5)]
    # Five spells: every quarter of the base gets one (not five in a row along one edge).
    assert {_quadrant(p) for p in five} == {0, 1, 2, 3}
    angles = sorted(math.atan2((y - 450) / 220, (x - 600) / 300) for x, y in five)
    gaps = [b - a for a, b in zip(angles, angles[1:])] + [angles[0] + math.tau - angles[-1]]
    assert max(gaps) < math.pi * 0.75  # evenly round, no side left out
    many = [next(points) for _ in range(40)]
    assert all(0.45 * 0.7 <= _out(p) <= 0.45 * 1.3 for p in five + many)  # at the reach, with a little jitter
    assert len(set(many)) >= len(many) - 2  # (hardly ever the same pixel twice)


def test_the_centre_is_the_middle_of_the_ring_however_many_points_a_side_has():
    edges = _ring()
    edges["nw"] = edges["nw"] * 5  # a side found with many more points than the rest
    edges["se"] = edges["se"][:2]
    x, y = attack.base_center(edges)
    assert abs(x - 600) <= 15 and abs(y - 450) <= 15


class _Taps:
    """A game that records the spell taps (the card's never spent: the count decides)."""

    def __init__(self):
        self.taps, self.rng = [], random.Random(1)
        self.screen = None

    def tap(self, x, y):
        self.taps.append(("card", (x, y)))

    def tap_many(self, points, jitter=0, pause=0.0):
        self.taps.append(("spot", list(points)))

    def refresh(self):
        return None

    def wait(self, *a, **k):
        pass

    def note(self, *a, **k):
        pass


def test_earthquakes_go_four_on_a_spot_then_the_rest_on_another(monkeypatch):
    monkeypatch.setattr(attack.armybar, "is_spent", lambda *a: False)
    monkeypatch.setattr(attack, "_wait", lambda *a, **k: None)
    monkeypatch.setattr(attack, "read_count", lambda *a: None)  # (no count read after: nothing tapped again)
    cfg = Config()
    edges, game = _ring(), _Taps()
    card = type("C", (), {"center": (500, 860)})()
    spots = attack.quake_spots((610, 440), edges, (600, 450), game.rng)
    attack.cast_quakes(game, card, spots, 8, cfg)
    drops = [p for kind, p in game.taps if kind == "spot"]
    assert [len(d) for d in drops] == [4, 4]  # 4 on the spells' spot, the other 4 elsewhere
    assert set(drops[0]) == {(610, 440)} and len(set(drops[1])) == 1 and drops[1][0] != (610, 440)
    assert _out(drops[1][0]) <= attack.SPOT_REACH + 0.01  # (still in the middle half)
    cfg.attack.quakes_per_spot = 2
    game.taps.clear()
    attack.cast_quakes(game, card, attack.quake_spots((610, 440), edges, (600, 450), game.rng), 4, cfg)
    assert [len(p) for kind, p in game.taps if kind == "spot"] == [2, 2]


def test_no_spot_gets_more_earthquakes_than_break_its_wall(monkeypatch):
    # 30 Nov: 5 on one spot, where 4 break the wall: the 5th was wasted; it goes on the next wall in.
    monkeypatch.setattr(attack.armybar, "is_spent", lambda *a: False)
    monkeypatch.setattr(attack, "_wait", lambda *a, **k: None)
    monkeypatch.setattr(attack, "read_count", lambda *a: None)  # (no count read after: nothing tapped again)
    game, card = _Taps(), type("C", (), {"center": (500, 860)})()
    for count, groups in ((5, [4, 1]), (6, [4, 2]), (11, [4, 4, 3]), (9, [4, 4, 1]), (3, [3])):
        game.taps.clear()
        attack.cast_quakes(game, card, iter([(1, 1), (2, 2), (3, 3)]), count, Config())
        assert [len(p) for kind, p in game.taps if kind == "spot"] == groups, count


class _Dropping(_Taps):
    """A game whose Earthquake card loses a spell per tap that goes down;
    the first burst on each spot drops ``drop`` of its taps."""

    def __init__(self, count, drop):
        super().__init__()
        self.count, self.drop, self.bursts = count, drop, 0

    def tap_many(self, points, jitter=0, pause=0.0):
        super().tap_many(points, jitter, pause)
        lost = self.drop if len(points) > self.drop and self.bursts % 2 == 0 else 0
        self.bursts += 1
        self.count -= len(points) - lost


def _dropping(monkeypatch, count, drop):
    game = _Dropping(count, drop)
    monkeypatch.setattr(attack.armybar, "is_spent", lambda *a: game.count == 0)
    monkeypatch.setattr(attack, "read_count", lambda *a: game.count or None)
    monkeypatch.setattr(attack, "_wait", lambda *a, **k: None)
    return game


def test_earthquakes_that_didnt_go_down_are_tapped_again_on_their_spot(monkeypatch):
    game = _dropping(monkeypatch, 8, 2)  # 2 of each 4 lost: the issue's "only 2 or 3 of 4"
    card = type("C", (), {"center": (500, 860)})()
    attack.cast_quakes(game, card, iter([(1, 1), (2, 2), (3, 3)]), 8, Config())
    drops = [p for kind, p in game.taps if kind == "spot"]
    assert [(len(d), d[0]) for d in drops] == [(4, (1, 1)), (2, (1, 1)), (4, (2, 2)), (2, (2, 2))]
    assert game.count == 0  # every one went down, 4 on each spot


def test_a_top_up_never_takes_the_next_spots_earthquakes(monkeypatch):
    game = _dropping(monkeypatch, 8, 1)
    game.tap_many = lambda points, jitter=0, pause=0.0: _Taps.tap_many(game, points)  # nothing ever goes down
    card = type("C", (), {"center": (500, 860)})()
    attack.cast_quakes(game, card, iter([(1, 1), (2, 2), (3, 3)]), 8, Config())
    first = [p for kind, p in game.taps if kind == "spot" and p[0] == (1, 1)]
    assert sum(map(len, first)) == 4 + 4 * attack.QUAKE_TOP_UPS  # each top-up at most the spot's 4


def test_earthquakes_that_all_went_down_arent_tapped_again(monkeypatch):
    game = _dropping(monkeypatch, 4, 0)
    attack.cast_quakes(game, type("C", (), {"center": (500, 860)})(), iter([(1, 1)]), 4, Config())
    assert [len(p) for kind, p in game.taps if kind == "spot"] == [4]


def test_earthquakes_on_the_way_in_go_from_the_outer_walls_toward_the_core():
    edges = _ring()
    spots = list(itertools.islice(attack.path_spots(edges, (600, 450), ["ne"]), 4))
    fx = sum(x for x, _ in edges["ne"]) / len(edges["ne"])
    fy = sum(y for _, y in edges["ne"]) / len(edges["ne"])
    assert fx > 600 and fy < 450  # (the ne points: up and right)
    outs = [_out(p) for p in spots]
    assert outs[0] > outs[1] > outs[2] and spots[3] == spots[2]  # outer walls, then deeper; more on the deepest
    assert 0.35 < outs[0] < 0.75 and outs[2] < 0.3  # inside the deploy ring, the last near the core
    assert all(x >= 600 and y <= 450 for x, y in spots)  # all on the ne side's line to the centre


def test_earthquakes_on_the_way_in_never_land_on_the_troops_deploy_points():
    """A deploy line far out on the grass: the first spot, 30% of the way in, was within an
    Earthquake's reach of the points the troops went down on. It goes further in instead."""
    import math

    ne = [(660 + i * 10, 260 + i * 8) for i in range(9)]  # middle (700, 292)
    edges = {"ne": ne, "sw": [(500, 500)]}
    centre = (640, 380)
    spots = list(itertools.islice(attack.path_spots(edges, centre, ["ne"]), 3))
    assert all(min(math.dist(s, p) for p in ne) >= attack.QUAKE_CLEAR for s in spots)
    assert math.dist(spots[0], centre) < math.dist((700, 292), centre)  # still on the way in, toward the core


def test_the_army_goes_in_behind_the_earthquakes_from_one_stretch():
    edges = _ring(n=80)
    origins = {s: "red line" for s in edges}
    edges["sw"] = edges["sw"][:5]  # a short side: the widest wins
    sides, troops = attack.quake_front(edges, edges, (600, 450), ["nw", "ne", "sw", "se"], None, origins,
                                       random.Random(3), 860)
    assert len(sides) == 1 and sides[0] != "sw"
    side = sides[0]
    assert 0 < len(troops[side]) < len(edges[side])  # only the stretch facing the quakes' line
    mid = (sum(x for x, _ in edges[side]) / len(edges[side]), sum(y for _, y in edges[side]) / len(edges[side]))
    assert all(math.dist(p, mid) < 200 for p in troops[side])
    pushed, _ = attack.quake_front(edges, edges, (600, 450), ["nw", "ne", "sw", "se"], ["sw", "se"], origins,
                                   random.Random(3), 860)
    assert pushed == ["sw", "se"]  # fought for stars: the push's sides
    fixed = {s: "fixed line" for s in edges}  # nothing found on the base itself: the side with the most points
    assert attack.quake_front(edges, edges, None, ["sw", "se"], None, fixed, None, 860)[0] == ["se"]


def test_the_earthquake_count_round_trips_and_old_spell_choices_become_auto(tmp_path):
    from farmbot.config import save_config

    assert Config().attack.quakes_per_spot == 4
    cfg = Config()
    cfg.attack.spells, cfg.attack.quakes_per_spot = "bat", 3
    save_config(cfg, tmp_path / "f.toml")
    back = load_config(tmp_path / "f.toml")
    assert back.attack.spells == "bat" and back.attack.quakes_per_spot == 3
    for old in ("earthquake", "all"):  # "Bats + quakes" and "All spells" are gone from the window
        cfg.attack.spells = old
        save_config(cfg, tmp_path / "old.toml")
        assert load_config(tmp_path / "old.toml").attack.spells == "auto"
    (tmp_path / "bad.toml").write_text("[attack]\nquakes_per_spot = 0\n")
    try:
        load_config(tmp_path / "bad.toml")
    except ValueError as exc:
        assert "quakes_per_spot" in str(exc)
    else:
        raise AssertionError("0 Earthquakes a spot was let through")
    assert Config().attack.quake_aim == "path"
    cfg.attack.quake_aim = "spots"
    save_config(cfg, tmp_path / "f.toml")
    assert load_config(tmp_path / "f.toml").attack.quake_aim == "spots"
    (tmp_path / "bad.toml").write_text('[attack]\nquake_aim = "walls"\n')
    try:
        load_config(tmp_path / "bad.toml")
    except ValueError as exc:
        assert "quake_aim" in str(exc)
    else:
        raise AssertionError("an unknown quake_aim was let through")
    assert Config().attack.funnel == "off"
    cfg.attack.funnel = "heroes"
    save_config(cfg, tmp_path / "f.toml")
    assert load_config(tmp_path / "f.toml").attack.funnel == "heroes"
    (tmp_path / "bad.toml").write_text('[attack]\nfunnel = "walls"\n')
    try:
        load_config(tmp_path / "bad.toml")
    except ValueError as exc:
        assert "funnel" in str(exc)
    else:
        raise AssertionError("an unknown funnel was let through")


def _quake():
    return cv2.imread(str(REPO_TEMPLATES / "cards" / "earthquake_spell.png"))


def test_the_earthquake_card_is_told_from_the_bat_spells_and_the_rest():
    screen = fixture("scout_bar_quake.webp")  # Ava's bar: 7 Bat Spells, 4 Earthquakes, a castle spell
    bar = Config().bar
    bar.band, bar.card_width, bar.edge_contrast = [0, -130, 0, 110], 90, 15  # (MuMu's, as set for Ava)
    cards = armybar.find_cards(screen, bar)
    quakes = [c for c in cards if armybar.card_is(screen, c, _quake())]
    bats = [c for c in cards if armybar.card_is(screen, c, _bat())]
    assert len(quakes) == 1 and len(bats) == 1 and quakes[0] is not bats[0] and quakes[0].kind == "spell"
    cfg = load_config(PROFILE)
    for name in ("bar_scroll_2.webp", "battle_live.webp", "scout_bar.webp"):  # no Earthquakes in these
        other = fixture(name)
        assert not any(armybar.card_is(other, c, _quake()) for c in armybar.find_cards(other, cfg.bar)), name
