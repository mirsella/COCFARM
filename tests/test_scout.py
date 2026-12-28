"""Scouting uses real building crops on synthetic maps without a live device."""

from pathlib import Path

import cv2
import numpy as np
import pytest

from farmbot import scout
from farmbot.config import BuilderConfig
from farmbot.tasks import builder
from farmbot.vision import TemplateLibrary


LIBRARY = TemplateLibrary(Path(__file__).resolve().parents[1] / "templates")


def paint(screen, name, x, y):
    art = LIBRARY.get(name)[0][1]
    h, w = art.shape[:2]
    screen[y : y + h, x : x + w] = art


def test_hall_detection_requires_one_location_above_the_bar():
    screen = np.zeros((773, 1718, 3), np.uint8)
    paint(screen, "buildings/town_hall/15", 480, 650)
    assert scout.Scout(LIBRARY, screen, 620).town_hall() is None
    paint(screen, "buildings/town_hall/15", 830, 230)
    assert scout.Scout(LIBRARY, screen, 620).town_hall() == (862, 282)
    small = cv2.resize(screen, (1374, 618), interpolation=cv2.INTER_AREA)
    assert scout.Scout(LIBRARY, small, 496).town_hall() == pytest.approx(
        (690, 226), abs=3
    )
    paint(screen, "buildings/town_hall/14", 380, 240)
    assert scout.Scout(LIBRARY, screen, 620).town_hall() is None


def test_dragons_need_a_measured_line_with_room_on_both_sides():
    edges = {
        "nw": [(x, 200) for x in range(100, 701, 50)],
        "ne": [(800, 200), (820, 220)],
    }
    origins = {"nw": "fixed line", "ne": "red line"}
    assert scout.dragon_entry(edges, origins, list(edges), (800, 260), [], 1) is None
    origins["nw"] = "building ring"
    entry = scout.dragon_entry(edges, origins, list(edges), (800, 260), [], 1)
    assert entry.side == "nw" and entry.middle == (550, 200)
    assert all(p in edges["nw"] for p in entry.flanks)
    assert entry.flanks[0][0] < entry.middle[0] < entry.flanks[1][0]


@pytest.mark.parametrize("hazard", ["crusher", "mega_tesla", "giant_cannon"])
def test_pekka_avoids_a_hazard_in_the_way_but_ignores_one_beyond_the_hall(hazard):
    corners = {"left": (100, 400), "right": (1000, 400)}
    hall = (550, 400)
    left = scout.PekkaPlan(hall, [(hazard, (320, 400))], [], 1)
    right = scout.PekkaPlan(hall, [(hazard, (780, 400))], [], 1)
    assert left.entry(corners, "left") == "right"
    assert right.entry(corners, "right") == "left"
    assert scout.PekkaPlan(hall, [], [], 1).entry(corners, "left") == "left"


def test_builder_points_clear_the_perimeter_and_skip_a_clipped_bottom(monkeypatch):
    screen = np.zeros((773, 1718, 3), np.uint8)
    layout = builder.Layout(BuilderConfig(), (1718, 773), 1.07, 622)
    monkeypatch.setattr(builder, "base_centre", lambda *_: (850, 300))
    for bottom in (540, 608):
        screen[:] = 0
        for x, y in [(330, 300), (1370, 300), (850, bottom)]:
            cv2.line(screen, (x - 52, y - 39), (x, y), (65, 75, 135), 2)
        points = builder._scouted_points(screen, layout)
        assert points["left"][0] < 330 and points["right"][0] > 1370
        assert "top" not in points
        if bottom == 540:
            assert 540 < points["bottom"][1] <= 582
        else:
            assert "bottom" not in points


def test_pekka_reads_a_new_objective_on_each_stage(make_game, monkeypatch):
    screen = np.zeros((773, 1718, 3), np.uint8)
    paint(screen, "builder/scout/hall/blue", 920, 300)
    paint(screen, "builder/scout/crusher/spiked", 660, 300)
    game, _ = make_game([screen])
    game.screen = screen
    game.vision.library = LIBRARY
    layout = builder.Layout(BuilderConfig(), (1718, 773), 1.07, 622)
    monkeypatch.setattr(builder, "base_centre", lambda *_: (850, 330))
    assert builder.pekka_corner(game, layout, True, "left")[0] == "right"
    assert builder.pekka_corner(game, layout, False, "left") is None
    screen[:] = 0
    paint(screen, "builder/scout/outpost/wood", 730, 280)
    assert builder.pekka_corner(game, layout, False, "right")[0] == "left"


@pytest.mark.parametrize("first,roof", [(True, "hall/blue"), (False, "outpost/wood")])
def test_builder_wide_zoom_applies_to_the_whole_stage(first, roof):
    screen = np.zeros((773, 1718, 3), np.uint8)
    paint(screen, "builder/scout/" + roof, 850, 270)
    paint(screen, "builder/scout/crusher/steel", 560, 300)
    paint(screen, "builder/scout/firecrackers/red", 1130, 260)
    # Only the battlefield zooms out. The screen and troop bar stay put.
    small = cv2.resize(screen, None, fx=0.79, fy=0.79, interpolation=cv2.INTER_AREA)
    screen[:] = 0
    screen[:small.shape[0], 180:180 + small.shape[1]] = small
    view = scout.Scout(LIBRARY, screen, 620)
    plan = view.builder_base(first)
    assert plan.hall == pytest.approx((880, 264), abs=6)
    assert plan.scale == pytest.approx(0.79)
    assert len(plan.hazards) == 1 and plan.hazards[0][0] == "crusher"
    assert plan.hazards[0][1] == pytest.approx((645, 277), abs=4)
    assert len(plan.firecrackers) == (0 if first else 1)
    # This perimeter is too small at normal zoom. Use the measured zoom
    # for the map while keeping the exclusion zone above the troop bar.
    layout = builder.Layout(BuilderConfig(), (1718, 773), 1.07, 622, plan=plan)
    for x, y in [(575, 300), (1125, 300), (850, 495)]:
        cv2.line(screen, (x - 40, y - 30), (x, y), (65, 75, 135), 2)
    points = builder._scouted_points(screen, layout, (850, 300))
    assert 1125 < points["right"][0] < 1160
    assert 495 < points["bottom"][1] <= 582
    assert plan.entry(points, "left") == "right"


def test_ambiguous_builder_halls_do_not_trigger_a_second_zoom():
    screen = np.zeros((773, 1718, 3), np.uint8)
    for x in (480, 940):
        paint(screen, "builder/scout/hall/blue", x, 270)
    view = scout.Scout(LIBRARY, screen, 620)
    assert view.builder_base(True) is None
    assert view.scale == 1.0


def test_second_lane_avoids_a_crusher_and_keeps_clear_of_boost_buttons():
    screen = np.zeros((773, 1718, 3), np.uint8)
    layout = builder.Layout(BuilderConfig(), (1718, 773), 1.07, 622)
    layout.plan = scout.PekkaPlan((850, 300), [("crusher", (530, 210))], [], 1)
    point = builder._flank(screen, layout, "left", (420, 300))
    assert point[1] > 300 and point[0] <= 420
    assert builder._flank(screen, layout, "left", (420, 380)) is None
    assert builder._flank(screen, layout, "bottom", (850, 560)) is None


@pytest.mark.parametrize("refused", [False, True])
def test_pekka_flank_waits_for_a_confirmed_drop(make_game, monkeypatch, refused):
    cfg = BuilderConfig(
        use_hero=False, scout_pekka=True, drop_distance="close", max_troop_cards=6
    )
    screen = np.zeros((920, 2000, 3), np.uint8)
    layout = builder.Layout(cfg, (2000, 920), 1.24)
    ready = [builder.slot_x(i, cfg) for i in range(1, 7)]
    for x in ready:
        screen[796:812, x - 30 : x + 30] = (230, 40, 250)
        screen[820:860, x - 30 : x] = 220
    monkeypatch.setattr(builder, "is_pekka", lambda *_: True)
    monkeypatch.setattr(builder, "base_centre", lambda *_: (1000, 350))
    monkeypatch.setattr(scout.Scout, "builder_base", lambda *_: scout.PekkaPlan((900, 350), [], [], 1))
    selected = None
    flank_taps = []

    def tap(x, y):
        nonlocal selected
        if y > 780:
            selected = min(ready, key=lambda col: abs(x - col))
            return
        if abs(y - 350) > 60:
            flank_taps.append(selected)
            if refused:
                return
        screen[796:812, selected - 30 : selected + 30] = (25, 205, 80)
        ready.remove(selected)
        selected = ready[0] if ready else None

    game, _ = make_game(lambda _: screen.copy(), on_tap=tap)
    _, sent = builder.deploy_stage(game, cfg, first=True, layout=layout)
    assert not ready and [s.index for s in sent] == list(range(1, 7))
    assert len(flank_taps) == (1 if refused else 2)


def test_second_stage_hero_switch_accounts_for_ground_and_air_threats():
    start = (420, 300)
    ground = scout.PekkaPlan((850, 300), [("crusher", (620, 310))], [], 1)
    air = scout.PekkaPlan((850, 300), [], [(620, 320)], 1)
    assert ground.switch_at("machine", start, 0.5) == 0.75
    assert ground.switch_at("copter", start, 0.5) == 0.5
    assert air.switch_at("copter", start, 0.5) == 0.75
    assert air.switch_at("machine", start, 0.5) == 0.5
    assert air.switch_at("copter", start, 0) == 0
    assert air.switch_at(None, start, 0.5) == 0.5


def test_carried_health_tolerates_shifted_and_selected_cards():
    cfg = BuilderConfig()
    screen = np.zeros((920, 1177, 3), np.uint8)
    slot = builder.Slot(2, 410)
    assert builder.carried_health(screen, slot, cfg, 1) is None
    screen[cfg.card_y - 10 : cfg.card_y - 5, 381:414] = (15, 50, 230)
    assert builder.carried_health(screen, slot, cfg, 1) == pytest.approx(0.5, abs=0.03)


def test_identify_active_badge_only_with_a_number_and_health_bar():
    layout = builder.Layout(BuilderConfig(), (1718, 773), 1.07, 622)
    hsv = np.zeros((773, 1718, 3), np.uint8)
    hsv[200:210, 500:538] = (142, 175, 240)
    hsv[194:210, 472:499] = (106, 170, 190)
    hsv[213:221, 472:513] = (45, 205, 220)

    def positions():
        return builder._pekka_positions(cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR), layout)

    assert not positions()
    hsv[196:203, 483:490] = (0, 0, 245)
    assert positions()[2] == pytest.approx((490, 275), abs=2)
    hsv[100:150] = hsv[185:235]
    assert not positions()  # two matching labels are ambiguous


def test_overcharge_near_a_defense_and_half_health_fallback(make_game, monkeypatch):
    screen = np.zeros((773, 1718, 3), np.uint8)
    game, _ = make_game([screen])
    game.screen = screen
    layout = builder.Layout(BuilderConfig(), (1718, 773), 1.07, 622)
    target = (620, 310)
    layout.plan = scout.PekkaPlan((850, 300), [("crusher", target)], [], 1)
    waiting = [builder.Slot(i, i * 100) for i in range(1, 6)]
    health = {1: 0.7, 2: 0.8, 3: 0.8, 4: 0.5, 5: 0.2}
    fired, blasted = [], set()
    monkeypatch.setattr(
        builder, "card_state", lambda s, x, c: "out" if x < 500 else "dead"
    )
    monkeypatch.setattr(builder, "troop_health", lambda s, slot, *_: health[slot.index])
    monkeypatch.setattr(
        builder, "_pekka_positions", lambda *_: {1: (400, 310), 2: target, 3: target}
    )
    monkeypatch.setattr(
        builder, "_tap_card", lambda g, slot, c: fired.append(slot.index)
    )
    builder._overcharge(game, layout, waiting, blasted)
    assert fired == [2, 4] and blasted == {target}
    health[1] = 0.4
    builder._overcharge(game, layout, waiting, blasted)
    assert fired == [2, 4, 1]
