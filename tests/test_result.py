"""Stars and Total damage off a battle's result screen."""

import sys
from pathlib import Path

import pytest

from farmbot import result, text
from farmbot.game import Game
from farmbot.tasks import attack
from farmbot.vision import TemplateLibrary, Vision

from conftest import FakeClock, FakeDevice, fixture

FONT = text.Font.load("templates/fonts/loot")


@pytest.mark.parametrize("name, stars, damage", [
    ("result_3_stars_100.jpg", 3, 100),
    ("result_2_stars_75.jpg", 2, 75),
    ("result_2_stars_88.jpg", 2, 88),
    ("result_2_stars_71.png", 2, 71),  # the 7 and 1 touch: one piece, cut in two
])
def test_stars_and_damage(name, stars, damage):
    assert result.read(fixture(name), FONT) == result.Result(stars, damage)


def test_not_a_result_screen():
    assert result.read(fixture("battle_dragons_out.jpg"), FONT) is None


# A war's result with "New Best" over it: the stars and damage sit 42 px lower.
WAR_SHIFT = (-2, 42)


def test_moved_stars_and_damage_are_read_where_they_moved_to():
    war = fixture("war_result.png")
    assert result.read(war, FONT) is None  # the usual spots miss them
    assert result.read(war, FONT, WAR_SHIFT) == result.Result(1, 58)


def test_a_shift_off_the_screen_reads_nothing():
    assert result.read(fixture("result_2_stars_75.jpg"), FONT, (0, -200)) is None


def test_the_label_matches_the_ocrs_misreads_only():
    for line in ("Total damage:", "Toba' damage:", "Yoeal danage:", "Total danage:"):
        assert result._is_label(line)
    for line in ("You got:", "Victory", "New Best", "100%"):
        assert not result._is_label(line)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' own OCR")
def test_the_total_damage_label_shows_where_the_result_is():
    shift = result.anchor(fixture("war_result.png"))
    assert result.moved(shift) and abs(shift[0] - WAR_SHIFT[0]) <= 2 and abs(shift[1] - WAR_SHIFT[1]) <= 2
    for name in ("result_2_stars_75.jpg", "result_2_stars_71.png", "result_3_stars_100.jpg"):
        assert not result.moved(result.anchor(fixture(name)))


def _game_on(name):
    screen = fixture(name)
    templates = Path(attack.__file__).resolve().parents[2] / "templates"
    game = Game(FakeDevice(lambda d: screen), Vision(TemplateLibrary(templates), default_threshold=0.85),
                sleep=FakeClock().sleep, clock=FakeClock())
    game.refresh()
    return game


def test_a_war_result_is_read_by_its_label(monkeypatch):
    looked = []
    monkeypatch.setattr(result, "anchor", lambda screen: looked.append(1) or WAR_SHIFT)
    game = _game_on("war_result.png")
    assert attack.read_result(game) == result.Result(1, 58) == game.last_result
    assert looked == [1]


def test_a_result_read_at_its_usual_spots_needs_no_ocr(monkeypatch):
    monkeypatch.setattr(result, "anchor", lambda screen: pytest.fail("no OCR needed"))
    game = _game_on("result_2_stars_88.jpg")
    assert attack.read_result(game) == result.Result(2, 88)
