"""Dark Elixir Drills and Storages, found on a base by their pictures."""

import itertools
from pathlib import Path

import cv2
import numpy as np
import pytest

from farmbot import darkelixir
from farmbot.game import T
from farmbot.vision import TemplateLibrary, Vision

TEMPLATES = Path(__file__).resolve().parent.parent / "templates"


def noise(height: int, width: int, seed: int) -> np.ndarray:
    return np.random.default_rng(seed).integers(0, 256, (height, width, 3), np.uint8)


def building(seed: int) -> np.ndarray:
    """A 40x40 picture of 4 px blocks (they survive the half-size first look)."""
    return cv2.resize(noise(10, 10, seed), (40, 40), interpolation=cv2.INTER_NEAREST)


DRILL_PICTURE, STORAGE_PICTURE = building(1), building(2)


def paste(screen: np.ndarray, picture: np.ndarray, at) -> None:
    """``picture`` on ``screen``, its middle ``at``."""
    (h, w), (x, y) = picture.shape[:2], at
    screen[y - h // 2:y - h // 2 + h, x - w // 2:x - w // 2 + w] = picture


def screen_with(drill=None, storage=None) -> np.ndarray:
    """A grey, grainy screen with the pictures pasted, centred where said."""
    screen = 128 + np.random.default_rng(0).integers(-10, 11, (920, 1177, 1))
    screen = np.repeat(screen, 3, axis=2).astype(np.uint8)
    for picture, at in ((DRILL_PICTURE, drill), (STORAGE_PICTURE, storage)):
        if at:
            paste(screen, picture, at)
    return screen


def like(picture: np.ndarray, share: float) -> np.ndarray:
    """``picture`` with something else showing through: less like it."""
    return cv2.addWeighted(picture, share, building(9), 1 - share, 0)


def save(root, folder: str, name: str, picture: np.ndarray) -> None:
    (root / folder).mkdir(parents=True, exist_ok=True)
    assert cv2.imwrite(str(root / folder / f"{name}.png"), picture)


@pytest.fixture
def vision(tmp_path):
    save(tmp_path, T.DARK_DRILL, "1", DRILL_PICTURE)
    save(tmp_path, T.DARK_STORAGE, "1", STORAGE_PICTURE)
    return Vision(TemplateLibrary(tmp_path))


def test_the_area_is_the_map_s_diamond_on_a_1177_by_920_screen():
    inside = darkelixir.area((920, 1177, 3))
    for x, y in ((587, 413), (187, 413), (1020, 413), (587, 96), (587, 747)):  # the furthest buildings labelled
        assert inside[y, x]
    # loot panel, resources, End Battle, Next, troop bar
    for x, y in ((20, 60), (1150, 60), (60, 700), (1120, 700), (587, 860)):
        assert not inside[y, x]
    assert inside[759, 587] and not inside[780, 587]  # on the diamond both: cut off where the troop bar starts


def test_the_area_stays_in_the_middle_of_a_wider_screen():
    inside = darkelixir.area((920, 1636, 3))
    assert inside[413, 1636 // 2] and not inside[413, 100] and not inside[413, 1536]


def test_a_drill_and_the_storage_are_found_by_name(vision):
    found = darkelixir.find(vision, screen_with(drill=(500, 400), storage=(650, 450)))
    assert {(f.kind, f.at) for f in found} == {("drill", (500, 400)), ("storage", (650, 450))}


def test_a_drill_low_on_the_area_is_found_though_its_picture_reaches_past_it(vision):
    found = darkelixir.find(vision, screen_with(drill=(587, 747)))
    assert [(f.kind, f.at) for f in found] == [("drill", (587, 747))]


@pytest.mark.parametrize("off", [
    (60, 700),    # where End Battle is, outside the area's box
    (1000, 700),  # in the box, outside the diamond: a rock, a tree
])
def test_nothing_off_the_base_is_reported(vision, off):
    assert darkelixir.find(vision, screen_with(drill=off)) == []


def test_one_building_is_reported_once_as_the_likelier(vision, tmp_path):
    worse = cv2.addWeighted(DRILL_PICTURE, 0.75, building(3), 0.25, 0)
    save(tmp_path, T.DARK_STORAGE, "2", worse)
    found = darkelixir.find(vision, screen_with(drill=(500, 400)))
    assert [(f.kind, f.at) for f in found] == [("drill", (500, 400))]


def test_the_best_match_comes_first(vision):
    screen = screen_with(drill=(500, 400), storage=(650, 450))
    screen[380:400, 480:520] = 128  # half the drill is hidden
    found = darkelixir.find(vision, screen)
    assert [f.kind for f in found] == ["storage", "drill"]
    assert found[0].score > found[1].score


def test_only_the_surest_storage_and_the_three_surest_drills_are_kept(vision):
    screen = screen_with(storage=(650, 300))
    paste(screen, like(STORAGE_PICTURE, 0.8), (480, 300))  # a base has one storage
    drills = {(400, 420): 1.0, (500, 420): 0.9, (600, 420): 0.8, (700, 420): 0.7}  # and three drills at most
    for at, share in drills.items():
        paste(screen, like(DRILL_PICTURE, share), at)
    found = darkelixir.find(vision, screen)
    assert [f.at for f in found if f.kind == "storage"] == [(650, 300)]
    assert [f.at for f in found if f.kind == "drill"] == [(400, 420), (500, 420), (600, 420)]


def test_a_second_storage_doesnt_come_back_as_a_drill(vision, tmp_path):
    save(tmp_path, T.DARK_DRILL, "2", like(STORAGE_PICTURE, 0.7))  # a drill picture that takes storages for drills
    screen = screen_with(storage=(650, 300))
    paste(screen, like(STORAGE_PICTURE, 0.95), (480, 300))
    assert [(f.kind, f.at) for f in darkelixir.find(vision, screen)] == [("storage", (650, 300))]


def test_no_screen_or_no_pictures_finds_nothing(vision, tmp_path):
    screen = screen_with(drill=(500, 400))
    assert darkelixir.find(Vision(TemplateLibrary(tmp_path / "none")), screen) == []
    assert darkelixir.find(vision, None) == []


def test_it_stops_at_its_time_limit(vision):
    ticks = itertools.count(0, 10)  # every look at the clock is 10 s on
    screen = screen_with(drill=(500, 400))
    assert darkelixir.find(vision, screen, clock=lambda: next(ticks)) == []


@pytest.mark.parametrize("in_time, kinds", [(1, {"storage"}), (2, {"storage", "drill"})])
def test_what_was_found_before_the_time_limit_is_returned(vision, tmp_path, in_time, kinds):
    """The kinds take turns, so a slow PC doesn't lose the same one every time."""
    for folder in (T.DARK_DRILL, T.DARK_STORAGE):
        save(tmp_path, folder, "2", building(7))
    ticks = iter([0] + [1] * in_time)  # in time for the first pictures only
    screen = screen_with(drill=(500, 400), storage=(650, 450))
    found = darkelixir.find(vision, screen, clock=lambda: next(ticks, 10))
    assert {f.kind for f in found} == kinds


@pytest.mark.parametrize("kind", darkelixir.FOLDERS)
def test_every_shipped_picture_finds_its_own_kind(kind):
    vision = Vision(TemplateLibrary(TEMPLATES))
    pictures = vision.library.get(darkelixir.FOLDERS[kind])
    assert pictures
    for name, picture in pictures:
        screen = noise(920, 1177, 0)
        paste(screen, picture, (500, 400))
        found = darkelixir.find(vision, screen, clock=lambda: 0)  # (however slow the PC)
        assert [(f.kind, f.at) for f in found] == [(kind, (500, 400))], name
