"""Troops toward the loot: storages and collectors told by colour, any level."""

import math

import cv2
import numpy as np
import pytest

from farmbot import deployzone, lootspots, redline
from farmbot.config import Config, load_config
from farmbot.tasks import attack
from farmbot.tasks.search import Loot

from conftest import fixture
from test_plan import CountingBattle, near
from test_redline import base_screen, battle_on, diamond_distance


def base_of(screen):
    cfg = Config()
    line = redline.detect(screen, cfg.redline) or deployzone.detect(screen, cfg.zone)
    assert line is not None
    return [p for pts in line.sides.values() for p in pts]


def spots_on(name):
    screen = fixture(name)
    outline = base_of(screen)
    return screen, outline, lootspots.find(screen, outline, Config().zone.exclude)


def inside(outline, point) -> bool:
    hull = cv2.convexHull(np.array(outline, np.int32).reshape(-1, 1, 2))
    return cv2.pointPolygonTest(hull, (float(point[0]), float(point[1])), False) >= 0


def found_near(spots, point, kind=None, reach=15) -> bool:
    return any(math.dist(s.point, point) <= reach and (kind is None or s.kind == kind) for s in spots)


# -- on real bases ----------------------------------------------------------------------
def test_full_elixir_storages_are_found_and_weigh_most():
    # TH14, four full Elixir Storages; a rainbow of scenery beside the base.
    screen, outline, spots = spots_on("loot_elixir_storages.png")
    storages = [(483, 325), (674, 317), (550, 562), (663, 528)]
    assert all(found_near(spots, s, "elixir") for s in storages)
    heaviest = sorted(spots, key=lambda s: -s.weight)[:4]
    assert all(any(math.dist(s.point, t) <= 15 for t in storages) for s in heaviest)
    at, _ = lootspots.heart(spots, screen.shape[1])
    assert min(math.dist(at, s) for s in storages) <= 20
    assert all(inside(outline, s.point) for s in spots)  # nothing on the rainbow


def test_collectors_are_found_on_another_level():
    # TH13: nearly empty storages; pale pink Elixir Collectors round the edge.
    _, _, spots = spots_on("scout_860x672.webp")
    collectors = [(235, 495), (359, 604), (877, 452), (888, 376), (764, 233)]
    assert sum(found_near(spots, c, "elixir") for c in collectors) >= 4
    assert all(s.kind == "elixir" for s in spots)


def test_the_builder_s_hut_and_town_hall_are_not_loot():
    # Their gold is brighter than a Gold Storage's: no gold is looked for by colour.
    _, _, spots = spots_on("battle_ice_scenery.jpg")
    assert not found_near(spots, (476, 198), reach=25)  # the Builder's Hut
    _, _, spots = spots_on("th14_city_scenery.webp")
    assert not found_near(spots, (620, 346), reach=25)  # the Town Hall's roof


def test_storages_round_the_base_are_each_a_heap():
    # TH15 (live): four full Elixir Storages, one at each point of the base.
    screen, _, spots = spots_on("loot_four_storages.png")
    storages = [(542, 255), (387, 437), (807, 437), (642, 576)]
    heaps = lootspots.heaps(spots, screen.shape[1])
    assert len(heaps) == 4
    assert all(any(math.dist(at, s) <= 20 for at, _ in heaps) for s in storages)


def test_pale_specks_are_not_gone_by():
    # Live: its storages showed no pink; three specks were all that was seen, and
    # troops sent after them took nothing. Too little to go by: troops spread.
    screen, _, spots = spots_on("loot_pale_storages.png")
    assert lootspots.heaps(spots, screen.shape[1]) == []


def test_one_heap_when_the_loot_is_together():
    spots = [lootspots.Spot("elixir", (100, 100), 300), lootspots.Spot("elixir", (500, 100), 50)]
    assert [at for at, _ in lootspots.heaps(spots, 860)] == [(100, 100)]  # the small one isn't worth a share
    spots.append(lootspots.Spot("elixir", (500, 400), 200))
    assert [at for at, _ in lootspots.heaps(spots, 860)] == [(100, 100), (500, 400)]


def test_low_town_hall_base():
    # TH3: the Elixir Storage is found.
    _, _, spots = spots_on("th3_scout_rims.webp")
    assert found_near(spots, (656, 375), "elixir", reach=20)


@pytest.mark.parametrize("name", ["battle_ice_scenery.jpg", "loot_elixir_storages.png", "th14_city_scenery.webp"])
def test_scenery_outside_the_base_is_never_a_spot(name):
    _, outline, spots = spots_on(name)
    assert spots and all(inside(outline, s.point) for s in spots)


# -- weighing ----------------------------------------------------------------------------
def test_the_base_s_loot_weighs_taught_buildings_against_elixir():
    spots = [lootspots.Spot("elixir", (100, 100), 300), lootspots.Spot("taught", (600, 100), 200)]
    assert lootspots.heart(spots, 860)[0] == (100, 100)
    assert lootspots.heart(spots, 860, Loot(gold=900_000, elixir=100_000, dark=0))[0] == (600, 100)
    assert lootspots.heart([], 860) is None


def test_stores_close_together_outweigh_one_bigger_store():
    spots = [lootspots.Spot("elixir", (100, 100), 100), lootspots.Spot("elixir", (130, 110), 100),
             lootspots.Spot("elixir", (500, 300), 150)]
    assert lootspots.heart(spots, 860)[0] in [(100, 100), (130, 110)]


def test_lines_and_huge_patches_are_not_stores():
    screen = np.full((672, 860, 3), (60, 150, 60), np.uint8)
    cv2.circle(screen, (300, 300), 10, (230, 60, 230), -1)  # a store
    cv2.line(screen, (100, 500), (400, 560), (230, 60, 230), 6)  # a wall run
    cv2.rectangle(screen, (500, 100), (760, 400), (230, 60, 230), -1)  # scenery
    outline = [(20, 20), (840, 20), (840, 650), (20, 650)]
    spots = lootspots.find(screen, outline)
    assert len(spots) == 1 and math.dist(spots[0].point, (300, 300)) <= 2


def test_the_front_is_the_stretch_nearest_the_loot():
    side = [(x, 0) for x in range(0, 1000, 20)]
    stretch = lootspots.front(side, (500, 200), 860)
    assert (500, 0) in stretch and all(abs(x - 500) <= 80 for x, _ in stretch)
    assert stretch == sorted(stretch)  # in the side's order


# -- in a battle ---------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def _results_elsewhere(monkeypatch, tmp_path):
    monkeypatch.setattr(attack, "RESULT_SCREENS", tmp_path / "results")
    monkeypatch.setattr(attack, "BASE_SCREENS", tmp_path / "bases")
    monkeypatch.setattr(attack, "LOOT_SCREENS", tmp_path / "loot_bases")


STORE = (1060, 250)  # inside the base, by its top-right (ne) side
FAR_STORE = (560, 480)  # by its bottom-left (sw) side


def with_store(screen, stores=(STORE,)):
    for store in stores:
        cv2.circle(screen, store, 14, (230, 60, 230), -1)
    return screen


def fight(make_game, placement, store=True, for_stars=False, stores=(STORE,)):
    battle = CountingBattle([("troop", 8), ("troop", 12)])
    draw = (lambda: with_store(base_screen(), stores)) if store else base_screen
    line = redline.detect(battle_on(draw(), CountingBattle([("troop", 8), ("troop", 12)])), Config().redline)
    game, _ = make_game(lambda d: battle_on(draw(), battle), on_tap=battle.tap)
    cfg = Config()
    cfg.attack.placement = placement
    attack.attack(game, cfg, for_stars=for_stars)
    return [p for _, p in battle.deployed], line


def test_troops_go_in_by_the_loot(make_game):
    drops, line = fight(make_game, "loot")
    assert len(drops) == 20
    assert all(near(p, line.sides["ne"]) for p in drops)
    nearest = min(line.sides["ne"], key=lambda p: math.dist(p, STORE))
    reach = 80 * 2000 / 860 + 10
    assert all(math.dist(p, nearest) <= reach for p in drops)
    assert all(0.97 < diamond_distance(p) < 1.15 for p in drops)  # still on the line


def test_loot_at_both_ends_splits_the_troops(make_game):
    drops, line = fight(make_game, "loot", stores=(STORE, FAR_STORE))
    reach = 80 * 2000 / 860 + 10
    for side, store in (("ne", STORE), ("sw", FAR_STORE)):
        nearest = min(line.sides[side], key=lambda p: math.dist(p, store))
        assert sum(math.dist(p, nearest) <= reach for p in drops) >= 8  # a fair share each
    assert not any(near(p, line.sides["nw"]) or near(p, line.sides["se"]) for p in drops)


def test_spare_sides_also_face_the_loot(make_game):
    # If the game refuses the side picked, the troops brought in still go in by the loot.
    battle = CountingBattle([("troop", 8)])
    game, _ = make_game(lambda d: battle_on(with_store(base_screen()), battle), on_tap=battle.tap)
    cfg = Config()
    cfg.attack.placement = "loot"
    edges, _ = attack.deploy_edges(game, cfg)
    pick = attack.loot_front(game, cfg, edges)
    assert pick.sides == ["ne"] and set(pick.stretches) == {"ne", "nw", "se", "sw"}
    for side in ("nw", "se"):  # the ends of these by the ne side
        stretch = pick.stretches[side]
        assert len(stretch) < len(edges[side])
        nearest = min(edges[side], key=lambda p: math.dist(p, STORE))
        assert nearest in stretch


def test_no_loot_seen_spreads_as_usual(make_game):
    drops, line = fight(make_game, "loot", store=False)
    assert {s for s, pts in line.sides.items() if any(near(p, pts) for p in drops)} == set(line.sides)


def test_spread_ignores_the_loot(make_game):
    drops, line = fight(make_game, "spread")
    assert {s for s, pts in line.sides.items() if any(near(p, pts) for p in drops)} == set(line.sides)


def test_placement_must_be_known(tmp_path):
    path = tmp_path / "farmbot.toml"
    path.write_text('[attack]\nplacement = "everywhere"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="placement"):
        load_config(path)


def test_one_side_on_still_searches_the_whole_base(make_game):
    battle = CountingBattle([("troop", 8)])
    game, _ = make_game(lambda d: battle_on(with_store(base_screen()), battle), on_tap=battle.tap)
    cfg = Config()
    cfg.attack.sides = ["sw"]  # the far side from the store
    cfg.attack.placement = "loot"
    edges, _ = attack.deploy_edges(game, cfg)
    assert len(game.deploy_outline) > len(edges["sw"])
    pick = attack.loot_front(game, cfg, edges)
    assert pick.sides == ["sw"] and math.dist(pick.heaps[0], STORE) <= 3


# -- "By the base": how the loot sits decides how troops go in ------------------------------
SQUARE = {"nw": [(x, 0) for x in range(0, 401, 20)], "se": [(x, 400) for x in range(0, 401, 20)],
          "sw": [(0, y) for y in range(0, 401, 20)], "ne": [(400, y) for y in range(0, 401, 20)]}
MIDDLE = (200, 200)


def test_loot_all_round_spreads():
    how = lootspots.by_layout([(200, 40), (360, 200), (200, 360)], SQUARE, list(SQUARE))
    assert how.spread and "all round" in how.why


def test_loot_in_the_core_goes_in_from_two_sides():
    how = lootspots.by_layout([(200, 160)], SQUARE, list(SQUARE))
    assert not how.spread and how.second in ("sw", "ne") and "core" in how.why  # (the nw side is nearest)


def test_loot_by_the_edge_goes_in_from_its_side():
    how = lootspots.by_layout([(200, 30), (360, 60)], SQUARE, list(SQUARE))
    assert not how.spread and how.second is None and "edge" in how.why
    assert lootspots.by_layout([(200, 160)], SQUARE, ["nw"]).second is None  # (one side only)


def test_depth_is_a_share_of_the_way_out():
    assert lootspots.depth(MIDDLE, MIDDLE, SQUARE["nw"]) == 0
    assert lootspots.depth((200, 0), MIDDLE, SQUARE["nw"]) == 1
    assert lootspots.depth((200, 100), MIDDLE, SQUARE["nw"]) == pytest.approx(0.5)


NW_STORE = (600, 260)  # by its top-left (nw) side
CORE_STORE = (780, 320)  # in the middle, above the building there


def sides_hit(drops, line):
    return {s for s, pts in line.sides.items() if any(near(p, pts) for p in drops)}


def test_by_the_base_spreads_when_the_loot_is_all_round(make_game):
    drops, line = fight(make_game, "layout", stores=(STORE, FAR_STORE, NW_STORE))
    assert sides_hit(drops, line) == set(line.sides)  # (every side, the se too)
    toward, _ = fight(make_game, "loot", stores=(STORE, FAR_STORE, NW_STORE))
    assert "se" not in sides_hit(toward, line)  # (Toward the loot: only the sides by a heap)


def test_by_the_base_closes_in_on_loot_in_the_core(make_game):
    drops, line = fight(make_game, "layout", stores=(CORE_STORE,))
    hit = sides_hit(drops, line)
    assert len(hit) == 2 and hit <= {"nw", "ne"}  # (the two sides nearest it)
    reach = 80 * 2000 / 860 + 10
    for side in hit:
        nearest = min(line.sides[side], key=lambda p: math.dist(p, CORE_STORE))
        assert sum(math.dist(p, nearest) <= reach for p in drops) >= 6


def test_by_the_base_goes_toward_loot_by_the_edge(make_game):
    drops, line = fight(make_game, "layout")
    assert sides_hit(drops, line) == {"ne"}


def test_by_the_base_is_for_farming_only(make_game):
    drops, line = fight(make_game, "layout", for_stars=True)
    assert len(drops) == 20  # (fought for stars: its own side choice; the loot isn't looked for)
