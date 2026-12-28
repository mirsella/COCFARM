"""The builder base's views with what's remembered between passes: fewer
looks, drags and screenshots, and the same (or better) taps."""

import random

import cv2
import numpy as np

from conftest import FakeClock, fixture
from farmbot.game import Game, T, normalize
from farmbot.tasks import builder

OFF = 600  # the second base: this far up and left of the first
HUD = [(0, 0, 300, 240), (880, 0, 1177, 170), (0, 400, 130, 510), (1050, 400, 1177, 520), (0, 720, 1177, 920)]
R = 26  # px: a tap this close to a bubble collects it


def _erase(img, x, y):
    x0, y0 = max(x - 2 * R, 0), max(y - 2 * R, 0)
    patch = img[y0:y + 2 * R, x0:x + 2 * R]
    mask = np.zeros(patch.shape[:2], np.uint8)
    cv2.circle(mask, (x - x0, y - y0), R, 255, -1)
    patch[:] = cv2.inpaint(patch, mask, 3, cv2.INPAINT_TELEA)


class World:
    """Two copies of a zoomed-out builder base (the second without its gem
    mine, Clock Tower and cart): drags move the camera, clamped at the
    map's edges; a tap on a bubble collects it."""

    def __init__(self, frame, tags):
        self.frame = frame
        second = frame.copy()
        for kind, x, y in tags:
            if kind not in ("gold", "elixir"):
                _erase(second, x, y)
        h, w = frame.shape[:2]
        self.world = np.zeros((h + OFF, w + OFF, 3), np.uint8)
        self.world[:h, :w] = second
        self.world[OFF:, OFF:] = frame
        self.tags = [(k, x + OFF, y + OFF) for k, x, y in tags] + [(k, x, y) for k, x, y in tags if k in ("gold", "elixir")]
        self.ox = self.oy = OFF
        self.events: list = []
        self.taps = self.swipes = self.shots = 0

    def screenshot(self):
        self.shots += 1
        h, w = self.frame.shape[:2]
        screen = self.world[self.oy:self.oy + h, self.ox:self.ox + w].copy()
        for x0, y0, x1, y1 in HUD:
            screen[y0:y1, x0:x1] = self.frame[y0:y1, x0:x1]
        return screen

    def tap(self, x, y):
        self.taps += 1
        wx, wy = x + self.ox, y + self.oy
        for i, (kind, tx, ty) in enumerate(self.tags):
            if np.hypot(tx - wx, ty - wy) <= R and kind in ("gold", "elixir", "gems"):
                del self.tags[i]
                _erase(self.world, tx, ty)
                self.events.append(kind)
                return
        self.events.append("miss")

    def swipe(self, x1, y1, x2, y2, ms=300):
        self.swipes += 1
        self.ox = int(np.clip(self.ox - (x2 - x1), 0, OFF))
        self.oy = int(np.clip(self.oy - (y2 - y1), 0, OFF))

    def foreground_package(self):
        return ""

    def left(self):
        return sorted(k for k, *_ in self.tags if k in ("gold", "elixir", "gems"))


TAGS = [("gold", 510, 358), ("elixir", 510, 495), ("cart", 753, 144), ("clock", 767, 321)]


def _game(real_vision, world):
    clock = FakeClock()
    return Game(world, real_vision, sleep=clock.sleep, clock=clock, reference_height=920, ui_scale=1.0,
                rng=random.Random(0))


def test_both_bases_are_emptied_in_few_looks_and_later_passes_drag_less(real_vision):
    frame = normalize(fixture("bb_clock_ready.png"))
    world = World(frame, TAGS)
    game = _game(real_vision, world)
    assert sorted(builder.collect_resources(game, restore=False)) == ["elixir", "gold"]
    assert world.left() == [] and "miss" not in world.events
    first = (world.shots, world.swipes)
    # Two drags to the second base, one more to see the camera stop; left
    # there (what comes next goes by the Build list and the Battle button).
    assert first[1] == 3
    assert (world.ox, world.oy) != (OFF, OFF) and builder.memory(game).on_second
    # No battle since: the next round starts back on the first base, by the drags remembered.
    world.swipes = 0
    builder.back_to_first_base(game)
    assert world.swipes == 2 and (world.ox, world.oy) == (OFF, OFF)
    # Next pass (refilled): the drags it took are remembered.
    world.__init__(frame, TAGS)
    builder.collect_resources(game, restore=False)
    assert world.left() == [] and "miss" not in world.events
    assert world.swipes == 2 and world.shots < first[0]


def test_the_first_base_is_emptied_and_the_second_isnt_visited_on_a_phone(real_vision, monkeypatch):
    monkeypatch.setattr(builder.hud, "on_phone", lambda game: True)
    world = World(normalize(fixture("bb_clock_ready.png")), TAGS)
    assert sorted(builder.collect_resources(_game(real_vision, world))) == ["elixir", "gold"]
    assert world.left() == ["elixir", "gold"] and "miss" not in world.events  # (the second base's own)
    assert world.swipes == 0


def test_a_remembered_drag_count_that_falls_short_drags_on(real_vision):
    noise = np.random.default_rng(0).integers(0, 256, (23, 30, 3), np.uint8)
    world = World(cv2.resize(noise, (1177, 920), interpolation=cv2.INTER_NEAREST), [])
    game = _game(real_vision, world)
    builder._to_second_base(game)
    assert (world.ox, world.oy) == (0, 0) and builder.memory(game).second_drags == 2
    builder.memory(game).second_drags = 1  # out of date
    world.ox = world.oy = OFF
    builder._to_second_base(game)
    assert (world.ox, world.oy) == (0, 0) and builder.memory(game).second_drags == 2


def test_one_bubble_seen_by_two_pictures_is_tapped_once(real_vision):
    frame = normalize(fixture("bb_village.webp"))
    game = _game(real_vision, World(frame, []))
    game.refresh()
    spots = builder.bubbles(game, ("gold", "elixir", "gems"), frame)
    assert sorted(k for k, *_ in spots) == ["elixir", "elixir", "gems", "gold"]  # one elixir is the cart's, by the dock
    order = builder._tap_order(spots)
    assert len(order) == 3 and not any(builder._by_the_dock(*s) for s in order)
    assert builder._tap_order([s for s in spots if builder._by_the_dock(*s)]) == [("elixir", 778, 79)]


def test_scaled_looks_find_the_same_as_scoring_every_size(real_vision):
    game = _game(real_vision, World(normalize(fixture("bb_clock_ready.png")), []))
    game.refresh()
    bubble = builder._sized_match(game, T.BB_CLOCK_READY, builder.CLOCK_SIZES, builder.CLOCK_THRESHOLD)
    assert bubble is not None and abs(bubble.x - 767) <= 3 and abs(bubble.y - 321) <= 3
    assert builder.memory(game).sizes  # remembered: tried first next time
    assert builder._cart_tags(game, game.screen, builder.CART_AREA) == [(753, 144)]
