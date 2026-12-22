"""Where troops go on each scenery the bases are seen on (issue #23).

Screenshots of every scenery seen (``fixtures/sceneries`` and a few older
fixtures). The deploy points must come from the red line or the ring round
the base on each, never from inside it, whatever colour its ground is."""

import cv2
import pytest

from farmbot import deployzone, redline
from farmbot.config import Config
from farmbot.tasks import attack

from conftest import fixture

ALL = {"nw", "ne", "sw", "se"}

# scenery: where every side's points are to come from
SCENERIES = {
    "sceneries/jungle.webp": "red line",  # the plain grass one
    "battle_ice_scenery.jpg": "red line",  # ice: no grass, the line itself on plain ground
    "th14_city_scenery.webp": "building ring",  # city paving: the line found is the golden walls'
    "sceneries/city_issue23.webp": "building ring",  # the screenshot in issue #23
    "sceneries/stone_floor.webp": "building ring",  # a grey stone floor
    "sceneries/frozen.webp": "building ring",  # snow and ice round a castle
    "sceneries/dark_stone.webp": "building ring",  # a dark stone floor
    # the skull jungle (Max, Town Hall 17): its forest's shade makes the grass
    # by the top sides read partly as non-ground; their points are plain ground
    "sceneries/skull_jungle_bob.webp": "red line",
    "sceneries/skull_jungle_bob2.webp": "red line",
}


# Grass thick with decorations (or darkened, the skull jungle): the line's
# points there sit among decorations, so a side the line can't give comes
# from the ring round the base's busy blob. Troops may land on decorations
# outside the base, so a ring point among them is fine.
DECORATED = ["sceneries/skull_jungle.webp", "sceneries/jungle_dense_decorations.webp",
             "sceneries/jungle_dense_decorations2.webp", "sceneries/skull_jungle_decorated.webp",
             "sceneries/skull_jungle_decorated2.webp",
             "sceneries/decorated_outskirts_bob.webp"]  # attacked live on Max: 1 star, 80%

# Sceneries only higher Town Halls see (Max): the base's clutter runs on into
# busy scenery round the map (sweets, a temple, city blocks, factories, a
# harbour). The busy blob round the middle, worn loose from the scenery, is
# the base; the ring goes round it.
BUSY_ROUND = ["sceneries/winter_sweets.webp", "sceneries/temple_checkerboard.webp",
              "sceneries/grey_city.webp", "sceneries/yellow_grass_factory.webp",
              "sceneries/harbour_night.webp"]


def _edges(make_game, name):
    screen = fixture(name)
    game, _ = make_game(lambda d: screen)
    cfg = Config()
    cfg.attack.sides = sorted(ALL)
    edges, center = attack.deploy_edges(game, cfg)
    return game, cfg, edges, center


@pytest.mark.parametrize("name", sorted(SCENERIES))
def test_every_side_is_found_on_every_scenery(make_game, name):
    game, cfg, edges, center = _edges(make_game, name)
    assert set(game.deploy_origins.values()) == {SCENERIES[name]}, game.deploy_origins
    assert center is not None
    busy = deployzone.texture(game.screen)
    for side, pts in edges.items():
        assert pts, side
        # on plain ground, not among buildings
        assert sorted(busy[y, x] for x, y in pts)[len(pts) // 2] <= deployzone.TEXTURE_BUSY, side


@pytest.mark.parametrize("name", ["th14_city_scenery.webp", "sceneries/city_issue23.webp"])
def test_golden_walls_on_a_grassless_scenery_are_not_taken_for_the_line(make_game, name):
    # Issue #23: on the city's paving the golden walls look like the line,
    # and with no grass to judge them by troops were sent onto them.
    game, cfg, edges, center = _edges(make_game, name)
    line = redline.detect(game.screen, cfg.redline)
    assert line is not None and any(len(p) >= cfg.redline.min_side_points for p in line.sides.values())
    assert deployzone.unknown_ground(deployzone.open_ground(game.screen, cfg.zone))
    for side, pts in line.sides.items():
        assert attack.on_open_ground(game.screen, pts, cfg, rims=line.rims) == [], side
    # the ring is outside them
    for side, pts in edges.items():
        walls = line.sides.get(side) or []
        if walls:
            far = sorted(_dist(p, center) for p in pts)[len(pts) // 2]
            assert far > sorted(_dist(p, center) for p in walls)[len(walls) // 2], side


def _dist(p, c):
    return ((p[0] - c[0]) ** 2 + (p[1] - c[1]) ** 2) ** 0.5


def test_the_festival_scenery_goes_round_the_buildings(make_game):
    game, cfg, edges, center = _edges(make_game, "sceneries/festival.webp")
    assert "fixed line" not in game.deploy_origins.values(), game.deploy_origins


@pytest.mark.parametrize("name", DECORATED)
def test_thickly_decorated_jungle_sceneries(make_game, name):
    game, cfg, edges, center = _edges(make_game, name)
    assert set(game.deploy_origins.values()) <= {"red line", "building ring"}, game.deploy_origins
    assert all(len(pts) >= 5 for pts in edges.values())


@pytest.mark.parametrize("name", BUSY_ROUND)
def test_sceneries_busy_round_the_map(make_game, name):
    game, cfg, edges, center = _edges(make_game, name)
    assert set(game.deploy_origins.values()) <= {"red line", "building ring"}, game.deploy_origins
    base = deployzone.busy_base(game.screen, cfg.zone)
    assert base is not None
    # the whole base, not a heap in its middle (a quarter of the screen or so)
    assert cv2.contourArea(base) >= 0.2 * game.screen.shape[0] * game.screen.shape[1]
    for side, pts in edges.items():
        assert len(pts) >= 5, side
        # round the base, none of them inside it
        assert not any(cv2.pointPolygonTest(base, (float(x), float(y)), False) > 0 for x, y in pts), side


def test_a_heap_in_the_middle_of_a_plain_floor_isnt_taken_for_the_base(make_game):
    # stone floor: troops heaped in the base's middle are its busiest blob;
    # the cluster of buildings round them is bigger, so the ring goes round that
    game, cfg, edges, center = _edges(make_game, "sceneries/stone_floor.webp")
    heap = deployzone.busy_base(game.screen, cfg.zone)
    assert cv2.contourArea(heap) < cv2.contourArea(deployzone.base_outline(game.screen, cfg.zone)[0])
    for side, pts in edges.items():
        assert max(cv2.pointPolygonTest(heap, (float(x), float(y)), True) for x, y in pts) < 0, side
