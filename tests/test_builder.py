"""Builder base: reading the troop bar and picking where to go in, on real
860 x 672 battle screens."""

import random

import cv2
import numpy as np
import pytest

from farmbot.config import BuilderConfig, Config, load_config, PROFILE
from farmbot.game import VIEW_NEAR, Game, T
from farmbot.tasks import builder
from farmbot.vision import Match, TemplateLibrary, Vision

from conftest import FakeClock, fixture


def states(screen, cfg=BuilderConfig()):
    return "".join(builder.card_state(screen, builder.slot_x(i, cfg), cfg)[0] for i in range(1, 11))


def test_card_states_before_and_during_a_battle():
    # Before: six Night Witch cards ready, four empty slots.
    assert states(fixture("bb_ready.webp")) == "rrrrrreeee"
    assert not builder.hero_out(fixture("bb_ready.webp"), BuilderConfig())
    # During: three witches dead, three on the field, the hero out.
    assert states(fixture("bb_mixed.webp")) == "dddoooeeee"
    assert builder.hero_out(fixture("bb_mixed.webp"), BuilderConfig())
    assert [s.index for s in builder.ready_troops(fixture("bb_ready.webp"), BuilderConfig())] == [1, 2, 3, 4, 5, 6]


def test_second_base_cards_carry_over_and_are_deployed():
    # The second base: survivors 1, 3, 4, 6 carried over (dark blue), 2 and 5
    # dead, 7 a fresh extra troop (purple); the hero carried over, hurt: its
    # health bar shows, but it's waiting to be placed again.
    screen = fixture("bb_stage2.webp")
    assert states(screen) == "rdrrdrreee"
    assert [s.index for s in builder.ready_troops(screen, BuilderConfig())] == [1, 3, 4, 6, 7]
    assert not builder.hero_out(screen, BuilderConfig())


def test_corner_is_far_from_the_base_or_as_configured():
    screen = fixture("bb_ready.webp")
    cfg = BuilderConfig()
    side, point = builder.pick_corner(screen, cfg)
    assert side in builder.CORNERS and point == builder.CORNERS[side]
    cx, cy = builder.base_centre(screen)
    assert 450 < cx < 800 and 250 < cy < 600  # the buildings sit mid-map
    cfg.corner = "top"
    assert builder.pick_corner(screen, cfg) == ("top", builder.CORNERS["top"])


def test_builder_settings_round_trip_through_the_form():
    from farmbot.form import apply_form, form_values

    cfg = Config()
    form = form_values(cfg)
    form.update({"bot.mode": "builder", "builder.corner": "left", "builder.ability_batch": "3",
                 "builder.hero_ability_after": "12.5"})
    apply_form(cfg, form)
    assert (cfg.bot.mode, cfg.builder.corner, cfg.builder.ability_batch, cfg.builder.hero_ability_after) == \
        ("builder", "left", 3, 12.5)
    assert load_config(PROFILE).bot.mode == "home"


def test_cart_interval_range_is_checked():
    from farmbot.form import validate, form_values

    form = form_values(Config())
    assert (form["builder.cart_every_min"], form["builder.cart_every_max"]) == ("5", "5") or \
        (form["builder.cart_every_min"], form["builder.cart_every_max"]) == (5, 5)
    form.update({"builder.cart_every_min": "6", "builder.cart_every_max": "3"})
    assert "builder.cart_every_max" in validate(form)[1]


def test_cart_tag_is_told_apart_from_collector_bubbles():
    assert builder._in_cart_area(755, 141)  # the cart by the dock
    assert not builder._in_cart_area(509, 495)  # an elixir collector


def test_empty_slots_over_water_are_not_cards():
    # The rocky map: the empty slots show blue water, like carried-over cards.
    assert states(fixture("bb_rocky.webp")) == "rrrrrreeee"


def test_refused_points_move_towards_the_base():
    assert builder._toward((200, 468), (640, 448), 0.15) == (266, 465)


def test_wall_upgrade_buttons_are_told_apart():
    # A selected builder wall: "Upgrade More" (no price) and "Upgrade" (gold).
    from farmbot.tasks.village import cost_kind

    screen = fixture("bb_wall_selected.webp")
    assert cost_kind(screen, 403, 840, builder.BB_ICON_OFFSET) == "gold"
    assert cost_kind(screen, 277, 832, builder.BB_ICON_OFFSET) is None


def test_price_button_is_found_in_the_upgrade_window():
    screen = fixture("bb_wall_upgrade.webp")
    x, y = builder._green_button(screen, (101, 588, 1061, 858))
    assert 480 < x < 700 and 700 < y < 790


def test_hero_health_is_read_from_the_bar_over_its_card():
    cfg = BuilderConfig()
    assert builder.hero_health(fixture("bb_ready.webp"), cfg) is None  # not placed yet: no bar
    assert builder.hero_health(fixture("bb_mixed.webp"), cfg) == 1.0
    health = builder.hero_health(fixture("bb_stage2.webp"), cfg)  # badly hurt, carried to the second base
    assert 0.2 < health < 0.35


def test_hero_picker_slots_stop_at_its_edge():
    # The picker (cropped from y=560): its right border is at x=240, so a
    # third slot would fall on the battle screen behind it (Boost Army).
    picker = fixture("bb_picker.webp")
    assert builder._picker_right_edge(picker, 115, 607 - 560) == 240


def _game(real_vision, screens):
    from farmbot.game import Game

    from conftest import FakeClock, FakeDevice

    device = FakeDevice(screens)
    clock = FakeClock()
    return Game(device, real_vision, sleep=clock.sleep, clock=clock), device


def test_the_hero_on_the_card_is_recognised(real_vision):
    cfg = BuilderConfig()
    game, _ = _game(real_vision, lambda d: fixture("bb_ready.webp"))
    assert builder.current_hero(game, fixture("bb_ready.webp"), cfg) == "machine"
    assert builder.current_hero(game, fixture("bb_stage2.webp"), cfg) == "machine"  # hurt, carried over
    assert builder.current_hero(game, fixture("bb_copter.webp"), cfg) == "copter"


def test_first_hero_is_chosen_from_the_picker(real_vision):
    # The Battle Copter is on the card; the Battle Machine is wanted.
    cfg = BuilderConfig()
    copter = fixture("bb_copter.webp")
    with_picker = copter.copy()
    picker = fixture("bb_picker.webp")  # cropped from y=560
    with_picker[560:560 + picker.shape[0], :picker.shape[1]] = picker
    game, device = _game(real_vision, lambda d: with_picker if d.taps else copter)
    assert builder.choose_hero(game, cfg, "machine")
    swap, pick = device.taps[0], device.taps[-1]
    assert len(device.taps) == 2
    # Tapped the left portrait (the Battle Machine), not the copter beside it.
    x, y = round(pick[0] / game.scale), round(pick[1] / game.scale)
    assert abs(x - 80) < 10 and abs(y - 690) < 10
    # Already the wanted hero: nothing to do.
    game, device = _game(real_vision, lambda d: copter)
    assert not builder.choose_hero(game, cfg, "copter") and not device.taps


def test_an_obstructed_defensive_layout_is_attacked_anyway(real_vision):
    # Now and then, after asking for a battle: "Defensive Layout obstructed",
    # Cancel or Attack. The bot presses Attack.
    from conftest import FakeClock, FakeDevice, fixture
    from farmbot.game import Game
    from farmbot.tasks.village import attack_despite_obstructed_layout

    taps = []
    clock = FakeClock()
    screen = fixture("layout_obstructed.webp")
    game = Game(FakeDevice(lambda d: screen, lambda x, y: taps.append((x, y))), real_vision,
                sleep=clock.sleep, clock=clock, reference_height=920)
    game.refresh()
    assert attack_despite_obstructed_layout(game)
    [(x, y)] = taps
    assert 610 < x < 850 and 520 < y < 615  # the green Attack, not Cancel
    blank = Game(FakeDevice(lambda d: fixture("bb_start_attack.webp")), real_vision, sleep=clock.sleep,
                 clock=clock, reference_height=920)
    blank.refresh()
    assert not attack_despite_obstructed_layout(blank)


def test_full_collectors_red_tags_are_found_by_their_icon():
    # A full builder base collector wears a red tag with its resource's icon
    # (gold coin or elixir drop) instead of a bubble.
    from farmbot.game import normalize

    tags = builder.full_tags(normalize(fixture("bb_village.webp")))
    assert sorted(kind for kind, _, _ in tags) == ["elixir", "gold"]
    for name in ("home.webp", "scout.webp", "battle_live.webp", "donate_0.webp", "army.webp"):
        assert builder.full_tags(normalize(fixture(name))) == [], name


def _hero_battle(make_game, monkeypatch, charges_at):
    """A one-base builder battle that ends after 60 s; ``charges_at(t)``:
    the hero's full ability bars t seconds after it landed. Returns when
    the hero's card was tapped (s after landing)."""
    from conftest import blank_screen
    from farmbot.config import BuilderConfig
    from farmbot.game import T
    from farmbot.tasks import builder

    game, _ = make_game(lambda d: blank_screen())
    cfg = BuilderConfig(troop_abilities=False, speed_up=False, hero_ability_after=15)
    landed = 100.0
    game.clock.now = landed  # (the FakeClock)
    taps = []
    monkeypatch.setattr(builder, "start_battle", lambda g: None)
    monkeypatch.setattr(builder, "deploy_stage", lambda g, c, first=False, layout=None: (landed, []))
    monkeypatch.setattr(builder, "battle_layout", lambda g, c: builder.Layout(c, builder.PC_SIZE))
    monkeypatch.setattr(builder, "stage_reset", lambda g: False)
    monkeypatch.setattr(builder, "hero_charges", lambda s, c, *_: charges_at(game.clock() - landed))
    monkeypatch.setattr(builder, "_finish", lambda g, stages: builder.BattleResult(stages))
    monkeypatch.setattr(game, "tap", lambda x, y, **k: taps.append(round(game.clock() - landed, 1))
                        if (x, y) == (cfg.hero_x, cfg.card_y) else None)
    real_find = game.find
    monkeypatch.setattr(game, "find", lambda name, *a, **k: game.clock() - landed > 60
                        if name == T.BB_RETURN_HOME else real_find(name, *a, **k))
    builder.attack(game, cfg)
    return taps


def test_result_takes_priority_over_ready_abilities(make_game, monkeypatch):
    from conftest import blank_screen

    game, device = make_game(lambda _: blank_screen())
    cfg = BuilderConfig(speed_up=False)
    # Card 6 overlaps the emote button and can read as an injured P.E.K.K.A.
    troops = [builder.Slot(i, builder.slot_x(i, cfg)) for i in (5, 6)]
    monkeypatch.setattr(builder, "is_pekka", lambda g, slot, *_: slot.index == 6)
    monkeypatch.setattr(builder, "card_state", lambda *_: "out")
    monkeypatch.setattr(builder, "troop_health", lambda *_: 0.2)
    monkeypatch.setattr(builder, "hero_charges", lambda *_: 3)
    monkeypatch.setattr(builder, "stage_reset", lambda g: False)
    monkeypatch.setattr(builder, "_finish", lambda g, stages: builder.BattleResult(stages))
    monkeypatch.setattr(game, "find", lambda name: name == T.BB_RETURN_HOME)
    result = builder.fight(game, cfg, deploy=lambda g, c, first: (g.clock() - 60, troops))
    assert result.stages == 1
    assert not device.taps


def test_the_builder_hero_fires_its_ability_each_time_all_three_bars_are_full(make_game, monkeypatch):
    # One bar on landing, two at 14 s, three at 26 s (the full third one
    # flashing): fired; they empty and refill (three again at 54 s): fired again.
    def charges(t):
        if t < 26:
            return 1 if t < 14 else 2
        if t < 27:
            return 3 if int(t * 2) % 2 else 2
        return 0 if t < 34 else 1 if t < 44 else 2 if t < 54 else 3 if t < 55 else 0
    taps = _hero_battle(make_game, monkeypatch, charges)
    assert len(taps) == 2 and 26 <= taps[0] < 27 and 54 <= taps[1] < 55


def test_without_the_charge_bars_the_builder_hero_fires_once_by_the_timer(make_game, monkeypatch):
    taps = _hero_battle(make_game, monkeypatch, lambda t: 0)
    assert len(taps) == 1 and 15 <= taps[0] < 16


def test_the_builder_hero_fires_though_its_flashing_third_bar_is_never_seen_full(make_game, monkeypatch):
    # Two full at 18 s, the third full from 28 s but dark at every look; used, they fill again.
    def charges(t):
        return 2 if 18 <= t < 34 or 52 <= t < 58 else 1
    taps = _hero_battle(make_game, monkeypatch, charges)
    assert len(taps) == 1 and 32 <= taps[0] < 33


def test_a_hero_that_falls_before_two_bars_are_full_isnt_tapped(make_game, monkeypatch, caplog):
    caplog.set_level("INFO")
    assert _hero_battle(make_game, monkeypatch, lambda t: 1 if t < 20 else 0) == []
    assert "at most 1 of its 3 bars" in caplog.text


def test_what_a_builder_battle_came_to_is_kept_and_logged(real_vision, make_game, monkeypatch, caplog):
    # (The battle screen's own stars and Overall Damage: three stars, one of them of the second base, 124%.)
    from farmbot import result
    from farmbot.game import T

    caplog.set_level("INFO")
    shown = fixture("bb_copter.webp")
    game, _ = make_game(lambda d: shown)
    monkeypatch.setattr(builder, "start_battle", lambda g: None)
    start = game.clock()
    monkeypatch.setattr(builder, "deploy_stage", lambda g, c, first=False, layout=None: (start, []))
    monkeypatch.setattr(builder, "stage_reset", lambda g: False)
    monkeypatch.setattr(builder, "_finish", lambda g, stages: builder.BattleResult(stages))
    monkeypatch.setattr(game, "find", lambda name, *a, **k: name == T.BB_RETURN_HOME and game.clock() - start > 5)
    monkeypatch.setattr(result, "overall_damage", lambda s, f, most=100: 124)
    monkeypatch.setattr("farmbot.tasks.attack.damage_font", lambda g: object())
    got = builder.attack(game, BuilderConfig(use_hero=False, speed_up=False, troop_abilities=False))
    assert (got.stages, got.stars, got.damage) == (1, 4, 124)
    assert "Builder battle: 4 star(s), 124% damage" in caplog.text


@pytest.mark.parametrize("hue", [45, 25, 15, 2])
@pytest.mark.parametrize("left", [0.8, 0.45, 0.15])
def test_a_hurt_troop_is_still_on_the_field_and_uses_its_ability(hue, left):
    # A troop's card in the battle, its health bar shortened on its own dark track, green to red.
    screen = np.zeros((920, 1177, 3), np.uint8)
    screen[640:920, 0:420] = fixture("bb_hero_charge_3.png")
    x0, x1, y0, y1 = 142, 228, 795, 815  # card 1's bar
    bar = cv2.cvtColor(screen[y0:y1, 150:151], cv2.COLOR_BGR2HSV)
    bar[..., 0] = hue
    screen[y0:y1, x0:x1] = screen[y0:y1, 220:221].copy()
    screen[y0:y1, x0:x0 + round(left * (x1 - x0))] = cv2.cvtColor(bar, cv2.COLOR_HSV2BGR)
    assert builder.card_state(screen, builder.slot_x(1, BuilderConfig()), BuilderConfig()) == "out"


@pytest.mark.parametrize("health, expected", [(0.8, 0), (None, 0), (0.0, 0), (0.25, 1)])
def test_a_hurt_builder_hero_uses_a_partial_charge_while_it_can(make_game, monkeypatch, health, expected):
    monkeypatch.setattr(builder, "hero_health", lambda *a: health)
    taps = _hero_battle(make_game, monkeypatch, lambda t: 1 if t < 1 else 0)
    assert len(taps) == expected


CLOCK_STEPS = ("bb_clock_ready.png", "bb_clock_selected.png", "bb_free_boost_window.png",
               "bb_clock_boosted.png", "bb_clock_done.png")


def _taps_on_screen(game, device):
    return [(round(x / game.scale), round(y / game.scale)) for x, y in device.taps]


def test_the_clock_towers_free_boost_is_used(real_vision):
    # Bubble → tower selected → "Free Boost!" → its window → Boost → deselect.
    screens = [fixture(n) for n in CLOCK_STEPS]
    game, device = _game(real_vision, lambda d: screens[min(len(d.taps), len(screens) - 1)])
    assert builder.boost_clock_tower(game)
    taps = _taps_on_screen(game, device)
    assert len(taps) == 4
    bubble, free, confirm = taps[:3]
    assert abs(bubble[0] - 767) < 12 and abs(bubble[1] - 321) < 12
    assert abs(free[0] - 652) < 15 and abs(free[1] - 778) < 15
    assert abs(confirm[0] - 592) < 20 and abs(confirm[1] - 587) < 15
    # Never the blue magic-item Boost right of "Free Boost!".
    assert not any(715 <= x <= 835 and 690 <= y <= 800 for x, y in taps)


@pytest.mark.parametrize("missed, boosted", [(1, True), (2, False)])
def test_a_clock_tap_that_selects_something_else_is_made_once_more(make_game, monkeypatch, missed, boosted):
    # Live: the view was still sliding after the sail, and the tap selected a wall.
    game, device = make_game(lambda d: np.zeros((920, 1177, 3), np.uint8))
    here = Match("here", 500, 400, 0.9, 20, 20)
    bubbles, dropped = [], []
    monkeypatch.setattr(game, "has", lambda name: True)
    monkeypatch.setattr(builder, "_sized_match", lambda *a: bubbles.append(here) or here)
    monkeypatch.setattr(game, "wait_for", lambda name, timeout=0: here if len(bubbles) > missed else None)
    monkeypatch.setattr(game, "find", lambda name: here)
    monkeypatch.setattr(game, "deselect", lambda always=False: dropped.append(always))
    monkeypatch.setattr(builder, "asks_for_gems", lambda g, y: False)
    monkeypatch.setattr(builder.village, "close_all_windows", lambda g: None)
    assert builder.boost_clock_tower(game) is boosted
    assert len(bubbles) == 2 and len(device.taps) == (4 if boosted else 2)
    assert len(dropped) == missed + 1


def test_the_builder_base_is_used_once_the_view_has_come_to_rest(make_game):
    looks = []

    def sliding(device):
        looks.append(len(looks))
        screen = np.zeros((920, 2045, 3), np.uint8)
        screen[200:700, 300 + 100 * min(len(looks), 4):900] = 200  # the map, until the fourth look
        screen[20:60, 1700:1750 + 40 * min(len(looks), 6)] = 200  # and the gold bar, until the sixth
        return screen

    game, _ = make_game(sliding)
    builder._come_to_rest(game)
    assert len(looks) == 7


def test_no_clock_no_taps(real_vision):
    game, device = _game(real_vision, lambda d: fixture("bb_clock_done.png"))
    assert not builder.boost_clock_tower(game)
    assert not device.taps


def test_without_the_free_boost_window_nothing_is_confirmed(real_vision):
    # "Free Boost!" tapped but its window never opens: no Boost is pressed.
    ready, selected = fixture("bb_clock_ready.png"), fixture("bb_clock_selected.png")
    game, device = _game(real_vision, lambda d: selected if d.taps else ready)
    assert not builder.boost_clock_tower(game)
    taps = _taps_on_screen(game, device)
    assert not any(500 <= x <= 690 and 550 <= y <= 625 for x, y in taps)  # where the window's Boost would be
    assert not any(715 <= x <= 835 and 690 <= y <= 800 for x, y in taps)


def test_a_boat_behind_the_battle_button_is_dragged_into_view_first(real_vision):
    # The view had settled low: the boat was behind the Battle button, and a
    # tap there opened the battle menu instead of sailing.
    from farmbot.game import Game
    from farmbot.tasks import builder

    from conftest import FakeClock, FakeDevice, fixture

    low, clear = fixture("home_boat_behind_battle.png"), fixture("home_boat_clear.png")
    swipes = []
    device, clock = FakeDevice(lambda d: clear if swipes else low), FakeClock()
    device.swipe = lambda *a, **k: swipes.append(a)
    game = Game(device, real_vision, sleep=clock.sleep, clock=clock)
    x, y = builder._home_boat(game)
    assert abs(x - 341) <= 3 and abs(y - 699) <= 3
    assert len(swipes) == 1
    # In full view but 45 px above the button: a tap there opened the battle menu.
    near = fixture("home_boat_near_battle.png")
    device, clock = FakeDevice(lambda d: near), FakeClock()
    game = Game(device, real_vision, sleep=clock.sleep, clock=clock)
    boat = builder._find_scaled(game, builder.T.BB_HOME_BOAT)
    assert boat is not None and builder._behind_battle(game, boat)
    assert not builder._behind_battle(game, (341, 699))


@pytest.mark.parametrize("comes", [0, 1])  # the popup there at once, or only after the first drag
def test_the_star_bonus_over_the_boat_is_closed_before_sailing_home(monkeypatch, comes):
    # It came up as the bot stopped: the boat under it wasn't found, and the game stayed in the builder base.
    from types import SimpleNamespace

    looks, swipes, tapped, popup = [], [], [], [True]

    def find(game, name):
        looks.append(name)
        return None if popup[0] else (916, 110)

    def clear(game, rounds):
        if len(swipes) < comes:
            return 0
        was, popup[0] = popup[0], False
        return int(was)

    game = SimpleNamespace(zoom_out=lambda: None, refresh=lambda: None, wait=lambda s: None,
                           swipe=lambda *a: swipes.append(a), tap=lambda *a: tapped.append(a))
    monkeypatch.setattr(builder, "in_builder_base", lambda game, refresh=True: True)
    monkeypatch.setattr(builder, "_find_scaled", find)
    monkeypatch.setattr(builder.village, "clear_popups", clear)
    monkeypatch.setattr(builder, "_home_loaded", lambda game, timeout: True)
    assert builder.go_to_home_village(game)
    assert tapped == [(916, 110)] and len(swipes) == comes


def test_no_boat_however_the_view_is_dragged_gives_up(real_vision):
    from farmbot.game import Game
    from farmbot.tasks import builder

    from conftest import FakeClock, FakeDevice, fixture

    low = fixture("home_boat_behind_battle.png")
    swipes = []
    device, clock = FakeDevice(lambda d: low), FakeClock()
    device.swipe = lambda *a, **k: swipes.append(a)
    game = Game(device, real_vision, sleep=clock.sleep, clock=clock)
    assert builder._home_boat(game) is None
    assert len(swipes) == builder.HOME_BOAT_DRAGS


def test_a_scenery_with_its_own_boat_is_found_by_the_marker_above_it(real_vision):
    # A scenery draws a ghost ship where the boat is, elsewhere on the shore:
    # the usual boat's picture isn't there, only the game's pin above the ship.
    from farmbot.game import Game
    from farmbot.tasks import builder

    from conftest import FakeClock, FakeDevice, fixture

    screen = fixture("home_scenery_boat.png")
    device, clock = FakeDevice(lambda d: screen), FakeClock()
    game = Game(device, real_vision, sleep=clock.sleep, clock=clock)
    assert builder._find_scaled(game, builder.T.BB_HOME_BOAT) is None
    x, y = builder._home_boat(game)
    assert abs(x - 445) <= 4 and 420 <= y <= 445  # the ship under the pin, not the pin


def _wall_buttons_on(name, real_vision):
    from farmbot.cli import StillDevice
    from farmbot.game import Game

    game = Game(StillDevice(fixture(name)), real_vision)
    game.refresh()
    return builder._wall_buttons(game)


def test_builder_wall_upgrade_button_in_the_old_look(real_vision):
    assert "gold" in _wall_buttons_on("bb_wall_selected.webp", real_vision)


def test_builder_wall_upgrade_button_in_the_home_look(real_vision):
    # Since the November 2026 update a selected builder base wall shows the
    # home village's Upgrade button (the Build list stays open beside it).
    buttons = _wall_buttons_on("bb_wall_selected_home_look.webp", real_vision)
    assert "gold" in buttons
    assert buttons["gold"].x < 400  # under the wall, not in the list


def _lost_battle(make_game, monkeypatch, shows, front=None):
    """A builder battle whose result never shows by itself; ``shows(t, clicked)``: the pictures on screen t seconds
    in. Returns the result (or the error), when it was over, and what was pressed."""
    from conftest import blank_screen
    from farmbot.config import BuilderConfig
    from farmbot.game import T
    from farmbot.tasks import village

    game, _ = make_game(lambda d: blank_screen())
    game.clock.now = 0.0
    clicked = []
    on = lambda name: name in shows(game.clock(), clicked)  # noqa: E731
    monkeypatch.setattr(builder, "start_battle", lambda g: None)
    monkeypatch.setattr(builder, "deploy_stage", lambda g, c, first=False, layout=None: (0.0, []))
    monkeypatch.setattr(builder, "stage_reset", lambda g: False)
    monkeypatch.setattr(builder, "_finish", lambda g, stages: builder.BattleResult(stages, "result"))
    monkeypatch.setattr(village, "clear_popups", lambda g, rounds=4: 0)
    monkeypatch.setattr(game, "has", lambda name: name in (T.TRY_AGAIN, T.RELOAD, T.END_BATTLE, T.BB_RETURN_HOME))
    monkeypatch.setattr(game, "find", lambda name, *a, **k: on(name) or None)
    monkeypatch.setattr(game, "click", lambda name, *a, **k: on(name) and (clicked.append(name) or True))
    monkeypatch.setattr(game, "scores", lambda *names: "")
    if front:
        monkeypatch.setattr(game, "check_in_front", lambda: front(game.clock()))
    try:
        got = builder.attack(game, BuilderConfig(troop_abilities=False, speed_up=False, use_hero=False))
    except RuntimeError as e:
        got = e
    return got, game.clock(), clicked


def test_a_builder_battle_cut_off_by_the_connection_is_over_in_seconds(make_game, monkeypatch):
    from farmbot.game import T

    def shows(t, clicked):
        if T.TRY_AGAIN in clicked:
            return {T.BB_BATTLE}  # the game loaded the builder base again
        return {T.TRY_AGAIN} if t > 30 else set()

    got, when, clicked = _lost_battle(make_game, monkeypatch, shows)
    assert got.stages == 1 and got.screen is None and when < 70 and clicked == [T.TRY_AGAIN]


def test_a_game_closed_in_a_builder_battle_is_noticed(make_game, monkeypatch):
    from farmbot.game import GameNotInFront

    def front(t):
        if t > 20:
            raise GameNotInFront("the launcher is in front")

    got, when, _ = _lost_battle(make_game, monkeypatch, lambda t, clicked: set(), front)
    assert isinstance(got, GameNotInFront) and when < 40


def test_a_builder_battle_that_hangs_is_ended_by_hand(make_game, monkeypatch):
    from farmbot.game import T

    got, _, clicked = _lost_battle(make_game, monkeypatch, lambda t, clicked: (
        {T.BB_RETURN_HOME} if T.END_BATTLE in clicked else {T.END_BATTLE}))
    assert got.screen == "result" and clicked == [T.END_BATTLE]
    got, _, _ = _lost_battle(make_game, monkeypatch, lambda t, clicked: set())
    assert isinstance(got, builder.BuilderError)


def test_an_obstructed_layout_window_that_stays_doesnt_hold_the_search_for_ever(make_game, monkeypatch):
    from conftest import blank_screen
    from farmbot.tasks import village

    game, _ = make_game(lambda d: blank_screen())
    monkeypatch.setattr(village, "attack_despite_obstructed_layout", lambda g: g.wait(1.0) or True)
    monkeypatch.setattr(game, "find", lambda name, *a, **k: None)
    start = game.clock()
    assert not builder._opponent_found(game, seconds=30)
    assert game.clock() - start < 40


@pytest.mark.parametrize("name, home", [
    ("bb_ready.webp", False), ("bb_mixed.webp", False), ("bb_rocky.webp", False), ("bb_copter.webp", False),
    ("bb_stage2.webp", False), ("bb_village.webp", True)])
def test_a_builder_battle_never_looks_like_the_builder_base(real_vision, name, home):
    from farmbot.game import T

    game, _ = _game(real_vision, lambda d: fixture(name))
    game.refresh()
    assert (game.find(T.BB_BATTLE) is not None) is home


COLLECTOR = (890, 1320)  # an elixir collector's bubble, where a computer's view has the cart's tag


class Shore:
    """A phone's zoomed-out builder base: the cart is by the dock, above what the screen shows."""

    phone_name = "a phone"
    SIZE = (773, 1718)
    CORNER = (228, 1550)  # as far right and down as the view goes

    def __init__(self, library, cart_picture, start=(150, 1200)):
        rng = np.random.default_rng(3)
        self.map = cv2.resize(rng.integers(0, 256, (120, 200, 3), np.uint8), (1946, 2323), interpolation=cv2.INTER_CUBIC)
        self.collect, self.close = (library.get(name)[0][1] for name in (T.BB_CART_COLLECT, T.CLOSE))
        self.title = library.get(T.BB_CART_TITLE)[0][1]
        self.cart = dict(library.get(T.BB_CART_WORLD))[cart_picture]
        if cart_picture != T.BB_CART_WORLD:  # smaller than its picture, with snow falling over it
            self.cart = cv2.resize(self.cart, None, fx=0.86, fy=0.86, interpolation=cv2.INTER_AREA)
            cv2.circle(self.cart, (45, 12), 5, (235, 235, 235), -1)
        self._put(self.map, self.cart, 1050, 850)
        self._put(self.map, library.get(T.BB_COLLECT_ELIXIR)[0][1], *COLLECTOR)
        self.start = self.x, self.y = start
        self.filled, self.window, self.opened, self.collected = cart_picture == T.BB_CART_WORLD, False, 0, 0
        self.lost_taps = 0  # how many taps on the cart do nothing
        self.lost_collect = False

    @staticmethod
    def _put(on, picture, x, y):
        on[y:y + picture.shape[0], x:x + picture.shape[1]] = picture

    def screenshot(self):
        h, w = self.SIZE
        screen = self.map[self.y:self.y + h, self.x:self.x + w].copy()
        if self.window:
            screen[60:700, 300:1400] = 200
            self._put(screen, self.close, 1320, 70)
            if self.title is not None:
                self._put(screen, self.title, 760, 70)
            button = self.collect if self.filled else cv2.cvtColor(
                cv2.cvtColor(self.collect, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
            self._put(screen, button, 1150, 640)
        return screen

    def tap(self, x, y):
        if self.window:
            if self.filled and y > 600 and not self.lost_collect:
                self.filled, self.collected = False, self.collected + 1
            elif y < 150:
                self.window = False
        elif abs(x + self.x - 1090) < 45 and abs(y + self.y - 880) < 40:
            if self.lost_taps:
                self.lost_taps -= 1
            else:
                self.window, self.opened = True, self.opened + 1

    def swipe(self, x1, y1, x2, y2, ms=300):
        assert not self.window
        h, w = self.SIZE
        self.x = int(np.clip(self.x - (x2 - x1), 0, self.map.shape[1] - w))
        self.y = int(np.clip(self.y - (y2 - y1), 0, self.map.shape[0] - h))


@pytest.mark.parametrize("picture", [T.BB_CART_WORLD, f"{T.BB_CART_WORLD}/empty"])
def test_a_phone_looks_for_the_elixir_cart_by_the_dock_and_comes_back(picture):
    clock, library = FakeClock(), TemplateLibrary("templates")
    shore = Shore(library, picture)
    game = Game(shore, Vision(library), rng=random.Random(1), clock=clock, sleep=clock.sleep, ui_scale=1.19)
    game.zoom_out = lambda *a, **k: None
    assert builder._cart_tags(game, game.refresh(), builder.CART_AREA)  # the collector's
    full = picture == T.BB_CART_WORLD
    assert builder.collect_elixir_cart(game) is full
    assert shore.opened == 1 and shore.collected == full and not shore.window
    assert abs(shore.x - shore.start[0]) <= VIEW_NEAR and abs(shore.y - shore.start[1]) <= VIEW_NEAR


def test_the_elixir_cart_is_found_after_the_player_moved_the_map():
    clock, library = FakeClock(), TemplateLibrary("templates")
    shore = Shore(library, T.BB_CART_WORLD, start=(150, 200))  # the cart behind the row of buttons
    shore.lost_taps = 1
    game = Game(shore, Vision(library), rng=random.Random(1), clock=clock, sleep=clock.sleep, ui_scale=1.19)
    game.zoom_out = lambda *a, **k: None
    game.refresh()
    assert builder.collect_elixir_cart(game)
    assert shore.opened == 1 and shore.collected == 1 and not shore.window
    # Left at the view the builder base opens on, not at the moved one.
    assert abs(shore.x - Shore.CORNER[0]) <= VIEW_NEAR and abs(shore.y - 1200) <= VIEW_NEAR


@pytest.mark.parametrize("missing_title", [True, False])
def test_a_different_collect_or_a_lost_collect_tap_is_not_counted(missing_title):
    clock, library = FakeClock(), TemplateLibrary("templates")
    shore = Shore(library, T.BB_CART_WORLD)
    if missing_title:
        shore.title = None
    else:
        shore.lost_collect = True
    game = Game(shore, Vision(library), clock=clock, sleep=clock.sleep, ui_scale=1.19)
    game.zoom_out = lambda *a, **k: None
    assert builder.collect_elixir_cart(game) is None
    assert shore.opened == 1 and not shore.collected and not shore.window


def test_cart_button_remeasures_a_grey_collect_missed_at_its_remembered_size():
    library = TemplateLibrary("templates")
    shore = Shore(library, T.BB_CART_WORLD)
    shore.window, shore.filled = True, False
    shore.collect = cv2.resize(shore.collect, None, fx=1.1, fy=1.1, interpolation=cv2.INTER_CUBIC)
    game = Game(shore, Vision(library), ui_scale=1.19)
    screen = game.refresh()
    game.vision.adaptive = False  # no adaptive retries after a previous miss
    assert not game.find(T.BB_CART_COLLECT, threshold=0.8)
    button = builder._phone_cart_button(game)
    assert button and not builder._is_green(screen, button)


def test_the_boat_narrows_the_search_but_doesnt_replace_the_cart():
    library = TemplateLibrary("templates")
    shore = Shore(library, T.BB_CART_WORLD)
    game = Game(shore, Vision(library), ui_scale=1.19)
    boat = library.get(T.BB_BUILDER_BOAT)[0][1]
    cart = cv2.resize(shore.cart, None, fx=1.25, fy=1.25)
    screen = game.refresh()
    Shore._put(screen, cv2.resize(boat, None, fx=1.9, fy=1.9), 1140, 102)
    assert builder._dock_cart(game) is None
    Shore._put(screen, cart, 850, 195)  # zoomed in more than the ordinary search allows
    assert builder.cart_world(game) is None
    found = builder._dock_cart(game)
    assert found and abs(found.x - 902) < 5 and abs(found.y - 229) < 5
