"""Lightning at a defense the user picks (24 Dec): toward its corner, so what stands beside it is caught too."""
import math

import numpy as np
import pytest

from farmbot.attackparts import zapspot
from farmbot.config import Config

W = 1177  # px wide, the size bases are kept at
MIDDLE = (590, 440)


def test_a_tile_is_measured_along_the_grid():
    assert zapspot._apart((500, 400), (511, 408), W) == pytest.approx(1, abs=0.05)
    assert zapspot._apart((500, 400), (522, 400), W) == pytest.approx(math.sqrt(2), abs=0.05)


@pytest.mark.parametrize("beside, way", [((566, 400), (1, 0)), ((434, 400), (-1, 0)), ((500, 450), (0, 1)),
                                         ((500, 350), (0, -1))])
def test_it_lands_toward_the_corner_the_neighbour_stands_at(beside, way):
    spot, caught = zapspot.corner((500, 400), [beside], MIDDLE, W)
    dx, dy = spot[0] - 500, spot[1] - 400
    assert caught == 1 and (dx > 5) - (dx < -5) == way[0] and (dy > 5) - (dy < -5) == way[1]


def test_the_picked_defense_is_always_well_inside_the_spell():
    for beside in ((566, 400), (434, 400), (500, 450), (500, 350), (900, 700)):
        spot, _ = zapspot.corner((500, 400), [beside], MIDDLE, W)
        assert zapspot._apart(spot, (500, 400), W) < zapspot.RADIUS


def test_with_nothing_beside_it_it_lands_toward_the_middle_of_the_base():
    spot, caught = zapspot.corner((400, 440), [], MIDDLE, W)
    assert caught == 0 and spot[0] > 400 and spot[1] == 440


def test_of_several_the_one_with_most_beside_it_then_the_nearest_to_the_push():
    alone, crowded, near = (400, 300), (700, 500), (450, 600)
    found = [("monolith", (745, 500)), ("air_defense", alone), ("air_defense", crowded), ("air_defense", near)]
    kind, spot, caught = zapspot.choose(found, "air_defense", MIDDLE, (400, 650), W)
    assert kind == "air_defense" and caught == 1 and math.dist(spot, crowded) < 30
    _, spot, caught = zapspot.choose(found[1:2] + found[3:], "air_defense", MIDDLE, (400, 650), W)
    assert caught == 0 and math.dist(spot, near) < 30


def test_none_of_the_kind_picked_goes_for_the_most_dangerous_found():
    found = [("inferno_tower", (500, 400)), ("air_defense", (800, 300))]
    assert zapspot.choose(found, "monolith", MIDDLE, None, W)[0] == "inferno_tower"
    assert zapspot.choose(found, zapspot.STRONGEST, MIDDLE, None, W)[0] == "inferno_tower"
    assert zapspot.choose([], "monolith", MIDDLE, None, W) is None


def _found(monkeypatch, *targets):
    from types import SimpleNamespace

    from farmbot import buildings, commander
    from farmbot.tasks import darkrun

    monkeypatch.setattr(buildings, "find", lambda v, screen, folder, like: [at for n, at in targets
                                                                         if f"buildings/{n}" == folder])
    monkeypatch.setattr(commander, "find_targets", lambda *a: [SimpleNamespace(name=n, at=at) for n, at in targets
                                                               if n in commander.TARGETS])
    monkeypatch.setattr(darkrun, "aimable", lambda at, game, cfg: at[1] < 700)
    return SimpleNamespace(vision=None, refresh=lambda: np.zeros((920, W, 3), np.uint8))


def test_the_bots_own_choice_doesnt_even_look():
    assert zapspot.aim(None, Config(), {}, MIDDLE, None) is None


def test_the_aim_is_where_the_defense_stands_not_its_top(monkeypatch):
    game, cfg = _found(monkeypatch, ("monolith", (590, 300))), Config()
    cfg.attack.lightning_target = "monolith"
    assert zapspot.aim(game, cfg, {}, MIDDLE, None) == zapspot._toward((590, 317), (1, 1), W)


def test_the_strongest_is_an_air_defense_only_for_an_army_that_flies(monkeypatch):
    from farmbot import buildings

    game, cfg = _found(monkeypatch, ("scattershot", (800, 300)), ("monolith", (590, 300))), Config()
    monkeypatch.setattr(buildings, "find", lambda *a: [(400, 300)])
    cfg.attack.lightning_target = "strongest"
    assert math.dist(zapspot.aim(game, cfg, {}, MIDDLE, None), (590, 317)) < 30
    assert math.dist(zapspot.aim(game, cfg, {}, MIDDLE, None, flies=True), (400, 313)) < 30
    # (in the order the commander found for this very army, when it looked already)
    known = [("scattershot", (800, 300)), ("monolith", (590, 300))]
    assert math.dist(zapspot.aim(game, cfg, {}, MIDDLE, None, known=known), (800, 305)) < 30


@pytest.mark.parametrize("name", ["air_sweeper", "wizard_tower"])
def test_a_common_defense_is_hit_only_when_picked(monkeypatch, name):
    edges = {"nw": [(120, 420), (590, 90)], "se": [(1060, 420), (590, 770)]}
    game, cfg = _found(monkeypatch, (name, (700, 300)), ("air_defense", (400, 300))), Config()
    cfg.attack.lightning_target = name
    at = zapspot.stands_at(name, (700, 300), W)
    assert math.dist(zapspot.aim(game, cfg, edges, MIDDLE, None, flies=True), at) < 30
    cfg.attack.lightning_target = "strongest"
    assert math.dist(zapspot.aim(game, cfg, {}, MIDDLE, None, flies=True), (400, 313)) < 30
    only = _found(monkeypatch, (name, (700, 300)))  # (nothing strong found: not this one instead)
    assert zapspot.aim(only, cfg, {}, MIDDLE, None) is None


def test_what_looks_like_the_picked_defense_off_the_base_isnt_hit(monkeypatch):
    # (A snowy tree or the troop bar can pass for a Wizard Tower; none stands off the base.)
    edges = {"nw": [(120, 420), (590, 90)], "se": [(1060, 420), (590, 770)]}
    game, cfg = _found(monkeypatch, ("wizard_tower", (150, 150)), ("wizard_tower", (700, 300))), Config()
    cfg.attack.lightning_target = "wizard_tower"
    at = zapspot.stands_at("wizard_tower", (700, 300), W)
    assert math.dist(zapspot.aim(game, cfg, edges, MIDDLE, (150, 150)), at) < 30
    assert zapspot.aim(game, cfg, {}, MIDDLE, None) is None  # (where the base ends isn't known: none is trusted)


def test_one_under_a_button_isnt_picked(monkeypatch):
    game, cfg = _found(monkeypatch, ("monolith", (590, 800)), ("air_defense", (400, 300))), Config()
    cfg.attack.lightning_target = "monolith"
    assert math.dist(zapspot.aim(game, cfg, {}, MIDDLE, None), (400, 313)) < 30
    assert zapspot.aim(_found(monkeypatch), cfg, {}, MIDDLE, None) is None


@pytest.mark.parametrize("wanted, spells, hit", [("monolith", "auto", True), ("auto", "auto", False),
                                                 ("monolith", "bat", False)])
def test_in_a_battle_every_lightning_goes_to_the_spot(make_game, monkeypatch, wanted, spells, hit):
    from test_plan import CountingBattle, base_screen, battle_on

    from farmbot import roles
    from farmbot.tasks import airzap, attack

    battle = CountingBattle([("troop", 8), ("spell", 4)])
    game, _ = make_game(lambda d: battle_on(base_screen(), battle), on_tap=battle.tap)
    cfg = Config()
    cfg.attack.lightning_target, cfg.attack.spells = wanted, spells
    spot, cast = (480, 300), []
    monkeypatch.setattr(attack, "read_army_and_base", lambda *a: attack.BaseRead("air", air_defenses=[(300, 300)]))
    monkeypatch.setattr(airzap, "zap", lambda *a: airzap.Struck())
    monkeypatch.setattr(zapspot, "aim", lambda game, cfg, *a: spot)
    monkeypatch.setattr(roles, "spell_role", lambda card, found: roles.ZAP)
    monkeypatch.setattr(attack, "cast_together", lambda game, card, at, *a: cast.append(at))
    attack.attack(game, cfg, for_stars=True)
    assert (spot in cast) == hit and (not hit or set(cast) == {spot})


def test_the_setting_takes_only_what_it_knows():
    from farmbot import commander
    from farmbot.configparts.choices import LIGHTNING_TARGETS

    assert set(LIGHTNING_TARGETS) == {zapspot.AUTO, zapspot.STRONGEST, *commander.TARGET_TEXT}
    assert Config().attack.lightning_target == zapspot.AUTO


@pytest.mark.parametrize("switch", [False, True])
def test_the_picked_defense_goes_before_the_air_defenses_when_farming(make_game, monkeypatch, switch):
    from farmbot import buildings, roles
    from farmbot.tasks import attack, darkrun
    from test_plan import CountingBattle, base_screen, battle_on

    battle = CountingBattle([("troop", 8), ("spell", 4)])
    game, _ = make_game(lambda d: battle_on(base_screen(), battle), on_tap=battle.tap)
    cfg = Config()
    cfg.attack.lightning_target, cfg.attack.zap_air_defenses = "monolith", switch
    monkeypatch.setattr(attack, "read_army_and_base", lambda *a: attack.BaseRead("ground"))
    monkeypatch.setattr(buildings, "find", lambda *a: [])
    monkeypatch.setattr(zapspot, "aim", lambda *a: (480, 300))
    monkeypatch.setattr(roles, "spell_role", lambda card, found: roles.ZAP)
    monkeypatch.setattr(darkrun, "is_lightning", lambda card, names: True)
    monkeypatch.setattr(darkrun, "names_of", lambda game, spells: {})
    cast = []
    monkeypatch.setattr(attack, "cast_together", lambda game, card, at, *a: cast.append(at))
    attack.attack(game, cfg, for_stars=False)
    assert cast and set(cast) == {(480, 300)}
