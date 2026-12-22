"""Clan Capital raids: every capital card told apart in the troop bar, each
army played its own way, and Jump, Frost and Rage cast at their times."""

from __future__ import annotations

import glob
import math
import os

import cv2
import numpy as np
import pytest

from farmbot.game import T
from farmbot.tasks import capital
from farmbot.tasks.capital import Army

CARDS = os.path.join(os.path.dirname(capital.__file__), "..", "..", "templates", "capital", "cards")


def cards() -> dict[str, np.ndarray]:
    return {os.path.basename(p)[:-4]: cv2.imread(p) for p in glob.glob(os.path.join(CARDS, "*.png"))}


def bar_with(card: np.ndarray, scale: float = 0.7, x: int = 300) -> np.ndarray:
    """A screen whose troop bar shows ``card`` around x, at the bar's size,
    under a lit header."""
    screen = np.full((920, 1177, 3), 60, np.uint8)
    small = cv2.resize(card, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    h, w = small.shape[:2]
    top, left = capital.BAR_Y - h // 2, x - w // 2
    screen[top:top + h, left:left + w] = small
    screen[capital.BAR_Y - 52:capital.BAR_Y - 38, x - 44:x + 44] = 230  # the card's header
    return screen


@pytest.mark.parametrize("name", sorted(os.path.basename(p)[:-4] for p in glob.glob(os.path.join(CARDS, "*.png"))))
def test_every_card_is_read_as_itself(name):
    known = cards()
    for scale in (0.65, 0.75):
        assert capital.bar_card(bar_with(known[name], scale), 300, known) == name


@pytest.mark.parametrize("card, alike", [("rage", "skeleton"), ("skeleton", "rage"),
                                         ("jump", "lightning"), ("lightning", "jump"),
                                         ("frost", "heal"), ("heal", "frost")])
def test_a_spell_without_a_picture_is_not_read_as_its_look_alike(card, alike):
    """Rage and Graveyard, Jump and Lightning are the same bottle in
    another colour: with no picture of one, it stays unknown."""
    known = cards()
    shown = known.pop(card)
    assert capital.bar_card(bar_with(shown), 300, known) == ""


def test_the_new_spells_count_as_spells():
    for spell in ("rage", "jump", "frost", "skeleton", "heal", "lightning"):
        assert spell in capital.SPELLS


@pytest.mark.parametrize("troops, style", [
    (["super_miner", "battle_ram"], "miners"),
    (["mountain_golem", "super_wizard", "sneaky_archers"], "golem"),
    (["hog_raiders", "skeleton_barrels"], "hogs"),
    (["super_dragon", "skeleton_barrels", "minion_horde"], "air"),
    (["flying_fortress"], "fortress"),
    (["super_barbarian", "flying_fortress"], "fortress"),  # as raided before
    (["super_barbarian", "battle_ram", "sneaky_archers"], "ground"),
    (["super_barbarian"], "ground"),
    (["unit0"], "ground"),
    ([], "ground"),
])
def test_army_style(troops, style):
    assert Army([(t, 1) for t in troops]).style == style


def test_ground_waves_send_tanks_first_and_hold_the_minions_back():
    army = Army([("super_barbarian", 8), ("battle_ram", 3), ("minion_horde", 2), ("super_giant", 1)])
    assert army.waves() == [["battle_ram", "super_giant"], ["super_barbarian"], ["minion_horde"]]


def test_air_waves_send_the_barrels_over_first():
    army = Army([("super_dragon", 4), ("skeleton_barrels", 5), ("minion_horde", 1)])
    assert army.waves() == [["skeleton_barrels"], ["super_dragon"], ["minion_horde"]]


def test_an_army_of_tanks_only_goes_down_at_once():
    assert Army([("battle_ram", 5)]).waves() == [[], ["battle_ram"], []]


@pytest.mark.parametrize("troops", [["super_miner", "battle_ram"], ["flying_fortress", "super_barbarian"]])
def test_miners_and_fortresses_still_go_down_in_one_clump(troops):
    army = Army([(t, 1) for t in troops])
    assert army.waves() == [[], troops, []]


def test_spells_are_timed_jump_then_frost_then_rage():
    army = Army([("super_barbarian", 8)], [("rage", 1), ("frost", 2), ("jump", 1), ("heal", 1)])
    assert [name for _, name in capital.plan_spells(army)] == ["jump", "frost", "rage"]
    assert capital.plan_spells(Army([("super_miner", 8)], [("heal", 2)])) == []


def test_jump_goes_on_the_way_in():
    assert capital.jump_spot((100, 500), (600, 300)) == (275, 430)
    assert capital.jump_spot((100, 500), None) is None


def test_rage_with_no_fight_seen_goes_a_little_way_in():
    screen = np.zeros((920, 1177, 3), np.uint8)  # no health bars
    assert capital.rage_spot(screen, (100, 500), (600, 300)) == (200, 460)
    assert capital.rage_spot(screen, (100, 500), None) == (100, 500)


def test_rage_goes_on_the_fight():
    screen = np.zeros((920, 1177, 3), np.uint8)
    purple = cv2.cvtColor(np.uint8([[[150, 220, 230]]]), cv2.COLOR_HSV2BGR)[0, 0]
    for x in (300, 330):
        screen[400:403, x - 15:x + 15] = purple  # two buildings' bars, being hit
    spot = capital.rage_spot(screen, (250, 450), (600, 300))
    assert abs(spot[0] - 315) <= 2 and abs(spot[1] - 426) <= 2


class _Game:
    """Just enough of a game for ``battle``: a clock that waits pass."""

    def __init__(self):
        self.now = 0.0
        self.vision = None

    def wait(self, s):
        self.now += s

    def clock(self):
        return self.now

    def refresh(self):
        return np.zeros((920, 1177, 3), np.uint8)

    def find(self, name):
        return None

    def has(self, name):
        return False


def test_super_wizards_follow_their_golem_well_behind(monkeypatch):
    from farmbot.config import CapitalConfig

    army = Army([("mountain_golem", 1), ("super_wizard", 5)], [("frost", 1)], [88, 188, 288])
    game, done = _Game(), []
    monkeypatch.setattr(capital, "read_army", lambda s, c, font=None: army)
    monkeypatch.setattr(capital, "drop_points", lambda s, n=4: [(100, 500)])
    monkeypatch.setattr(capital, "_drop_spread",
                        lambda g, x, spots, n, name, fallback, have=0: done.append((round(g.clock(), 1), name)) or n)
    monkeypatch.setattr(capital, "deploy_area", lambda s: (None, (600, 300)))
    monkeypatch.setattr(capital, "slot_ready", lambda s, x: True)
    monkeypatch.setattr(capital, "_drop", lambda g, x, spot, n: 1)
    monkeypatch.setattr(capital, "_heal", lambda *a, **k: None)
    monkeypatch.setattr(capital, "frost_spot", lambda s, drop: (300, 400))
    capital.battle(game, CapitalConfig())
    assert [n for _, n in done[:2]] == ["mountain_golem", "super_wizard"]
    assert done[1][0] - done[0][0] == pytest.approx(capital.GOLEM_LEAD)  # (live: 2 s was too little)


def test_battle_plays_a_ground_army_in_waves_and_times_its_spells(monkeypatch):
    from farmbot.config import CapitalConfig

    army = Army([("super_barbarian", 8), ("battle_ram", 3), ("minion_horde", 2)],
                [("jump", 1), ("rage", 1), ("frost", 1)], [88, 188, 288, 399, 499, 599])
    game, done = _Game(), []
    monkeypatch.setattr(capital, "read_army", lambda s, c, font=None: army)
    monkeypatch.setattr(capital, "drop_points", lambda s, n=4: [(100, 500)])
    monkeypatch.setattr(capital, "_drop_spread",
                        lambda g, x, spots, n, name, fallback, have=0: done.append((round(g.clock(), 1), name)) or n)
    monkeypatch.setattr(capital, "deploy_area", lambda s: (None, (600, 300)))
    monkeypatch.setattr(capital, "slot_ready", lambda s, x: True)
    monkeypatch.setattr(capital, "_drop_somewhere",
                        lambda g, x, points, n, name: done.append((round(g.clock(), 1), name)) or n)
    monkeypatch.setattr(capital, "_drop", lambda g, x, spot, n: done.append((round(g.clock(), 1), x)) or 1)
    monkeypatch.setattr(capital, "_heal", lambda *a, **k: None)
    monkeypatch.setattr(capital, "frost_spot", lambda s, drop: (300, 400))
    capital.battle(game, CapitalConfig())
    names = [name for _, name in done]
    assert names[:2] == ["battle_ram", "super_barbarian"]  # the rams lead
    assert done[1][0] - done[0][0] == pytest.approx(capital.TANK_LEAD)
    # Jump (x 399), Frost (599), Rage (499), then the minions held back.
    assert names[2:] == [399, 599, 499, "minion_horde"]  # one Frost: the army has one
    dropped = done[1][0]
    assert done[2][0] - dropped == pytest.approx(capital.JUMP_AFTER, abs=0.2)
    assert done[-1][0] - dropped == pytest.approx(capital.HELD_BACK_AFTER, abs=0.2)


def test_frost_again_while_the_army_has_more(monkeypatch):
    army = Army([("super_barbarian", 8)], [("frost", 3)], [88, 199])
    game, done = _Game(), []
    monkeypatch.setattr(capital, "slot_ready", lambda s, x: True)
    monkeypatch.setattr(capital, "frost_spot", lambda s, drop: (300, 400))
    monkeypatch.setattr(capital, "_drop", lambda g, x, spot, n: done.append(round(g.clock(), 1)) or 1)
    capital._timed(game, army, [], (100, 500), (600, 300), 0.0)
    assert done == [capital.FROST_AFTER, capital.FROST_AFTER + capital.FROST_GAP,
                    capital.FROST_AFTER + 2 * capital.FROST_GAP]


def test_each_jump_goes_over_the_next_wall(monkeypatch):
    """Live 2026-12-19: of two Jumps only the first was cast."""
    army = Army([("super_barbarian", 8)], [("jump", 2)], [88, 199])
    game, done = _Game(), []
    monkeypatch.setattr(capital, "slot_ready", lambda s, x: True)
    monkeypatch.setattr(capital, "_drop", lambda g, x, spot, n: done.append((round(g.clock(), 1), spot)) or 1)
    capital._timed(game, army, [], (100, 500), (600, 300), 0.0)
    assert done == [(capital.JUMP_AFTER, (275, 430)), (capital.JUMP_AFTER + capital.JUMP_NEXT[0], (400, 380))]


@pytest.mark.parametrize("name", ["frost", "raid_cart", "rocket_balloons", "skeleton", "super_barbarian"])
def test_a_pale_card_with_units_left_is_ready(name):
    """Live 2026-12-19: the Frost card, x1 and lit, was taken for empty,
    and no Frost was cast."""
    card = cards()[name]
    assert capital.slot_ready(bar_with(card, 1.0), 300)
    grey = cv2.cvtColor(cv2.cvtColor(card, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
    assert not capital.slot_ready(bar_with(grey, 1.0), 300)


SPOTS = [(100, 500), (180, 520), (400, 500), (150, 560), (260, 500)]


def test_a_wave_is_spread_over_spots_near_the_best():
    assert capital.spread_spots(SPOTS) == [(100, 500), (400, 500), (260, 500)]
    assert capital.spread_spots([]) == []


def test_the_reserve_goes_in_on_another_side():
    assert capital.second_side(SPOTS + [(800, 500)]) == (800, 500)  # the best of those far enough off
    assert capital.second_side(SPOTS[:2] + [(300, 560)]) == (180, 520)  # none far: the farthest
    assert capital.second_side(SPOTS[:1]) is None


def test_shares_split_a_card_over_the_spots():
    assert capital.shares(20, 3) == [7, 7, 6]
    assert capital.shares(2, 3) == [1, 1]


def test_a_spot_that_takes_none_passes_its_share_on(monkeypatch):
    got = []

    def drop(g, x, spot, n, have=0):
        got.append((spot, n))
        return 0 if spot == (180, 520) else n
    monkeypatch.setattr(capital, "_drop", drop)
    monkeypatch.setattr(capital, "slot_ready", lambda s, x: True)
    assert capital._drop_spread(_Game(), 88, SPOTS[:3], 9, "super_barbarian", []) == 9
    assert got == [((100, 500), 3), ((180, 520), 3), ((400, 500), 6)]


def test_spots_close_together_are_one_clump_and_skipped():
    """Live 2026-12-19: three spots within 130 px of each other, and the
    army went down as one clump."""
    spots = capital.spread_spots([(741, 188), (731, 295), (671, 315), (600, 420), (480, 560)])
    assert spots[0] == (741, 188) and len(spots) == 3
    assert min(math.dist(a, b) for a in spots for b in spots if a != b) >= capital.SPREAD_GAP


@pytest.mark.parametrize("troops, reserve", [
    ([("battle_ram", 6), ("super_barbarian", 20), ("sneaky_archers", 6)], ("super_barbarian", 7)),
    ([("super_barbarian", 4), ("sneaky_archers", 3)], None),  # too few to split
    ([("super_barbarian", 2), ("flying_fortress", 2)], None),  # one clump, as before
    ([("super_miner", 10)], None),
])
def test_what_is_kept_in_reserve(troops, reserve):
    assert Army(troops, [], []).reserve() == reserve


@pytest.mark.parametrize("bars, at", [([], capital.STALL_FROM + capital.STALL_FOR), ([(300, 300)], capital.RESERVE_BY)])
def test_the_reserve_goes_in_when_the_attack_stalls(monkeypatch, bars, at):
    army = Army([("super_barbarian", 20)], [], [88])
    game, done = _Game(), []
    monkeypatch.setattr(capital, "enemy_bars", lambda s: bars)
    monkeypatch.setattr(capital, "_drop_somewhere",
                        lambda g, x, points, n, name: done.append((round(g.clock(), 1), points[0], n)) or n)
    capital._timed(game, army, [], (100, 500), (600, 300), 0.0, reserve=("super_barbarian", 7), second=(400, 500))
    assert done == [(at, (400, 500), 7)]

class _BoxGame(_Game):
    """The "Attack anyway?" box, which takes a tap only once it has settled."""

    def __init__(self):
        super().__init__()
        self.box_at, self.taps, self.started = 0.0, [], False

    def has(self, name):
        return True

    def find(self, name):
        if name == T.END_BATTLE and self.started:
            return "end"
        if name == T.CAPITAL_SURE_ATTACK and not self.started:
            return "attack"
        return None

    def tap_match(self, match):
        self.taps.append(round(self.now, 1))
        self.started = self.now - self.box_at >= capital.SETTLE


def test_the_attack_anyway_box_is_tapped_once_it_has_settled():
    game = _BoxGame()
    assert capital._battle_starts(game)
    assert game.taps == [capital.SETTLE]


def _count_bar(x, digits):
    """A made-up troop bar: a blue card label with a white "x" and the
    given digits (the capital font's own glyphs) over the card at x."""
    from pathlib import Path

    folder = Path(__file__).resolve().parents[1] / "templates" / "fonts" / "capital_count"
    screen = np.zeros((920, 1177, 3), np.uint8)
    screen[capital.BAR_Y - 80:capital.BAR_Y - 35, x - 10:x + 60] = (200, 120, 40)  # the label's blue
    top = capital.BAR_Y - 62
    cross = np.eye(12, dtype=bool) | np.fliplr(np.eye(12, dtype=bool))
    cross |= np.roll(cross, 1, axis=1)
    screen[top + 3:top + 15, x:x + 12][cross] = 255
    left = x + 16
    for d in digits:
        glyph = cv2.imread(str(folder / f"{d}_1.png"), cv2.IMREAD_GRAYSCALE)
        h, w = glyph.shape
        screen[top:top + h, left:left + w][glyph > 127] = 255
        left += w + 2
    return screen


@pytest.mark.parametrize("digits", ["6", "20", "2", "15"])
def test_a_card_count_is_read(digits):
    from pathlib import Path
    from farmbot.text import Font

    font = Font.load(Path(__file__).resolve().parents[1] / "templates" / "fonts" / "capital_count")
    assert capital.read_count(_count_bar(200, digits), 200, font) == int(digits)


def test_a_card_count_not_read_for_sure_is_none():
    from pathlib import Path
    from farmbot.text import Font

    font = Font.load(Path(__file__).resolve().parents[1] / "templates" / "fonts" / "capital_count")
    blot = _count_bar(200, "")
    blot[capital.BAR_Y - 62:capital.BAR_Y - 45, 216:236] = 255  # a white block, not a digit
    assert capital.read_count(blot, 200, font) is None
    assert capital.read_count(_count_bar(200, "6"), 200, None) is None


def test_no_reserve_when_the_counts_were_not_read():
    ALL = capital.ALL
    assert Army([("battle_ram", ALL), ("super_barbarian", ALL), ("sneaky_archers", ALL)], [], []).reserve() is None
    assert Army([("battle_ram", ALL), ("super_barbarian", 20), ("sneaky_archers", ALL)], [], []).reserve() == (
        "super_barbarian", 7)


def test_a_card_whose_count_is_unknown_goes_round_the_spots(monkeypatch):
    left, calls = [7], []

    def drop(g, x, spot, n, have=0):
        got = min(n, left[0])
        left[0] -= got
        calls.append((spot, n))
        return got

    monkeypatch.setattr(capital, "_drop", drop)
    monkeypatch.setattr(capital, "slot_ready", lambda s, x: left[0] > 0)
    assert capital._drop_spread(_Game(), 88, SPOTS[:3], capital.ALL, "super_barbarian", []) == 7
    b = capital.SPREAD_BATCH
    assert calls[:3] == [((100, 500), b), ((180, 520), b), ((400, 500), b)]
    assert {spot for spot, _ in calls} == set(SPOTS[:3])


def test_the_second_side_is_far_from_every_spot_the_army_went():
    points = [(100, 500), (250, 500), (370, 500), (500, 500)]
    assert capital.spread_spots(points) == [(100, 500), (250, 500), (370, 500)]
    assert capital.second_side(points) == (500, 500)


def test_an_army_with_no_counts_read_keeps_nothing_back(monkeypatch):
    from farmbot.config import CapitalConfig

    ALL = capital.ALL
    army = Army([("battle_ram", ALL), ("super_barbarian", ALL), ("sneaky_archers", ALL)], [("jump", ALL)],
                [88, 188, 288, 388])
    seen = {}
    monkeypatch.setattr(capital, "read_army", lambda s, c, font=None: army)
    monkeypatch.setattr(capital, "drop_points", lambda s, n=4: list(SPOTS))
    monkeypatch.setattr(capital, "deploy_area", lambda s: (None, (600, 300)))
    monkeypatch.setattr(capital, "_drop_spread", lambda g, x, spots, n, name, fallback, have=0: seen.setdefault(name, n))
    monkeypatch.setattr(capital, "_timed", lambda *a, **k: seen.update(k))
    monkeypatch.setattr(capital, "_heal", lambda *a, **k: None)
    monkeypatch.setattr(capital, "slot_ready", lambda s, x: True)
    capital.battle(_Game(), CapitalConfig())
    assert seen["reserve"] is None
    assert seen["sneaky_archers"] == seen["super_barbarian"] == ALL


def test_purple_scenery_seen_before_the_drop_is_no_fight():
    def bar(screen, x, y):
        screen[y:y + 3, x - 15:x + 15] = (200, 40, 200)  # BGR purple: a health bar's fill

    before = np.zeros((920, 1177, 3), np.uint8)
    bar(before, 300, 300)
    capital.note_scenery(before)
    try:
        during = before.copy()
        bar(during, 500, 400)
        assert capital.enemy_bars(before) == []
        assert [(x, round(y, -1)) for x, y in capital.enemy_bars(during)] == [(500, 400)]
    finally:
        capital.note_scenery(np.zeros((920, 1177, 3), np.uint8))

