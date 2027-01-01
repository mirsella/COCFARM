"""Where troops go on low Town Hall bases, and the quicker checks around it."""
import math

import cv2
import numpy as np

from farmbot import deployzone, redline
from farmbot.config import Config, load_config
from farmbot.game import _pinch_once, normalize
from farmbot.tasks import attack

from conftest import fixture
from test_redline import base_screen, diamond_distance

RED = (0, 0, 230)


def _sides(line, cfg) -> set[str]:
    return set() if line is None else {s for s, p in line.sides.items() if len(p) >= cfg.min_side_points}


def test_low_town_hall_ring_goes_round_the_buildings_not_the_map():
    # Town Hall 3: bright grass over the whole map, the base small in its middle.
    screen = normalize(fixture("th3_scout_rims.webp"))
    h, w = screen.shape[:2]
    cfg = Config().zone
    hull, offset = deployzone.base_outline(screen, cfg)
    assert cv2.contourArea(hull) < 0.15 * w * h  # the buildings, not the map
    assert offset > cfg.offset_px
    zone = deployzone.detect(screen, cfg)
    x, y, bw, bh = cv2.boundingRect(hull)
    room = 3 * offset
    points = [p for pts in zone.sides.values() for p in pts]
    assert points and all(x - room <= px <= x + bw + room and y - room <= py <= y + bh + room for px, py in points)


def test_red_line_along_dirt_is_found_on_its_rims():
    cfg = Config().redline
    screen = normalize(fixture("th3_scout_rims.webp"))
    assert redline._detect(screen, cfg, redline.red_mask(screen, cfg)) is None  # thick-patch filter loses it
    assert len(_sides(redline.detect(screen, cfg), cfg)) >= 3
    screen = normalize(fixture("th3_scout_rims2.webp"))
    plain = _sides(redline._detect(screen, cfg, redline.red_mask(screen, cfg)), cfg)
    assert _sides(redline.detect(screen, cfg), cfg) > plain


def test_a_small_base_line_on_three_sides_counts():
    # A low Town Hall's line is short: narrower than the extent rule wants,
    # but going round three sides it's the base's.
    screen = np.full((920, 2000, 3), (60, 150, 60), np.uint8)
    cx, cy, hw, hh = 1000, 450, 160, 110
    corners = [(cx, cy - hh), (cx + hw, cy), (cx, cy + hh), (cx - hw, cy)]
    for i in range(3):  # ne, se, sw
        (x1, y1), (x2, y2) = corners[i], corners[(i + 1) % 4]
        steps = int(math.hypot(x2 - x1, y2 - y1) // 12)
        for k in range(steps + 1):
            cv2.circle(screen, (round(x1 + (x2 - x1) * k / steps), round(y1 + (y2 - y1) * k / steps)), 3, RED, -1)
    cfg = Config().redline
    assert hw * 2 < cfg.min_extent * 2000  # too narrow on its own
    line = redline.detect(screen, cfg)
    assert {"ne", "se", "sw"} <= _sides(line, cfg)


def test_town_hall_2_battle_drops_on_the_red_line_all_round(make_game):
    screen = fixture("th2_battle.webp")
    game, _ = make_game(lambda d: screen)
    edges, center = attack.deploy_edges(game, Config())
    line = redline.detect(normalize(screen), Config().redline)
    assert _sides(line, Config().redline) == {"ne", "se", "sw", "nw"}
    for side, pts in edges.items():
        assert pts == attack.on_open_ground(game.screen, line.sides[side], Config()), side


def test_a_side_missing_on_one_frame_is_taken_from_the_next(make_game):
    # The line pulses: a side too faint on the first frame shows on the next.
    shots = []

    def screen(device):
        shots.append(1)
        return base_screen(gap_on="nw" if len(shots) == 1 else None)

    game, _ = make_game(screen)
    cfg = Config()
    cfg.zone.enabled = False
    cfg.attack.deploy_lines["nw"] = [100, 100, 200, 100]  # not on the diamond
    edges, _ = attack.deploy_edges(game, cfg)
    assert all(0.97 < diamond_distance(p) < 1.15 for s in ("nw", "ne", "se", "sw") for p in edges[s])


def test_bar_that_fits_needs_no_test_swipe(make_game):
    from test_spells import PROFILE

    def fits(name, cfg):
        screen = fixture(name)
        game, _ = make_game(lambda d: screen)
        return attack.bar_fits(game, cfg)

    assert fits("th2_battle.webp", Config())  # one card, empty slots after it
    profile = load_config(PROFILE)
    assert fits("scout_bar.webp", profile)
    assert not fits("bar_scroll_0.webp", profile)  # cards up to the edge
    # cards not found (gaps in the row): could be more past the edge too
    assert not fits("bar_scroll_2.webp", Config())


def test_a_check_pinch_is_a_single_one():
    calls = []

    def pinch(times=2):
        calls.append(times)
        return True

    def old_pinch():
        calls.append("old")
        return False

    assert _pinch_once(pinch) and calls == [1]
    assert not _pinch_once(old_pinch) and calls == [1, "old"]


def test_the_side_most_troops_went_to_is_known():
    edges = {"nw": [(100, 100), (110, 100)], "se": [(500, 500), (510, 500)], "ne": [(300, 50)]}
    points = attack.DeployPoints(edges, ["nw", "se", "ne"])
    assert points.busiest() is None  # nothing dropped yet
    for _ in range(3):
        side, _ = points.take(5)
    points.round(4)
    counts = dict(points.dropped)
    assert sum(counts.values()) == 19
    busiest = points.busiest()
    assert counts[busiest] == max(counts.values())
    spots = points.on_side(busiest)
    assert all(next(spots) in edges[busiest] for _ in range(5))


def test_the_grand_warden_goes_where_most_troops_went(real_vision):
    from test_spells import PROFILE

    from conftest import FakeClock, FakeDevice
    from farmbot import armybar
    from farmbot.game import Game

    screen = fixture("bar_scroll_2.webp")
    clock = FakeClock()
    game = Game(FakeDevice(lambda d: screen), real_vision, sleep=clock.sleep, clock=clock)
    cfg = load_config(PROFILE)
    singles = [c for c in armybar.find_cards(screen, cfg.bar) if c.kind == "single"]
    edges = {"nw": [(100, 100)], "se": [(500, 500)]}
    points = attack.DeployPoints(edges, ["nw", "se"])
    assert attack.warden_points(game, singles, points) == {}  # no troops out yet: no side to pick
    points.take(3)
    points.take(8)
    own = attack.warden_points(game, singles, points)
    [(warden, spots)] = own.items()
    assert warden.left == 745  # his card, not the King's, Queen's or Champion's
    assert next(spots) == edges[points.busiest()][0] == (500, 500)


def test_wall_rims_on_city_scenery_are_not_taken_for_the_line(make_game):
    # No grass or dirt to judge by: the rims of the walls inside the base
    # look like a line, and troops went there (seen live, refused).
    screen = fixture("th14_city_scenery.webp")
    line = redline.detect(normalize(screen), Config().redline)
    assert line is not None and line.rims
    game, _ = make_game(lambda d: screen)
    cfg = Config()
    edges, _ = attack.deploy_edges(game, cfg)
    inside = [p for s in edges for p in edges[s] if p in line.sides.get(s, [])]
    assert not inside


def test_the_grand_warden_goes_to_the_very_point_most_troops_went_out_at(real_vision):
    # A held finger streams most of a card out at one point: the Warden goes
    # there, not just somewhere along that side (it runs the base's length).
    from test_spells import PROFILE

    from conftest import FakeClock, FakeDevice
    from farmbot import armybar
    from farmbot.game import Game

    screen = fixture("bar_scroll_2.webp")
    clock = FakeClock()
    game = Game(FakeDevice(lambda d: screen), real_vision, sleep=clock.sleep, clock=clock)
    cfg = load_config(PROFILE)
    singles = [c for c in armybar.find_cards(screen, cfg.bar) if c.kind == "single"]
    edges = {"nw": [(100 + 60 * i, 100) for i in range(10)], "se": [(500 + 60 * i, 600) for i in range(10)]}
    points = attack.DeployPoints(edges, ["nw", "se"])
    points.went("nw", [(100, 100), (160, 100)], 2)  # two tapped at one end of the side
    points.went("nw", [(520, 100)], 6)  # six held out at one point
    points.went("se", [(500, 600), (560, 600), (620, 600)], 3)
    assert points.heart() == ("nw", (520, 100), 6)
    [(warden, spots)] = attack.warden_points(game, singles, points).items()
    assert next(spots) == (520, 100)
    assert next(spots) in edges["nw"]  # refused there: another point on that side
    # Troops near each other count together: three batches side by side beat one bigger drop elsewhere.
    points = attack.DeployPoints(edges, ["nw", "se"])
    points.went("se", [(500, 600), (560, 600)], 4)
    points.went("se", [(620, 600)], 3)
    points.went("nw", [(100, 100)], 5)
    assert points.heart()[0] == "se" and points.heart()[2] == 7
    # A side the game refused since is left out.
    points.live = ["nw"]
    assert points.heart() == ("nw", (100, 100), 5)


def test_a_phone_without_a_red_line_drops_on_the_maps_edge_once_it_knows_the_zoom(make_game, monkeypatch):
    # 1 Jan, live: dark jungle ground hides the line. The fixed lines lay off the map, and the game refused the sides.
    from types import SimpleNamespace

    from farmbot import game as game_module, phone, plan

    monkeypatch.setattr(game_module, "VIEW_AREA", phone.VIEW_AREA)
    cfg = load_config("android/phone.toml")
    phone.use_phone_places(cfg)
    cfg.zone.enabled = False
    dark = np.full((773, 1718, 3), (40, 30, 45), np.uint8)
    hall = [(854, 208)]
    monkeypatch.setattr(attack.scout.Scout, "town_hall", lambda self: hall[0])
    game, _ = make_game(lambda d: dark, ui_scale=920 / 773)
    game.mobile = SimpleNamespace()
    edges, center = attack.deploy_edges(game, cfg)
    assert set(game.deploy_origins.values()) == {plan.MAP_EDGE} and plan.MAP_EDGE in plan.TRUSTED
    assert center is not None  # the base is found: nothing to zoom out again for
    assert all(450 < 0.75 * abs(x - 859) + abs(y - 355) < 530 for pts in edges.values() for x, y in pts)

    hall[0] = None  # no Town Hall at the usual size: the view may be zoomed in, and the lines anywhere
    edges, center = attack.deploy_edges(game, cfg)
    assert set(game.deploy_origins.values()) == {"fixed line"} and center is None
