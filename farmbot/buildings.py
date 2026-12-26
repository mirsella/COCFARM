"""Enemy buildings on a battle's base, from pictures the user taught.

Buildings change with every level and skin: each is a folder of pictures
(``buildings/air_defense/<level>.png``), cut in the Pictures tool from a
base kept in ``screens/bases`` (every war and ranked battle keeps its base
there). The Air Defense's ship with the bot; a user adds more, or others,
the same way.
With no picture of a building, it's simply never found, and the attack
plays as it would without it.
"""

from __future__ import annotations

import logging
import math
from typing import TYPE_CHECKING

import cv2
import numpy as np

from farmbot.game import T
from farmbot.geometry import Point, Rect
from farmbot.vision import _resized, match_template

if TYPE_CHECKING:
    from farmbot.vision import Vision

log = logging.getLogger(__name__)

LIKENESS = 0.8  # a building's picture against the base: lower, and other buildings pass for it
# An Air Defense's launcher turns and its level changes its colours, so no one
# cut of it fits the next closely. The pictures that ship (m1-m24) are each the
# average of many Air Defenses that look alike: what is the building's stays,
# what stood behind it fades. On 60 bases kept aside, marked by eye: 213 of 222
# found and nothing else (21 single cuts at 0.65: 156). m13-m21 (24 Dec) are kinds
# only the bases fought live had (dark green, blue-striped, grey, red): on 45 of
# those none came from, 169 found, not 76. m22-m24 (25 Dec): yellow
# and black on red, and the blue ones with open tubes; on 50 newer bases 191 of
# 202 found, not 179 (66 of 72, not 62, on the 18 that no search began from), and nothing else. Walls and trees reach 0.6.
AIR_DEFENSE_LIKENESS = 0.62
# An Air Sweeper (m1-m8, averages too): its barrel turns, its drum stays the same. On 100 bases kept aside, marked by
# eye: 157 of 172 found and nothing else; most of the rest stand partly behind something. The lowest levels'
# (a dark drum, a blue barrel) are often missed. The likest other thing, a Dark Spell Factory, reached 0.66 once.
AIR_SWEEPER_LIKENESS = 0.65
# A Wizard Tower (m1-m17, averages, one or more per level): it doesn't turn, so they fit closely. On 50 bases kept
# aside, marked by eye: 212 of 227 found and nothing else, nor on the 651 they were cut from. Off the base a snowy
# tree or a rock passed for one 12 times there: ``zapspot`` takes only what stands on it.
WIZARD_TOWER_LIKENESS = 0.72
APART = 0.6  # matches nearer than this share of the picture's size are the same building
# How large a base is drawn, zoomed all the way out, against the PC's window the pictures
# were cut from: 1.38x on a 2400 x 1080 phone. A picture fits within about 0.07 of its size.
SIZES = (1.38, 1.26, 1.5, 1.14)
SIZE_SURE = 2  # buildings found at a size before it's kept for this screen
# An Air Defense found is itself looked for on the rest of the base: only its middle (px left, up, right and
# down at its pictures' own size), as walls behind it make up much of the rest. On 6 phone bases they fit each
# other from 0.56 up, and nothing else above 0.54.
MIDDLE = (13, 13, 13, 9)
ALIKE = 0.6
ALIKE_MOST = 8  # places; more, and it's a piece of wall or a tree (a base has four Air Defenses)
SAME_PLACE = 25  # px (likewise): nearer than this, it's the one already found
GROUND = 14  # px (likewise) from an Air Defense's middle, its launcher, down to the middle of the tiles it stands on


def _at(vision: Vision, screen: np.ndarray, name: str, threshold: float, size: float,
        region: Rect | None = None) -> list[tuple[float, Point]]:
    """The likeness and place of each building ``name`` drawn at ``size``, best first."""
    if size == 1.0:
        matches = vision.find_all(screen, name, threshold, region)
    else:
        matches = [m for tname, image in vision.library.get(name)
                   for m in match_template(screen, _resized(image, size), threshold, region, tname)]
    found: list[tuple[float, Point, int]] = []
    for match in sorted(matches, key=lambda m: -m.score):
        reach = APART * max(match.w, match.h)
        if all(abs(match.x - x) > reach or abs(match.y - y) > reach for _, (x, y), _ in found):
            found.append((match.score, (match.x, match.y), max(match.w, match.h)))
    return [(score, place) for score, place, _ in found]


def _alike(screen: np.ndarray, found: list[Point], size: float, region: Rect | None) -> list[Point]:
    """The Air Defenses ``found``, and what looks like one of them: a base's
    own are mostly of one level, one skin and turned the same way, so they
    fit each other more closely than any picture kept."""
    kept, waiting = [], list(found)
    left, up, right, down = (round(v * size) for v in MIDDLE)
    while waiting:
        x, y = here = waiting.pop(0)
        if left <= x <= screen.shape[1] - right and up <= y <= screen.shape[0] - down:
            cut = screen[y - up:y + down, x - left:x + right]
            alike = [(m.x + left - cut.shape[1] // 2, m.y + up - cut.shape[0] // 2)
                     for m in match_template(screen, cut, ALIKE, region)]
            if len(alike) > ALIKE_MOST:
                log.info("What's at %s is no Air Defense: %d places look like it", here, len(alike))
                continue
            waiting += [place for place in alike
                        if all(math.dist(place, known) > SAME_PLACE * size for known in [*kept, here, *waiting])]
        kept.append(here)
    return kept


def find(vision: Vision, screen: np.ndarray, name: str, threshold: float = LIKENESS,
         region: Rect | None = None) -> list[Point]:
    """Where the building ``name`` (a picture folder) stands on ``screen``,
    one point per building, best match first. [] if none, or no picture. In ``region`` only, if given.
    Looked for at the size this screen's buildings are known to be drawn at;
    until one is known, at the pictures' own, then at each of ``SIZES``."""
    if screen is None or not vision.library.has(name):
        return []
    size = vision.building_size or 1.0
    found = _at(vision, screen, name, threshold, size, region)
    if not found and vision.building_size is None:
        size, found = max(((s, _at(vision, screen, name, threshold, s, region)) for s in SIZES),
                          key=lambda tried: sum(score for score, _ in tried[1]))
    if vision.building_size is None and len(found) >= SIZE_SURE:
        vision.building_size = size
        if size != 1.0:
            log.info("Buildings are drawn at %.2fx their pictures on this screen", size)
    if found:
        log.info("Found %d %s: %s", len(found), name.split("/")[-1].replace("_", " "),
                 ", ".join(f"{p}" for _, p in found))
    return [p for _, p in found]


def air_defenses(vision: Vision, screen: np.ndarray, region: Rect | None = None) -> list[Point]:
    """Where the Air Defenses stand on ``screen``, as :func:`find` has it,
    with the ones no picture fits but that look like those found."""
    known = vision.building_size
    found = find(vision, screen, T.AIR_DEFENSE, AIR_DEFENSE_LIKENESS, region)
    alike = _alike(screen, found, vision.building_size or 1.0, region)
    if not alike and region is None and known is not None:
        # A size can be learned wrong from two buildings that fit a neighbouring one a little better.
        log.info("No Air Defense at %.2fx its pictures: looking at every size again", known)
        vision.building_size = None
        return air_defenses(vision, screen)
    if alike != found:
        log.info("Air Defenses by the look of those found: %s", ", ".join(f"{p}" for p in alike))
    return alike


def ground_of(place: Point, size: float) -> Point:
    """The middle of the tiles the Air Defense at ``place`` stands on: where a spell is dropped to be centred on it."""
    return place[0], place[1] + round(GROUND * size)


ITS_LOOK = (19, 21, 19, 14)  # px (at the pictures' own size) left, above, right, below its middle: likeness_to's cut
SHIFTED = 9  # px (likewise) the view may have moved meanwhile: less than to the next building (some bases line them up)


def likeness_to(before: np.ndarray, now: np.ndarray, place: Point, size: float) -> float:
    """How much what's at ``place`` on the screen ``now`` looks like what
    was there ``before`` (0 to 1): a building brought down no longer does.
    Its picture tells less: burnt ground, a wreck and a piece of wall are
    more than half like some Air Defenses."""
    x, y = place
    left, up, right, down = (round(v * size) for v in ITS_LOOK)
    shift = round(SHIFTED * size)
    top, start = max(0, y - up), max(0, x - left)
    cut = before[top:y + down, start:x + right]
    seen = now[max(0, top - shift):y + down + shift, max(0, start - shift):x + right + shift]
    return max(0.0, float(cv2.matchTemplate(seen, cut, cv2.TM_CCOEFF_NORMED).max()))
