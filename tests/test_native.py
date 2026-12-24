"""The Rust picture search (``native/``) against OpenCV's. Needs its library built for this computer, named by ``COCFARM_NATIVE``."""

import cv2
import numpy as np
import pytest

from farmbot import native, vision
from farmbot.geometry import Rect

pytestmark = pytest.mark.skipif(native.LIBRARY is None, reason="COCFARM_NATIVE doesn't name the library")


@pytest.fixture(params=["grey", "colour"])
def screen(request):
    small = np.random.default_rng(5).integers(0, 255, (68, 150, 3), np.uint8)
    screen = cv2.resize(small, (600, 270), interpolation=cv2.INTER_CUBIC)
    return cv2.cvtColor(screen, cv2.COLOR_BGR2GRAY) if request.param == "grey" else screen


@pytest.mark.parametrize("w, h", [(6, 5), (17, 14), (90, 21)])
def test_a_picture_is_found_where_opencv_finds_it(screen, w, h):
    picture = screen[101:101 + h, 303:303 + w].copy()
    screen[30:30 + h, 40:40 + w] = cv2.addWeighted(picture, 0.7, screen[30:30 + h, 40:40 + w], 0.3, 0)  # another, less alike
    scores = cv2.matchTemplate(screen, picture, cv2.TM_CCOEFF_NORMED)
    ys, xs = np.nonzero(scores >= 0.8)
    hits = native.Image(screen).hits(picture, 0.8)
    assert sorted(zip(hits["y"], hits["x"])) == sorted(zip(ys, xs)) and len(hits) >= 2
    assert hits["score"] == pytest.approx(scores[hits["y"], hits["x"]], abs=1e-3)


def test_the_best_place_is_looked_for_in_its_area_only(screen):
    picture, look = screen[100:130, 300:360].copy(), native.Image(screen)
    assert look.best(picture, 0.5) == pytest.approx(1.0, abs=1e-6)
    assert look.best(picture, 0.5, (0, 0, 200, 270)) == 0.5  # nothing better there


def test_a_flat_picture_or_screen_is_like_nothing(screen):
    flat = np.full_like(screen, 90)
    assert not len(native.Image(flat).hits(screen[:30, :40].copy(), 0.1))
    assert native.Image(screen).best(flat[:30, :40].copy(), 0.1) == 0.1


def test_a_large_bright_picture_doesnt_overflow():
    small = np.random.default_rng(5).integers(225, 256, (90, 160, 3), np.uint8)
    screen = cv2.resize(small, (640, 360), interpolation=cv2.INTER_CUBIC)
    assert native.Image(screen).best(screen[40:240, 100:500].copy(), 0.5) == pytest.approx(1.0, abs=1e-6)


def test_a_picture_the_search_cant_take_is_an_error(screen):
    with pytest.raises(ValueError):
        native.Image(screen).best(np.zeros((20, 20, 1 if screen.ndim == 3 else 3), np.uint8), 0.5)


def test_a_button_drawn_a_little_off_its_learned_size_is_found_at_the_first_look(screen):
    button = screen[100:130, 300:420].copy()

    class Library:
        def get(self, name):
            return [(name, button)]

    look = vision.Vision(Library())
    look.window_scale, look.scales["button"] = 0.85, 0.85  # (learned as its window popped in)
    screen[90:140, 290:430] = 120
    away = screen.copy()
    for _ in range(3):
        assert not look.find_all(away.copy(), "button", 0.85)
    drawn = vision._resized(button, 0.92)
    screen[100:100 + drawn.shape[0], 300:300 + drawn.shape[1]] = drawn
    assert look.find_all(screen, "button", 0.85)


def test_the_best_size_is_opencvs(screen, monkeypatch):
    picture = cv2.resize(screen[100:130, 300:360], None, fx=1.1, fy=1.1)
    looks = [(None, 0.6), (Rect(250, 80, 200, 100), 0.6)]
    by_rust = [vision.best_scale(screen, picture, [0.85, 0.91], region, floor) for region, floor in looks]
    monkeypatch.setattr(native, "LIBRARY", None)
    assert [size for size, _ in by_rust] == [vision.best_scale(screen, picture, [0.85, 0.91], r, f)[0] for r, f in looks]
    assert vision.best_scale(screen, picture, [0.91])[1] == pytest.approx(by_rust[0][1], abs=1e-3)
