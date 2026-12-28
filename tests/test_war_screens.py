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
    monkeypatch.setattr(war, "attacks_to_make", lambda g: False)  # (the look at the army: tests/test_ready.py)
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


def test_the_war_bases_are_filled_each_hour_on_preparation_day(make_game, monkeypatch):
    from farmbot.tasks import war_donate

    game, _ = make_game(lambda d: None)
    cfg = Config()
    now = [datetime(2026, 12, 23, 1)]
    bot = Bot(game, cfg, now=lambda: now[0])
    calls, day, watching = [], [True], [False]
    button, left = ["there"], [timedelta(hours=20)]
    monkeypatch.setattr(game, "refresh", lambda: None)
    monkeypatch.setattr(war, "war_button", lambda g: button[0])
    monkeypatch.setattr(war, "time_left", lambda g, b: left[0])
    ahead = lambda: bot._war_donate_after[None] - now[0]  # noqa: E731
    spare = timedelta(minutes=5)

    def donate_to_all(g, c):
        calls.append(c)
        if not day[0]:
            raise war_donate.NotPreparationDay
        if watching[0]:
            raise war_donate.NotInWar
        return 3

    monkeypatch.setattr(war_donate, "donate_to_all", donate_to_all)
    monkeypatch.setattr(game, "zoom_out", lambda **k: None)
    bot.war_donations()
    assert not calls  # off unless switched on
    cfg.war.donate = True
    bot.war_donations()
    bot.war_donations()
    assert len(calls) == 1
    assert ahead() == timedelta(hours=1)
    now[0] += timedelta(hours=1)
    left[0] = timedelta(minutes=40)  # the last look of preparation day: the next war is what's left
    bot.war_donations()
    assert len(calls) == 2 and ahead() == timedelta(hours=24, minutes=40) + spare
    now[0] += ahead()
    day[0], left[0] = False, timedelta(hours=9)  # battle day: nothing until it's over
    bot.war_donations()
    assert len(calls) == 3 and ahead() == timedelta(hours=9) + spare
    now[0] += ahead()
    left[0] = None  # its clock unread
    bot.war_donations()
    assert len(calls) == 4 and ahead() == timedelta(hours=6) + spare
    now[0] += ahead()
    for there, clock in ((None, None), ("there", timedelta())):  # no war, or one that has ended: nothing is opened
        button[0], left[0] = there, clock
        bot.war_donations()
        assert len(calls) == 4 and ahead() == timedelta(hours=1)
        now[0] += ahead()
    # The next war, without this account: what's left of preparation day, and all of battle day.
    button[0], day[0], watching[0], left[0] = "there", True, True, timedelta(hours=1, minutes=58)
    calls.clear()
    bot.war_donations()
    assert len(calls) == 1 and ahead() == timedelta(hours=25, minutes=58) + spare
    now[0] += timedelta(hours=25)
    bot.war_donations()
    assert len(calls) == 1
    bot._account = "Max"  # another account has its own looks...
    bot.war_donations()
    bot._account = None  # ...and switching back brings none forward
    bot.war_donations()
    assert len(calls) == 2
    now[0] += ahead()
    bot.war_donations()
    assert len(calls) == 3


@pytest.mark.parametrize("name, hours, minutes", [
    ("home_centred_bob.webp", 20, 10), ("home_nov2026.webp", 19, 3), ("home_scenery_boat.png", 17, 32),
    ("home_slid_bob.webp", 20, 5), ("home_star_bonus_3.webp", 18, 36), ("home_star_bonus_done.webp", 18, 19),
    ("home_war_button.png", 5, 9), ("home_war_no_badge.png", 4, 30), ("home_war_ended.png", 0, 0)])
def test_the_war_buttons_clock_is_read(name, hours, minutes):
    game, _ = _still(name)
    assert war.time_left(game, war.war_button(game)) == timedelta(hours=hours, minutes=minutes)


@pytest.mark.parametrize("said, left", [
    ("1h58m", timedelta(hours=1, minutes=58)), ("2h", timedelta(hours=2)), ("45m12s", timedelta(minutes=45)),
    ("45m", timedelta(minutes=45)), ("24h", timedelta(hours=24)), ("71h5m", None), ("1h75m", None), ("1?58m", None),
    ("30s", None), ("", None),
    ("8m22m", None), ("Ended", timedelta()), ("?nded", None)])
def test_a_clock_that_makes_no_sense_isnt_used(monkeypatch, said, left):
    game, _ = _still("home_war_button.png")
    button = war.war_button(game)
    monkeypatch.setattr(war, "segment", lambda *a: list(said))
    monkeypatch.setattr(game.vision, "font",
                        lambda name: type("Said", (), {"classify": staticmethod(lambda c: (c, 0.0 if c == "?" else 1.0))}))
    assert war.time_left(game, button) == left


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


# -- between Attack! and the first troop -------------------------------------
def _on_the_way(monkeypatch, load, then=None, fails=0):
    """A war attack whose base takes ``load`` s to show once Confirm Attack is answered (``then``: the
    screen until then), and ``fails`` screenshots that fail meanwhile; what was fought, and the taps
    that came with the battle on screen."""
    fake = FakeWar([3, 0, 3], at=2)
    army, question, base = fixture("war_army.png"), fixture("war_confirm.png"), fixture("war_base.png")
    waiting = fixture(then) if then else army * 0
    state = {"since": None, "fails": fails, "again": then is None}
    fought, ending = [], []

    def at():
        if fake.where == "loading" and state["again"] and clock() - state["since"] >= load:
            fake.where = "base"
        return fake.where

    def screen(device):
        if at() == "loading" and state["fails"]:
            state["fails"] -= 1
            raise RuntimeError("no screenshot")
        return {"battle": army, "confirm": question, "loading": waiting, "base": base}.get(fake.where) \
            if fake.where in ("battle", "confirm", "loading", "base") else fake.screen(device)

    def tap(x, y):
        where = at()
        if where == "battle" and 900 < x < 1095 and 670 < y < 715:
            fake.where = "confirm"
        elif where == "confirm" and 606 < x < 826 and 532 < y < 628:
            fake.where, state["since"] = "loading", clock()
        elif where == "loading":
            state["again"], state["since"] = True, clock()  # Try Again
        elif where == "base":
            ending.append((x, y))
            fake.where = "map"  # (surrendered)
        elif where not in ("battle", "confirm"):
            fake.tap(x, y)

    def battle(g, cfg, **how):
        fought.append(fake.at)
        fake.greyed.update((1, 2, 3))
        fake.where = "map"

    game, _ = _game(screen, on_tap=tap)
    clock = game.clock
    monkeypatch.setattr(war.attack, "attack", battle)
    return game, fought, ending


@pytest.mark.parametrize("how", [{"load": 5}, {"load": 70}, {"load": 20, "then": "connection_error.webp"},
                                 {"load": 10, "fails": 2}])
def test_an_attack_thats_been_used_is_fought_however_long_its_base_takes(monkeypatch, how):
    # Confirm Attack uses up the attack: giving up on the base then ended the battle once it showed.
    game, fought, ending = _on_the_way(monkeypatch, **how)
    assert war.attacks(game, Config()) == 1
    assert fought == [2] and ending == []


def test_a_base_that_never_comes_is_given_up(monkeypatch):
    game, fought, _ = _on_the_way(monkeypatch, load=10_000)
    monkeypatch.setattr(war, "leave", lambda g: None)
    with pytest.raises(war.WarError, match="led to no battle"):
        war.attacks(game, Config())
    assert fought == [] and game.clock() < 400


def test_a_lost_connection_that_ends_in_the_village_isnt_waited_out():
    shots = {"lost": fixture("connection_error.webp"), "home": fixture("home_war_button.png")}
    state = {"at": "lost"}
    game, device = _game(lambda d: shots[state["at"]], on_tap=lambda x, y: state.update(at="home"))
    assert not war.to_battle(game) and len(device.taps) == 1 and game.clock() < 10


def test_a_base_a_clanmate_took_meanwhile_isnt_attacked(monkeypatch, caplog):
    fake = FakeWar([3, 0, 0, 0, 0], at=3)
    game, _ = _war(monkeypatch, fake, attacks_left=1)
    walked = war.survey

    def survey(g):
        found = walked(g)
        fake.stars[2] = 3  # (while the rest of the map was walked)
        return found

    monkeypatch.setattr(war, "survey", survey)
    with caplog.at_level("INFO"):
        assert war.attacks(game, Config()) == 1
    assert fake.attacked == [4] and "base 3 has 3 stars now" in caplog.text


@pytest.mark.parametrize("late, dropped", [((3,), ()), ((), (3,)), ((8, 12), ()), ((), (1, 6, 12))])
def test_a_slow_or_missed_arrow_doesnt_shift_the_bases(monkeypatch, late, dropped):
    # An arrow answered late looked like the end of the map, and every base after it was numbered one off.
    fake = FakeWar([3, 3, 3, 0, 3, 3, 3], at=4)
    game, device = _game(fake.screen)
    arrows, due = [0], []

    def tap(x, y):
        if fake.where != "panel" or not (235 < x < 300 or 880 < x < 945):
            return fake.tap(x, y)
        arrows[0] += 1
        if arrows[0] in dropped:
            return None
        if arrows[0] in late:
            return due.append((game.clock() + 1.5, x, y))
        return fake.tap(x, y)

    def screen(d):
        while due and game.clock() >= due[0][0]:
            fake.tap(*due.pop(0)[1:])
        return fake.screen(d)

    device.on_tap, device.screens = tap, screen
    fake.where = "map"
    game.refresh()
    war.open_panel(game)
    bases, at = war.survey(game)
    assert [b.stars for b in bases] == fake.stars and at == 4
    war.go_to(game, len(bases), 4)
    assert fake.at == 4
