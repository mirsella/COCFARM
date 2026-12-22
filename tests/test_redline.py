import math

import cv2
import numpy as np

from farmbot import redline
from farmbot.config import Config, RedLineConfig
from farmbot.tasks import attack

from conftest import SimulatedBattle, blank_screen, draw_button

CX, CY, HALF_W, HALF_H = 800, 380, 450, 300
RED = (0, 0, 230)  # BGR


def diamond_corners():
    return [(CX, CY - HALF_H), (CX + HALF_W, CY), (CX, CY + HALF_H), (CX - HALF_W, CY)]


def base_screen(gap_on: str | None = None) -> np.ndarray:
    """Grass with a dotted red diamond, a red-roofed building inside it, a
    stray red speck and a red End Battle button in the ignored corner."""
    screen = np.full((920, 2000, 3), (60, 150, 60), np.uint8)
    corners = diamond_corners()
    edge_side = {0: "ne", 1: "se", 2: "sw", 3: "nw"}
    for i in range(4):
        if edge_side[i] == gap_on:
            continue
        (x1, y1), (x2, y2) = corners[i], corners[(i + 1) % 4]
        steps = int(math.hypot(x2 - x1, y2 - y1) // 14)
        for k in range(steps + 1):
            cv2.circle(screen, (round(x1 + (x2 - x1) * k / steps), round(y1 + (y2 - y1) * k / steps)), 3, RED, -1)
    cv2.rectangle(screen, (760, 340), (840, 400), RED, -1)  # building inside the base
    cv2.circle(screen, (1500, 120), 1, RED, -1)  # speck of noise
    cv2.rectangle(screen, (20, 650), (220, 720), RED, -1)  # End Battle button
    return screen


def diamond_distance(p) -> float:
    """< 1 inside the diamond, 1 on it, > 1 outside."""
    return abs(p[0] - CX) / HALF_W + abs(p[1] - CY) / HALF_H


def test_detects_all_four_edges_just_outside_the_line():
    cfg = RedLineConfig()
    line = redline.detect(base_screen(), cfg)
    assert line is not None
    assert abs(line.center[0] - CX) <= 5 and abs(line.center[1] - CY) <= 5
    for side, points in line.sides.items():
        assert len(points) >= cfg.min_side_points, side
        for p in points:
            # Outside the line, but by no more than the offset plus dot size.
            assert 1.0 < diamond_distance(p) < 1.12, (side, p)
    # Corner points may sit on the axis, hence the small tolerance.
    assert all(x >= CX - 2 and y <= CY + 2 for x, y in line.sides["ne"])
    assert all(x <= CX + 2 and y >= CY - 2 for x, y in line.sides["sw"])


def test_ignores_red_ui_outside_the_line():
    line = redline.detect(base_screen(), RedLineConfig())
    every = [p for pts in line.sides.values() for p in pts]
    assert not any(p[0] < 300 and p[1] > 600 for p in every)  # End Battle button
    assert not any(abs(p[0] - 1500) < 20 and abs(p[1] - 120) < 20 for p in every)  # speck


def test_missing_edge_comes_back_short():
    cfg = RedLineConfig()
    line = redline.detect(base_screen(gap_on="nw"), cfg)
    assert len(line.sides["ne"]) >= cfg.min_side_points
    # Only the building and the corners of the neighbouring edges remain there.
    assert all(diamond_distance(p) < 1.12 for p in line.sides["nw"])


def test_no_red_line():
    assert redline.detect(blank_screen(), RedLineConfig()) is None


def test_spread():
    pts = [(i, 0) for i in range(10)]
    assert redline.spread(pts, 3) == [(0, 0), (5, 0), (9, 0)]
    assert redline.spread(pts, 1) == [(5, 0)]
    assert len(redline.spread(pts[:2], 5)) == 5
    assert redline.spread([], 4) == []


def battle_on(screen, battle):
    battle.draw(screen)
    draw_button(screen, "buttons/return_home", 1400, 300)
    return screen


def test_attack_deploys_along_detected_line(make_game):
    battle = SimulatedBattle([("troop", 8), ("troop", 12)])
    game, _ = make_game(lambda d: battle_on(base_screen(), battle), on_tap=battle.tap)
    cfg = Config()
    cfg.attack.sides = ["nw", "se"]
    attack.attack(game, cfg)
    drops = [p for _, p in battle.deployed]
    assert len(drops) == 8 + 12
    for p in drops:
        assert 0.97 < diamond_distance(p) < 1.15, p  # within tap jitter of the line


def test_falls_back_to_fixed_line_for_missing_side(make_game):
    game, _ = make_game(lambda d: base_screen(gap_on="nw"))
    cfg = Config()
    cfg.zone.enabled = False
    cfg.attack.sides = ["nw", "se"]
    cfg.attack.deploy_lines["nw"] = [100, 100, 200, 100]  # obviously not on the diamond
    edges, _ = attack.deploy_edges(game, cfg)
    assert all(y == 100 for _, y in edges["nw"])
    assert all(0.97 < diamond_distance(p) < 1.15 for p in edges["se"])


def test_line_points_among_buildings_are_not_trusted():
    import numpy as np

    from farmbot.config import Config
    from farmbot.tasks.attack import on_open_ground

    screen = np.zeros((920, 2000, 3), np.uint8)
    screen[:] = (40, 160, 90)  # grass (BGR)
    screen[400:600, 900:1300] = (90, 60, 40)  # a block of buildings
    cfg = Config()
    on_grass = [(200 + 40 * i, 200) for i in range(8)]
    cluttered = [(950 + 40 * i, 500) for i in range(8)]
    assert on_open_ground(screen, on_grass, cfg) == on_grass
    assert on_open_ground(screen, cluttered, cfg) == []
    # Without grass anywhere (snow maps) points are judged by how busy with edges they are: plain here.
    assert on_open_ground(np.zeros_like(screen), cluttered, cfg) == cluttered


BRIGHT_GRASS, DARK_GRASS, BUILDING = (40, 200, 140), (50, 140, 110), (90, 90, 90)  # BGR


def village_screen(flashed: bool, faint: tuple[str, ...] = ("se", "sw")) -> np.ndarray:
    """A base the way the game draws it: dark grass round a bright building
    area, buildings on it, and the red line: just one side of it faintly
    seen (``faint``: its lower half), or (``flashed``) all of it, as after a refused tap."""
    screen = np.full((920, 2000, 3), DARK_GRASS, np.uint8)
    corners = np.array(diamond_corners(), np.int32)
    inner = (corners - (CX, CY)) * 0.9 + (CX, CY)
    cv2.fillPoly(screen, [inner.astype(np.int32)], BRIGHT_GRASS)
    cv2.line(screen, (CX - 400, CY), (CX + 400, CY), BUILDING, 16)  # rows of walls: the
    cv2.line(screen, (CX, CY - 270), (CX, CY + 270), BUILDING, 16)  # grass in patches
    for x, y in ((CX - 200, CY), (CX + 200, CY), (CX, CY - 130), (CX, CY + 130), (CX, CY)):
        cv2.rectangle(screen, (x - 40, y - 30), (x + 40, y + 30), BUILDING, -1)
    edges = {0: "ne", 1: "se", 2: "sw", 3: "nw"}
    for i in range(4):
        if not flashed and edges[i] not in faint:
            continue
        (x1, y1), (x2, y2) = diamond_corners()[i], diamond_corners()[(i + 1) % 4]
        steps = int(math.hypot(x2 - x1, y2 - y1) // 14)
        for k in range(steps + 1):
            cv2.circle(screen, (round(x1 + (x2 - x1) * k / steps), round(y1 + (y2 - y1) * k / steps)), 3, RED, -1)
    return screen



def test_the_faint_line_and_the_ring_are_used(make_game):
    game, _ = make_game(lambda d: village_screen(False, faint=("ne", "se", "sw")))
    edges, _ = attack.deploy_edges(game, Config())
    assert all(1.0 < diamond_distance(p) < 1.1 for s in ("ne", "se", "sw") for p in edges[s])  # the faint line
    # The fourth: the ring just outside the bright grass, about at the line.
    assert edges["nw"] and all(0.9 < diamond_distance(p) < 1.1 for p in edges["nw"])


def test_older_offsets_move_up_to_the_line(tmp_path):
    from farmbot.config import load_config

    path = tmp_path / "farmbot.toml"
    path.write_text("[redline]\noffset_px = 12\nreveal_tap = false\n[zone]\noffset_px = 30\n", encoding="utf-8")
    cfg = load_config(path)
    assert (cfg.redline.offset_px, cfg.zone.offset_px) == (6, 14)
    path.write_text("[redline]\noffset_px = 9\n[zone]\noffset_px = 20\n", encoding="utf-8")
    cfg = load_config(path)
    assert (cfg.redline.offset_px, cfg.zone.offset_px) == (9, 20)  # set by hand: kept


def test_finding_the_deploy_points_drops_no_troop(make_game):
    # No tap inside the base to make the line show: inside, grass by the
    # buildings can take a troop (seen live).
    battle = SimulatedBattle([("troop", 8)])
    game, _ = make_game(lambda d: battle_on(village_screen(False, faint=("ne", "se", "sw")), battle), on_tap=battle.tap)
    attack.deploy_edges(game, Config())
    assert not battle.deployed


ICE = (207, 181, 100)  # BGR: the ice scenery's ground
ICE_LINE = (176, 151, 110)  # the line over it, as seen: still the ice's hue, a little less blue


def ice_screen(line: bool = True) -> np.ndarray:
    """Ice ground (with a little noise), the faint line round the base as
    seen over ice, and dark buildings inside it."""
    rng = np.random.default_rng(1)
    screen = np.clip(np.full((920, 2000, 3), ICE, np.int16) + rng.integers(-4, 5, (920, 2000, 3)), 0, 255)
    screen = screen.astype(np.uint8)
    if line:
        corners = diamond_corners()
        for i in range(4):
            cv2.line(screen, corners[i], corners[(i + 1) % 4], ICE_LINE, 2)
    for dx, dy in ((-150, -60), (120, 40), (0, 120), (-60, 90)):
        cv2.rectangle(screen, (CX + dx - 30, CY + dy - 25), (CX + dx + 30, CY + dy + 25), (70, 60, 60), -1)
    return screen


def test_the_line_over_ice_is_found_by_its_tint():
    # Over ice the line keeps the ice's hue: neither colour range finds it.
    cfg = RedLineConfig()
    line = redline.detect(ice_screen(), cfg)
    assert line is not None
    assert abs(line.center[0] - CX) <= 10 and abs(line.center[1] - CY) <= 10
    for side, points in line.sides.items():
        assert len(points) >= cfg.min_side_points, side
        assert all(0.97 < diamond_distance(p) < 1.12 for p in points), side
    assert redline.detect(ice_screen(line=False), cfg) is None


def test_blue_buildings_on_grass_are_not_taken_for_the_tint():
    # A Town Hall's blue roof on grass has edges of the same lift: without
    # ice all round, the tint isn't looked for (seen live: a ring round it).
    screen = np.full((920, 2000, 3), (60, 150, 60), np.uint8)
    cv2.rectangle(screen, (CX - 80, CY - 50), (CX + 80, CY + 50), ICE, -1)
    cv2.rectangle(screen, (CX - 80, CY - 50), (CX + 80, CY + 50), ICE_LINE, 2)
    assert not redline.tint_mask(screen, RedLineConfig()).any()
    assert redline.detect(screen, RedLineConfig()) is None


def test_a_real_ice_base_is_found_all_round(make_game):
    from conftest import fixture

    screen = fixture("battle_ice_scenery.jpg")  # LDPlayer 14, 1177x920: lava beside the ice
    line = redline.detect(screen, RedLineConfig())
    assert line is not None and all(len(p) >= 15 for p in line.sides.values())
    assert 560 <= line.center[0] <= 660 and 370 <= line.center[1] <= 430  # the base, not the lava
    game, _ = make_game(lambda d: screen)
    edges, center = attack.deploy_edges(game, Config())
    assert center is not None
    assert all(game.deploy_origins[s] == "red line" for s in edges)
