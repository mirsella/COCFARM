"""The pale loot bubbles over home-village buildings (farmbot/bubbles.py)."""

from collections import Counter

from farmbot import bubbles
from farmbot.tasks import village

from conftest import blank_screen, fixture


def kinds(name):
    return Counter(b.kind for b in bubbles.find(fixture(name)))


def test_each_kind_of_loot_bubble_is_told_by_its_colour():
    found = kinds("home_war_no_badge.png")
    assert found["ice"] == 1 and found["gold"] == 7 and found["elixir"] == 6
    found = kinds("home_gravestones.png")
    assert (found["gold"], found["elixir"], found["dark"]) == (6, 5, 2)


def test_bubbles_that_arent_loot_are_left_alone():
    # The purple hexagon in a gold ring by the boat, and the boat's and airship's bubbles.
    near = {(b.x, b.y): b.kind for b in bubbles.find(fixture("home_boat_near_battle.png"))}
    assert near[(364, 800)] is None
    for name in ("bb_village.webp", "war_home_map.png"):
        assert set(kinds(name)) <= {None}


def test_collecting_taps_one_bubble_of_each_kind_asked(make_game):
    screen = fixture("home_war_no_badge.png")
    game, device = make_game(lambda d: screen)
    assert village.collect_resources(game, ("gold", "ice")) == ["gold", "ice"]
    assert len(device.taps) == 2
    ice = next(b for b in bubbles.find(screen) if b.kind == "ice")
    assert abs(device.taps[1][0] - ice.x) <= 2 and abs(device.taps[1][1] - ice.y) <= 2
    game, device = make_game(lambda d: blank_screen())
    assert village.collect_resources(game, ("gold", "elixir", "dark", "ice")) == [] and device.taps == []


def test_a_bubble_beside_the_chat_button_is_not_tapped():
    """Max, 19 Nov: a Dark Elixir bubble at the screen's left edge, beside
    the clan chat button: tapping it opened the chat. One nearer the middle
    is tapped instead (any one collects them all)."""
    w, h = 860, 672
    assert village.near_side_buttons(93, 378, w, h)  # (the one beside the chat button)
    assert not village.near_side_buttons(466, 385, w, h)
    assert not village.near_side_buttons(399 * w // 1177, 101 * h // 920, w, h)  # an ice cube up top, mid-screen
