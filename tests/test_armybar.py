"""Reading the troop bar's cards where the scenery hides their edges (farmbot/armybar.py)."""

import cv2
import numpy as np
import pytest

from farmbot import armybar
from farmbot.config import Config

BROWN, PURPLE, FRAME = (45, 75, 110), (214, 76, 113), (120, 30, 45)


def _bar(card=657, ground=BROWN, header=PURPLE, strip=True):
    """A brown spell card on brown ground (21 Dec, live: the Earthquake in a desert): its right edge doesn't show,
    but the bottle's side and a line in the sand, a card's width apart, do. Returns the screen and its settings."""
    screen = np.full((920, 1177, 3), ground, np.uint8)
    cv2.rectangle(screen, (card, 790), (card + 91, 903), tuple(c + 25 for c in ground), -1)
    cv2.rectangle(screen, (card, 790), (card + 3, 903), FRAME, -1)  # the left of its frame
    if strip:
        cv2.rectangle(screen, (card + 5, 791), (card + 86, 812), header, -1)
    cv2.rectangle(screen, (card + 45, 796), (card + 84, 808), (255, 255, 255), -1)  # its "x10"
    cv2.rectangle(screen, (card + 8, 880), (card + 30, 896), (20, 20, 20), -1)
    cv2.putText(screen, "3", (card + 14, 895), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 2)
    cv2.line(screen, (card - 19, 790), (card - 19, 903), (150, 180, 215), 3)  # the line in the sand
    cv2.rectangle(screen, (card + 58, 813), (card + 66, 903), FRAME, -1)  # the bottle's side
    cfg = Config().bar
    cfg.band, cfg.card_width = [0, -130, 0, 110], 90
    return screen, cfg


@pytest.mark.parametrize("card", [300, 657])
def test_a_card_whose_edge_the_scenery_hides_is_read_by_its_header(card):
    screen, cfg = _bar(card)
    found = armybar.find_cards(screen, cfg)
    assert [c.kind for c in found] == ["spell"]
    assert abs(found[0].left - card) <= 4 and abs(found[0].right - (card + 92)) <= 4


def test_a_header_that_cant_be_measured_changes_nothing():
    screen, cfg = _bar(strip=False)
    hsv = cv2.cvtColor(screen, cv2.COLOR_BGR2HSV)
    box = armybar.Rect(638, 790, 86, 110)
    assert armybar._by_header(hsv, box, cfg) == box


def test_a_card_read_right_already_stays_as_it_is():
    screen, cfg = _bar()
    hsv = cv2.cvtColor(screen, cv2.COLOR_BGR2HSV)
    for left in (655, 657, 659):  # (a few px either way: no change, so bars read well read as before)
        box = armybar.Rect(left, 790, 92, 110)
        assert armybar._by_header(hsv, box, cfg) == box


def _row(*boxes):
    return [(score, armybar.Rect(x, 637, w, 110)) for x, w, score in boxes]


def test_a_box_across_the_gap_does_not_cost_the_cards_beside_it():
    # 1 Jan, live: the box at 886 beat the Lightning at 922 and its neighbour, and eleven Lightning went out as a hero.
    found = armybar._best_row(_row((702, 94, 0.42), (796, 90, -0.89), (807, 94, 0.15), (886, 95, 0.25),
                                   (922, 93, 0.2), (972, 103, -0.82), (1037, 94, 0.42)))
    assert sorted(r.x for r in found) == [702, 807, 922, 1037]


def test_two_poor_boxes_do_not_replace_a_lone_card():
    # A Stone Slammer left late in a battle, its neighbours gone; and a poor box clear of the others still counts.
    found = armybar._best_row(_row((356, 85, -1.96), (378, 94, 0.55), (437, 95, 0.13 - 1.2), (900, 94, -1.8)))
    assert sorted(r.x for r in found) == [378, 900]
