"""Farming from two opposite sides (nw and se, or ne and sw) took more loot a
minute than from all four (rounds 21 and 30). With ``pair_sides`` the bot
picks, per base, the opposite pair whose edge it found widest."""
from farmbot import plan
from farmbot.config import Config

FOUR = ["nw", "ne", "sw", "se"]
FOUND = {s: "red line" for s in FOUR}


def _edges(**counts):
    return {s: [(i, i) for i in range(n)] for s, n in counts.items()}


def test_the_pair_with_the_wider_front_is_picked():
    edges = _edges(nw=12, ne=9, sw=10, se=11)  # nw+se: 11 at the narrower side; ne+sw: 9
    assert plan.opposite_pair(edges, FOUND, FOUR) == ["nw", "se"]
    edges = _edges(nw=20, ne=9, sw=10, se=3)  # se cut off by the screen's edge: ne+sw is wider
    assert plan.opposite_pair(edges, FOUND, FOUR) == ["ne", "sw"]


def test_only_sides_found_on_the_base_and_asked_for_count():
    edges = _edges(nw=20, ne=9, sw=10, se=20)
    assert plan.opposite_pair(edges, {**FOUND, "se": "fixed"}, FOUR) == ["ne", "sw"]  # (se on a fixed line)
    assert plan.opposite_pair(edges, FOUND, ["nw", "ne", "sw"]) == ["ne", "sw"]  # (se not wanted)
    assert plan.opposite_pair(edges, FOUND, ["nw", "ne"]) is None  # (no pair of opposite sides)
    assert plan.opposite_pair(_edges(nw=5, ne=5, sw=0, se=0), FOUND, FOUR) is None


def test_off_by_default():
    assert Config().attack.pair_sides is False
