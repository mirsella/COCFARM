"""Whether the army flies or walks: by the housing space it takes, not by its cards."""

from types import SimpleNamespace

import numpy as np
import pytest

from farmbot import buildings, commander, plan
from farmbot.armybar import Card
from farmbot.config import Config
from farmbot.game import T
from farmbot.tasks import attack

from conftest import fixture
from test_plan import _bar_860
from test_war_screens import _still


def kind_of(units, unknown=0):
    return plan.kind_by_space(units, unknown)


def test_a_mixed_army_goes_by_its_space():
    assert kind_of({"balloon": 5, "minion": 3, "valkyrie": 30}) == "ground"  # (two flyers' cards of three)
    assert kind_of({"dragon": 12, "hog_rider": 5}) == "air"
    assert kind_of({"dragon": 12, "hog_rider": 5, "wizard": 3}) == "air"  # (two walkers' cards of three)
    assert kind_of({"balloon": 4, "hog_rider": 30}) == "ground"
    assert kind_of({"electro_dragon": 11, "healer": 1, "wizard": 2}) == "air"
    assert kind_of({"yeti": 12, "healer": 5}) == "ground"  # (Healers go where the ones they heal go)
    assert kind_of({"barch_squad": 10, "balloon": 5}) == "ground"  # (a squad has its space too)


def test_an_even_or_unseen_army_isnt_told():
    assert kind_of({}) is None and kind_of({"healer": 5}) is None
    assert kind_of({"dragon": 5, "hog_rider": 20}) is None
    assert kind_of({"balloon": 5}, unknown=2) is None  # (what the others are could turn it)
    assert kind_of({"balloon": 5, "my_loons": 30}) is None  # (a picture named after no unit: its space isn't known)


def test_a_count_that_wasnt_read_only_counts_where_it_cant_turn_the_answer():
    assert kind_of({"electro_dragon": None, "wizard": 2}) == "air"  # (one at least: 30 against 8)
    assert kind_of({"balloon": 2, "valkyrie": None}) is None  # (one Valkyrie or thirty)
    assert kind_of({"dragon": 12, "wizard": None}) == "air"  # (no army holds 240 more in Wizards)
    assert kind_of({"dragon": 12}, unknown=1) == "air"


TROOPS = [Card(x, x + 90, 800, 910, "troop", 200) for x in (10, 110, 210)]
HEROES = [Card(x, x + 90, 800, 910, "single", 200) for x in (310, 410, 510, 610)]
SIEGE = Card(710, 800, 800, 910, "siege", 200)


def _bar(monkeypatch, army, taught=True):
    """A bar of ``army`` ({unit: count}) beside four heroes and a siege machine; what was looked for on the base."""
    units = dict(zip(TROOPS, army))
    cards = list(units) + HEROES + [SIEGE]
    screen = np.zeros((920, 1177, 3), np.uint8)
    pictures = {T.AIR_CARDS: [("air", "air")], T.GROUND_CARDS: [("ground", "ground")]} if taught else {}
    library = SimpleNamespace(has=lambda n: n in pictures, get=lambda n: pictures[n])
    game = SimpleNamespace(vision=SimpleNamespace(library=library), screen=screen, refresh=lambda: screen)
    looked = []
    monkeypatch.setattr("farmbot.tasks.village._keep_screen", lambda *a: None)
    monkeypatch.setattr(attack, "_bar_cards", lambda g, c: cards)
    monkeypatch.setattr(attack.armybar, "card_is", lambda s, card, picture: card in units and picture == (
        "air" if units[card] in plan.FLYERS else "ground"))
    monkeypatch.setattr(commander, "tell_troops", lambda lib, s, cs: {c: units[c] for c in cs if c in units})
    monkeypatch.setattr(attack, "read_count", lambda g, card, cfg: army[units[card]])
    monkeypatch.setattr(buildings, "find", lambda vision, s, name, *a: looked.append(name) or [(5, 5)])
    return game, cards, looked


def _counts(cards):
    return {c: attack.read_count(None, c, None) for c in cards if c.kind == "troop"}


@pytest.mark.parametrize("army, kind", [
    ({"dragon": 12}, "air"),  # one card, beside four heroes and a siege machine
    ({"dragon": 12, "hog_rider": 5}, "air"),
    ({"balloon": 5, "minion": 3, "valkyrie": 30}, "ground"),
    ({"dragon": 10, "archer": 5, "barbarian": 5}, "air")])
def test_the_battle_and_the_warden_read_the_same_kind(monkeypatch, army, kind):
    game, cards, looked = _bar(monkeypatch, army)
    read = attack.read_army_and_base(game, Config())
    assert read.kind == kind
    assert (looked, read.toward) == (([T.AIR_DEFENSE], [(5, 5)]) if kind == "air" else ([], []))
    assert attack.army_kind(game, cards, _counts(cards)) == kind


def test_an_army_that_cant_be_told_goes_by_its_cards_as_before(monkeypatch):
    game, cards, _ = _bar(monkeypatch, {"minion": 5, "balloon": 5, "archer": 5})
    monkeypatch.setattr(commander, "tell_troops", lambda *a: {})
    assert attack.army_kind(game, cards, _counts(cards)) == "air"  # two cards of three
    assert attack.read_army_and_base(game, Config()).kind is None  # ...of eight, the heroes among them
    game, cards, _ = _bar(monkeypatch, {"giant": 5}, taught=False)
    monkeypatch.setattr(commander, "tell_troops", lambda *a: {})
    assert attack.army_kind(game, cards, _counts(cards)) is None


def test_the_commander_corrects_a_kind_read_wrong(monkeypatch):
    monkeypatch.setattr(buildings, "find", lambda *a: pytest.fail("no Air Defense matters to walkers"))
    read, army = attack.BaseRead("air", air_defenses=[(5, 5)]), commander.Army(units={"balloon": 5, "valkyrie": 30})
    commander.told_by_name(SimpleNamespace(vision=None), None, read, army)
    assert (read.kind, army.kind, read.air_defenses) == ("ground", "ground", [])
    read, army = attack.BaseRead("ground"), commander.Army(units={"wizard": 5}, unknown=2)  # not told: left alone
    commander.told_by_name(SimpleNamespace(vision=None), None, read, army)
    assert read.kind == "ground"


@pytest.mark.parametrize("name, by_cards, kind", [
    ("scout_860x672.webp", None, "air"),  # ten Electro Dragons beside five heroes and a siege machine
    ("scout.webp", None, "air"),  # eleven, with a Bowler and a card not told
    ("bar_barch_bob.webp", None, "ground"),  # 23 squads, a Hog Rider and a Minion
    ("mumu_bar_counts.png", "ground", None)])  # (a few fliers, two cards not told: left to the cards)
def test_real_bars(name, by_cards, kind):
    game, _ = _still(name)
    cfg = Config()
    cards = attack.armybar.find_cards(fixture(name), cfg.bar if name == "scout.webp" else _bar_860())
    library = game.vision.library
    air, ground = ([p for _, p in library.get(n)] for n in (T.AIR_CARDS, T.GROUND_CARDS))
    units = [c for c in cards if c.kind != "spell"]
    assert plan.army_kind(game.screen, units, air, ground, attack.armybar.card_is) == by_cards
    counts = {c: attack.read_count(game, c, cfg) for c in cards if c.kind == "troop"}
    assert attack.kind_told(game, game.screen, cards, counts) == kind
