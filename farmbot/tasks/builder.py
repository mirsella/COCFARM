"""Builder base: sail over, attack, and see both stages of the battle through.

A builder battle has two bases. Taking the first to 100% moves the attack on
to a second one, with a few more troops. Each stage is played the same way:

1. A Power P.E.K.K.A. leads the hero when available. With scouting on,
   each stage gets its own approach and a fresh reinforcement leads survivors.
2. The remaining troops follow. A large P.E.K.K.A. group can send a pair
   down a nearby flank after the main entry has worked.
3. Troop abilities fire in batches (``ability_batch`` cards at a time,
   ``ability_delay`` seconds apart); a Power P.E.K.K.A.'s at half health
   or earlier beside a priority target.
4. The hero waits for all three charge bars unless badly wounded. Where
   the bars can't be seen, the ability fires once, ``hero_ability_after``
   seconds after the hero landed.

The band across the top of each card says what is going on: purple = ready
to deploy, green = on the field, grey = dead.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from typing import Callable

import cv2
import numpy as np

from farmbot import diag, hud, human, redline, result, scout, text
from farmbot.config import BuilderConfig
from farmbot.geometry import Rect
from farmbot.tasks.search import Loot
from farmbot.game import VIEW_NEAR, VIEW_STILL, Game, T, looked_late, view_area, view_change, view_shift
from farmbot.tasks.build_list import asks_for_gems
from farmbot.tasks import village
from farmbot.vision import Match, Vision

log = logging.getLogger(__name__)

# Map corners of the zoomed-out builder battle (bot coordinates). The bottom
# corner is under the troop bar, so it isn't used.
CORNERS = {"left": (200, 468), "top": (595, 165), "right": (995, 455)}
MAP = np.array([(170, 468), (595, 140), (1020, 455), (600, 770)])
ISO_RATIO = 0.75
MAX_STAGES = 3  # two in practice; one more in case of a surprise
# The elixir cart sits by the dock (zoomed-out builder base, bot coordinates);
# its tag looks just like an elixir collector's bubble.
CART_AREA = (690, 90, 830, 200)  # x0, y0, x1, y1
BUBBLE_THRESHOLD = 0.8
BUBBLE_STAYED = 12  # px: a bubble this close to the one just tapped is the same one
CARD_DETAIL = 25.0  # grey-level spread of a card's picture (cards ~50, empty slots under 10)
PLACE_OUT = 3  # steps a refused drop point is first moved out by, to the edge
PLACE_STEPS = 6  # tries from the drop point in towards the base
PLACE_STEP = 0.15  # share of the way to the base each move covers
BATTLE_AREA = [0, -200, 220, 200]  # [x, y, w, h]: the Battle button, bottom left

# Timings, in seconds.
DRAG_SETTLE = 1  # after dragging the map, for the view to come to rest
SHORT_DRAG_SETTLE = 0.8  # after a short drag
GLIDE_SETTLE = 0.5  # a view still gliding from a drag: looked at again
POLL = 0.5  # between looks while waiting for a screen
WINDOW_TIMEOUT = 4  # for a window (the cart's, the Clock Tower's, the Build list) to open
WINDOW_CLOSE_WAIT = 0.6  # after closing a window over the builder base
COLLECT_TAP_WAIT = 1.0  # after tapping a bubble
CART_FLY_WAIT = 3.0  # the elixir flies to the storage over the window's X
CART_CLOSE_WAIT = 1.0  # after closing the cart's window
BOOST_CONFIRM_WAIT = 2.0  # after confirming the Clock Tower's free boost
COUNTERS_SETTLE = 1.5  # the resource counters run down to what's left
BUILD_LIST_WAIT = 1.2  # the Build list scrolls into place
BUTTONS_FADE_IN = 0.6  # a selected wall's buttons fade in
PICKER_TIMEOUT = 3  # for the hero picker to open
HERO_TAP_WAIT = 0.8  # after tapping in the hero picker
SAIL_TIMEOUT = 20  # for the boat ride to the builder base
FIND_NOW_TIMEOUT = 6  # for Find Now to show
SEARCH_POLL = 1.0  # between looks while the opponent is searched for
BATTLE_BUTTON_TIMEOUT = 10  # for Battle to show again after a cancelled search
PLACE_WAIT = 0.6  # after dropping the first unit (part of the troop delay)
STAGE_POLL = 0.5  # after a batch of troops, before the bar is read again
SURRENDER_WAIT = 0.6  # after End Battle, for Surrender's question
SURRENDER_TIMEOUT = 3  # for Surrender's Okay
RESULT_TIMEOUT = 15  # for the result screen (or the village after it)
SETTLE_POLL = 0.4  # between looks while the village loads after a battle
BATTLE_POLL = 0.5  # between looks while a battle plays
RESULT_GRACE = 90  # seconds past the battle's own time for its result to show
RESULT_POLL = 2  # between looks for the result


class BuilderError(RuntimeError):
    pass


class DeploymentCountError(BuilderError):
    """A deployment count is unknown: finish the battle, then stop without retry."""


# ------------------------------------------------------------------ getting there
def in_builder_base(game: Game, refresh: bool = True) -> bool:
    """Whether the screen shows the builder base (``refresh``: looks again first)."""
    if not game.has(T.BB_BATTLE):
        return False
    if refresh:
        game.refresh()
    return game.find(T.BB_BATTLE, region=hud.from_left(game, game.region(BATTLE_AREA))) is not None


BOAT_SIZES = (0.9, 1.0, 1.1, 1.2, 1.3, 1.4, 1.5, 1.6)  # the village isn't always zoomed all the way out, and
# on a tall wide screen (2560 x 1152) the boat home shows at 1.45. At 1.4-1.6 the boat pictures
# matched nothing but boats on 300 screens (phones' and the PC's).
MARKER_SIZES = BOAT_SIZES[:5]  # the marker's lower threshold let 1.6 match the maintenance screen
BOAT_THRESHOLD = 0.85
BOAT_DRAG = (500, 250, 400, 600, 600)  # x1, y1, x2, y2, ms: pulls the builder base's dock down into view
HOME_BOAT_DRAG = (500, 560, 640, 220, 600)  # pulls the home village's dock (bottom left) up into view
# The map holds two bases; the second lies up and left of the first (whose
# dock the boat home is at). Upgrading something on the second leaves the
# camera there: drag the map up and left (the view goes down and right)
# until it stops moving, at the first base, then pull the dock into view.
# Drags stay clear of the buttons a selected building shows at the bottom.
FIRST_BASE_DRAG = (725, 580, 425, 280, 700)
# The home village's view can settle low, the boat (bottom left) behind the
# Battle button: drag the map up and right, the boat with it.
HOME_BOAT_DRAG = (600, 450, 750, 250, 600)  # x1, y1, x2, y2, ms
HOME_BOAT_DRAGS = 3
BATTLE_BUTTON = (3.0, 12.0, 1.5)  # around the Battle label, in its heights (either side, above, below): the
# button and the margin its touch reaches past it (a boat 45 px above it opened the battle menu)
# The row of buttons along the bottom (event buttons, News, chests) starts this many Battle-label
# heights above the label, all the way across: on a wide phone the boat can sit behind it far
# right of the Battle button (2340 x 1080: a boat 16 px above the label opened the news).
BOTTOM_ROW = 3.0
FIRST_BASE_DRAGS = 8


def _find_scaled(game: Game, name: str, threshold: float = BOAT_THRESHOLD,
                 below: float = 0.0, sizes: tuple[float, ...] = BOAT_SIZES) -> tuple[int, int] | None:
    """Centre of ``name`` on screen at whatever size it shows, or ``None``.
    ``below``: the point this many of its heights under its centre instead."""
    game.refresh()
    match = game.find(name) if not below else None
    if match is not None:
        return match.x, match.y
    found = _sized_match(game, name, sizes, threshold)
    return None if found is None else (found.x, found.y + round(below * found.h))


def _sized_match(game: Game, name: str, sizes: tuple[float, ...], threshold: float):
    """The best match of ``name`` on the current screenshot at whichever of
    ``sizes`` it shows, or ``None``. Each picture is tried first at the
    size it last matched at, alone (one look instead of one per size, and
    no screen-wide scoring); at every size when it isn't found there."""
    from farmbot.vision import match_template, _resized

    known = memory(game).sizes
    for tname, image in game.vision.library.get(name):
        last = known.get(tname)
        if last:
            found = match_template(game.screen, _resized(image, last), threshold)
            if found:
                return found[0]
        # Every size, each looked at coarse to fine (a fraction of scoring the whole screen at each).
        best = None
        for scale in sizes:
            found = match_template(game.screen, _resized(image, scale), threshold)
            if found and (best is None or found[0].score > best[1].score):
                best = scale, found[0]
        if best is not None:
            known[tname] = best[0]
            return best[1]
    return None


# A scenery can draw its own boat (a ghost ship, say), somewhere else on the
# shore; the game then pins a small picture of the usual boat above it. The
# pin is small and drawn over the scenery, so it matches less exactly than
# the boat does (0.81 live, the next best spot 0.62).
MARKER_THRESHOLD = 0.72
MARKER_TO_BOAT = 1.7  # the boat's middle, in marker heights under the marker's


def _marked_boat(game: Game) -> tuple[int, int] | None:
    """The boat under the scenery's boat marker, or ``None``."""
    if not game.has(T.BB_BOAT_MARKER):
        return None
    return _find_scaled(game, T.BB_BOAT_MARKER, MARKER_THRESHOLD, MARKER_TO_BOAT, MARKER_SIZES)


def go_to_builder_base(game: Game) -> bool:
    """Sail from the home village to the builder base. True once there."""
    if in_builder_base(game):
        return True
    game.zoom_out()
    boat = _home_boat(game)
    if boat is None:
        # On short screens (phones) the dock, bottom left, can sit off screen
        # or under the bottom buttons: drag the map up into view.
        game.swipe(*HOME_BOAT_DRAG)
        game.wait(1)
        boat = _find_scaled(game, T.BB_HOME_BOAT)
    if boat is None:
        raise BuilderError("boat to the builder base not visible; is the home village showing?")
    game.tap(*boat)
    if not game.wait_for(T.BB_BATTLE, timeout=SAIL_TIMEOUT):
        raise BuilderError("builder base didn't load")
    log.info("Sailed to the builder base")
    return True


def _home_boat(game: Game) -> tuple[int, int] | None:
    """The home village's boat, clear of the Battle button: the view can
    settle low, with the boat behind the button (a tap there opens the
    battle menu) or off the screen. Then the view is dragged up and right
    and looked at again."""
    for look in range(HOME_BOAT_DRAGS + 1):
        boat = _find_scaled(game, T.BB_HOME_BOAT) or _marked_boat(game)
        if boat is not None and not _behind_battle(game, boat):
            return boat
        if look == HOME_BOAT_DRAGS:
            break
        log.info("The boat is %s; dragging the view", "behind the buttons" if boat else "out of sight")
        game.swipe(*HOME_BOAT_DRAG)
        game.wait(DRAG_SETTLE)
    return None


def _behind_battle(game: Game, point: tuple[int, int]) -> bool:
    if not game.has(T.BATTLE):
        return False
    label = game.find(T.BATTLE)  # the button's "Battle" label, at its bottom
    if label is None:
        return False
    if point[1] >= label.y - BOTTOM_ROW * label.h:
        return True  # behind the bottom row of buttons
    side, above, below = (round(k * label.h) for k in BATTLE_BUTTON)
    return (abs(point[0] - label.x) <= label.w // 2 + side
            and label.y - above <= point[1] <= label.y + below)


def _boat_at_first_base(game: Game) -> tuple[int, int] | None:
    """Drag the view to the first base (see FIRST_BASE_DRAG), looking for
    the boat home on the way, then pull its dock into view."""
    before = game.refresh().copy()
    for _ in range(FIRST_BASE_DRAGS):
        game.swipe(*FIRST_BASE_DRAG)
        game.wait(DRAG_SETTLE)
        boat = _find_scaled(game, T.BB_BUILDER_BOAT)
        if boat is not None:
            return boat
        if view_change(before, game.screen) < VIEW_STILL:
            break  # at the map's edge: the first base
        before = game.screen.copy()
    game.swipe(*BOAT_DRAG)
    game.wait(DRAG_SETTLE)
    return _find_scaled(game, T.BB_BUILDER_BOAT)


def go_to_home_village(game: Game) -> bool:
    """Sail back from the builder base. True if it did."""
    if not in_builder_base(game):
        return False
    game.zoom_out()
    boat = _find_scaled(game, T.BB_BUILDER_BOAT)
    if boat is None:
        # Fresh from loading, the dock sits under the resource bars (top
        # right): drag the map down to bring it into view.
        game.swipe(*BOAT_DRAG)
        game.wait(DRAG_SETTLE)
        boat = _find_scaled(game, T.BB_BUILDER_BOAT)
    if boat is None:
        log.info("Boat home not in view: looking for it at the first base")
        boat = _boat_at_first_base(game)
    for tries in range(2):
        if boat is None:
            log.info("Boat to the home village not visible")
            return False
        game.wait(GLIDE_SETTLE)  # (found while the view still glided from a drag: found again where it stopped)
        boat = _find_scaled(game, T.BB_BUILDER_BOAT) or boat
        game.tap(*boat)
        if _home_loaded(game, HOME_LOADS):
            log.info("Sailed back to the home village")
            return True
        if not in_builder_base(game) or tries:
            break
        # Still here: the tap missed the boat (it took it for the dock, or the view moved).
        log.info("Boat home tapped, but still in the builder base: looking for it again")
        boat = _find_scaled(game, T.BB_BUILDER_BOAT)
    log.info("Home village didn't load")
    return False


HOME_LOADS = 20.0  # s at most from the boat tapped to the home village shown


def _home_loaded(game: Game, timeout: float) -> bool:
    """The home village is shown: its Battle button, and not the builder
    base's (the two look alike: the home one's picture is found on the
    builder base's too)."""
    deadline = game.clock() + timeout
    while True:
        game.refresh()
        if not in_builder_base(game, refresh=False) and game.find(T.BATTLE) is not None:
            return True
        if game.clock() >= deadline:
            return False
        game.wait(POLL)


# Putting the camera back where a picture of the view was taken (upgrading
# moves it onto what was upgraded, and the elixir cart is looked for at a
# fixed spot). The builder base's map holds two bases, so there's no
# middle to centre on as at home: the two pictures are matched instead,
# by features (they only need to overlap in part).
VIEW_STEP = 350  # px per drag at most
# Shorter drags read as taps in the game: they select (and a drag starting on
# a selected building moves it). A smaller move goes out and back.
VIEW_LEAST_DRAG = 80
VIEW_MS = 900
VIEW_TRIES = 9
# No overlap: drag the map one way and look again, then back past where it
# started the other way (where it was 0, -300, 0, +300, 0, ... drags away).
VIEW_SEARCH = [(-300, -300), (300, 300), (300, 300), (-300, -300)]


def restore_view(game: Game, reference: np.ndarray) -> bool:
    """Drag the map back to where it was in ``reference`` (a zoomed-out
    screen). True once it's there. When the views don't overlap (the
    camera went to the second base, say), it goes to the first base, which
    the builder base opens on, and looks again from there."""
    if _restore_view(game, reference):
        return True
    log.info("Builder base view: looking for it again from the first base")
    _to_first_base(game)
    if _restore_view(game, reference):
        return True
    log.info("Couldn't put the builder base view back")
    return False


def _to_first_base(game: Game) -> None:
    """Drag the view down and right until it stops: the first base."""
    before = game.refresh().copy()
    for _ in range(FIRST_BASE_DRAGS):
        game.swipe(*FIRST_BASE_DRAG)
        game.wait(DRAG_SETTLE)
        if view_change(before, game.refresh()) < VIEW_STILL:
            break
        before = game.screen.copy()


def _restore_view(game: Game, reference: np.ndarray) -> bool:
    x0, y0, x1, y1 = view_area(reference)
    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
    searched = 0
    for _ in range(VIEW_TRIES):
        shift = view_shift(reference, game.refresh())
        log.debug("Builder base view: %s from where it was", shift)
        if shift is None and _close_window(game):
            continue  # it hid the map
        if shift is None:
            dx, dy = VIEW_SEARCH[searched % len(VIEW_SEARCH)]
            searched += 1
        else:
            if max(map(abs, shift)) <= VIEW_NEAR:
                return True
            dx, dy = (int(np.clip(-v, -VIEW_STEP, VIEW_STEP)) for v in shift)
        _drag(game, cx, cy, dx, dy)
    return False


def _drag(game: Game, cx: int, cy: int, dx: int, dy: int) -> None:
    """Move the map by (dx, dy) with drags around (cx, cy), none short
    enough to count as a tap."""
    moves = [(dx, dy)]
    if np.hypot(dx, dy) < VIEW_LEAST_DRAG:
        moves = [(dx + VIEW_LEAST_DRAG, dy), (-VIEW_LEAST_DRAG, 0)]
    for mx, my in moves:
        game.swipe(cx - mx // 2, cy - my // 2, cx + mx // 2, cy + my // 2, VIEW_MS)
        game.wait(SHORT_DRAG_SETTLE)


# ------------------------------------------------------------------ collecting
# A full collector (or the full elixir cart) wears a red tag with its
# resource's icon on it, gold coin or elixir drop, rather than the usual
# bubble: found by its colours, as gold collectors' coins vary.
TAG_RED = ((3, 150, 120), (12, 255, 230))  # HSV
TAG_SIZE = (18, 48)  # px, either side
TAG_FILL = (0.25, 0.8)  # share of the tag's box that's red (the icon fills the rest)
TAG_ICON = {"gold": ((18, 120, 150), (35, 255, 255)), "elixir": ((125, 100, 100), (155, 255, 255))}
TAG_ICON_SHARE = 0.3  # of the middle of the tag


def full_tags(screen: np.ndarray) -> list[tuple[str, int, int]]:
    """``(kind, x, y)`` of each red "full" tag on the builder base, its
    icon's resource as ``kind``."""
    hsv = cv2.cvtColor(screen, cv2.COLOR_BGR2HSV)
    red = cv2.inRange(hsv, *TAG_RED)
    count, _, stats, _ = cv2.connectedComponentsWithStats(red)
    tags = []
    for i in range(1, count):
        x, y, w, h, area = (int(v) for v in stats[i])
        if not (TAG_SIZE[0] <= w <= TAG_SIZE[1] and TAG_SIZE[0] <= h <= TAG_SIZE[1] and 0.7 <= w / h <= 1.5):
            continue
        if not TAG_FILL[0] <= area / (w * h) <= TAG_FILL[1]:
            continue
        middle = hsv[y + h // 4:y + 3 * h // 4, x + w // 4:x + 3 * w // 4]
        for kind, (low, high) in TAG_ICON.items():
            if np.count_nonzero(cv2.inRange(middle, low, high)) >= TAG_ICON_SHARE * middle.shape[0] * middle.shape[1]:
                tags.append((kind, x + w // 2, y + h // 2))
                break
    return tags


def _in_cart_area(x: int, y: int) -> bool:
    x0, y0, x1, y1 = CART_AREA
    return x0 <= x <= x1 and y0 <= y <= y1


def collect_resources(game: Game, tries: int = 4,
                      kinds: tuple[str, ...] = ("gold", "elixir", "gems")) -> list[str]:
    """Empty the first base's full gold mines, elixir collectors and gem
    mine (of ``kinds``: leave out a full storage's, whose collectors can't
    be emptied) by tapping their bubbles (never the elixir cart's tag).
    Returns what was collected. The second base isn't visited: 15 of 17
    trips there on a phone found nothing."""
    game.zoom_out()
    collected = _collect_in_view(game, tries, kinds)
    if collected:
        log.info("Collected builder base %s", ", ".join(collected))
    return collected


@dataclass
class Memory:
    """What the builder base looked like last time, kept on the game for
    the session: the layout rarely changes, so it saves looking and
    dragging. Everything here is checked against what's on screen before
    it's used, and forgotten (looked for afresh) when it doesn't fit."""
    second_drags: int = 0  # drags from the first base to the second's edge (0: not known)
    second_view: np.ndarray | None = None  # the screen at the second base's edge
    # The elixir cart's tag: where it was on the screen kept with it (its
    # tag looks like an elixir bubble, and out of its usual spot it's
    # told apart only by tapping it, which opens its window).
    cart_view: np.ndarray | None = None
    cart: tuple[int, int] | None = None
    sizes: dict[str, float] = field(default_factory=dict)  # picture -> the size it last matched at (boat, clock)

    def remember_cart(self, screen: np.ndarray, point: tuple[int, int]) -> None:
        """Keeps where the cart was seen, and the screen it was seen on."""
        self.cart_view, self.cart = screen.copy(), point

    def cart_on(self, screen: np.ndarray) -> tuple[int, int] | None:
        """Where the cart's tag is on ``screen``, as remembered, or ``None``
        (not known, or the two views don't overlap)."""
        if self.cart is None or self.cart_view is None:
            return None
        shift = view_shift(self.cart_view, screen)
        return None if shift is None else (self.cart[0] + shift[0], self.cart[1] + shift[1])


def memory(game: Game) -> Memory:
    """The game's builder base memory (made on first use)."""
    return game.__dict__.setdefault("_bb_memory", Memory())


def _to_second_base(game: Game) -> np.ndarray:
    """Drag the view up and left until it stops: the second base. Returns
    the screenshot it ended on. The drags it took last time are made in a
    row, then the view checked against the one they reached then (the
    camera stops at the map's edge, so it's the same view); without that,
    or if it isn't, it drags on until a drag doesn't move it."""
    x1, y1, x2, y2, ms = FIRST_BASE_DRAG
    mem = memory(game)
    drags = 0
    if mem.second_drags and mem.second_view is not None:
        for _ in range(mem.second_drags):
            game.swipe(x2, y2, x1, y1, ms)
            game.wait(DRAG_SETTLE)
        drags = mem.second_drags
        shift = view_shift(mem.second_view, game.refresh())
        if shift is not None and max(map(abs, shift)) <= VIEW_NEAR:
            return game.screen
        log.info("Builder base: the second base isn't where it was (%s off); dragging on", shift)
        mem.second_drags, mem.second_view = 0, None
    before = game.screen if game.screen is not None else game.refresh()
    before = before.copy()
    for _ in range(FIRST_BASE_DRAGS):
        game.swipe(x2, y2, x1, y1, ms)
        game.wait(DRAG_SETTLE)
        if view_change(before, game.refresh()) < VIEW_STILL:
            mem.second_drags, mem.second_view = max(drags, 1), game.screen.copy()
            break
        drags += 1
        before = game.screen.copy()
    return game.screen


BUBBLE_NAMES = (("gold", T.BB_COLLECT_GOLD), ("elixir", T.BB_COLLECT_ELIXIR), ("gems", T.BB_COLLECT_GEMS))
# The elixir cart's tag can show outside CART_AREA (the view isn't always
# where the boat left it): an elixir bubble up here, by the dock, may be the
# cart, so it's tapped last, on its own (its window would catch other taps).
DOCK_AREA = (600, 0, 1060, 420)  # x0, y0, x1, y1
SAME_SPOT = 20  # px: two finds this close are one bubble (seen by two of its pictures)


def bubbles(game: Game, kinds: tuple[str, ...], screen: np.ndarray | None = None) -> list[tuple[str, int, int]]:
    """``(kind, x, y)`` of every bubble or red "full" tag of ``kinds`` on
    one screenshot (the current one, or a fresh one if there's none), one
    per collector, clear of the elixir cart's usual spot."""
    if screen is None:
        screen = game.screen if game.screen is not None else game.refresh()
    from farmbot.game import find_pool

    # Each picture on its own thread (OpenCV lets go of Python's lock while
    # matching), the red tags meanwhile.
    pool = find_pool()
    looks = [(kind, [pool.submit(game.vision.find_all, screen, tname, BUBBLE_THRESHOLD)
                     for tname, _ in game.vision.library.get(name)])
             for kind, name in BUBBLE_NAMES if kind in kinds and game.has(name)]
    found: list[tuple[str, int, int]] = []
    tags = full_tags(screen) if {"gold", "elixir"} & set(kinds) else []
    for kind, futures in looks:
        matches = sorted((m for f in futures for m in f.result()), key=lambda m: -m.score)
        spots = [m.point for m in matches]
        spots += [(x, y) for tag, x, y in tags if tag == kind]  # full: a red tag
        for x, y in spots:
            if _in_cart_area(x, y) or any(np.hypot(x - fx, y - fy) <= SAME_SPOT for _, fx, fy in found):
                continue
            found.append((kind, x, y))
    return found


def _by_the_dock(kind: str, x: int, y: int) -> bool:
    x0, y0, x1, y1 = DOCK_AREA
    return kind == "elixir" and x0 <= x <= x1 and y0 <= y <= y1


def _near(point: tuple[int, int], points: list[tuple[int, int]], distance: float) -> bool:
    return any(np.hypot(point[0] - x, point[1] - y) <= distance for x, y in points)


def _tap_order(spots: list[tuple[str, int, int]]) -> list[tuple[str, int, int]]:
    """The bubbles in an order that keeps the finger's path short (nearest
    next, from the left), one that may be the elixir cart last, alone."""
    plain = [s for s in spots if not _by_the_dock(*s)]
    order: list[tuple[str, int, int]] = []
    while plain:
        last = order[-1][1:] if order else (0, 0)
        nxt = min(plain, key=lambda s: np.hypot(s[1] - last[0], s[2] - last[1]))
        plain.remove(nxt)
        order.append(nxt)
    return order or [s for s in spots if _by_the_dock(*s)][:1]


def _collect_in_view(game: Game, tries: int, kinds: tuple[str, ...] = ("gold", "elixir", "gems")) -> list[str]:
    """Tap every bubble in view, all kinds from one look, then look again:
    a bubble still there after its tap means its storage is full (or it
    isn't a bubble), and it isn't tapped again (that only selects the
    building, and a drag starting on it would move it)."""
    screen: np.ndarray | None = None
    collected: list[str] = []
    tapped: list[tuple[int, int]] = []
    cart: list[tuple[int, int]] = []  # bubbles that turned out to be the elixir cart's
    said: set[str] = set()
    dock = False  # the last tap was on a bubble by the dock (perhaps the cart's)
    looked: np.ndarray | None = None  # the screen the last taps were aimed on
    for _ in range(tries):
        if screen is None:
            screen = game.refresh()
        if dock and _cart_open(game):
            # The last tap was the cart's tag: keep clear of it from now on.
            cart.append(tapped[-1])
            if looked is not None:
                memory(game).remember_cart(looked, tapped[-1])
            _close_window(game, look=False)
            screen = None
            continue
        if _close_window(game, look=False):
            screen = None
            continue  # it hid the map
        spots = bubbles(game, kinds, screen)
        if not cart and any(_by_the_dock(*s) for s in spots):
            known = memory(game).cart_on(screen)
            if known is not None:
                cart.append(known)
        spots = [s for s in spots if not _near(s[1:], cart, BUBBLE_STAYED)]
        for kind, x, y in spots:
            if _near((x, y), tapped, BUBBLE_STAYED) and kind not in said:
                said.add(kind)
                log.info("Builder base %s: the bubble stayed (storage full?)", kind)
        fresh = _tap_order([s for s in spots if not _near(s[1:], tapped, BUBBLE_STAYED)])
        if not fresh:
            break
        looked = screen
        for kind, x, y in fresh:
            game.tap(x, y, jitter=3)
            game.wait(COLLECT_TAP_WAIT)
            tapped.append((x, y))
            dock = _by_the_dock(kind, x, y)
            if kind not in collected:
                collected.append(kind)
        screen = None
    return collected


def _cart_open(game: Game) -> bool:
    """The elixir cart's window is open (its Collect button shows)."""
    return game.has(T.BB_CART_COLLECT) and game.find(T.BB_CART_COLLECT, threshold=0.8) is not None


def _close_window(game: Game, look: bool = True) -> bool:
    """Close a window a tap opened over the map (the elixir cart's, when
    the second base's view brings it out of its usual place): drags under
    it would only scroll it. True if one was. ``look``: on a fresh
    screenshot (else the one just taken)."""
    if not game.has(T.CLOSE):
        return False
    if look or game.screen is None:
        game.refresh()
    if not game.click(T.CLOSE):
        return False
    log.info("Closed a window over the builder base")
    game.wait(WINDOW_CLOSE_WAIT)
    return True


def collect_elixir_cart(game: Game, full_only: bool = False) -> bool | None:
    """Open the elixir cart by the dock and press Collect (only while it's
    green: grey means nothing to collect). True if collected, False if empty
    or skipped, None if a phone visit failed and should stay due.
    ``full_only``: only if it's full (its tag the drop on red)."""
    if not (game.has(T.BB_COLLECT_ELIXIR) and game.has(T.BB_CART_COLLECT)):
        return False
    phone = hud.on_phone(game)
    if phone and full_only:
        return False  # the usual tag position on a phone is inside the base, over a collector
    game.zoom_out()
    if phone:
        return _collect_by_the_dock(game, game.refresh().copy())
    screen = game.screen if game.screen is not None else game.refresh()
    # Its tag: an elixir drop (as on a collector's bubble), or, once it's full, the drop on red.
    # Looked for around its usual spot only, and where it was last seen, if the view moved.
    tags = _cart_tags(game, screen, CART_AREA, full_only)
    known = memory(game).cart_on(screen) if not tags else None
    if known is not None:
        tags = [p for p in _cart_tags(game, screen, _around(known, CART_NEAR), full_only)
                if _near(p, [known], BUBBLE_STAYED)]
    if not tags:
        if not full_only:
            log.info("Elixir cart: nothing to collect")
        return False
    if full_only:
        log.info("Elixir cart: full; collecting it before its turn")
    return _empty_cart(game, tags[0], screen)


def _phone_cart_button(game: Game) -> Match | None:
    """Only trust Collect inside the cart. The grey button scores about
    0.82 on the POCO, and a size learned mid-animation can miss it entirely."""
    if not game.has(T.BB_CART_TITLE) or not game.find(T.BB_CART_TITLE):
        return None
    button = game.find(T.BB_CART_COLLECT, threshold=0.8)
    if button is None:
        # The title confirms the window is open: remeasure at phone sizes
        # even if adaptive matching is resting after an earlier miss.
        matches = game.find_any_size(T.BB_CART_COLLECT, (1.1, 1.05, 1.0, 0.95), 0.8)
        if matches:
            button = matches[0]
            log.debug("Elixir cart: found Collect after remeasuring (match %.2f)", button.score)
    return button


def _open_phone_cart(game: Game, point: tuple[int, int]) -> Match | None:
    """Wait for the cart title before trusting a Collect button on a phone."""
    if not game.has(T.BB_CART_TITLE):
        log.warning("Elixir cart: missing title picture; leaving Collect alone")
        return None
    for attempt in range(2):  # (a tap gets lost now and then)
        if attempt:
            cart = _dock_cart(game)
            if cart is None:
                return None  # the view moved or another window opened
            point = cart.point
        game.tap(*point, jitter=3)
        if game.wait_for(T.BB_CART_TITLE, timeout=WINDOW_TIMEOUT):
            game.wait(GLIDE_SETTLE)  # let the window finish opening
            game.refresh()
            button = _phone_cart_button(game)
            if not button:
                log.warning("Elixir cart: couldn't confirm both the title and Collect; leaving it alone")
            return button
        log.warning("Elixir cart: its title didn't appear")
        if game.find(T.BB_CART_COLLECT, threshold=0.8):
            break  # a different Collect window
    return None


def _empty_cart(game: Game, point: tuple[int, int], screen: np.ndarray | None = None) -> bool | None:
    """Open the cart and collect only when green. Remember the view on PC."""
    phone = hud.on_phone(game)
    if phone:
        button = _open_phone_cart(game, point)
        if button is None:
            return None
    else:
        for _ in range(2):
            game.tap(*point, jitter=3)
            button = game.wait_for(T.BB_CART_COLLECT, timeout=WINDOW_TIMEOUT)
            if button is not None or not game.has(T.BB_CART_TITLE) or game.find(T.BB_CART_TITLE):
                break
            log.warning("Elixir cart: its window didn't open")
        if button is not None and screen is not None:
            memory(game).remember_cart(screen, point)
    collected = False
    if button is not None and _is_green(game.screen, button):
        game.tap_match(button)
        game.wait(CART_FLY_WAIT)
        if phone:
            game.refresh()
            again = _phone_cart_button(game)
            if not again or _is_green(game.screen, again):
                log.warning("Elixir cart: couldn't confirm Collect turned grey; trying again next visit")
                return None
        collected = True
        log.info("Collected the elixir cart")
    for _ in range(3):  # close the window, and make sure it's closed
        game.refresh()
        if not game.find(T.BB_CART_COLLECT, threshold=0.8):
            break
        game.click(T.CLOSE)
        game.wait(CART_CLOSE_WAIT)
    return collected


CART_SIZES = (1.0, 0.86, 0.94, 1.07)  # of its pictures, taken on a phone with the view zoomed out
CART_THRESHOLD = 0.7  # (snow falling over it takes it down to 0.79; nothing else on 80 screens got past 0.4)
CART_DRAGS = 3
CART_SHORT_DRAG = (500, 250, 450, 425, 600)  # half the distance, so the glide can't skip the dock


def cart_world(game: Game, sizes: tuple[float, ...] = CART_SIZES) -> Match | None:
    """The elixir cart itself on the current screenshot, whatever its tag shows."""
    w, h = game.size
    region = game.region([w // 6, 0, w - 2 * (w // 6), h * 4 // 5])  # (down to the row of buttons)
    matches = game.find_any_size(T.BB_CART_WORLD, sizes, CART_THRESHOLD, region)
    return matches[0] if matches else None


def _dock_cart(game: Game) -> Match | None:
    """Look for a partly covered cart only where the boat puts the dock.
    The offset scales with zoom: about 230 px left and 75 down at a boat
    width of 86. Never tap a position inferred from the boat alone."""
    cart = cart_world(game)
    if cart or not game.has(T.BB_BUILDER_BOAT):
        return cart
    boat = _sized_match(game, T.BB_BUILDER_BOAT, BOAT_SIZES + (1.7, 1.8, 1.9, 2.0), BOAT_THRESHOLD)
    if boat is None:
        return None
    x, y = boat.x - round(2.7 * boat.w), boat.y + round(0.85 * boat.w)
    w, h = game.size
    r = round(0.7 * boat.w)
    if not (w // 6 < x < w * 5 // 6 and r < y < h * 4 // 5 - r):
        return None
    region = Rect(x - r, y - r, 2 * r, 2 * r)
    for match in game.find_any_size(T.BB_CART_WORLD, CART_SIZES + (1.15, 1.25, 1.33), 0.60, region):
        if abs(match.x - x) <= r // 2 and abs(match.y - y) <= r // 2:
            log.info("Elixir cart: found by the boat (match %.2f)", match.score)
            return match
    return None


def _drag_to_cart(game: Game, drag=BOAT_DRAG, limit: int = CART_DRAGS) -> tuple[Match | None, int]:
    """Drag the dock down into view until the cart shows: the cart, and how many drags it took."""
    for drags in range(limit + 1):
        cart = _dock_cart(game)
        if cart is not None:
            # The map may still be gliding. Only use fresh coordinates.
            game.wait(GLIDE_SETTLE)
            game.refresh()
            cart = _dock_cart(game)
            if cart is not None:
                return cart, drags
        if drags == limit:
            break
        game.swipe(*drag)
        game.wait(DRAG_SETTLE)
        game.refresh()
    return None, limit


def _collect_by_the_dock(game: Game, view: np.ndarray) -> bool | None:
    """On a phone's wide screen the zoomed-out view stops short of the dock: drag it down into view,
    empty the cart there, and put the view back as it was in ``view``. True if it was collected."""
    drag = BOAT_DRAG
    cart, drags = _drag_to_cart(game)
    if cart is None:
        # The map was left with the dock below the screen, so those drags took it further away. One
        # drag up from the first base's corner is about the view the builder base opens on.
        log.info("Elixir cart: not in view; looking again in shorter steps from the first base")
        game.zoom_out(force=True)  # a battle can leave the view closer than the remembered zoom
        _to_first_base(game)
        game.swipe(*BOAT_DRAG)
        game.wait(DRAG_SETTLE)
        view = game.refresh().copy()
        drag = CART_SHORT_DRAG
        cart, drags = _drag_to_cart(game, drag, 2 * CART_DRAGS)
    collected = None
    if cart is None:
        log.warning("Elixir cart: not found by the dock")
    else:
        collected = _empty_cart(game, cart.point)
        _close_window(game)  # (still open with its Collect button not seen: the drags back would scroll it)
        if collected is False:
            log.info("Elixir cart: nothing to collect")
    x1, y1, x2, y2, ms = drag
    for _ in range(drags):  # (the dock and the base share too little for restore_view alone)
        game.swipe(x2, y2, x1, y1, ms)
        game.wait(SHORT_DRAG_SETTLE)
    restore_view(game, view)
    return collected


CART_NEAR = 40  # px around where the cart's tag was last seen, looked at when the view has moved


def _around(point: tuple[int, int], margin: int) -> tuple[int, int, int, int]:
    return point[0] - margin, point[1] - margin, point[0] + margin, point[1] + margin


def _cart_tags(game: Game, screen: np.ndarray, area: tuple[int, int, int, int],
               full_only: bool = False) -> list[tuple[int, int]]:
    """The cart's tag in ``area`` (x0, y0, x1, y1): an elixir drop, or the
    drop on red once it's full (only that, ``full_only``). Only that area
    (and a margin for the pictures' size) is looked at."""
    from farmbot.geometry import Rect

    x0, y0, x1, y1 = area
    pad = 40
    region = Rect(x0 - pad, y0 - pad, x1 - x0 + 2 * pad, y1 - y0 + 2 * pad)
    inside = (lambda x, y: x0 <= x <= x1 and y0 <= y <= y1)
    tags = [] if full_only else [m.point for m in game.find_all(T.BB_COLLECT_ELIXIR, threshold=0.75, region=region)
                                 if inside(m.x, m.y)]
    rx, ry = max(region.x, 0), max(region.y, 0)
    part = screen[ry:region.y + region.h, rx:region.x + region.w]
    tags += [(x + rx, y + ry) for kind, x, y in full_tags(part) if kind == "elixir" and inside(x + rx, y + ry)]
    return tags


CLOCK_SIZES = (0.9, 1.0, 1.1)
CLOCK_THRESHOLD = 0.8


def clock_ready(game: Game) -> bool:
    """The Clock Tower's free boost is ready: its clock bubble shows (on a
    fresh screenshot). A quick look (the bubble's size is remembered)."""
    if not (game.has(T.BB_CLOCK_READY) and game.has(T.BB_CLOCK_FREE_BOOST) and game.has(T.BB_FREE_BOOST_WINDOW)):
        return False
    game.refresh()
    return _sized_match(game, T.BB_CLOCK_READY, CLOCK_SIZES, CLOCK_THRESHOLD) is not None


def boost_clock_tower(game: Game) -> bool:
    """Use the Clock Tower's free boost if its clock bubble shows: tap the
    bubble (selects the tower), its "Free Boost!" button, then Boost in the
    "Free Boost!" window, which only ever opens for the free one. The blue
    Boost beside it (a magic item) is never touched. True if boosted."""
    if not (game.has(T.BB_CLOCK_READY) and game.has(T.BB_CLOCK_FREE_BOOST) and game.has(T.BB_FREE_BOOST_WINDOW)):
        return False
    game.refresh()
    bubble = _sized_match(game, T.BB_CLOCK_READY, CLOCK_SIZES, CLOCK_THRESHOLD)
    if bubble is None:
        return False
    game.tap(bubble.x, bubble.y, jitter=2)
    boosted = False
    button = game.wait_for(T.BB_CLOCK_FREE_BOOST, timeout=WINDOW_TIMEOUT)
    if button is not None:
        game.tap_match(button)
        if game.wait_for(T.BB_FREE_BOOST_WINDOW, timeout=WINDOW_TIMEOUT) is not None:
            confirm = game.find(T.BB_FREE_BOOST_CONFIRM)
            if confirm is not None:
                game.tap_match(confirm)
                game.wait(BOOST_CONFIRM_WAIT)
                boosted = True
                log.info("Clock Tower: free boost on")
    if not boosted:
        log.info("Clock Tower: the free boost didn't go through")
    village.close_all_windows(game)
    game.deselect(always=True)
    return boosted


# ------------------------------------------------------------------ walls
BB_ICON_OFFSET = (39, -65)  # cost icon relative to the builder Upgrade button's text
# A selected builder base wall's Upgrade button: the old builder base look,
# and the home village look the game draws there since its November 2026 update.
BB_WALL_BUTTONS = (T.BB_UPGRADE, T.UPGRADE)


def _wall_buttons(game: Game) -> dict[str | None, Match]:
    """The Upgrade buttons under a selected builder base wall, by what they
    cost ("gold", "elixir"; None: no price, like Upgrade More), in either look."""
    from farmbot.tasks.village import _icon_offset, cost_kind

    buttons = {}
    for name in BB_WALL_BUTTONS:
        if not game.has(name):
            continue
        for m in game.find_all(name):
            offset = BB_ICON_OFFSET if name == T.BB_UPGRADE else _icon_offset(m)
            buttons.setdefault(cost_kind(game.screen, m.x, m.y, offset), m)
    return buttons


def _green_button(screen: np.ndarray, region: tuple[int, int, int, int]) -> tuple[int, int] | None:
    """Centre of the biggest bright green area in ``region`` (x0, y0, x1, y1):
    the price button of the builder base upgrade window."""
    x0, y0, x1, y1 = region
    hsv = cv2.cvtColor(screen[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (35, 150, 170), (50, 255, 255))
    count, _, stats, centres = cv2.connectedComponentsWithStats(mask)
    if count < 2:
        return None
    i = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    if stats[i, cv2.CC_STAT_AREA] < 2000:
        return None
    cx, cy = centres[i]
    return round(x0 + cx), round(y0 + cy)


def upgrade_walls(game: Game, cfg: BuilderConfig, read_resources: Callable[[], Loot | None],
                  keep: dict[str, int], known: dict | None = None, last: bool = False) -> int:
    """Spend spare builder gold and elixir on builder base walls, all in one
    go as at home: Build → scroll to the cheapest "Wall x N" → Upgrade More
    until as many are selected as the spare covers at the row's price →
    Upgrade → Okay (one wall: the upgrade window's green price button);
    then again in the other resource, if it has some to spare too.
    ``keep``: how much of each resource stays. ``known``:
    kept between calls, the wall's price (see ``village.upgrade_walls``).
    ``last``: a battle comes next, which zooms out by itself, so the walls
    are left as they are (selected, zoomed in on); otherwise they're
    dropped and the view zoomed out. Returns how many walls were upgraded."""
    from farmbot.tasks.village import payable, wall_budget, walls_done

    needed = (T.BUILD, T.WALL_SUGGESTION, T.BB_UPGRADE_TITLE, T.CLOSE)
    if not cfg.walls or not all(game.has(n) for n in needed) or not any(game.has(n) for n in BB_WALL_BUTTONS):
        return 0
    # Not dropped or zoomed out first: the Build list (opened for each
    # resource) drops what an upgrade left selected, and goes by no view.
    loot = read_resources()
    budget = wall_budget(cfg.walls_use, loot, keep) if loot else []
    known = {} if known is None else known
    if not budget:
        log.info("Builder walls: %s", "nothing to spare above what's kept" if keep else
                 "how much the storages hold isn't known yet")
    else:
        # The price last seen, for each resource: they pay for different walls
        # (a low wall level takes gold only).
        budget = [k for k in budget if payable(loot, [k], keep, known.setdefault(k, {}), "Builder walls")]
    if not budget:
        if not last:  # an upgrade before may have left something selected, zoomed in on
            game.deselect()
            game.zoom_out()
        return 0
    start, upgraded = loot, {}
    try:
        for i, kind in enumerate(budget):
            if i and not payable(loot, [kind], keep, known[kind], "Builder walls"):
                continue
            count, price, loot = _upgrade_walls(game, loot, [kind], keep, known[kind])
            if count:
                upgraded[kind] = (count, price)
    finally:
        village.close_all_windows(game)
        if not last:
            # Dropped and zoomed out, not dragged back: what comes next goes
            # by the Build list, or sails home (the boat is looked for at the
            # first base whatever the view).
            _drop(game)
    if not upgraded:
        return 0
    game.wait(COUNTERS_SETTLE)
    return walls_done(start, read_resources(), upgraded, "builder base wall")


def _drop(game: Game) -> None:
    """Drop what's selected (see ``village.deselect``) and zoom out."""
    from farmbot.tasks.village import deselect

    deselect(game)
    game.zoom_out()


def _cheapest_wall(game: Game, kind: str):
    """The cheapest "Wall x N" row that ``kind`` ("gold", "elixir") can pay
    for: the list filtered to that resource and sorted Cost Min, its first
    wall. (Unfiltered, the list's walls are spread through it by price, and
    a low wall level takes gold only.) Without the filter's pictures, the
    walls found by scrolling."""
    from farmbot.tasks import build_list
    from farmbot.tasks.village import find_wall_entry, first_wall

    lst = build_list.BUILDER
    if all(game.has(n) for n in (T.LIST_FILTER, T.SORT_COST_MIN, lst.resource_filter[kind])):
        build_list.open_tab(game, "buildings", lst)
        if build_list.set_filter(game, lst.resource_filter[kind], None, T.SORT_COST_MIN, lst):
            return first_wall(game)
        log.info("Builder walls: the list's %s filter didn't set; looking through it unfiltered", kind)
    return find_wall_entry(game)


def _upgrade_walls(game: Game, loot: Loot, budget: list[str], keep: dict[str, int],
                   known: dict) -> tuple[int, int | None, Loot]:
    """One resource's walls (see ``village._upgrade_walls``). Returns how
    many walls were selected and paid for, at what price, and the
    resources left after (as paid)."""
    from farmbot.tasks.village import (MAX_WALLS, WALL_SCREENS, _keep_screen, select_more,
                                       select_wall, wall_price, price_is_red)

    # The list doesn't stay open after an upgrade, as it does at home.
    village.close_all_windows(game)
    game.refresh()
    if not game.click(T.BUILD) or not game.wait_for(T.CLOSE, timeout=WINDOW_TIMEOUT):
        log.info("Builder walls: the Build list didn't open")
        return 0, None, loot
    game.wait(BUILD_LIST_WAIT)
    entry = _cheapest_wall(game, budget[0])
    if entry is None:
        log.info("No builder base wall to upgrade in the list")
        return 0, None, loot
    price = wall_price(game, entry)
    red = not price and price_is_red(game, entry)
    if price:
        known["price"] = price
        # The list is filtered to this resource: its price, so the wall
        # needn't be selected only to find one can't be paid for.
        spare = getattr(loot, budget[0]) - keep[budget[0]]
        if spare < price:
            log.info("Builder walls: %s %s spare, a wall costs %s", f"{spare:,}", budget[0], f"{price:,}")
            return 0, None, loot
    if not select_wall(game, entry, BB_WALL_BUTTONS):
        alike = max(game.likeness(n) for n in BB_WALL_BUTTONS)
        log.info("Builder walls: no Upgrade button under the wall (%.2f alike)", alike)
        _keep_screen(WALL_SCREENS, game.screen)
        return 0, None, loot
    game.wait(BUTTONS_FADE_IN)
    game.refresh()
    buttons = _wall_buttons(game)
    kind = next((k for k in budget if k in buttons), None)
    if kind is None:
        log.info("Builder walls: no upgrade payable with %s (buttons cost %s)", budget, list(buttons))
        return 0, None, loot
    spare = getattr(loot, kind) - keep[kind]
    if not price:
        # Unread: the price last seen. Never tap Upgrade without knowing it's
        # paid for (short of loot, the game offers to make it up in gems).
        price = known.get("price")
        if not price:
            log.info("Builder walls: %s", "not enough to pay for one (its price shows red)" if red
                     else "couldn't read the price; trying again next round")
            return 0, None, loot
        log.info("Builder walls: couldn't read the price; it was %s", f"{price:,}")
    count = min(MAX_WALLS, spare // price)
    if count < 1:
        log.info("Builder walls: %s %s spare, a wall costs %s", f"{spare:,}", kind, f"{price:,}")
        return 0, None, loot
    if count > 1 and not (game.has(T.UPGRADE_MORE) and game.has(T.ADD_WALL)):
        count = 1
    if count > 1:
        count = select_more(game, count)
    game.refresh()
    buttons = _wall_buttons(game)
    if kind not in buttons:
        log.info("Builder walls: the %s Upgrade button went away", kind)
        return 0, None, loot
    game.tap_match(buttons[kind])
    if not _confirm_walls(game):
        log.info("Builder walls: the upgrade window didn't open")
        return 0, None, loot
    game.wait(COUNTERS_SETTLE)
    left = getattr(loot, kind) - count * price
    return count, price, replace(loot, **{kind: left})


def _confirm_walls(game: Game, timeout: float = WINDOW_TIMEOUT) -> bool:
    """Accept the window Upgrade opened: after Upgrade More, an "Upgrade
    Walls" question with Okay; for one wall, the upgrade window's green
    price button."""
    deadline = game.clock() + timeout
    while True:
        started = game.clock()
        game.refresh()
        okay = game.find(T.OKAY) if game.has(T.OKAY) else None
        button = (okay.x, okay.y) if okay else None
        title = game.find(T.BB_UPGRADE_TITLE) if button is None else None
        if title is not None:
            button = _green_button(game.screen, (title.x - 360, title.y + 450, title.x + 600, title.y + 720))
        if button is not None:
            if asks_for_gems(game, button[1]):
                log.warning("Builder walls: the upgrade asks for gems; leaving it alone")
                return False
            game.tap(*button)
            return True
        if game.clock() >= deadline and looked_late(started, deadline, timeout):
            return False
        game.wait(POLL)


def _is_green(screen: np.ndarray, match) -> bool:
    x0, y0 = match.x - match.w // 2, match.y - match.h // 2
    patch = cv2.cvtColor(screen[y0:y0 + match.h, x0:x0 + match.w], cv2.COLOR_BGR2HSV)
    return float(np.median(patch[:, :, 1])) > 60 and 30 <= float(np.median(patch[:, :, 0])) <= 70


# ------------------------------------------------------------------ cards
@dataclass
class Slot:
    index: int  # 0 = hero, 1.. = troops
    x: int


def slot_x(index: int, cfg: BuilderConfig) -> int:
    """The x of army card ``index`` (0: the hero)."""
    return cfg.hero_x if index == 0 else round(cfg.first_troop_x + (index - 1) * cfg.card_step)


def card_state(screen: np.ndarray, x: int, cfg: BuilderConfig) -> str:
    """"ready", "out", "dead" or "empty" for the card centred on ``x``, from
    the band across its top: purple (fresh) or dark blue (carried over from
    the first base) = ready, green = on the field, grey = dead, anything
    else = no card."""
    y = cfg.card_y
    patch = screen[y - 34:y - 18, max(x - 30, 0):x + 30]
    if patch.size == 0:
        return "empty"
    # A card shows a detailed troop picture; an empty slot is a dashed
    # outline over the map (sometimes water, the same blue as some cards).
    picture = cv2.cvtColor(screen[y - 10:y + 30, max(x - 30, 0):x + 30], cv2.COLOR_BGR2GRAY)
    if float(picture.std()) < CARD_DETAIL:
        return "empty"
    h, s, v = (float(np.median(c)) for c in cv2.split(cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)))
    if s < 30 and v > 80:
        return "dead"
    if 38 <= h <= 60 and s > 150:
        return "out"
    if 130 <= h <= 155 and s > 100 and v > 200:
        return "ready"  # fresh troop
    if 100 <= h <= 125 and s > 120 and v >= 60:
        return "ready"  # blue: counted ordinary troops, or carried-over troops
    if _health_bar(screen[y - 34:y - 18, max(x - 44, 0):max(x - 24, 0)]) >= HURT_BAR:
        return "out"  # hurt: a shorter yellow, orange or red bar on the dark track
    return "empty"


# The Power P.E.K.K.A.'s Overcharge blasts everything round her, and goes off by itself when she
# dies: on a timer it's spent at the base's edge, so it waits until she's hurt, in among the
# defences. She also goes in front of the hero, who then isn't the first one shot at. Both are
# what Marble Runner did: 59 of its 92 battles got to the second base, against 13 of 46 with the
# hero first and the timer (same phone and army; which of the two matters more isn't known).
OVERCHARGE_AT = 0.5  # her health
PEKKA_LIKENESS = 0.7  # her card: 0.77 before she's sent (dimmer, arrows over it), 0.92+ on the field; no card 0.64
TROOP_BAR = (-43, 43)  # px from a card's centre its health bar goes from and to (at 860 x 672, bot coordinates)
TROOP_BAR_ROWS = (-28, -22)  # rows of it, from the card's centre


def is_pekka(game: Game, slot: Slot, cfg: BuilderConfig, scale: float = 1.0) -> bool:
    """``slot`` holds a Power P.E.K.K.A."""
    if not game.has(T.BB_PEKKA) or game.screen is None:
        return False
    x, y = slot.x, cfg.card_y
    card = game.screen[max(y - 40, 0):y + 70, max(x - 60, 0):x + 60]
    for _, art in game.vision.library.get(T.BB_PEKKA):
        art = cv2.resize(art, None, fx=scale, fy=scale)
        if card.shape[0] < art.shape[0] or card.shape[1] < art.shape[1]:
            continue
        if float(cv2.matchTemplate(card, art, cv2.TM_CCOEFF_NORMED).max()) >= PEKKA_LIKENESS:
            return True
        # A survivor's health bar covers the helmet, but not the eyes.
        if cfg.scout_pekka and carried_health(game.screen, slot, cfg, scale) is not None:
            face = art[round(16 * scale):]
            if len(face) >= 12 and float(cv2.matchTemplate(card, face, cv2.TM_CCOEFF_NORMED).max()) >= PEKKA_LIKENESS:
                return True
    return False


def carried_health(screen: np.ndarray, slot: Slot, cfg: BuilderConfig, scale: float) -> float | None:
    """The short bar inside a survivor's ready card, including a raised selection."""
    x, y = slot.x, cfg.card_y
    half = round(34 * scale)
    band = screen[y - round(13 * scale):y + 3, x - half:x + half]
    if not band.size:
        return None
    h, s, v = cv2.split(cv2.cvtColor(band, cv2.COLOR_BGR2HSV))
    fill = (s > 125) & (v > 110) & ((h <= 65) | (h >= 170))
    # Ignore a few stray pixels in the portrait; the bar fills from the left.
    # A two-pixel error in the measured card spacing can shift the last
    # reinforcement by more than ten pixels relative to the first one.
    lengths = fill[fill[:, :14].sum(axis=1) >= 3].sum(axis=1)
    if len(lengths) < 3:
        return None
    return float(np.median(lengths)) / (2 * half)


def troop_health(screen: np.ndarray, slot: Slot, cfg: BuilderConfig, scale: float = 1.0) -> float | None:
    """The health (0-1) of the troop on the field from ``slot``, by the bar
    across its card; ``None`` if it shows none."""
    left, right = (slot.x + round(d * scale) for d in TROOP_BAR)
    top, bottom = (cfg.card_y + round(d * scale) for d in TROOP_BAR_ROWS)
    bar = screen[max(top, 0):bottom, max(left, 0):right]
    if bar.size == 0:
        return None
    hsv = cv2.cvtColor(bar, cv2.COLOR_BGR2HSV)
    h, s, v = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    lit = (((s > 120) & (v > 100) & ((h <= 85) | (h >= 170))).mean(axis=0) >= 0.7)
    if not lit[:6].any():  # it fills from its left end
        return None
    dark = np.flatnonzero(~lit[6:])
    return float(6 + dark[0] if len(dark) else len(lit)) / len(lit)


def without_hero(cfg: BuilderConfig) -> BuilderConfig:
    """No unlocked hero: ordinary troops start one card further left."""
    return replace(cfg, use_hero=False, hero_ability=False,
                   first_troop_x=round(cfg.first_troop_x - cfg.card_step))


def troop_count(screen: np.ndarray, slot: Slot, cfg: BuilderConfig, vision: Vision) -> int | None:
    """Ordinary blue cards show Nx; purple/remaining single-unit cards hold one."""
    patch = screen[cfg.card_y - 34:cfg.card_y - 18, slot.x - 30:slot.x + 30]
    h, _, v = np.median(cv2.cvtColor(patch, cv2.COLOR_BGR2HSV), axis=(0, 1))
    if not (100 <= h <= 125 and v > 170):
        return 1
    # Selecting a card raises its header eight pixels; keep both positions in view.
    pieces = text.segment(screen, Rect(slot.x + 5, cfg.card_y - 51, 43, 36))
    if len(pieces) < 2:
        return None
    digits = [vision.font("fonts/count").classify(p) for p in pieces[:-1]]  # trailing x
    if any(not char.isdigit() or score < 0.7 for char, score in digits):
        return None
    count = int("".join(char for char, _ in digits))
    return count if 0 < count <= 400 else None


HURT_BAR = 4  # px of health bar a hurt troop's card band shows at the least


def _health_bar(patch: np.ndarray) -> int:
    """Pixels of a health bar (green, yellow, orange or red) in ``patch``: the
    left end of a card's band, where the bar starts however short it is."""
    if patch.size == 0:
        return 0
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV).reshape(-1, 3)
    return int(((hsv[:, 1] > 150) & (hsv[:, 2] > 110) & ((hsv[:, 0] <= 60) | (hsv[:, 0] >= 170))).sum())


def hero_out(screen: np.ndarray, cfg: BuilderConfig) -> bool:
    """The hero is on the field: its card pops up and the health bar
    (green, or yellow/red when hurt) shows above it. A hero carried hurt to
    the second base also has a bar, but inside the top of its card (lower
    down), and still has to be placed."""
    x, y = cfg.hero_x, cfg.card_y
    band = cv2.cvtColor(screen[y - 66:y - 40, x - 38:x + 40], cv2.COLOR_BGR2HSV).reshape(-1, 3)
    bar = (band[:, 1] > 160) & (band[:, 2] > 190) & ((band[:, 0] <= 60) | (band[:, 0] >= 170))
    # Not out (or waiting at the second base): 0; out: 0.04 (badly hurt) to 0.26.
    return float(bar.mean()) > 0.018


# The hero's health bar over its card (bot coordinates at 860 x 672): it
# starts this far left of the card's centre and is this long when full. It sits lower before the hero is
# placed (between the two bases) than once it's on the field.
BAR_INSET, BAR_LENGTH = 35, 72
SWAP_BUTTON = (17, 58)  # the green swap button, relative to (hero_x, card_y)
PICKER_SLOTS = ((-35, 83), (63, 83), (161, 83))  # hero portraits relative to the "Change Heroes" title


def hero_health(screen: np.ndarray, cfg: BuilderConfig) -> float | None:
    """The hero's health (0-1) from the bar over its card: 0 if the card is
    greyed out (dead), ``None`` if there's no bar (not hurt yet)."""
    x, y = cfg.hero_x, cfg.card_y
    card = cv2.cvtColor(screen[y - 10:y + 40, x - 30:x + 30], cv2.COLOR_BGR2HSV)
    if card.size and float(np.median(card[:, :, 1])) < 30:
        return 0.0
    left = x - BAR_INSET
    band = cv2.cvtColor(screen[y - 70:y - 18, max(left - 6, 0):left + BAR_LENGTH + 6], cv2.COLOR_BGR2HSV)
    h, s, v = band[:, :, 0].astype(int), band[:, :, 1], band[:, :, 2]
    fill = (s > 150) & (v > 140) & (((h >= 35) & (h <= 65)) | ((h >= 18) & (h < 35)) | (h >= 170) | (h <= 6))
    best = 0
    for row in fill:
        run, start = 0, None
        for i, on in enumerate(row):
            if on and start is None:
                if i > 12:  # a bar fills from its left end
                    break
                start = i
            if start is not None:
                if not on:
                    break
                run = i - start + 1
        best = max(best, run)
    if best < 4:
        return None
    return min(best / BAR_LENGTH, 1.0)


# The hero's ability charge: three bars over its card while it's on the
# field (left to right, each taller), filling one after the other: purple
# once full, blue while it fills. Bot coordinates, relative to (hero_x, card_y).
CHARGE_ROW = -69  # a row across all three
CHARGE_BARS = ((-34, -18), (-10, 4), (12, 33))  # x spans, inside each bar's border
CHARGES_TO_FIRE = 3  # wait for maximum power while the hero can survive
HERO_HURT = 0.30  # use a partial charge before the hero falls
CHARGE_FULL = 0.6  # share of a bar's row that's purple when it's full


def hero_charges(screen: np.ndarray, cfg: BuilderConfig, scale: float = 1.0) -> int:
    """How many of the hero's three ability bars are full (0: none, or
    the bars aren't showing). A full third bar flashes, so it reads as
    full only now and then: often enough, as it's read twice a second.
    ``scale``: the troop bar's size on this screen (:class:`Layout`); the
    bars are that much bigger and further from the card."""
    x, y = cfg.hero_x, cfg.card_y + round(CHARGE_ROW * scale)
    full = 0
    for x0, x1 in CHARGE_BARS:
        patch = screen[y - 2:y + 3, x + round(x0 * scale):x + round(x1 * scale)]
        if patch.size == 0:
            break
        h, s, v = cv2.split(cv2.cvtColor(patch, cv2.COLOR_BGR2HSV))
        if float(((h >= 135) & (h <= 165) & (s > 120) & (v > 150)).mean()) < CHARGE_FULL:
            break  # they fill in order
        full += 1
    return full


def _picker_right_edge(screen: np.ndarray, tx: int, ty: int) -> int:
    """x of the hero picker's light right border (the screen's edge if none)."""
    band = cv2.cvtColor(screen[ty + 10:ty + 150, tx:], cv2.COLOR_BGR2HSV)
    light = ((band[:, :, 2] > 170) & (band[:, :, 1] < 60)).mean(axis=0)
    columns = np.nonzero(light > 0.6)[0]
    return tx + int(columns[0]) if len(columns) else screen.shape[1]


def _likeness(image: np.ndarray, art: np.ndarray, sizes=np.arange(0.5, 1.25, 0.05)) -> float:
    """How well ``art`` (grey) shows up somewhere in ``image`` (grey), at the
    best of a few sizes."""
    best = 0.0
    for k in sizes:
        t = cv2.resize(art, None, fx=k, fy=k)
        if t.shape[0] < image.shape[0] and t.shape[1] < image.shape[1]:
            best = max(best, float(cv2.matchTemplate(image, t, cv2.TM_CCOEFF_NORMED).max()))
    return best


def _open_picker(game: Game, cfg: BuilderConfig) -> list[tuple[np.ndarray, tuple[int, int]]] | None:
    """Tap the swap button and return the picker's hero portraits (grey) with
    where to tap each; ``None`` if it didn't open."""
    if not game.has(T.BB_CHANGE_HEROES):
        return None
    dx, dy = SWAP_BUTTON
    game.tap(cfg.hero_x + dx, cfg.card_y + dy)
    title = game.wait_for(T.BB_CHANGE_HEROES, timeout=PICKER_TIMEOUT)
    if title is None:
        log.info("The hero picker didn't open")
        return None
    screen = game.screen
    right = _picker_right_edge(screen, title.x, title.y)
    options = []
    for ox, oy in PICKER_SLOTS:
        px, py = title.x + ox, title.y + oy
        if px + 40 > right:
            break  # past the picker: the battle screen behind it
        portrait = cv2.cvtColor(screen[max(py - 50, 0):py + 55, max(px - 50, 0):px + 50], cv2.COLOR_BGR2GRAY)
        if portrait.shape[0] < 100 or portrait.shape[1] < 100 or float(portrait[25:80, 20:80].std()) < 25:
            continue  # no hero in this slot
        options.append((portrait, (px, py)))
    return options


def _close_picker(game: Game, cfg: BuilderConfig) -> None:
    dx, dy = SWAP_BUTTON
    game.tap(cfg.hero_x + dx, cfg.card_y + dy)


def switch_hero(game: Game, cfg: BuilderConfig) -> bool:
    """Open the hero picker from the swap button and choose the hero that
    looks least like the one on the card now. True if it switched."""
    x, y = cfg.hero_x, cfg.card_y
    # The card shows a close-up of the hero: matched at a few sizes against
    # each picker portrait, it looks most like its own.
    current = cv2.cvtColor(game.refresh()[y - 35:y + 40, x - 33:x + 33], cv2.COLOR_BGR2GRAY)
    options = _open_picker(game, cfg)
    if options is None:
        return False
    if len(options) < 2:
        _close_picker(game, cfg)
        return False
    _, point = min((_likeness(portrait, current), point) for portrait, point in options)
    game.tap(*point)
    game.wait(HERO_TAP_WAIT)
    log.info("Switched hero")
    return True


HEROES = {"machine": T.BB_HERO_MACHINE, "copter": T.BB_HERO_COPTER}
HERO_NAMES = {"machine": "Battle Machine", "copter": "Battle Copter"}
HERO_MATCH = 0.7  # its own card art scores 0.88+ (card or picker), the other hero's 0.45 or less


def _hero_art(game: Game, key: str) -> list[np.ndarray]:
    name = HEROES[key]
    if not game.has(name):
        return []
    return [cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) for _, image in game.vision.library.get(name)]


def current_hero(game: Game, screen: np.ndarray, cfg: BuilderConfig) -> str | None:
    """Which hero is on the card ("machine" or "copter"), or ``None``."""
    x, y = cfg.hero_x, cfg.card_y
    area = cv2.cvtColor(screen[y - 35:y + 50, x - 43:x + 43], cv2.COLOR_BGR2GRAY)
    sizes = np.arange(0.85, 1.16, 0.05)
    scores = {key: max((_likeness(area, art, sizes) for art in _hero_art(game, key)), default=0.0) for key in HEROES}
    key = max(scores, key=scores.get)
    return key if scores[key] >= HERO_MATCH else None


def choose_hero(game: Game, cfg: BuilderConfig, want: str) -> bool:
    """Put ``want`` ("machine" or "copter") on the hero card, from the
    picker, if another hero is there. True if it changed the hero."""
    have = current_hero(game, game.refresh(), cfg)
    if have is None or have == want:
        return False
    art = _hero_art(game, want)
    options = _open_picker(game, cfg) if art else None
    if not options:
        return False
    score, point = max((max(_likeness(portrait, a) for a in art), point) for portrait, point in options)
    if score < HERO_MATCH:
        log.info("The %s isn't in the hero picker", HERO_NAMES[want])
        _close_picker(game, cfg)
        return False
    game.tap(*point)
    game.wait(HERO_TAP_WAIT)
    log.info("Chose the %s for the first base", HERO_NAMES[want])
    return True


def ready_troops(screen: np.ndarray, cfg: BuilderConfig) -> list[Slot]:
    """The troop cards that can still be dropped."""
    slots = [Slot(i, slot_x(i, cfg)) for i in range(1, cfg.max_troop_cards + 1)]
    return [s for s in slots if card_state(screen, s.x, cfg) == "ready"]


# ------------------------------------------------------------------ the screen
PC_SIZE = (1177, 920)  # the 860 x 672 screen the positions here were measured on (bot coordinates)
HERO_ART_DROP = 7.5  # the hero card's art sits this far below the card's centre (card_y)
CARD_SIZES = np.arange(0.9, 1.21, 0.01)
CENTRED_BAR = (1.0, 1.1)  # sizes phones and tablets draw the troop bar at, centred
BAR_DOUBT = 0.03  # the art and the card's place this far apart: the art is drawn at another size
CARD_MATCH = 0.8  # the hero's card art scores 0.96+ on phones and tablets
# Phones and tablets: the map's corners, from the base's centre (bot
# coordinates at 860 x 672, times the map's size), kept inside the part of
# the screen that holds no buttons (Surrender bottom left, the damage
# bottom right, the timer and names at the top).
BASE_TO_CORNER = {"left": (-395, 13), "top": (0, -290), "right": (400, 0)}
SAFE_SIDES, SAFE_TOP, SAFE_ABOVE_BAR = (200, 230), 100, 40


@dataclass
class Layout:
    """Where a builder battle's parts are on this screen. The constants
    here were measured on the PC's 860 x 672 screen; phones and tablets draw
    the troop bar a little bigger (1.03-1.06x, centred) and show the map at
    their own size and place, which moves with each zoom."""

    cfg: BuilderConfig  # with the troop bar where it is on this screen
    size: tuple[int, int]  # the screen (bot coordinates)
    map_scale: float = 1.0  # the map's size relative to the PC's
    bar_top: int = 780  # the troop bar's top edge
    bar_scale: float = 1.0  # the troop bar's size relative to the PC's
    plan: scout.PekkaPlan | None = None  # replaced on each stage

    @property
    def pc(self) -> bool:
        """The PC's screen: the map's corners are where they were measured."""
        w, h = self.size
        return abs(w / h - PC_SIZE[0] / PC_SIZE[1]) < 0.05


def battle_layout(game: Game, cfg: BuilderConfig) -> Layout:
    """This screen's layout, from the hero's card art in the troop bar."""
    screen = game.refresh()
    h, w = screen.shape[:2]
    layout = Layout(cfg, (w, h))
    if layout.pc:
        return layout
    best = (0.0, 1.0, (0.0, 0.0))
    for _, art in [i for key in HEROES if game.has(HEROES[key]) for i in game.vision.library.get(HEROES[key])]:
        area = screen[h // 2:, :w // 2]
        for k in CARD_SIZES:
            t = cv2.resize(art, None, fx=k, fy=k)
            _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(area, t, cv2.TM_CCOEFF_NORMED))
            if score > best[0]:
                best = (score, float(k), (x + t.shape[1] / 2, h // 2 + y + t.shape[0] / 2))
    score, k, (x, y) = best
    # Phones draw the bar centred, so where the hero's card is tells its size too. The art alone can
    # mislead: the Battle Copter's card shows it smaller until it's on the field (0.98x in a 1.05x
    # bar), and the troop cards looked for from it are then further off with each one.
    centred = (w / 2 - x) / (PC_SIZE[0] / 2 - cfg.hero_x)
    if score >= CARD_MATCH and abs(centred - k) > BAR_DOUBT and CENTRED_BAR[0] <= centred <= CENTRED_BAR[1]:
        log.debug("The hero's card art says %.2fx, its place %.2fx: going by its place", k, centred)
        k = centred
        hero_x, card_y = x, h - k * (PC_SIZE[1] - cfg.card_y)
    elif score >= CARD_MATCH:
        hero_x, card_y = x, y - HERO_ART_DROP * k
    else:  # no hero card (none picked): as phones draw the bar, centred
        k = 1.05
        hero_x, card_y = w / 2 + k * (cfg.hero_x - PC_SIZE[0] / 2), h - k * (PC_SIZE[1] - cfg.card_y)
    log.info("Troop bar at %.2fx, the hero's card at (%d, %d)", k, hero_x, card_y)
    layout.cfg = replace(cfg, hero_x=round(hero_x), card_y=round(card_y), card_step=cfg.card_step * k,
                         first_troop_x=round(hero_x + k * (cfg.first_troop_x - cfg.hero_x)))
    layout.map_scale = scout.map_scale(w, h)
    layout.bar_top = round(card_y - k * (cfg.card_y - 780))
    layout.bar_scale = k
    return layout


# ------------------------------------------------------------------ placement
def base_centre(screen: np.ndarray, layout: Layout | None = None) -> tuple[int, int]:
    """Where the enemy buildings are thickest: bright or warm pixels on the
    dull teal ground, inside the map."""
    hsv = cv2.cvtColor(screen, cv2.COLOR_BGR2HSV)
    h, s, v = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    mask = ((v > 150) | ((s > 120) & ((h < 35) | (h > 130)))).astype(np.uint8) * 255
    inside = np.zeros_like(mask)
    if layout is None or layout.pc:
        cv2.fillPoly(inside, [MAP], 255)
        boost = 650
        window = (121, 91)
    else:  # where the map is isn't known: all of it that holds no buttons
        (left, right), top = SAFE_SIDES, SAFE_TOP
        inside[top:layout.bar_top, left:screen.shape[1] - right] = 255
        boost = layout.bar_top - round(140 * layout.map_scale)
        # About the base's size: with the whole screen looked at, a small window settles on any
        # bright corner of it (torches, a fire), and a corner from there can land on its walls.
        window = (round(457 * layout.map_scale) | 1, round(343 * layout.map_scale) | 1)
    mask &= inside
    mask[boost:] = 0  # the Boost buttons
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    density = cv2.blur(mask.astype(np.float32), window)
    y, x = np.unravel_index(int(np.argmax(density)), density.shape)
    return int(x), int(y)


def corners(screen: np.ndarray, layout: Layout | None = None,
            centre: tuple[int, int] | None = None) -> dict[str, tuple[int, int]]:
    """Where to go in at each corner. On phones and tablets: out from the
    base, inside the part of the screen without buttons (a point off the
    map's ground is refused and moved in towards the base)."""
    if layout is None or layout.pc:
        return CORNERS
    cx, cy = centre or base_centre(screen, layout)
    w = screen.shape[1]
    (left, right), top = SAFE_SIDES, SAFE_TOP
    return {name: (int(np.clip(cx + dx * layout.map_scale, left, w - right)),
                   int(np.clip(cy + dy * layout.map_scale, top, layout.bar_top - SAFE_ABOVE_BAR)))
            for name, (dx, dy) in BASE_TO_CORNER.items()}


def pick_corner(screen: np.ndarray, cfg: BuilderConfig, layout: Layout | None = None,
                centre: tuple[int, int] | None = None) -> tuple[str, tuple[int, int]]:
    """The configured corner, or (``auto``) the one farthest from the base;
    with ``drop_distance`` "far", the point out at the edge on that side."""
    cx, cy = centre or base_centre(screen, layout)
    points = corners(screen, layout, (cx, cy))
    if cfg.corner in points:
        name = cfg.corner
    else:
        name = max(points, key=lambda k: np.hypot(points[k][0] - cx, (points[k][1] - cy) / ISO_RATIO))
    point = points[name]
    if cfg.drop_distance == "far":
        point = far_point(screen, (cx, cy), point, layout)
    return name, point


def _scouted_points(screen: np.ndarray, layout: Layout,
                     centre: tuple[int, int] | None = None) -> dict[str, tuple[int, int]]:
    """On phones, move just outside the red perimeter. The top and bottom
    corners often extend off screen; only use them with a visible boundary."""
    cx, cy = centre or base_centre(screen, layout)
    points = corners(screen, layout, (cx, cy))
    if layout.pc:
        return points
    del points["top"]
    w, h = layout.size
    # The boundary shrinks with the buildings. Leave the screen limits
    # and the fallback corners alone if we can't measure the perimeter.
    scale = layout.plan.scale * scout.REFERENCE_MAP_SCALE if layout.plan else layout.map_scale
    ys, xs = np.nonzero(redline.builder_line(screen[:layout.bar_top]))
    across = xs[abs(ys - cy) < 85 * scale]
    if not len(across) or np.ptp(across) < 560 * scale:
        log.info("Builder deployment boundary unclear; comparing the two side entries")
        return points
    margin = round(26 * scale)
    left, right = int(across.min()) - margin, int(across.max()) + margin
    if SAFE_SIDES[0] <= left < cx - 250 * scale:
        points["left"] = (left, cy)
    if cx + 250 * scale < right <= w - SAFE_SIDES[1]:
        points["right"] = (right, cy)
    vertical = ys[abs(xs - cx) < 90 * scale]
    if len(vertical):
        top, bottom = int(vertical.min()) - margin, int(vertical.max()) + margin
        if SAFE_TOP <= top < cy - 210 * scale:
            points["top"] = (cx, top)
        # Keep clear of the Boost buttons and damage meter even after jitter.
        if (w >= 2 * h and 0.45 * w <= cx <= 0.60 * w
                and cy + 210 * scale < bottom <= layout.bar_top - SAFE_ABOVE_BAR):
            points["bottom"] = (cx, bottom)
    return points


def pekka_corner(game: Game, layout: Layout, first: bool, preferred: str,
                 centre: tuple[int, int] | None = None) -> tuple[str, tuple[int, int]] | None:
    """Reassess the approach on each stage. The first troop must still
    confirm the chosen point before the rest of the army can follow."""
    screen = game.screen
    layout.plan = scout.Scout(game.vision.library, screen, layout.bar_top).builder_base(first)
    if layout.plan is None:
        log.info("Power P.E.K.K.A.: %s unclear; keeping the %s corner",
                 "Builder Hall" if first else "Outpost", preferred)
        return None
    points = _scouted_points(screen, layout, centre)
    side = layout.plan.entry(points, preferred)
    log.info("Power P.E.K.K.A.: %s corner toward %s at %s; map scale %.2f; defenses: %s", side,
             "Builder Hall" if first else "Outpost", layout.plan.hall, layout.plan.scale, layout.plan.hazards)
    return side, points[side]


def _flank(screen: np.ndarray, layout: Layout, side: str, point: tuple[int, int]) -> tuple[int, int] | None:
    """Probe only a side adjacent to a confirmed drop, clear of the controls.
    The line pulses; without it, stay slightly farther out than the lead."""
    if not layout.plan or layout.pc or side not in ("left", "right"):
        return None
    scale = layout.plan.scale
    x, y = point
    sign = 1 if side == "right" else -1
    ys, xs = np.nonzero(redline.builder_line(screen[:layout.bar_top]))
    candidates = []
    for offset in (-110, 110, -80, 80):
        row = y + round(offset * scale)
        if not SAFE_TOP + 8 <= row <= layout.bar_top - round(160 * layout.map_scale):
            continue  # above Boost Army, Boost Heroes and the damage meter
        nearby = xs[abs(ys - row) < 14 * scale]
        col = x + sign * round(12 * scale)
        if len(nearby):
            outside = int((sign * nearby).max()) + round(24 * scale)
            col = sign * max(sign * col, outside)
        if SAFE_SIDES[0] + 8 <= col <= layout.size[0] - SAFE_SIDES[1] - 8:
            candidates.append((col, row))
    return layout.plan.flank(point, candidates)


FAR_MARGIN = 0.03  # share of the map kept clear of its very edge


def far_point(screen: np.ndarray, centre: tuple[int, int], point: tuple[int, int],
              layout: Layout | None = None) -> tuple[int, int]:
    """On, out from the base through ``point``, as far as the map goes (on
    phones: as far as the screen without buttons goes; a point off the
    ground there is refused and moved back in). Troops that walk further
    before reaching a building have longer to use it: witches summon more bats."""
    cx, cy = centre
    dx, dy = point[0] - cx, point[1] - cy
    if not dx and not dy:
        return point
    if layout is None or layout.pc:
        mid = MAP.mean(axis=0)
        edge = ((MAP - mid) * (1 - FAR_MARGIN) + mid).astype(np.float32).reshape(-1, 1, 2)
        inside = lambda x, y: cv2.pointPolygonTest(edge, (float(x), float(y)), False) >= 0
    else:
        w = screen.shape[1]
        (left, right), top = SAFE_SIDES, SAFE_TOP
        bottom = layout.bar_top - SAFE_ABOVE_BAR
        inside = lambda x, y: left <= x <= w - right and top <= y <= bottom
    best = point
    for t in np.arange(1.0, 4.01, 0.05):  # out from the base in small steps, to the edge
        x, y = cx + dx * t, cy + dy * t
        if not inside(x, y):
            break
        best = (round(x), round(y))
    return best


# ------------------------------------------------------------------ battle
SEARCH_FOR = 60  # seconds the opponent search may take before it's cancelled and started again
SEARCHES = 3  # searches before giving up
LOADING_FOR = 20  # s more for an opponent found (no Cancel any more) to load
COOLDOWN_MAX = 360  # s an attack cooldown is waited out at most
COOLDOWN_LOOK = 10  # s between looks at it


def start_battle(game: Game) -> None:
    """Builder base → Battle → Find Now! → the battle screen. A search that
    runs long is cancelled and started again (the game's matchmaking can
    stall), rather than the whole game being restarted."""
    for search in range(SEARCHES):
        _find_now(game)
        if _opponent_found(game):
            game.wait(SEARCH_POLL)
            return
        game.refresh()
        if game.find(T.BB_BATTLE_STARTS) or game.find(T.BB_BATTLE_ENDS):  # found just then
            game.wait(SEARCH_POLL)
            return
        if search == SEARCHES - 1:
            break
        if not game.click(T.BB_SEARCH_CANCEL):
            # No Cancel: past the search, the opponent's base loading.
            if _opponent_found(game, LOADING_FOR):
                game.wait(SEARCH_POLL)
                return
            break
        log.info("Builder base: no opponent after %d s; cancelled the search to search again", SEARCH_FOR)
        if not game.wait_for(T.BB_BATTLE, timeout=BATTLE_BUTTON_TIMEOUT):
            break
    raise BuilderError("no opponent found")


def _find_now(game: Game) -> None:
    from farmbot.tasks.village import clear_popups

    for attempt in range(3):
        game.refresh()
        if game.find(T.BB_FIND_NOW):  # the Start Attack window is already open
            game.click(T.BB_FIND_NOW)
            return
        if game.find(T.BB_ATTACK_COOLDOWN):
            _wait_out_cooldown(game)
            return
        clear_popups(game)  # the Star Bonus window shows after some battles
        game.refresh()
        # Bottom left only: the Start Attack window has the same axes on top.
        if not game.click(T.BB_BATTLE, region=hud.from_left(game, game.region(BATTLE_AREA))):
            raise BuilderError("builder base Battle button not visible")
        if game.click_when_visible(T.BB_FIND_NOW, timeout=FIND_NOW_TIMEOUT):
            return
        game.refresh()
        if game.find(T.BB_ATTACK_COOLDOWN):
            _wait_out_cooldown(game)
            return
        log.info("Find Now! didn't show; trying again")
    raise BuilderError("Find Now! didn't show")


def _wait_out_cooldown(game: Game) -> None:
    """The Start Attack window shows "Attack available in: 1m 45s" where
    Find Now! goes (a battle left early, by a restart, holds attacks back
    a while): it's kept open until Find Now! comes back, then tapped."""
    log.info("Builder base: attacks are on a cooldown (a battle was left early); waiting it out")
    deadline = game.clock() + COOLDOWN_MAX
    while game.clock() < deadline:
        game.wait(COOLDOWN_LOOK)
        game.refresh()
        if game.click(T.BB_FIND_NOW):
            log.info("Builder base: the cooldown is over")
            return
        if not game.find(T.BB_ATTACK_COOLDOWN):
            raise BuilderError("the Start Attack window closed during the cooldown")
    raise BuilderError("attacks still on cooldown")


def _opponent_found(game: Game, seconds: float | None = None) -> bool:
    """Whether the battle screen shows within ``seconds`` (SEARCH_FOR)."""
    from farmbot.tasks.village import attack_despite_obstructed_layout

    deadline = game.clock() + (SEARCH_FOR if seconds is None else seconds)
    while True:
        game.refresh()
        if banner(game, T.BB_BATTLE_STARTS) or banner(game, T.BB_BATTLE_ENDS):
            return True
        if attack_despite_obstructed_layout(game):
            continue
        if game.clock() >= deadline:
            return False
        game.wait(SEARCH_POLL)


def _rhythm_wait(game: Game, seconds: float, shortest: float = 0.85) -> None:
    """Wait about ``seconds``: exactly, or with "Battle rhythm varies" a
    little longer or shorter (never under ``shortest`` of it)."""
    varied = human.pause(game.rng, seconds, game.uses("battle_rhythm"), shortest=shortest)
    game.note("battle_rhythm", human.pause_extra(seconds, shortest=shortest), varied - seconds)
    if varied > 0:
        game.wait(varied, exact=True)


def _later(game: Game, seconds: float) -> float:
    """A battle's timing, ``seconds``: each battle its own, around it, with
    "Battle rhythm varies" (it adds no time: the battle plays on)."""
    return seconds * game.rng.uniform(*TIMING_SPREAD) if game.uses("battle_rhythm") else seconds


TIMING_SPREAD = (0.8, 1.25)


def _tap_card(game: Game, slot: Slot, cfg: BuilderConfig) -> None:
    game.tap(slot.x, cfg.card_y)
    game.wait(cfg.tap_gap)


def _toward(point: tuple[int, int], target: tuple[int, int], share: float) -> tuple[int, int]:
    return (round(point[0] + (target[0] - point[0]) * share), round(point[1] + (target[1] - point[1]) * share))


def _drop_points(start: tuple[int, int], centre: tuple[int, int],
                 edge: tuple[int, int] | None) -> list[tuple[int, int]]:
    """``start``, then on out to ``edge`` (a wide base's red line can go
    round ``start``), then in towards the base (the edge is rock or water on
    some maps)."""
    points = [start]
    if edge is not None and np.hypot(edge[0] - start[0], edge[1] - start[1]) > PLACE_OUT * 10:
        points += [_toward(start, edge, k / PLACE_OUT) for k in range(1, PLACE_OUT + 1)]
    point = start
    for _ in range(PLACE_STEPS - 1):
        point = _toward(point, centre, PLACE_STEP)
        points.append(point)
    return points


def place_first(game: Game, slot: Slot, start: tuple[int, int], centre: tuple[int, int],
                placed: Callable[[np.ndarray], bool], cfg: BuilderConfig,
                edge: tuple[int, int] | None = None) -> tuple[int, int] | None:
    """Drop the unit on ``slot`` at ``start``; where the game refuses, try
    further out, up to ``edge``, then closer to the base. Returns the point
    that worked, or ``None``."""
    for attempt, point in enumerate(_drop_points(start, centre, edge)):
        if attempt % 3 == 0:  # (re)select the card now and then; it normally stays selected
            _tap_card(game, slot, cfg)
        game.tap(*point, jitter=3)
        game.wait(PLACE_WAIT)
        if placed(game.refresh()):
            if attempt:
                log.info("The drop was refused at %s; it went in at %s", start, point)
            return point
    return None


def deploy_stage(game: Game, cfg: BuilderConfig, first: bool = False,
                 layout: Layout | None = None, *,
                 drop: tuple[tuple[int, int], tuple[int, int]] | None = None,
                 observe: Callable[[Game], None] | None = None) -> tuple[float, list[Slot]]:
    """Deploy behind a confirmed lead, with an optional P.E.K.K.A. flank.
    Returns when the hero landed and the troops sent.
    On the ``first`` base, the hero is set to ``cfg.first_hero`` first."""
    def observed(screen: np.ndarray) -> np.ndarray:
        if observe is not None:
            observe(game)
        return screen

    if first:
        game.look_around()  # "Look around before deploying"
    game.zoom_out(quick=True)  # each stage opens at the game's default zoom
    if first and cfg.use_hero and cfg.first_hero in HEROES:
        choose_hero(game, cfg, cfg.first_hero)
    screen = observed(game.refresh())
    troops = ready_troops(screen, cfg)
    if layout:
        layout.plan = None
    scale = layout.bar_scale if layout else 1.0
    scouting = cfg.scout_pekka and cfg.drop_distance == "close" and drop is None and layout is not None

    def health_at_drop(slot: Slot) -> float:
        # Fresh reinforcements have no carried health bar.
        return carried_health(game.screen, slot, cfg, scale) or 1.0

    # Keep the bar in game order. Only the first drop needs a different card.
    if scouting and not first:
        tanks = (s for s in troops if is_pekka(game, s, cfg, scale))
        pekka = max(tanks, key=health_at_drop, default=None)
    else:
        pekka = troops[0] if troops and is_pekka(game, troops[0], cfg, scale) else None
    if pekka and pekka != troops[0]:
        log.info("Power P.E.K.K.A.: card %d leads the survivors", pekka.index)
    fallback = None
    if drop is None:
        centre = base_centre(screen, layout)
        side, point = pick_corner(screen, cfg, layout, centre)
        if pekka and scouting:
            choice = pekka_corner(game, layout, first, side, centre)
            if choice and choice[1] != point:
                fallback = point
                side, point = choice
        edge = far_point(screen, centre, point, layout)
    else:
        side = "phone's left edge"
        point, centre = drop
        edge = None
    log.info("Stage: hero and %d troop card(s) from the %s corner", len(troops), side)
    hero = Slot(0, cfg.hero_x)
    if cfg.use_hero and cfg.switch_hero:
        health = hero_health(screen, cfg)
        threshold = cfg.switch_below
        if not first and layout and layout.plan and health is not None and health >= threshold:
            have = current_hero(game, screen, cfg)
            threshold = layout.plan.switch_at(have, point, threshold)
        if health is not None and health < threshold:
            log.info("Hero health %d%%, below %d%% for this approach: switching hero", health * 100, threshold * 100)
            if switch_hero(game, cfg):
                screen = observed(game.refresh())
    landed = game.clock()
    sent: list[Slot] = []

    def first_troop() -> None:
        """Find the spot for the rest of the army with the lead troop."""
        nonlocal point, troops, edge
        lead = pekka or troops[0]
        count = troop_count(screen, lead, cfg, game.vision)
        if count is None:
            raise DeploymentCountError("Builder troop count unreadable before first deployment; deployments stopped")
        def placed(s):
            if card_state(observed(s), lead.x, cfg) != "ready":
                return True
            left = troop_count(s, lead, cfg, game.vision)
            if left is None:
                raise DeploymentCountError("Builder troop count unreadable after first deployment; effect uncertain")
            return left < count
        found = place_first(game, lead, point, centre, placed, cfg, edge)
        if found is None and fallback is not None:
            log.info("Power P.E.K.K.A.: the %s entry was refused; retrying at %s", side, fallback)
            layout.plan = None
            point = fallback
            edge = far_point(screen, centre, point, layout)
            found = place_first(game, lead, point, centre, placed, cfg, edge)
        if found is not None:
            point = found
            sent.append(lead)
        troops = ready_troops(observed(game.refresh()), cfg)

    if cfg.use_hero and not hero_out(screen, cfg):
        if pekka:
            log.info("A Power P.E.K.K.A. goes in front of the hero")
            first_troop()
        found = place_first(game, hero, point, centre, lambda s: hero_out(observed(s), cfg), cfg, edge)
        if found is None:
            log.warning("The hero couldn't be placed")
        else:
            point = found
        landed = game.clock()
        if pekka:
            troops = ready_troops(observed(game.refresh()), cfg)
        else:
            _rhythm_wait(game, max(cfg.troop_delay - PLACE_WAIT, 0))
    elif troops:
        first_troop()  # No hero to find a good spot with: the first troop does it.
    flank = None
    if (layout and layout.plan and sent and len(troops) >= 3
            and all(is_pekka(game, s, cfg, scale) for s in troops)):
        flank = _flank(screen, layout, side, point)
        if flank:
            # One fresh troop tests the second lane before sending a partner.
            # A refused probe is still ready and goes with the main group.
            probe = max(troops, key=health_at_drop)
            if troop_count(game.screen, probe, cfg, game.vision) != 1:
                raise DeploymentCountError("Builder flank card count uncertain; deployments stopped")
            _tap_card(game, probe, cfg)
            game.tap(*flank, jitter=3)
            game.wait(PLACE_WAIT)
            after = observed(game.refresh())
            if card_state(after, probe.x, cfg) == "out":
                log.info("Power P.E.K.K.A.: card %d opened the flank at %s beside %s", probe.index, flank, point)
                sent.append(probe)
            else:
                log.info("Power P.E.K.K.A.: flank at %s unconfirmed; remaining cards follow the lead", flank)
                flank = None
            troops = ready_troops(after, cfg)
    for attempt in range(2):  # a second pass for cards whose tap was dropped
        if not troops:
            break
        # Select the first card; each tap on the map sends the selected
        # troop and the game selects the next card. The pause is the troop speed.
        counts = [troop_count(game.screen, s, cfg, game.vision) for s in troops]
        if any(n is None for n in counts):
            raise DeploymentCountError("Builder troop count unreadable; remaining deployments stopped")
        _tap_card(game, troops[0], cfg)
        taps = sum(counts)
        pause = human.pauses(game.rng, taps, cfg.tap_delay, game.uses("battle_rhythm"))
        game.note("battle_rhythm", human.pauses_extra(taps, cfg.tap_delay),
                  sum(pause[:-1]) - cfg.tap_delay * (taps - 1) if isinstance(pause, list) else 0.0)
        drops = [point] * taps
        if flank and attempt == 0 and taps >= 3:
            drops[1] = flank  # at least three stay with the hero
        game.tap_many(drops, jitter=6, pause=pause)
        sent += troops
        game.wait(STAGE_POLL)
        tried = len(troops)
        troops = ready_troops(observed(game.refresh()), cfg)
        if not troops:
            break
        log.info("%d troop card(s) didn't go out; trying again", len(troops))
        if len(troops) == tried:  # none went out: the fast taps aren't getting through
            game.stop_fast_taps()
    return landed, sorted({s.index: s for s in sent}.values(), key=lambda s: s.index)


def _fire_abilities(game: Game, batch: list[Slot], cfg: BuilderConfig) -> int:
    """Tap each card's ability; a card whose troop is gone is skipped."""
    screen = game.screen
    fired = 0
    for slot in batch:
        if card_state(screen, slot.x, cfg) != "out":
            continue
        _tap_card(game, slot, cfg)
        fired += 1
    return fired


# A troop's number sits on the same color above its head and on its card.
# Use the badge only beside a purple ability strip and over a health bar.
BADGE_HUES = (93, 106, 113, 130, 143, 155, 175, 14)


def _pekka_positions(screen: np.ndarray, layout: Layout) -> dict[int, tuple[int, int]]:
    """Unambiguous floating badges, in map coordinates. A spent ability,
    overlapping numbers or a missing strip leave the health rule in charge."""
    k = layout.bar_scale
    hsv = cv2.cvtColor(screen[:layout.bar_top], cv2.COLOR_BGR2HSV)
    purple = cv2.inRange(hsv, (133, 96, 185), (160, 255, 255))
    strip = cv2.morphologyEx(purple, cv2.MORPH_OPEN, np.ones((round(5 * k), round(22 * k)), np.uint8))
    found, seen = {}, set()
    for x, y, w, h, _ in cv2.connectedComponentsWithStats(strip)[2][1:]:
        if not (29 * k <= w <= 43 * k and 5 * k <= h <= 15 * k and x >= 30 * k and y >= 10 * k):
            continue
        x, y = int(x), int(y)
        badge = hsv[y - round(8 * k):y + round(9 * k), x - round(27 * k):x - round(4 * k)]
        hue, sat, value = np.median(badge[round(9 * k):, :round(6 * k)], axis=(0, 1))
        if sat < 100 or value < 100 or ((badge[:, :, 1] < 65) & (badge[:, :, 2] > 170)).sum() < 12 * k * k:
            continue
        bar = screen[y + round(12 * k):y + round(18 * k), x - round(26 * k):x - round(17 * k)]
        if _health_bar(bar) < HURT_BAR:
            continue
        error, index = min((abs(hue - color), i) for i, color in enumerate(BADGE_HUES, 1))
        if error > 3:
            continue
        if index in seen:
            found.pop(index, None)
            continue
        seen.add(index)
        found[index] = (x - round(10 * k), y + round(75 * k))
    return found


def _overcharge(game: Game, layout: Layout, waiting: list[Slot], blasted: set[tuple[int, int]]) -> None:
    """Use one early blast per priority building. Never delay a half-health blast."""
    screen, cfg, plan = game.screen, layout.cfg, layout.plan
    positions = None
    for slot in waiting.copy():
        if card_state(screen, slot.x, cfg) != "out":
            continue
        health = troop_health(screen, slot, cfg, layout.bar_scale)
        if health is None or health > 0.85:
            continue
        target = None
        if plan:
            if positions is None:
                positions = _pekka_positions(screen, layout)
            if pos := positions.get(slot.index):
                target = plan.blast_target(pos, blasted)
        if health <= OVERCHARGE_AT or target:
            _tap_card(game, slot, cfg)
            waiting.remove(slot)
            if target:
                blasted.add(target)
            log.info("Overcharge: the Power P.E.K.K.A. on card %d, at %d%% health%s",
                     slot.index, health * 100, f" beside {target}" if target else "")


HERO_ABILITY_GAP = 2.0  # s after firing the hero's ability before the bars are read again (they drop)
BANNER_THRESHOLD = 0.77  # on phones the right banner scores 0.81-0.90 (the base shows through it), the other under 0.70
# The timer's caption, top middle: a long line of text, which only matches
# within a hundredth or two of its size (0.97x on one phone scores 0.91,
# 0.99x 0.58), so its sizes are tried closely, around the top middle only,
# and (until it has shown once and its size is known) every few seconds.
BANNER_AREA = (80, 260)  # px from the top; px either side of the middle
BANNER_SIZES = np.arange(0.84, 1.33, 0.01)
BANNER_SEARCH_EVERY = 4.0  # seconds (on the same screen: another screen is searched at once)
BANNER_NEW_SCREEN = 0.2  # share of the screen check's thumbnail changed: another screen (see screens.SAME_VILLAGE)


def _banner_memory(game: Game, screen) -> tuple[dict[str, float], dict[str, float]]:
    """``(sizes, searched)`` for this game at this screen size: each banner picture's
    size it showed at, and when each banner's sizes were last all tried (and on what
    screen: its thumbnail). Kept per game
    and screen size: a size learned on another screen (the game's bars changed, or
    another game) mustn't stop the search here."""
    memory = game.__dict__.setdefault("_banner_memory", {})
    return memory.setdefault(screen.shape[:2], ({}, {}))


def banner(game: Game, name: str, threshold: float | None = None) -> bool:
    """``name`` ("Battle starts in" or "Battle ends in") is showing."""
    from farmbot.vision import _resized, _score

    if not game.has(name):
        return False
    threshold = BANNER_THRESHOLD if threshold is None else threshold
    screen = game.screen if game.screen is not None else game.refresh()
    middle = screen.shape[1] // 2
    strip = screen[:BANNER_AREA[0], max(middle - BANNER_AREA[1], 0):middle + BANNER_AREA[1]]
    pictures = game.vision.library.get(name)
    _banner_sizes, _banner_searched = _banner_memory(game, screen)
    for picture, image in pictures:
        known = _banner_sizes.get(picture)
        if known is not None and _score(strip, _resized(image, known)) >= threshold:
            return True
    if any(picture in _banner_sizes for picture, _ in pictures):
        return False
    # Every few seconds on the same screen; at once on another (a builder battle just
    # started after the village was looked at: it isn't missed for those seconds).
    from farmbot.screens import _thumb, changed_share

    thumb = _thumb(screen)
    last = _banner_searched.get(name)
    if last and game.clock() - last[0] < BANNER_SEARCH_EVERY and changed_share(thumb, last[1]) < BANNER_NEW_SCREEN:
        return False
    _banner_searched[name] = (game.clock(), thumb)
    for picture, image in pictures:
        score, size = max((_score(strip, _resized(image, k)), float(k)) for k in BANNER_SIZES)
        if score >= threshold:
            _banner_sizes[picture] = size
            return True
    return False


def stage_reset(game: Game) -> bool:
    """The first base fell and the second began: its "Battle starts in"
    countdown is up. (The cards alone can't tell: between the bases the
    survivors' cards look much like ready ones.)"""
    return banner(game, T.BB_BATTLE_STARTS, BANNER_THRESHOLD)


@dataclass
class BattleResult:
    stages: int  # bases attacked (2 = the first fell and the second was played)
    screen: np.ndarray | None = None  # the result screen (damage, stars, rewards)


def end_battle(game: Game) -> bool:
    """Press End Battle (and Okay, if it asks) and wait for the result.
    True once the result's Return Home shows."""
    if not game.has(T.END_BATTLE) or not game.click(T.END_BATTLE):
        return False
    game.wait(SURRENDER_WAIT)
    if game.has(T.SURRENDER_OK):
        game.click_when_visible(T.SURRENDER_OK, timeout=SURRENDER_TIMEOUT)
    return game.wait_for(T.BB_RETURN_HOME, timeout=RESULT_TIMEOUT) is not None


def _finish(game: Game, stages: int, button: Match | None = None) -> BattleResult:
    """Keep the result screen, then Return Home."""
    from farmbot.tasks.attack import look_at_result

    result = BattleResult(stages, None if game.screen is None else game.screen.copy())
    look_at_result(game)
    if button is None:
        game.click(T.BB_RETURN_HOME)
    else:
        game.tap_match(button)
    if game.wait_for(T.BB_BATTLE, timeout=RESULT_TIMEOUT):
        if getattr(game, "note_wanted", False):  # a Clan Games challenge's note (it shows a few seconds)
            from farmbot.tasks import clan_games

            game.games_note = clan_games.catch_note(game)
        _settle_home(game)
    return result


HOME_SETTLE = 5.0  # s at most for the clouds to clear off the village after a battle


def _settle_home(game: Game) -> None:
    """Back from a battle the Battle button shows through the clouds while
    they still clear: wait until two looks agree. A pinch (the zoom-out
    that follows) made while they move lands as a one-finger drag."""
    before = game.refresh()
    deadline = game.clock() + HOME_SETTLE
    while game.clock() < deadline:
        game.wait(SETTLE_POLL, exact=True)
        after = game.refresh()
        if view_change(before, after) < VIEW_STILL:
            return
        before = after


END_READS = 2  # readings in a row at the damage or stars set before the battle is ended (one misread doesn't)


def end_reached(screen: np.ndarray, cfg: BuilderConfig, font: text.Font | None, ui_scale: float = 0.0,
                inset: int = 0) -> str | None:
    """Why the battle should end now, by ``end_at_damage`` or ``end_at_stars``
    (the Overall Damage, both bases together, and the stars so far, bottom
    right); None while neither is reached or can be read."""
    wanted = round(cfg.end_at_damage * 100)
    if wanted and font is not None:
        damage = result.overall_damage(screen, font, ui_scale, inset, most=200)
        if damage is not None and damage >= wanted:
            return "%d%% damage reached (Builder base → Attacking → Battle → End at this damage: %d%%; 0 turns it " \
                   "off)" % (damage, wanted)
    if cfg.end_at_stars:
        lit = result.battle_stars(screen, ui_scale, inset)
        stars = None if lit is None else result.stars_earned(lit, builder=True)
        if stars is not None and stars >= cfg.end_at_stars:
            return "%d star%s earned (Builder base → Attacking → Battle → End at this many stars: %d; 0 turns it " \
                   "off)" % (stars, "" if stars == 1 else "s", cfg.end_at_stars)
    return None


def attack(game: Game, cfg: BuilderConfig, on_stage: Callable[[int], None] | None = None,
           on_deployment_error: Callable[[], None] | None = None) -> BattleResult:
    """One builder battle, every stage, back to the builder base.
    ``on_stage`` hears each base as it begins (1, 2)."""
    start_battle(game)
    return fight(game, cfg, on_stage, on_deployment_error)


def fight(game: Game, cfg: BuilderConfig, on_stage: Callable[[int], None] | None = None,
          on_deployment_error: Callable[[], None] | None = None, *,
          deploy: Callable[..., tuple[float, list[Slot]]] | None = None,
          stage_started: Callable[[Game], bool] | None = None,
          return_button: Callable[[Game], Match | None] | None = None) -> BattleResult:
    """Play a matched Builder Battle through to the result and tap Return Home."""
    def result_button() -> Match | None:
        return game.find(T.BB_RETURN_HOME) if return_button is None else return_button(game)

    def finish(button: Match | None, stages: int) -> BattleResult:
        return _finish(game, stages) if return_button is None else _finish(game, stages, button)

    def await_result(timeout: float, stages: int) -> BattleResult | None:
        if return_button is None:
            button = game.wait_for(T.BB_RETURN_HOME, timeout=timeout, interval=RESULT_POLL)
            return finish(button, stages) if button else None
        deadline = game.clock() + timeout
        while True:
            game.refresh()
            if button := result_button():
                return finish(button, stages)
            if game.clock() >= deadline:
                return None
            game.wait(RESULT_POLL, exact=True)

    # (a custom ``deploy`` comes with its own positions, already set for its screen)
    layout = battle_layout(game, cfg) if deploy is None else Layout(cfg, PC_SIZE)
    cfg = layout.cfg
    stages = 0
    started = game.clock()
    font = None
    if cfg.end_at_damage:
        from farmbot.tasks.attack import DAMAGE_FONT, damage_font

        font = damage_font(game)
        if font is None:
            log.warning("End at this damage: the Overall Damage can't be read (no %s font)", DAMAGE_FONT,
                        extra=diag.links(("End at this damage", "builder.end_at_damage")))
    at_end = 0  # readings in a row at the damage or stars set
    while stages < MAX_STAGES:
        if on_stage:
            on_stage(stages + 1)
        try:
            if deploy is None:
                landed, troops = deploy_stage(game, cfg, first=stages == 0, layout=layout)
            else:
                landed, troops = deploy(game, cfg, first=stages == 0)
        except DeploymentCountError:
            # Preserve this phase before waiting changes the screen. No further
            # deployments or abilities after an uncertain input effect.
            log.exception("Builder deployment stopped; waiting for the natural battle result")
            if on_deployment_error:
                on_deployment_error()
            await_result(cfg.battle_timeout + RESULT_GRACE, stages + 1)
            raise
        stages += 1
        hurt_first = [s for s in troops if is_pekka(game, s, cfg, layout.bar_scale)] if cfg.troop_abilities else []
        blasted = set()
        timed = [s for s in troops if s not in hurt_first]
        batches = [timed[i:i + cfg.ability_batch] for i in range(0, len(timed), max(cfg.ability_batch, 1))]
        next_batch = game.clock() + _later(game, cfg.ability_delay)
        hero_after = _later(game, cfg.hero_ability_after)
        ability = cfg.use_hero and cfg.hero_ability
        charges_seen = False  # the charge bars showed: fire by them, not the timer
        hero_next, hero_uses = landed, 0
        new_stage = False
        # The countdown is this base's own until it goes (nothing went out: it runs on until
        # the battle starts by itself); one seen after that is the next base's.
        counting = stage_started is None and stage_reset(game)
        while game.clock() - started < cfg.battle_timeout:
            now = game.clock()
            screen = game.refresh()
            # Return Home can look like a troop health bar, and the emote
            # button occupies card 6. Check this frame before any combat tap.
            if button := result_button():
                log.info("Builder battle over after %d stage(s)", stages)
                return finish(button, stages)
            if cfg.troop_abilities and batches and now >= next_batch:
                batch = batches.pop(0)
                fired = _fire_abilities(game, batch, cfg)
                log.info("Troop abilities: %d of cards %s", fired, [s.index for s in batch])
                next_batch = now + _later(game, cfg.ability_delay)
            if hurt_first:
                _overcharge(game, layout, hurt_first, blasted)
            if ability and now >= hero_next:
                charges = hero_charges(screen, cfg, layout.bar_scale)
                charges_seen = charges_seen or charges > 0
                timer = not charges_seen and not hero_uses and now - landed >= hero_after
                health = hero_health(screen, cfg) if 0 < charges < CHARGES_TO_FIRE else None
                hurt = health is not None and 0 < health <= HERO_HURT
                if charges >= CHARGES_TO_FIRE or hurt or timer:
                    game.tap(cfg.hero_x, cfg.card_y)
                    hero_uses += 1
                    hero_next = now + HERO_ABILITY_GAP
                    why = "after the time set" if timer else f"{charges} bars charged"
                    if hurt:
                        why += f", {health:.0%} health"
                    log.info("Hero ability (%s)", why, extra=diag.links(("Hero ability", "builder.hero_ability")))
            if cfg.speed_up and game.has(T.BB_SPEED) and game.click(T.BB_SPEED):
                log.info("Battle speed: 4x")
            if cfg.end_at_damage or cfg.end_at_stars:
                why = end_reached(screen, cfg, font, game.ui_scale or 1.0, hud.inset(game, measure_now=False))
                at_end = at_end + 1 if why else 0
                if at_end >= END_READS and end_battle(game):
                    log.info("Ending the builder battle: %s", why, extra=diag.links(
                        ("End at this damage", "builder.end_at_damage"), ("End at this many stars", "builder.end_at_stars")))
                    return _finish(game, stages)
            # The desktop matcher needs a time gate. A custom phase tracker
            # must see every poll, including combat immediately after landing.
            if stage_started is not None:
                next_stage = stage_started(game)
            else:
                countdown = stage_reset(game)
                counting = counting and countdown
                next_stage = now - landed > 5 and countdown and not counting
            if next_stage:
                if not cfg.second_base and end_battle(game):
                    log.info("First base down: ending the battle there (Builder base → Attacking → Battle → Attack the "
                             "second base too is off)",
                             extra=diag.links(("Attack the second base too", "builder.second_base")))
                    return _finish(game, stages)
                log.info("First base down: on to the next one")
                _rhythm_wait(game, cfg.stage_delay)
                new_stage = True
                break
            game.wait(BATTLE_POLL, exact=True)
        if not new_stage:
            break
    # Time's up (or something unexpected): wait for the result, then go home.
    if result := await_result(RESULT_GRACE, stages):
        return result
    raise BuilderError("builder battle result never showed")
