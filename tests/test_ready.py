"""The army looked at before a war or ranked attack: what the army window says (real screenshots), what's made again,
what the player is told, and the wait for Clan Castle troops."""

from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from farmbot import plan
from farmbot.armybar import Card
from farmbot.attackparts import bar
from farmbot.bot import Bot
from farmbot.botparts import wars
from farmbot.config import Config
from farmbot.device import DeviceError
from farmbot.game import Game
from farmbot.tasks import attack, clan, ranked, ready, recipes, war
from farmbot.tasks.ready import Look
from farmbot.vision import TemplateLibrary, Vision

from conftest import FakeClock, FakeDevice, fixture

TEMPLATES = Path(ready.__file__).resolve().parents[2] / "templates"
NOW = datetime(2026, 11, 12, 12)
DRAGONS, VALKYRIES = ((4000059, 10), (26000028, 11), (4000091, 3)), ((4000012, 37), (26000010, 10), (4000091, 3))
FULL = {"troop": (300, 300), "spell": (11, 11), "siege": (3, 3), "hero": (4, 4)}


def _read(screen):
    device, clock = FakeDevice(lambda d: screen), FakeClock()
    game = Game(device, Vision(TemplateLibrary(TEMPLATES), default_threshold=0.85), sleep=clock.sleep, clock=clock)
    game.refresh()
    return ready.read(game), device


# -- what the army window says ------------------------------------------------
@pytest.mark.parametrize("name, rows, units, asleep, castle", [
    # The war's own army window: two heroes upgrading, and a castle whose labels say 45/45 with every card faded.
    ("war_army.png", {**FULL, "hero": (2, 4)}, DRAGONS, False, False),
    ("castle_empty/army_full.png", FULL, ((4000059, 10), (26000035, 11), (4000091, 3)), False, False),
    ("castle_empty/army_empty.png", FULL, ((4000059, 10), (26000035, 11), (4000091, 3)), False, False),
    ("castle_empty/army_request_open.png", {**FULL, "troop": (296, 300), "spell": (10, 11)}, VALKYRIES, False, False),
    ("castle_empty/army_cooldown.png", FULL, None, False, True),  # (a unit with no picture: the rest is still read)
    ("army_window_2026.webp", {**FULL, "troop": (352, 352), "siege": (1, 3)}, ..., False, True),  # (one spell there)
    ("super_army.png", {**FULL, "siege": (1, 3), "hero": (1, 4)}, None, True, False)])
def test_the_army_window_is_read_without_a_tap(name, rows, units, asleep, castle):
    look, device = _read(fixture(name))
    assert look.rows == rows and look.asleep is asleep and look.castle is castle
    assert units is ... or look.units == units
    assert device.taps == []


@pytest.mark.parametrize("name", ["ranked_confirm.png", "castle_empty/village.png", "castle_empty/remove.png"])
def test_a_screen_that_cant_be_read_says_nothing(name):
    look, device = _read(fixture(name))
    assert look == Look() and look.missing() == [] and device.taps == []


def test_a_label_read_only_in_part_is_not_known():
    screen = fixture("war_army.png")
    screen[285:310, 540:572] = (55, 72, 108)  # the troops' "300/": painted over
    look, _ = _read(screen)
    assert "troop" not in look.rows and look.missing() == []


# -- in words -----------------------------------------------------------------
def test_whats_missing_is_told_and_room_no_unit_fits_isnt():
    assert Look(FULL, DRAGONS, castle=True).missing() == []
    assert Look({**FULL, "troop": (296, 300), "spell": (10, 11), "siege": (1, 3)}).missing() == []
    said = Look({"troop": (240, 300), "spell": (7, 11), "siege": (0, 3), "hero": (2, 4)}, asleep=True,
                castle=False).missing()
    assert len(said) == 6 and "240 of 300" in said[0] and "2 of 4 heroes" in said[4] and "empty" in said[5]
    assert Look().missing() == []


def test_what_the_settings_leave_in_the_bar_is_told():
    cfg = Config().attack
    cfg.use_siege, cfg.spells = True, "auto"
    look = Look(FULL, VALKYRIES)
    assert look.left_out(cfg) == []
    cfg.use_siege, cfg.spells = False, "bat"
    assert len(look.left_out(cfg)) == 2
    assert len(Look(FULL, DRAGONS).left_out(cfg)) == 1  # (its spells are Bat Spells)


def test_an_army_that_isnt_the_strategys_is_told():
    from farmbot import strategies

    cfg = strategies.applied(Config().attack, strategies.named("TH10-12 War: Electro Dragon spam"))
    cfg.use_siege = True
    assert Look(FULL, DRAGONS).left_out(cfg) == []
    assert "Electro Dragon spam" in Look(FULL, VALKYRIES).left_out(cfg)[0]


def test_another_army_is_told_by_its_units_or_else_by_how_full_it_is():
    was = Look(FULL, DRAGONS, castle=True)
    assert not was.differs(Look(FULL, DRAGONS[::-1], castle=False)) and Look(FULL, VALKYRIES).differs(was)
    assert not Look(FULL).differs(was) and Look({"troop": (200, 300)}).differs(was) and not Look().differs(was)


# -- the bot ------------------------------------------------------------------
class Farm:
    """A farm on battle day with ``hours`` of the war left and both attacks to make. ``looks``: what the army window
    shows at each look (the last again and again)."""

    def __init__(self, make_game, monkeypatch, looks, hours=12.0, recipe="", requests=True):
        game, _ = make_game(lambda d: None)
        cfg = Config()
        cfg.war.enabled, cfg.clan.request_troops = True, requests
        cfg.attack.recipe, cfg.attack.use_siege = recipe, True
        self.now, self.ends, self.looks = NOW, NOW + timedelta(hours=hours), list(looks)
        self.made, self.fought, self.told, self.clock_reads, self.uses = [], [], [], True, True
        self.bot = bot = Bot(game, cfg, now=lambda: self.now)
        bot._account = "Ava"
        bot.status = lambda *a: None
        bot.notifier.send = lambda title, text="", **k: self.told.append((title, text))
        monkeypatch.setattr(game, "zoom_out", lambda **k: None)
        monkeypatch.setattr(game, "refresh", lambda **k: None)
        monkeypatch.setattr(wars.screens, "settle", lambda g: self.made.append("settled"))
        monkeypatch.setattr(war, "attacks_to_make", lambda g: True)
        monkeypatch.setattr(war, "war_button", lambda g: "button")
        monkeypatch.setattr(war, "time_left", lambda g, b: self.ends - self.now if self.clock_reads else None)
        monkeypatch.setattr(war, "attacks", lambda g, c: self.fought.append(self.now) or 2)
        monkeypatch.setattr(recipes, "use_recipe", lambda g, name: self.made.append(name) or self.uses)
        monkeypatch.setattr(ready, "look", self.look)

    def look(self, game):
        found = self.looks.pop(0) if len(self.looks) > 1 else self.looks[0]
        if isinstance(found, Exception):
            raise found
        return found

    def visit(self, minutes=0):
        """A round's look at the war ``minutes`` later; whether its attacks were made."""
        self.now += timedelta(minutes=minutes)
        before = len(self.fought)
        self.bot.war_attacks()
        return len(self.fought) > before


GOOD, EMPTY = Look(FULL, DRAGONS, castle=True), Look(FULL, DRAGONS, castle=False)


@pytest.mark.parametrize("found", [None, Look(), GOOD, ValueError("an odd screen"),
                                   Look({**FULL, "troop": (100, 300), "hero": (1, 4)}, asleep=True, castle=True)])
def test_whatever_the_look_says_or_doesnt_the_war_is_fought(make_game, monkeypatch, found):
    farm = Farm(make_game, monkeypatch, [found])
    assert farm.visit() and farm.bot._war_misses == 0
    assert farm.made == (["settled"] if isinstance(found, Exception) else [])  # (nothing left open over the village)


def test_a_device_that_went_ends_the_round_as_ever(make_game, monkeypatch):
    farm = Farm(make_game, monkeypatch, [DeviceError("gone")])
    with pytest.raises(DeviceError):
        farm.visit()


def test_an_army_changed_since_it_was_made_is_made_again_once(make_game, monkeypatch):
    farm = Farm(make_game, monkeypatch, [GOOD, GOOD, Look(FULL, VALKYRIES, castle=True), GOOD], recipe="Ava's dragons")
    farm.bot._recipe_done = "Ava's dragons"  # (farming's too, made a while ago: not known to be there still)
    assert farm.visit() and farm.made == ["Ava's dragons"]
    assert farm.visit(60) and farm.made == ["Ava's dragons"]  # (as it was made)
    assert farm.visit(60) and farm.made == ["Ava's dragons"] * 2
    assert farm.visit(60) and farm.made == ["Ava's dragons"] * 2


def test_a_look_that_read_nothing_is_nothing_to_go_by(make_game, monkeypatch):
    farm = Farm(make_game, monkeypatch, [Look()], recipe="Ava's dragons")
    assert farm.visit() and farm.bot._armies_seen == {}


def test_a_recipe_smaller_than_the_camps_isnt_made_again_and_again(make_game, monkeypatch):
    small = Look({**FULL, "troop": (200, 300)}, ((4000059, 6),), castle=True)
    farm = Farm(make_game, monkeypatch, [small], recipe="Ava's dragons")
    assert [farm.visit(60) for _ in range(3)] == [True] * 3 and farm.made == ["Ava's dragons"]
    assert len(farm.told) == 1 and "200 of 300" in farm.told[0][1]  # (told once a day)


def test_an_army_that_couldnt_be_made_is_told(make_game, monkeypatch):
    farm = Farm(make_game, monkeypatch, [GOOD], recipe="Ava's dragons")
    farm.uses = False  # (no such recipe in the game)
    assert farm.visit() and "Ava's dragons" in farm.told[0][1]
    assert farm.bot._armies_seen == {}  # (what's there isn't that army: nothing to go by)


def test_without_an_army_of_its_own_none_is_made(make_game, monkeypatch):
    farm = Farm(make_game, monkeypatch, [GOOD, Look(FULL, VALKYRIES, castle=True)])
    assert farm.visit() and farm.visit(60) and farm.made == [] and farm.told == []


def test_the_player_is_told_what_was_missing(make_game, monkeypatch, caplog):
    farm = Farm(make_game, monkeypatch, [Look({**FULL, "hero": (2, 4)}, DRAGONS, castle=False)], requests=False)
    with caplog.at_level("INFO"):
        assert farm.visit()
    assert "2 of 4 heroes" in caplog.text
    (title, text), = farm.told
    assert title.startswith("Clan war") and "2 of 4 heroes" in text and "Clan Castle is empty" in text


def test_a_recipe_that_breaks_is_tried_again_soon_and_fought_without_in_the_end(make_game, monkeypatch):
    farm = Farm(make_game, monkeypatch, [GOOD], recipe="Ava's dragons")
    monkeypatch.setattr(recipes, "use_recipe", lambda g, name: (_ for _ in ()).throw(ValueError("odd")))
    for _ in range(wars.WAR_MISSES):
        with pytest.raises(ValueError):
            farm.visit(5)
    assert not farm.fought and farm.visit(30)


# -- waiting for the Clan Castle ----------------------------------------------
def test_an_empty_castle_is_waited_for_and_then_fought_without(make_game, monkeypatch):
    farm = Farm(make_game, monkeypatch, [EMPTY])
    assert not farm.visit() and farm.bot._castle_awaited()
    assert farm.bot._war_next["Ava"] == (NOW + wars.CASTLE_LOOK, wars.RETRY)  # (closed meanwhile, it's back for it)
    assert not farm.visit(5) and not farm.visit(5) and not farm.visit(10)
    assert farm.visit(10) and farm.now == NOW + wars.CASTLE_WAIT and not farm.bot._castle_awaited()
    assert farm.visit(60)  # (another attack left: not waited for again in this war)
    farm.ends += timedelta(hours=48)
    assert not farm.visit(60)  # the next war


def test_troops_that_came_end_the_wait(make_game, monkeypatch):
    farm = Farm(make_game, monkeypatch, [EMPTY, GOOD, EMPTY])
    assert not farm.visit() and farm.visit(10) and not farm.bot._castle_awaited()
    assert farm.visit(30)  # (used in the first attack: the second doesn't wait)


def _stops(cfg):
    cfg.bot.max_attacks = 10


def _full(cfg):
    cfg.bot.stop_when_full = ["gold"]


def _limit(cfg):
    cfg.schedule.daily_attacks_max = 20


def _hours(cfg):
    cfg.schedule.enabled, cfg.schedule.active_hours = True, [11, 12]
    cfg.schedule.active_hours = [h for h in range(24) if h != 12]


def _closes(cfg):
    cfg.upgrade.enabled = cfg.upgrade.wake_up = True


def _builder(cfg):
    cfg.bot.mode = "builder"


@pytest.mark.parametrize("change", [_stops, _full, _limit, _hours, _closes, _builder])
def test_a_farm_that_may_not_be_there_later_doesnt_wait(make_game, monkeypatch, change):
    farm = Farm(make_game, monkeypatch, [EMPTY])
    change(farm.bot.config)
    assert farm.visit() and not farm.bot._castle_awaited()


@pytest.mark.parametrize("how", [dict(hours=3.4), dict(requests=False)])
def test_little_time_or_nobody_asked_for_troops_isnt_waited_for(make_game, monkeypatch, how):
    assert Farm(make_game, monkeypatch, [EMPTY], **how).visit()


def test_an_unread_clock_or_castle_isnt_waited_for(make_game, monkeypatch):
    farm = Farm(make_game, monkeypatch, [EMPTY])
    farm.clock_reads = False
    assert farm.visit()
    assert Farm(make_game, monkeypatch, [Look(FULL, DRAGONS)]).visit()


def test_farming_leaves_the_castle_for_the_war_attack(monkeypatch):
    cards = [Card(x, x + 90, 0, 100, kind, 90.0) for x, kind in ((0, "troop"), (100, "castle"), (200, "single"),
                                                                    (300, "siege"))]  # (it takes the troops along)
    monkeypatch.setattr(bar.armybar, "find_cards", lambda screen, cfg: cards)
    cfg = Config()
    cfg.attack.use_siege = True
    game = SimpleNamespace(refresh=lambda: None, castle_awaited=True)
    assert [c.kind for c in bar._bar_cards(game, cfg)] == ["troop", "single"]
    game.castle_awaited = False
    assert len(bar._bar_cards(game, cfg)) == 4


def test_a_battle_for_keeps_uses_the_castle(make_game, monkeypatch):
    game, _ = make_game(lambda d: None)
    game.castle_awaited = True
    monkeypatch.setattr(attack, "attack", lambda g, c, **k: g.castle_awaited)
    assert attack.attack_for_keeps(game, Config()) is False


def test_the_castle_isnt_emptied_for_a_request_while_its_waited_for(make_game, monkeypatch):
    farm = Farm(make_game, monkeypatch, [EMPTY])
    farm.bot.config.clan.empty_castle = True
    asked = []
    monkeypatch.setattr(clan, "request_from_army", lambda g, c: asked.append("emptied") or True)
    monkeypatch.setattr(clan, "request_troops", lambda g, c, close: asked.append("chat") or (True, None))
    farm.visit()
    farm.bot._next_request = None
    farm.bot._request_troops()
    farm.now += wars.CASTLE_WAIT
    farm.bot._next_request = None
    farm.bot._request_troops()
    assert asked == ["chat", "emptied"]


# -- ranked -------------------------------------------------------------------
def test_ranked_battles_look_once_and_never_wait(make_game, monkeypatch):
    farm = Farm(make_game, monkeypatch, [EMPTY])
    farm.bot.config.ranked.enabled = True

    def attacks(game, cfg, prepare=None, back=None):
        prepare()
        farm.fought.append("ranked")
        return 3

    monkeypatch.setattr(ranked, "attacks", attacks)
    farm.bot.ranked_attacks()
    assert farm.fought == ["ranked"] and farm.told[0][0].startswith("Ranked") and not farm.bot._castle_awaited()


# -- a battle taken up again --------------------------------------------------
def test_whats_left_of_a_war_army_goes_in_where_the_rest_did(make_game, monkeypatch):
    game, _ = make_game(lambda d: np.zeros((920, 1177, 3), np.uint8))
    how = []

    def fight(g, cfg, **k):
        how.append(k.get("again"))
        g.star_plan = {"push": ["ne"]}
        if len(how) == 1:
            raise RuntimeError("a lost look")

    monkeypatch.setattr(attack, "attack", fight)
    monkeypatch.setattr(attack, "_still_on", lambda g: True)
    monkeypatch.setattr(attack, "reconnect", lambda g, look=True: False)
    attack.attack_for_keeps(game, Config(), war_map=True)
    assert how == [None, ["ne"]]


def test_the_battle_befores_side_is_not_kept(make_game, monkeypatch):
    game, _ = make_game(lambda d: np.zeros((920, 1177, 3), np.uint8))
    game.star_plan = {"push": ["sw"]}
    how = []

    def fight(g, cfg, **k):
        how.append(k.get("again"))
        if len(how) == 1:
            raise RuntimeError("before anything was planned")

    monkeypatch.setattr(attack, "attack", fight)
    monkeypatch.setattr(attack, "_still_on", lambda g: True)
    monkeypatch.setattr(attack, "reconnect", lambda g, look=True: False)
    attack.attack_for_keeps(game, Config(), war_map=True)
    assert how == [None, None]


def test_an_attack_taken_up_again_keeps_its_side(make_game, monkeypatch):
    game, _ = make_game(lambda d: np.zeros((920, 1177, 3), np.uint8))
    edges = {s: [(100, 100), (200, 200)] for s in ("nw", "ne", "sw", "se")}
    cfg = Config()
    cfg.human = type(cfg.human)()
    pushed = []

    class Done(Exception):
        pass

    def no_cards(g, c):
        pushed.append(g.star_plan["push"])
        raise Done

    monkeypatch.setattr(attack, "deploy_edges", lambda g, c, w=False: (
        setattr(g, "deploy_origins", dict.fromkeys(edges, "red line")), (edges, (500, 400)))[1])
    monkeypatch.setattr(attack, "read_army_and_base", lambda g, c: attack.BaseRead())
    monkeypatch.setattr(plan, "focus_sides", lambda *a, **k: ["nw"])
    monkeypatch.setattr(attack, "quakes_ready", lambda *a: False)
    monkeypatch.setattr(attack, "bar_fits", lambda *a: True)
    monkeypatch.setattr(attack, "_bar_cards", no_cards)
    for name in ("zoom_out", "look_around"):
        monkeypatch.setattr(game, name, lambda *a, **k: None)
    for again in (None, ["ne"]):
        with pytest.raises(Done):
            attack.attack(game, cfg, for_stars=True, again=again)
    assert pushed == [["nw"], ["ne"]]
