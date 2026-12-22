"""Clan war attacks: the war's screens (real MuMu screenshots) and the attacks made through them."""

from datetime import datetime, timedelta
from pathlib import Path

import cv2
import pytest

from farmbot import screens
from farmbot.bot import Bot
from farmbot.config import Config
from farmbot.game import Game
from farmbot.tasks import war
from farmbot.vision import TemplateLibrary, Vision

from conftest import FakeClock, FakeDevice, fixture

TEMPLATES = Path(war.__file__).resolve().parents[2] / "templates"


def _game(screen_of, on_tap=None):
    device, clock = FakeDevice(screen_of, on_tap), FakeClock()
    game = Game(device, Vision(TemplateLibrary(TEMPLATES), default_threshold=0.85), sleep=clock.sleep, clock=clock)
    return game, device


def _still(name):
    screen = fixture(name)
    game, device = _game(lambda d: screen)
    game.refresh()
    return game, device


def _greyed(screen, x0, y0, x1, y1):
    box = screen[y0:y1, x0:x1]
    screen[y0:y1, x0:x1] = cv2.cvtColor(cv2.cvtColor(box, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
    return screen


@pytest.mark.parametrize("name, stars", [("war_panel_new.png", 0), ("war_panel_1star.png", 1),
                                         ("war_panel_2stars.png", 2), ("war_panel_3stars.png", 3)])
def test_a_bases_stars_are_read_from_its_panel(name, stars):
    game, _ = _still(name)
    assert war.panel_open(game) and war.stars(game.screen) == stars
    assert war.attack_button(game) is not None  # orange: it can be attacked


def test_a_greyed_attack_button_is_not_tapped():
    screen = _greyed(fixture("war_panel_new.png").copy(), 596, 720, 752, 782)
    game, _ = _game(lambda d: screen)
    game.refresh()
    assert war.attack_button(game) is None


def test_the_war_map_is_known_and_left_for_home():
    for name in ("war_enemy_map.png", "war_home_map.png", "war_preparation.png", "war_panel_new.png"):
        game, _ = _still(name)
        assert screens.identify(game, refresh=False) is screens.Screen.WAR, name
    state = {"home": False}
    war_map, home = fixture("war_enemy_map.png"), fixture("home_war_button.png")
    game, device = _game(lambda d: home if state["home"] else war_map,
                         on_tap=lambda x, y: state.update(home=x < 160 and y > 780))
    assert screens.settle(game) is screens.Screen.HOME
    assert len(device.taps) == 1  # Return Home, bottom left


def test_battle_day_is_told_from_preparation_day():
    assert war.battle_day(_still("war_enemy_map.png")[0])
    assert not war.battle_day(_still("war_preparation.png")[0])


def test_only_the_home_map_is_switched_to_the_enemys():
    game, device = _still("war_enemy_map.png")
    war.show_enemy_map(game)
    assert device.taps == []
    game, device = _still("war_home_map.png")
    war.show_enemy_map(game)
    assert len(device.taps) == 1 and device.taps[0][0] > 1000  # the side button


def test_the_war_army_then_the_question_are_answered_on_their_own_buttons():
    # The army's Attack!, then Confirm Attack's green Attack! (a tap beside the question closes it).
    state = {"at": "army"}
    shots = {"army": fixture("war_army.png"), "confirm": fixture("war_confirm.png"), "battle": fixture("scout.webp")}

    def tap(x, y):
        if state["at"] == "army" and 900 < x < 1095 and 670 < y < 715:
            state["at"] = "confirm"
        elif state["at"] == "confirm":
            state["at"] = "battle" if 606 < x < 826 and 532 < y < 628 else "army"

    game, device = _game(lambda d: shots[state["at"]], on_tap=tap)
    assert war.to_battle(game)
    assert len(device.taps) == 2


class FakeWar:
    """A war whose panel steps through the bases: each base's panel is a real
    panel screenshot (by its stars) with its number drawn over the title."""

    PANELS = {0: "war_panel_new.png", 1: "war_panel_1star.png", 2: "war_panel_2stars.png", 3: "war_panel_3stars.png"}

    def __init__(self, stars, at, battle_day=True, greyed=()):
        self.stars, self.at, self.greyed = list(stars), at, set(greyed)
        self.where = "home"
        self.map = fixture("war_enemy_map.png" if battle_day else "war_preparation.png")
        self.home = fixture("home_war_button.png")
        self.attacked = []

    def screen(self, device):
        if self.where == "home":
            return self.home
        if self.where == "map":
            return self.map
        screen = fixture(self.PANELS[self.stars[self.at - 1]]).copy()
        r = war.TITLE
        screen[r.y:r.y + r.h, r.x:r.x + r.w] = 40
        cv2.putText(screen, f"{self.at}. base", (r.x + 150, r.y + 26), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (40, 90, 240), 2)
        if self.at in self.greyed:
            _greyed(screen, 560, 700, 860, 790)
        return screen

    def tap(self, x, y):
        def near(p):
            return abs(x - p[0]) < 40 and abs(y - p[1]) < 40

        if self.where == "home":
            if x < 220 and 440 < y < 700:
                self.where = "map"
        elif x < 160 and y > 780:
            self.where = "home"
        elif self.where == "map":
            self.where = "panel"  # (the recommended target, or any base)
        elif near(war.PREVIOUS):
            self.at = max(self.at - 1, 1)
        elif near(war.NEXT):
            self.at = min(self.at + 1, len(self.stars))
        elif 560 < x < 860 and 700 < y < 790 and self.at not in self.greyed:
            self.attacked.append(self.at)
            self.greyed.add(self.at)
            self.stars[self.at - 1] = 3
            self.where = "battle"


def _war(monkeypatch, fake, attacks_left=2):
    game, device = _game(fake.screen, on_tap=fake.tap)
    left = [attacks_left]

    def battle(g, cfg, for_stars=False, war_map=False):
        assert for_stars and war_map
        left[0] -= 1
        if left[0] <= 0:
            fake.greyed.update(range(1, len(fake.stars) + 1))  # no attacks left: every Attack! is grey
        fake.where = "map"

    monkeypatch.setattr(war, "to_battle", lambda g: fake.where == "battle")
    monkeypatch.setattr(war.attack, "attack", battle)
    return game, device


def test_every_base_is_walked_and_its_stars_read(monkeypatch):
    fake = FakeWar([3, 2, 0, 1, 0, 3], at=4)
    fake.where = "map"
    game, _ = _war(monkeypatch, fake)
    game.refresh()
    assert war.open_panel(game)
    bases, anchor = war.survey(game)
    assert [b.stars for b in bases] == [3, 2, 0, 1, 0, 3] and anchor == 4
    assert fake.at == 6  # left on the last base


def test_both_war_attacks_go_on_the_nearest_unstarred_bases(monkeypatch):
    fake = FakeWar([3, 2, 0, 1, 0, 3, 0], at=4)
    game, _ = _war(monkeypatch, fake)
    assert war.attacks(game, Config()) == 2
    assert fake.attacked == [5, 3]  # from the recommended target (4): below, then above
    assert fake.where == "home"


def test_from_the_bottom_with_starred_bases_allowed(monkeypatch):
    fake = FakeWar([3, 2, 0, 1, 0, 3, 2], at=4)
    game, _ = _war(monkeypatch, fake)
    cfg = Config()
    cfg.war.target, cfg.war.max_stars = "bottom", 2
    assert war.attacks(game, cfg) == 2
    assert fake.attacked == [7, 5]


def test_a_dry_run_attacks_nothing(monkeypatch):
    fake = FakeWar([3, 0, 0], at=2)
    game, _ = _war(monkeypatch, fake)
    assert war.attacks(game, Config(), dry_run=True) == 0
    assert fake.attacked == [] and fake.where == "home"


def test_nothing_happens_on_preparation_day_or_without_a_war(monkeypatch):
    fake = FakeWar([0, 0, 0], at=2, battle_day=False)
    game, device = _war(monkeypatch, fake)
    assert war.attacks(game, Config()) == 0
    assert fake.attacked == [] and fake.where == "home" and len(device.taps) == 2  # in, and out again
    no_war = fixture("home_no_gravestones.png")
    game, device = _game(lambda d: no_war)
    monkeypatch.setattr(war.screens, "settle", lambda g: screens.Screen.HOME)
    assert war.attacks(game, Config()) == 0 and device.taps == []


def test_no_base_left_to_attack_and_no_attacks_left(monkeypatch):
    fake = FakeWar([3, 2, 1], at=2)
    game, _ = _war(monkeypatch, fake)
    assert war.attacks(game, Config()) == 0 and fake.attacked == []  # none unstarred
    fake = FakeWar([3, 0, 0], at=2, greyed={1, 2, 3})  # both attacks used: every Attack! is grey
    game, _ = _war(monkeypatch, fake)
    assert war.attacks(game, Config()) == 0 and fake.attacked == []


def test_a_base_this_account_already_attacked_is_passed_over(monkeypatch):
    fake = FakeWar([3, 0, 0, 0], at=2, greyed={2})
    game, _ = _war(monkeypatch, fake, attacks_left=1)
    assert war.attacks(game, Config()) == 1
    assert fake.attacked == [3]


def test_the_bot_looks_at_the_war_every_half_hour(make_game, monkeypatch):
    game, _ = make_game(lambda d: None)
    cfg = Config()
    now = [datetime(2026, 11, 10, 12)]
    bot = Bot(game, cfg, now=lambda: now[0])
    calls = []
    monkeypatch.setattr(war, "attacks", lambda g, c: calls.append(1) or 2)
    monkeypatch.setattr(game, "zoom_out", lambda **k: None)
    bot.war_attacks()
    assert not calls  # off unless switched on
    cfg.war.enabled = True
    bot.war_attacks()
    bot.war_attacks()
    assert len(calls) == 1 and bot.session["war"] == 2
    now[0] += timedelta(minutes=31)
    bot.war_attacks()
    assert len(calls) == 2


def test_a_war_battles_result_is_left_by_its_war_map_button():
    game, _ = _still("war_result.png")
    assert screens.identify(game, refresh=False) is screens.Screen.RESULTS
    state = {"at": 0}
    shots = [fixture("war_result.png"), fixture("war_enemy_map.png"), fixture("home_war_button.png")]

    def tap(x, y):
        if state["at"] == 0 and 480 < x < 700 and 740 < y < 820:  # War Map
            state["at"] = 1
        elif state["at"] == 1 and x < 160 and y > 780:  # Return Home
            state["at"] = 2

    game, device = _game(lambda d: shots[state["at"]], on_tap=tap)
    assert screens.settle(game) is screens.Screen.HOME and len(device.taps) == 2


def test_the_war_button_is_found_though_its_swords_clash_now_and_then():
    # While attacks are left the swords move for a moment: a look that falls on it is made again.
    home, war_map = fixture("home_war_button.png"), fixture("war_enemy_map.png")
    clash = home.copy()
    clash[530:580, 55:100] = clash[530:580, 55:100][::-1, ::-1]
    state = {"looks": 0, "open": False}

    def screen(device):
        state["looks"] += 1
        return war_map if state["open"] else clash if state["looks"] <= 3 else home

    game, device = _game(screen, on_tap=lambda x, y: state.update(open=True))
    assert war.open_war(game) and len(device.taps) == 1


def test_the_war_isnt_opened_when_the_button_shows_no_attacks(caplog):
    # No red badge on the war button: both attacks made, or it isn't battle day.
    home = fixture("home_war_no_badge.png")
    game, device = _game(lambda d: home)
    with caplog.at_level("INFO"):
        assert war.attacks(game, Config()) == 0
    assert device.taps == [] and "no attacks to make" in caplog.text


def test_with_one_attack_left_the_bot_stops_after_it(monkeypatch, caplog):
    # The game greys every Attack! once the last attack is made; the bases left aren't each tried.
    fake = FakeWar([0, 0, 0, 0, 0, 0], at=3)
    game, device = _war(monkeypatch, fake, attacks_left=1)
    with caplog.at_level("INFO"):
        assert war.attacks(game, Config()) == 1
    assert fake.attacked == [3] and fake.where == "home"
    assert "already attacked" not in caplog.text and "no attacks left" in caplog.text


def test_a_base_that_was_only_tapped_isnt_taken_for_the_recommended_one(monkeypatch, caplog):
    # No "Recommended target" on the part of the map showing: the lowest qualifying base is taken.
    fake = FakeWar([0, 0, 3, 0, 3], at=1)
    fake.map = fixture("war_enemy_map.png").copy()
    fake.map[470:500, 780:960] = fake.map[440:470, 780:960]  # (the label painted out)
    game, _ = _war(monkeypatch, fake, attacks_left=1)
    with caplog.at_level("INFO"):
        assert war.attacks(game, Config()) == 1
    assert fake.attacked == [4] and "no recommended target" in caplog.text


def test_the_real_grey_attack_button_with_no_attacks_left():
    game, _ = _still("war_panel_no_attacks.png")
    assert war.panel_open(game) and war.stars(game.screen) == 1
    assert war.attack_button(game) is None


def test_a_war_bases_red_line_is_used_though_no_grass_lies_beyond_it(make_game):
    # The war map's ground ends at the line (rock and lava outside): judged by the ground
    # around it, as in a village, the line was thrown away and troops went on fixed lines.
    from farmbot.tasks import attack

    screen = fixture("war_base.png")
    game, _ = make_game(lambda d: screen)
    cfg = Config()
    edges, center = attack.deploy_edges(game, cfg, war_map=True)
    fixed = attack.fixed_lines(screen.shape[1], cfg)
    assert center is not None
    assert all(edges[s] != fixed[s] and len(edges[s]) >= cfg.redline.min_side_points for s in cfg.attack.sides)
