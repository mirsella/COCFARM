"""The Star Bonus strip above the Battle button: how many of the day's stars are lit."""

import pytest

from farmbot import starbonus
from farmbot.game import Game

from conftest import fixture


class _Still:
    def __init__(self, screen):
        self.screen = screen

    def screenshot(self):
        return self.screen


def _read(real_vision, name):
    return starbonus.read(Game(_Still(fixture(name)), real_vision, reference_height=920))


@pytest.mark.parametrize("name, earned", [
    ("home_star_bonus_3.webp", 3),  # November 2026: three white, a brown and a gold-framed one
    ("home_star_bonus_3_dim.webp", 3),  # the same, the screen dimmed a moment (a window opening)
    ("home_nov2026.webp", 0),
    ("home.webp", 0),  # the older, dark strip
])
def test_the_strips_stars_are_read(real_vision, name, earned):
    assert _read(real_vision, name) == starbonus.Stars(earned, 5)


@pytest.mark.parametrize("name", ["home_war_button.png", "home_boat_clear.png", "home_gravestones.png",
                                  "home_scenery_boat.png", "chest_room_kitchen.webp", "star_bonus.png"])
def test_no_strip_no_stars(real_vision, name):
    # The day's bonus received (the strip goes), or not the village at all.
    assert _read(real_vision, name) is None


def test_the_check_on_battle_means_the_days_bonus_is_received(real_vision):
    # November 2026: after Claim the strip is grey again; the green check on Battle tells it's done.
    stars = _read(real_vision, "home_star_bonus_done.webp")
    assert stars is not None and stars.done
    assert _read(real_vision, "star_bonus_claim.webp").done  # (the check shows under its window too)
    assert starbonus.wanted(Game(_Still(fixture("home_star_bonus_done.webp")), real_vision,
                                 reference_height=920)) is None


def test_only_a_strip_with_stars_left_is_wanted():
    assert starbonus.Stars(5, 5).done
    assert starbonus.Stars(4, 5).done is False


def test_a_strip_half_covered_is_not_read(real_vision):
    # Three of its stars showing under a window: not a count to go by.
    import numpy as np

    screen = fixture("home_star_bonus_3.webp").copy()
    screen[700:780, 95:400] = np.uint8(90)
    assert starbonus.read(Game(_Still(screen), real_vision, reference_height=920)) is None


def test_the_strip_alone_decides_even_right_after_a_claim(monkeypatch):
    # Max's, 16 Nov 2026: a bonus claimed at 10:21, the next one counting at
    # once (two in a row), and a player can claim one by hand: nothing kept
    # about a claim, the strip is read every time.
    shown = {"stars": starbonus.Stars(0, 5)}
    monkeypatch.setattr(starbonus, "read", lambda game: shown["stars"])
    assert starbonus.wanted(object()) == starbonus.Stars(0, 5)
    shown["stars"] = starbonus.Stars(5, 5)
    assert starbonus.wanted(object()) is None
    shown["stars"] = None  # no strip (the check on Battle, or covered)
    assert starbonus.wanted(object()) is None


@pytest.mark.parametrize("lines, stars", [
    ([(None, "0/9")], 9), ([(None, "O / 9")], 9), ([(None, "9/9")], 0),
    ([], 0),  # nothing written over Battle: received
    ([(None, "x7#")], None), (None, None)])  # misread, or no OCR: not known
def test_the_builder_bases_count_is_read(make_game, monkeypatch, lines, stars):
    from types import SimpleNamespace

    from farmbot import redact
    from conftest import blank_screen

    game, _ = make_game(lambda d: blank_screen())
    game.refresh()
    monkeypatch.setattr(game, "find", lambda name, **k: SimpleNamespace(x=145, y=672))
    monkeypatch.setattr(redact, "read_text", lambda image, zoom: lines)
    assert starbonus.left(game, "builder") == stars
    monkeypatch.setattr(game, "find", lambda name, **k: None)
    assert starbonus.left(game, "builder") is None  # Battle covered (a popup over it): not known


def test_missing_ocr_doesnt_mean_the_builder_bonus_is_done_when_the_count_is_visible(make_game, monkeypatch):
    from types import SimpleNamespace

    from farmbot import redact
    from conftest import blank_screen

    game, _ = make_game(lambda d: blank_screen())
    game.refresh()[580:605, 110:140] = 245
    monkeypatch.setattr(game, "find", lambda name: SimpleNamespace(x=145, y=672))
    monkeypatch.setattr(redact, "read_text", lambda *a: [])
    assert starbonus.read_builder(game) is None
