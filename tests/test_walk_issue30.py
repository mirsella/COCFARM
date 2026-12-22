"""Issue #30: the Royal Champion's walk. Invisibility Spells go ahead of her
and again before she walks out of one's circle; never on an old sighting
(nor twice where one missed her); her ability for the Rocket Spear by its
level."""

import math

import numpy as np
import pytest

from farmbot import townhall
from farmbot.config import Config
from farmbot.tasks import attack, walk


@pytest.fixture(autouse=True)
def _results_elsewhere(monkeypatch, tmp_path):
    monkeypatch.setattr(attack, "RESULT_SCREENS", tmp_path / "results")


class _Game:
    """A game whose clock moves with its waits, recording taps (with when)."""

    def __init__(self):
        self.now, self.taps = 0.0, []

    def clock(self):
        return self.now

    def wait(self, s, **k):
        self.now += s

    def refresh(self):
        return None

    def tap(self, x, y, jitter=0):
        self.taps.append(((x, y), self.now))


HERO = type("C", (), {"center": (300, 850)})()
SPELL = type("C", (), {"center": (700, 850)})()


def _casts(game):
    """(spot, when) of each Invisibility Spell cast."""
    return [(game.taps[i + 1][0], t) for i, (p, t) in enumerate(game.taps) if p == SPELL.center]


def _run(monkeypatch, where, health=0.6, spells=4, walk_time=8.0, **kw):
    """Her walk with her health steady and ``where(now)`` where she's seen (None: not)."""
    game, cfg = _Game(), Config()
    cfg.attack.walk_time = walk_time
    monkeypatch.setattr(walk.armybar, "hero_health", lambda screen, card: health(game.now) if callable(health) else health)
    monkeypatch.setattr(attack, "pick_reward", lambda game: False)
    monkeypatch.setattr(walk, "find", lambda *a: where(game.now))
    done = walk.Walk(HERO, "nw", kw.pop("start", (100, 300)), 0.0, invisibility=[SPELL], **kw)
    if done.seen is None:
        done.seen = done.start
    walk._watch(game, cfg, done, {id(SPELL): spells}, "Royal Champion")
    return game, done


# -- 2: never on an old spot ----------------------------------------------------
def test_never_found_no_spell_goes_on_where_she_went_down(monkeypatch):
    # Issue #30: two spells on her deploy point (457,179); she was at (572,231), 130 px on.
    game, _ = _run(monkeypatch, lambda now: None if now < 2.0 else (572, 231), start=(457, 179))
    casts = _casts(game)
    assert casts and all(spot != (457, 179) for spot, _ in casts)
    assert casts[0][1] >= 2.0 and math.dist(casts[0][0], (572, 231)) <= 5  # once she's seen: on her


def test_seen_long_ago_no_spell_goes_there(monkeypatch):
    # Issue #30: two spells on (493,181), seen a while back; she was at (777,368), 340 px on.
    game, _ = _run(monkeypatch, lambda now: None if now < 4.0 else (777, 368),
                   seen=(493, 181), found=True, seen_at=-3.0)
    casts = _casts(game)
    assert casts and all(math.dist(spot, (493, 181)) > 100 for spot, _ in casts)
    assert casts[0][1] >= 4.0 and math.dist(casts[0][0], (777, 368)) <= 5


def test_seen_a_moment_ago_her_heading_says_where_she_is(monkeypatch):
    # 20 px a second rightwards, last seen 1.5 s ago at (200, 300): she's about 30 px on by now.
    done = walk.Walk(None, "nw", (100, 300), 0.0, seen=(200, 300), found=True, seen_at=0.0,
                     track=[(-1.0, (180, 300)), (0.0, (200, 300))])
    assert walk._now_at(done, 1.5) == (230, 300)
    x, y = walk._ahead(done, 1.5, None)
    assert y == 300 and 230 < x <= 230 + walk.LEAD_MOST * walk.SPELL_RADIUS[0]
    assert walk._ahead(done, 1.0 + walk.PREDICT_FOR, None) is None  # too old to go by
    done.track = [(0.0, (200, 300))]  # one sighting: no heading
    assert walk._ahead(done, 1.5, None) is None
    assert walk._ahead(done, 0.5, None) == (200, 300)  # (just seen: on her)


@pytest.mark.parametrize("v", [(20.0, 0.0), (0.0, 20.0), (14.0, 14.0), (-20.0, 5.0)])
def test_by_her_heading_the_circle_still_holds_where_she_was_last_seen(v):
    # Had she stopped (at a building) just after she was seen, a spell by her heading still covers her.
    track = [(-1.0, (300 - round(v[0]), 300 - round(v[1]))), (0.0, (300, 300))]
    done = walk.Walk(None, "nw", (100, 300), 0.0, seen=(300, 300), found=True, seen_at=0.0, track=track)
    age = 0.0
    while age <= walk.PREDICT_FOR:
        there = walk._ahead(done, age, None)
        assert there is not None and not walk._outside((300, 300), there, None)
        age += 0.1


def test_with_the_fox_on_her_no_spell_on_an_old_spot_unless_she_stood(monkeypatch):
    # In the fox's turn, a spell goes early on where she was seen only if she stood there (a slow
    # walk is no stand), and never where one missed her.
    done = walk.Walk(None, "nw", (100, 300), 0.0, seen=(300, 300), found=True, seen_at=0.0, still=True,
                     track=[(-1.0, (310, 300)), (0.0, (300, 300))])  # (10 px a second: walking)
    assert not walk._standing(done)
    done.track = [(-1.0, (302, 301)), (0.0, (300, 300))]
    assert walk._standing(done)


def test_standing_with_her_sightings_jittering_no_extra_spells(monkeypatch):
    jitter = [(0, 0), (3, -2), (-3, 2), (2, 3), (-4, -1), (1, -3)]
    game, _ = _run(monkeypatch, lambda now: (400 + jitter[round(now * 10) % 6][0], 300 + jitter[round(now * 10) % 6][1]),
                   spells=6, walk_time=12.0, seen=(400, 300), found=True)
    casts = _casts(game)
    assert len(casts) == 3  # one as each wears off (0, 4, 8), none for a "walk" out of its circle
    assert all(math.dist(spot, (400, 300)) <= 15 for spot, _ in casts)


def test_unseen_under_her_spell_the_next_waits_to_see_her_then_goes_on_her(monkeypatch):
    # Under a spell her bar can go unseen for seconds (18 Nov: 5-9 s). Walking on unseen, past what
    # her heading can say, the next waits till she's seen as it wears off: then on her, not on the old spot.
    def at(now):
        return round(300 + 20 * now), 300

    def where(now):
        last = max((t for _, t in _casts(game)), default=-10.0)
        return None if last + 1.0 <= now < last + walk.INVISIBLE_FOR + 0.2 else at(now)

    game = None
    real = _Game.__init__

    def init(self):
        nonlocal game
        real(self)
        game = self

    monkeypatch.setattr(_Game, "__init__", init)
    game, _ = _run(monkeypatch, where, spells=6, walk_time=12.0, seen=(300, 300), found=True)
    casts = _casts(game)
    assert len(casts) >= 2
    for (spot, t), (_, before) in zip(casts[1:], casts):
        assert t >= before + walk.INVISIBLE_FOR + 0.2  # once she's seen again...
        assert abs(spot[0] - at(t)[0]) <= walk.LEAD_MOST * walk.SPELL_RADIUS[0] + 5  # ...on her (or ahead)


def test_after_a_miss_no_spell_goes_on_a_guess_again(monkeypatch):
    # Seen walking, then not: a spell by her heading; her health drops on (it missed): none on a
    # guess again, only once she's seen.
    def where(now):
        return (round(200 + 20 * now), 300) if now < 1.0 or now >= 6.0 else None

    def health(now):
        return 0.9 if now < 1.5 else max(0.3, 0.8 - 0.1 * (now - 1.5))

    game, done = _run(monkeypatch, where, health=health, walk_time=7.0, seen=(200, 300), found=True)
    casts = _casts(game)
    assert done.missed_on  # (the first missed her)
    assert len(casts) == 2 and casts[1][1] >= 6.0  # the next only once she's seen again...
    assert math.dist(casts[1][0], (200 + 20 * 6.0, 300)) <= walk.LEAD_MOST * walk.SPELL_RADIUS[0] + 5  # ...on her


def test_no_guess_inside_the_circle_of_a_spell_that_missed():
    done = walk.Walk(None, "nw", (100, 300), 0.0, seen=(200, 300), found=True, seen_at=0.0,
                     track=[(-1.0, (195, 300)), (0.0, (200, 300))])
    assert walk._ahead(done, 1.2, None) is not None
    done.missed_on = [(206, 300)]
    assert walk._ahead(done, 1.2, None) is None  # (a guess, where one missed her)
    assert walk._ahead(done, 0.5, None) is not None  # (just seen there: she's there)


# -- 1: ahead of her, and again before she walks out ----------------------------
def test_leaves_is_when_she_walks_out_of_the_circle():
    rx = walk.SPELL_RADIUS[0]
    assert walk._leaves((0, 0), (20.0, 0.0), (0, 0), None) == pytest.approx(rx / 20)
    assert walk._leaves((rx // 2, 0), (20.0, 0.0), (0, 0), None) == pytest.approx(rx / 40, abs=0.05)
    assert walk._leaves((rx + 5, 0), (20.0, 0.0), (0, 0), None) == 0.0  # out already
    assert walk._leaves((0, 0), None, (0, 0), None) is None  # standing
    assert walk._leaves((0, 0), (0.0, 0.0), (0, 0), None) is None


@pytest.mark.parametrize("speed, dx, dy", [(20.0, 1, 0), (18.0, 0.8, 0.6), (15.0, 0, 1)])
def test_walking_on_she_stays_inside_a_spell_s_circle_till_the_spells_run_out(monkeypatch, speed, dx, dy):
    # Issue #30: she walked out of a spell's circle and was hit while the bot thought her hidden; it
    # cast again only once it saw her out. Walking straight on (seen, pale, all along), every moment
    # from the first spell's taking hold she's inside a circle that's holding.
    def at(now):
        return round(300 + speed * dx * now), round(300 + speed * dy * now)

    game, done = _run(monkeypatch, at, spells=10, walk_time=16.0, seen=(300, 300), found=True)
    casts = _casts(game)
    assert len(casts) >= 3
    rx, ry = walk.SPELL_RADIUS
    t = casts[0][1] + walk.SPELL_LAND
    out = 0.0
    while t < min(14.0, casts[-1][1] + walk.SPELL_LAND):
        p = at(t)
        held = [s for s, c in casts if c + walk.SPELL_LAND <= t < c + walk.SPELL_LAND + walk.INVISIBLE_FOR]
        if not any(((p[0] - s[0]) / rx) ** 2 + ((p[1] - s[1]) / ry) ** 2 <= 1.0 for s in held):
            out += 0.05
        t += 0.05
    assert out <= 0.3  # (a look or so at most)


def test_standing_she_gets_her_spells_as_they_wear_off(monkeypatch):
    game, _ = _run(monkeypatch, lambda now: (400, 300), spells=4, walk_time=10.0, seen=(400, 300), found=True)
    casts = _casts(game)
    assert len(casts) == 3 and all(spot == (400, 300) for spot, _ in casts)  # on her, no recasts
    assert all(b - a >= walk.INVISIBLE_FOR for (_, a), (_, b) in zip(casts, casts[1:]))


# -- 3: her ability for the Rocket Spear, by its level ---------------------------
def test_the_spear_s_level_comes_from_the_kept_export():
    assert walk.spear_level(None) is None
    assert walk.spear_level(townhall.Village(town_hall=15, levels={90000013: 14})) == 14
    assert walk.spear_level(townhall.Village(town_hall=15, levels={90000040: 9})) is None  # (Electro Boots only)
    assert walk.spear_early(None) and walk.spear_early(walk.SPEAR_EARLY_LEVEL)
    assert not walk.spear_early(walk.SPEAR_EARLY_LEVEL - 1)


@pytest.mark.parametrize("level, early", [(None, True), (27, True), (walk.SPEAR_EARLY_LEVEL, True),
                                          (walk.SPEAR_EARLY_LEVEL - 1, False), (1, False)])
def test_her_ability_for_the_rocket_spear_goes_at_once_only_from_its_level(monkeypatch, level, early):
    game, cfg = _Game(), Config()
    cfg.attack.walk_time, cfg.attack.hero_walk = 6.0, "champion"
    hero = type("C", (), {"center": (300, 850), "top": 790})()
    monkeypatch.setattr(walk, "_pictures", lambda game, name: ["spear"] if name == walk.T.ROCKET_SPEAR else [])
    monkeypatch.setattr(walk.armybar, "hero_bar", lambda screen, card: None)
    monkeypatch.setattr(walk.armybar, "shows_equipment", lambda screen, card, picture: True)
    monkeypatch.setattr(walk.armybar, "hero_health", lambda screen, card: 1.0 if game.now < 3.0 else 0.9)
    monkeypatch.setattr(attack, "pick_reward", lambda game: False)
    monkeypatch.setattr(walk, "find", lambda *a: (400, 300))
    monkeypatch.setattr(walk, "_down", lambda *a: False)
    game.refresh = lambda: np.zeros((920, 1177, 3), np.uint8)
    done = walk.Walk(hero, "nw", (100, 300), 0.0, seen=(400, 300), found=True, spear_level=level)
    walk._watch(game, cfg, done, {}, "Royal Champion")
    ability = [t for p, t in game.taps if p == hero.center]
    assert (ability and ability[0] < 0.5) if early else not ability  # (lower: kept for when she's low)


def test_the_walk_takes_the_spear_s_level(monkeypatch):
    seen = {}
    monkeypatch.setattr(walk, "walker", lambda game, cfg, singles: HERO)
    monkeypatch.setattr(walk, "_like", lambda game, cards, name: [])
    monkeypatch.setattr(walk, "_watch", lambda game, cfg, done, left, name: seen.setdefault("level", done.spear_level))
    monkeypatch.setattr(attack, "place_singles", lambda game, cards, *a, **k: cards)
    game, cfg = _Game(), Config()
    cfg.attack.hero_walk = "champion"
    walk.walk(game, cfg, [HERO], [], [], {}, {"nw": [(100, 300), (120, 310)]}, ["nw"], spear=12)
    assert seen["level"] == 12
