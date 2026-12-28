"""Lightning on the Air Defenses before the army goes in (farmbot/tasks/airzap.py)."""
import numpy as np
import pytest

from farmbot import armybar, buildings
from farmbot.armybar import Card
from farmbot.config import Config
from farmbot.game import Stopped, T
from farmbot.tasks import airzap, attack, darkrun
from farmbot.vision import TemplateLibrary

from conftest import blank_screen

A, B, C = (900, 300), (1100, 400), (600, 250)
FRONT = [(1200, 420), (1180, 440)]  # the push comes in nearest B, then A, then C
CARD = Card(800, 890, 765, 870, "spell", 100.0)


@pytest.fixture
def battle(make_game, monkeypatch):
    """``battle(takes, count)``: how many Lightnings each Air Defense takes, and how many were brought."""
    def start(takes, count=11):
        game, _ = make_game(lambda d: blank_screen())
        start.casts = []
        monkeypatch.setattr(darkrun, "_lightning_card", lambda game, cfg: CARD if count != 0 else None)
        monkeypatch.setattr(darkrun, "aimable", lambda at, game, cfg: True)
        monkeypatch.setattr(armybar, "is_spent", lambda screen, card, cfg: False)
        monkeypatch.setattr(attack, "read_count", lambda game, card, cfg: count)
        monkeypatch.setattr(attack, "cast_one", lambda game, card, at, cfg: start.casts.append(at))
        monkeypatch.setattr(airzap, "stands", lambda game, at: start.casts.count(at) < takes[at])
        return game
    return start


def test_each_until_its_gone_the_nearest_to_the_push_first(battle):
    game = battle({A: 4, B: 3, C: 9})
    struck = airzap.zap(game, Config(), [C, A, B], FRONT, use_all=True)
    assert battle.casts == [B] * 3 + [A] * 4 + [C] * 4  # (11 brought: C gets what's left)
    assert struck.gone == [B, A] and struck.zapped.cast == 11


def test_farming_keeps_what_wouldnt_destroy_another(battle):
    game = battle({A: 4, B: 4, C: 4})
    struck = airzap.zap(game, Config(), [A, B, C], FRONT, use_all=False)
    assert battle.casts == [B] * 4 + [A] * 4 and struck.zapped.left  # 3 left: too few for C


def test_one_that_wont_fall_is_passed_over(battle):
    game = battle({A: 99, B: 3})
    airzap.zap(game, Config(), [A], FRONT, use_all=True)
    assert battle.casts == [A] * airzap.MOST_ON_ONE


def test_a_count_not_read_stops_at_the_empty_card(battle, monkeypatch):
    game = battle({A: 99, B: 99}, count=None)
    monkeypatch.setattr(armybar, "is_spent", lambda screen, card, cfg: len(battle.casts) >= 5)
    airzap.zap(game, Config(), [A, B], FRONT, use_all=True)
    assert battle.casts == [B] * 5


def test_no_lightning_or_no_air_defense_is_a_battle_as_before(battle):
    game = battle({A: 3}, count=0)
    assert airzap.zap(game, Config(), [A], FRONT, True) == airzap.Struck()
    assert airzap.zap(battle({}), Config(), [], FRONT, True) == airzap.Struck() and not battle.casts


def test_hidden_for_one_look_isnt_gone(battle, monkeypatch):
    game = battle({A: 9})
    looks = iter([False, True, False, False])  # smoke over it, seen again; then gone in both
    monkeypatch.setattr(airzap, "stands", lambda game, at: next(looks))
    airzap.zap(game, Config(), [A], FRONT, True)
    assert battle.casts == [A] * 4


def test_a_failure_ends_the_lightning_not_the_attack_but_stop_stops(battle, monkeypatch):
    game = battle({A: 9})
    monkeypatch.setattr(airzap, "stands", lambda game, at: 1 / 0)
    assert airzap.zap(game, Config(), [A], FRONT, True).gone == []

    def stop(game, at):
        raise Stopped

    monkeypatch.setattr(airzap, "stands", stop)
    with pytest.raises(Stopped):
        airzap.zap(game, Config(), [A], FRONT, True)


def test_standing_is_told_from_rubble_by_the_shipped_pictures(make_game):
    library = TemplateLibrary("templates")
    picture = library.get(T.AIR_DEFENSE)[0][1]
    h, w = picture.shape[:2]
    screen = blank_screen()
    screen[:] = np.random.default_rng(1).integers(0, 255, screen.shape, np.uint8)  # (nothing like one)
    top, left = 300 - h // 2 + 4, 900 - w // 2 - 3  # (a few px off where it was found)
    screen[top:top + h, left:left + w] = picture
    game, _ = make_game(lambda d: screen)
    game.vision.library = library
    game.refresh()
    assert airzap.stands(game, A) and not airzap.stands(game, B)


# ------------------------------------------------- in a battle (attack.attack)
@pytest.mark.parametrize("for_stars, kind, switch, spells, zapped", [
    (True, "air", False, "auto", True),       # war and ranked with an air army: always
    (True, "ground", True, "auto", False),
    (True, "air", False, "bat", False),       # "Bat Spells only" leaves the rest in the bar
    (True, "air", False, "earthquake", False),
    (False, None, True, "auto", True),        # farming: the switch
    (False, None, False, "auto", False),
])
def test_which_battles_and_before_any_troop(make_game, monkeypatch, for_stars, kind, switch, spells, zapped):
    from test_plan import CountingBattle, base_screen, battle_on

    battle = CountingBattle([("troop", 8), ("spell", 4)])
    game, _ = make_game(lambda d: battle_on(base_screen(), battle), on_tap=battle.tap)
    cfg = Config()
    cfg.attack.spells, cfg.attack.zap_air_defenses = spells, switch
    monkeypatch.setattr(attack, "read_army_and_base",
                        lambda game, cfg: attack.BaseRead(kind, air_defenses=[A] if kind == "air" else []))
    monkeypatch.setattr(buildings, "find", lambda vision, screen, name, *a: [A] if name == T.AIR_DEFENSE else [])
    calls = []

    def zap(game, cfg, found, front, use_all):
        calls.append((found, use_all, len(battle.deployed), bool(front)))
        return airzap.Struck(gone=[A])

    monkeypatch.setattr(airzap, "zap", zap)
    attack.attack(game, cfg, for_stars=for_stars)
    assert calls == ([([A], for_stars, 0, True)] if zapped else [])
    assert any(kind == "troop" for kind, _ in battle.deployed) or battle.deployed


def test_a_dark_run_keeps_its_lightning_for_the_drills(make_game, monkeypatch):
    from test_plan import CountingBattle, base_screen, battle_on

    battle = CountingBattle([("troop", 8)])
    game, _ = make_game(lambda d: battle_on(base_screen(), battle), on_tap=battle.tap)
    cfg = Config()
    cfg.attack.dark_run = cfg.attack.zap_air_defenses = True
    monkeypatch.setattr(airzap, "zap", lambda *a: pytest.fail("the Air Defenses got it"))
    attack.attack(game, cfg)
