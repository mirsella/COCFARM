"""Clan Capital raids: the army picked for each district from the units the
clan has unlocked (read off the army editor), judged by the damage each
army did there before, and put in the editor."""

from __future__ import annotations

import glob
import os

import cv2
import numpy as np
import pytest

from farmbot.game import T
from farmbot.tasks import capital, capital_army as ca
from farmbot.tasks.capital import Army

CARDS = os.path.join(os.path.dirname(capital.__file__), "..", "..", "templates", "capital", "cards")
EVERY = set(ca.HOUSING) | set(ca.SPELL_SPACE)


def cards() -> dict[str, np.ndarray]:
    return {os.path.basename(p)[:-4]: cv2.imread(p) for p in glob.glob(os.path.join(CARDS, "*.png"))}


def editor(placed: dict[str, tuple[int, int]], grey: set[str] = frozenset()) -> np.ndarray:
    """A made-up editor page: each card's picture at its place, ``grey`` ones greyed."""
    known = cards()
    screen = np.full((920, 1177, 3), 225, np.uint8)
    for name, (x, y) in placed.items():
        picture = known[name]
        if name in grey:
            picture = cv2.cvtColor(cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
        h, w = picture.shape[:2]
        screen[y - h // 2:y - h // 2 + h, x - w // 2:x - w // 2 + w] = picture
    return screen


@pytest.mark.parametrize("name", sorted(ca.PLANS))
def test_every_army_is_played_its_own_way(name):
    expected = {"miners": "miners", "hogs": "hogs", "golem": "golem", "dragons": "air", "ground": "ground"}
    plan = ca.PLANS[name]
    assert Army(troops=[(n, 1) for n, _ in plan.troops]).style == expected[name]


def test_every_unit_in_the_plans_has_a_picture_and_a_size():
    known = cards()
    for plan in ca.PLANS.values():
        for unit, _ in plan.troops + plan.spells:
            assert unit in known and unit in EVERY, unit
    assert set(ca.DISTRICT_PLANS) == set(capital.DISTRICTS)


def test_a_district_gets_its_likeliest_army_when_all_is_unlocked():
    assert ca.choose("Wizard Valley", EVERY).name == "golem"
    assert ca.choose("Skeleton Park", EVERY).name == "hogs"


def test_an_army_whose_main_troop_is_locked_gives_way_to_the_next():
    # (a clan without Super Miners or a Mountain Golem yet)
    unlocked = EVERY - {"mountain_golem", "super_dragon"}
    assert ca.choose("Wizard Valley", unlocked).name == "miners"
    assert ca.choose("Wizard Valley", unlocked - {"super_miner"}).name == "hogs"
    # only the first troops a clan has: the ground army, without what's locked
    plan = ca.choose("Wizard Valley", {"super_barbarian", "sneaky_archers", "rage"})
    assert plan.name == "ground"
    assert plan.troops == (("sneaky_archers", 6), ("super_barbarian", ca.FILL)) and plan.spells == (("rage", 1),)
    assert ca.choose("Wizard Valley", set()) is None


def test_an_army_that_did_badly_on_a_district_is_passed_over():
    history = {"Wizard Valley": {"golem": [12, 20]}}
    assert ca.choose("Wizard Valley", EVERY, history).name == "dragons"  # untried, next in line
    history = {"Wizard Valley": {"golem": [70]}}
    assert ca.choose("Wizard Valley", EVERY, history).name == "golem"
    history = {"Wizard Valley": {"golem": [12], "dragons": [27], "miners": [30], "hogs": [55]}}
    assert ca.choose("Wizard Valley", EVERY, history).name == "hogs"


def test_raid_results_are_kept_for_each_district_and_army(tmp_path):
    path = tmp_path / "Ava.raids.json"
    assert ca.load_history(path) == {}
    for gained in (10, 20, 30, 40, 50, 60):
        ca.note_result(path, "Wizard Valley", "golem", gained)
    ca.note_result(path, "Dragon Cliffs", "hogs", 35)
    assert ca.load_history(path) == {"Wizard Valley": {"golem": [20, 30, 40, 50, 60]}, "Dragon Cliffs": {"hogs": [35]}}
    ca.note_result(None, "Wizard Valley", "golem", 5)  # (no account file: nothing kept)


def test_the_cards_in_colour_are_the_unlocked_ones():
    placed = {"super_barbarian": (100, 551), "hog_raiders": (890, 716), "raid_cart": (732, 716),
              "super_miner": (263, 716), "frost": (737, 551)}
    screen = editor(placed, grey={"super_miner"})
    found = ca.find_cards(screen, cards())
    assert {n: at for n, at in found.items() if n in placed} == placed
    lit = {n for n, at in found.items() if ca.in_colour(screen, at)}
    assert lit == {"super_barbarian", "hog_raiders", "raid_cart", "frost"}  # pale Raid Cart and Frost too


class Editor:
    """A stand-in army editor on two pages: a card tapped often enough to
    use up the room greys, as in the game."""

    def __init__(self, pages: list[dict[str, tuple[int, int]]], room: dict[str, int]):
        self.pages, self.room, self.page = pages, room, 0
        self.taps: dict[str, int] = {}

    def refresh(self):
        full = {n for n in self.pages[self.page] if self.taps.get(n, 0) >= self.room.get(n, 99)}
        self.screen = editor(self.pages[self.page], grey=full)
        return self.screen

    def tap(self, x, y):
        for name, at in self.pages[self.page].items():
            if at == (x, y):
                self.taps[name] = min(self.taps.get(name, 0) + 1, self.room.get(name, 99))

    def swipe(self, x1, y1, x2, y2, ms=0):
        self.page = 1 if x2 < x1 else 0

    def wait(self, seconds):
        pass


def test_the_army_is_put_in_the_editor_from_both_pages():
    pages = [{"mountain_golem": (1048, 716), "super_wizard": (416, 716)},
             {"frost": (737, 716), "lightning": (580, 716), "mountain_golem": (106, 716)}]
    game = Editor(pages, room={"super_wizard": 5, "lightning": 2})
    assert ca.fill(game, ca.PLANS["golem"], cards())
    assert game.taps == {"mountain_golem": 1, "super_wizard": 5, "frost": 1, "lightning": 2}


def test_a_card_not_in_the_editor_stops_the_filling():
    game = Editor([{"super_barbarian": (100, 551)}, {}], room={})
    assert not ca.fill(game, ca.PLANS["golem"], cards())


def test_the_unlocked_units_are_read_off_both_pages():
    pages = [{"super_barbarian": (100, 551), "hog_raiders": (890, 716)},
             {"heal": (580, 551), "skeleton": (895, 716)}]
    game = Editor(pages, room={"hog_raiders": 0})  # (greyed: as a locked card)
    assert ca.read_unlocked(game, cards()) == {"super_barbarian", "heal", "skeleton"}
    assert game.page == 0


def test_hog_raiders_are_healed_on_the_first_one_hurt_or_soon_after_the_drop():
    hogs = Army(troops=[("hog_raiders", 14)], spells=[("skeleton", 1), ("heal", 1)])
    groups, late_after, late_at = capital.heal_rule(hogs)
    # (live: 1-4 of 14 hogs' bars show; their average never fell under 70%)
    bars = [(400, 300, 0.64), (420, 310, 0.85), (700, 200, 1.0)]
    assert capital.heal_spot(bars, 0.7, 1) is None  # as before: never cast
    assert capital.heal_spot(bars, 0.7, groups) == (400, 320)
    assert late_after <= 15 and capital.heal_spot([(500, 400, 1.0)], late_at, groups) == (500, 420)
    fortress = Army(troops=[("flying_fortress", 2)])
    assert capital.heal_rule(fortress) == (2, capital.LATE_HEAL_AFTER, capital.LATE_HEAL_AT)


def test_the_golem_army_has_no_jump_and_its_wizards_wait_longer():
    assert "jump" not in dict(ca.PLANS["golem"].spells)
    assert capital.GOLEM_LEAD >= 2 * capital.TANK_LEAD


def test_finishing_a_district_counts_as_a_success(tmp_path):
    assert ca.share_of_left(0, 45) == 45
    assert ca.share_of_left(85, 100) == 100
    assert ca.share_of_left(50, 75) == 50
    assert ca.share_of_left(60, 58) == 0  # (a misread)
    assert ca.share_of_left(100, 100) is None  # nothing was left to destroy
    path = tmp_path / "Ava.raids.json"
    ca.note_result(path, "Skeleton Park", "hogs", ca.share_of_left(85, 100))
    assert ca.choose("Skeleton Park", EVERY, ca.load_history(path)).name == "hogs"
