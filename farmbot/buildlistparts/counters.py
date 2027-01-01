"""Free builders and labs read from the counters, and the Goblins there."""

from __future__ import annotations

from farmbot import hud

from typing import TYPE_CHECKING

from farmbot.buildlistparts.reading import _tab_strip, tab_scale
from farmbot.buildlistparts.layout import HOME
from farmbot.game import Game, T
from farmbot.geometry import Rect
from farmbot.text import fraction_by_digits, pieces
from farmbot.vision import Match

if TYPE_CHECKING:
    from farmbot.buildlistparts.layout import BuildList

# The builder counter ("3/5": free of all) above the Build button, in Build
# text heights from its middle.
BUILDERS = (-3.0, -6.8, 2.75, 1.2)  # x, y, width, height
# Before the laboratory (town hall 1-2) there's one counter, wider, centred
# over Build, its number beside the builder's face ("[face] 2/2"): from
# the face, at the same height. Its pieces before the number are skipped.
BUILDERS_ALONE = (-1.6, -6.8, 3.2, 1.2)
# The laboratory's counter, right of the builders' (the builder base's Star Laboratory: "0/1").
LAB = (0.2, -6.8, 3.2, 1.2)
# Where a goblin shows over the counters, in Build text heights from its
# middle: the builders' left of it, the laboratory's right.
GOBLINS = (-4.0, 4.0, -9.0, -5.5)  # x from, to; y from, to
SEPARATOR_SCORE = 0.65  # the "/" reads as a poor digit
# A tab's own counter ("1/2": free of all) under its picture: x either side
# of the tab's middle, y from the bottom (top, height).
TAB_COUNTER = (45, 55, 30)


def free_builders(game: Game) -> int | None:
    """Free builders, from the counter above the Build button ("3/5": 3).
    With every builder busy the game offers its Goblin Builder (a goblin over
    the counter, "1/7"), who costs gems: 0."""
    if not game.has(T.BUILD):
        return None
    game.refresh()
    build = game.find(T.BUILD)
    if build is None:
        return None
    if "builder" in goblins(game, build):
        return 0
    h = build.h

    def at(box: tuple[float, float, float, float]) -> Rect:
        x, y, width, height = box
        return Rect(build.x + round(x * h), build.y + round(y * h), round(width * h), round(height * h))

    free = _read_free(game, at(BUILDERS))
    if free is None:
        # Nothing where the builders' counter is when there are two: one
        # counter only, the number beside the face.
        free = _read_free(game, at(BUILDERS_ALONE), lead=True)
    return free


def free_lab(game: Game) -> int | None:
    """The laboratory's free count, from its counter above the Build button
    beside the builders' ("0/1": busy). None if it can't be read."""
    if not game.has(T.BUILD):
        return None
    game.refresh()
    build = game.find(T.BUILD)
    if build is None:
        return None
    if "lab" in goblins(game, build):
        return 0
    h = build.h
    x, y, width, height = LAB
    return _read_free(game, Rect(build.x + round(x * h), build.y + round(y * h), round(width * h),
                                 round(height * h)))


def goblins(game: Game, build: Match | None = None) -> set[str]:
    """The counters above the Build button that show a goblin ("builder",
    "lab"): the Goblin Builder or Goblin Researcher, offered for gems once
    the real ones are busy."""
    if not game.has(T.GOBLIN):
        return set()
    build = build or game.find(T.BUILD)
    if build is None:
        return set()
    h = build.h
    x0, x1, y0, y1 = GOBLINS
    found = set()
    threshold = 0.73 if hud.on_phone(game) else None
    for goblin in game.vision.find_all(game._current(), T.GOBLIN, threshold=threshold, region=Rect(
            build.x + round(x0 * h), build.y + round(y0 * h), round((x1 - x0) * h), round((y1 - y0) * h))):
        found.add("builder" if goblin.x < build.x else "lab")
    return found


def tab_free(game: Game, tab: str, lst: BuildList = HOME) -> int | None:
    """The free count under a tab's picture ("1/2": 1): builders under
    Buildings & Heroes, researchers under the builder base's Army Upgrades."""
    w, h = game.size
    half, top, height = TAB_COUNTER
    right, scale = _tab_strip(game, lst)
    x = right - round(scale * lst.tabs[tab])
    region = Rect(x - half, h - top, 2 * half, height)
    if hud.on_phone(game):
        # A green Goblin Researcher counts as "1/2" even while the free
        # lab is busy. The same offer changes six builders to seven.
        pair = fraction_by_digits(game.screen[h - top:h - top + height, x - half:x + half], game.vision.font)
        if not pair or pair[0] > pair[1]:
            return None
        if pair[1] > (1 if tab != "buildings" else 3 if lst.builder_base else 6):
            return 0
        if tab != "pets" and game.has(T.GOBLIN) and game.find(
                T.GOBLIN, threshold=0.73, region=Rect(x - half, h - 110, 2 * half, 55)):
            return 0
        return pair[0]
    return _read_free(game, region)


def _read_free(game: Game, region: Rect, lead: bool = False) -> int | None:
    """The number before the "/" in ``region``; with ``lead``, what comes
    before the number (the builder's face) is skipped, and the "/" must
    follow it."""
    font = game.vision.font(T.LOOT_FONT)
    digits = []
    for _, mask in pieces(game._current(), region):
        char, score = font.classify(mask)
        if score < SEPARATOR_SCORE or not char.isdigit():
            if lead and not digits:
                continue  # (the face)
            if lead:
                return int("".join(digits))  # the "/" (or what ends the number)
            break  # the "/": the free count is before it
        digits.append(char)
    if lead:
        return None  # no "/" after it: not the counter
    return int("".join(digits)) if digits else None
