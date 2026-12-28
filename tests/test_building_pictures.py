"""The building pictures that ship: levels that had none are found."""

from pathlib import Path

import cv2
import numpy as np
import pytest

from farmbot import commander, imagefile
from farmbot.buildings import AIR_DEFENSE_LIKENESS, AIR_SWEEPER_LIKENESS, WIZARD_TOWER_LIKENESS, find
from farmbot.gameparts.names import T
from farmbot.vision import TemplateLibrary, Vision


CUTS = Path(__file__).parent / "fixtures" / "building_cuts"  # single buildings cut from bases: kept locally, like the screenshots


def cut_of(name: str) -> np.ndarray:
    """The picture ``name``; the test is skipped where it's missing."""
    path = CUTS / f"{name}.png"
    if not path.is_file():
        pytest.skip(f"picture {name} not available")
    return imagefile.read(str(path))


@pytest.mark.parametrize("cut", ["13_2", "b12", "c18", "e2", "e5", "e7", "yellow", "blue_open"])
def test_an_air_defense_is_found_at_any_level(real_vision, cut):
    # (e: the newest level, dark with red tips.) Here a little lighter and blurred.
    seen = cv2.GaussianBlur(cut_of(f"air_defense_{cut}"), (3, 3), 0.6)
    screen = np.full((600, 800, 3), (60, 150, 140), np.uint8)
    h, w = seen.shape[:2]
    screen[300:300 + h, 400:400 + w] = cv2.convertScaleAbs(seen, alpha=0.95, beta=8)
    found = find(real_vision, screen, "buildings/air_defense", AIR_DEFENSE_LIKENESS)
    assert len(found) == 1 and abs(found[0][0] - 400 - w // 2) <= 3 and abs(found[0][1] - 300 - h // 2) <= 3


@pytest.mark.parametrize("cut", ["left", "down", "right"])
def test_an_air_sweeper_is_found_whichever_way_it_points(real_vision, cut):
    # Here a little lighter and blurred; an Air Defense beside it isn't one.
    seen = cv2.GaussianBlur(cut_of(f"air_sweeper_{cut}"), (3, 3), 0.6)
    screen = np.full((600, 800, 3), (60, 150, 140), np.uint8)
    h, w = seen.shape[:2]
    screen[300:300 + h, 400:400 + w] = cv2.convertScaleAbs(seen, alpha=0.95, beta=8)
    other = cut_of("air_defense_b12")
    screen[300:300 + other.shape[0], 200:200 + other.shape[1]] = other
    found = find(real_vision, screen, T.AIR_SWEEPER, AIR_SWEEPER_LIKENESS)
    assert len(found) == 1 and abs(found[0][0] - 400 - w // 2) <= 3 and abs(found[0][1] - 300 - h // 2) <= 3


@pytest.mark.parametrize("cut", ["stone", "white", "blue", "green", "dark"])
def test_a_wizard_tower_is_found_at_any_level(real_vision, cut):
    # Here a little lighter and blurred; an Air Defense beside it isn't one.
    seen = cv2.GaussianBlur(cut_of(f"wizard_tower_{cut}"), (3, 3), 0.6)
    screen = np.full((600, 800, 3), (60, 150, 140), np.uint8)
    h, w = seen.shape[:2]
    screen[300:300 + h, 400:400 + w] = cv2.convertScaleAbs(seen, alpha=0.95, beta=8)
    other = cut_of("air_defense_b12")
    screen[300:300 + other.shape[0], 200:200 + other.shape[1]] = other
    found = find(real_vision, screen, T.WIZARD_TOWER, WIZARD_TOWER_LIKENESS)
    assert len(found) == 1 and abs(found[0][0] - 400 - w // 2) <= 5 and abs(found[0][1] - 300 - h // 2) <= 5


@pytest.mark.parametrize("name, cut", [("inferno_tower", "brown"), ("inferno_tower", "red"), ("inferno_tower", "black"),
                                       ("scattershot", "d1"), ("scattershot", "d2"), ("scattershot", "d3"),
                                       ("scattershot", "d5"), ("scattershot", "th163"), ("monolith", "th174"),
                                       ("monolith", "b162"), ("eagle_artillery", "14a"), ("eagle_artillery", "b72"),
                                       ("scattershot", "barrel"), ("scattershot", "purple_barrel"),
                                       ("firespitter", "left"), ("firespitter", "right"), ("firespitter", "dark"),
                                       ("revenge_tower", "light"), ("revenge_tower", "dark"),
                                       ("revenge_tower", "gold"), ("monolith", "silver"),
                                       ("inferno_tower", "small"), ("inferno_tower", "empty")])
def test_a_strong_defense_is_found_at_any_level(name, cut):
    # (brown, small, empty and silver: the lowest levels, which no picture knew before 25 Dec. d: the
    # purple and orange Scattershot.) Among noise, a little lighter and blurred.
    seen = cv2.GaussianBlur(cut_of(f"{name}_{cut}"), (3, 3), 0.6)
    screen = np.random.default_rng(3).integers(90, 130, (920, 1177, 3), np.uint8)
    h, w = seen.shape[:2]
    screen[400:400 + h, 500:500 + w] = cv2.convertScaleAbs(seen, alpha=0.95, beta=8)
    edges = {"nw": [(120, 420), (590, 90)], "se": [(1060, 420), (590, 770)]}
    army = commander.Army(units={"yeti": 12})
    found = commander.find_targets(Vision(TemplateLibrary("templates")), screen, edges, (590, 420), army, [])
    assert [t.name for t in found] == [name]
    assert abs(found[0].at[0] - 500 - w // 2) <= 3 and abs(found[0].at[1] - 400 - h // 2) <= 3
