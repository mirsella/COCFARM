"""Dark Elixir Drills and Storages on an enemy base, from their pictures.

As with the strong defenses (``commander.find_targets``), each building is a
folder of pictures (``buildings/dark_elixir_drill/<name>.png``), one look
each. A picture is named for where it was cut from (``s`` a scouted base,
``v`` a visited one), then that base's Town Hall and a number: ``s14_1``.
With no picture of a building, it's simply never found.

They're looked for in one fixed diamond of the screen: the zoomed-out battle
view always centres the map, and the bot's own outline of the base cut
buildings off. Off the diamond is only scenery and buttons.
"""

from __future__ import annotations

import itertools
import logging
import math
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

import cv2
import numpy as np

from farmbot.config import BarConfig
from farmbot.game import T
from farmbot.geometry import Point, Rect
from farmbot.vision import match_template

if TYPE_CHECKING:
    from farmbot.vision import Vision

log = logging.getLogger(__name__)

DRILL, STORAGE = "drill", "storage"
FOLDERS = {STORAGE: T.DARK_STORAGE, DRILL: T.DARK_DRILL}
MOST = {STORAGE: 1, DRILL: 3}  # how many a base has at most, at any Town Hall
# A building's picture against the base: for each kind the lowest with at least 98% of the
# matches right on the bases the pictures come from (tests/measure_dark.py, the "cut" half),
# each base scored without its own pictures. Lower, storages are taken for much else.
# (Set when only the inside of the bot's outline of the base was searched, not area().)
LIKENESS = {DRILL: 0.50, STORAGE: 0.66}
LOOK_FOR = 3.0  # seconds at most: it's one look a battle, before anything is dropped, and a slow PC should finish it
SAME_SPOT = 20  # px: matches nearer than this are one building, whichever kind they took it for
# Where a building can stand, as shares of the screen so other widths work: the map's
# middle, and half the height of its diamond (whose half width is 4/3 of that).
MIDDLE_Y, HALF_HEIGHT = 0.449, 0.436


@dataclass(frozen=True)
class Found:
    kind: str  # DRILL or STORAGE
    at: Point  # the building's middle
    score: float  # how like its picture it looks


def area(shape: tuple) -> np.ndarray:
    """Where on a screen of ``shape`` a building can stand: 255 there, else 0.
    Fixed, since the zoomed-out battle view always centres the map (the
    bot's outline of the base cut buildings off). Not the troop bar or below."""
    h, w = shape[:2]
    y, x = np.ogrid[:h, :w]
    half_height = HALF_HEIGHT * h
    inside = np.abs(x - (0.5 * w - 1)) / (half_height * 4 / 3) + np.abs(y - MIDDLE_Y * h) / half_height <= 1
    mask = np.where(inside, 255, 0).astype(np.uint8)
    mask[Rect.from_list(BarConfig().band).resolve(w, h).y:] = 0
    return mask


def find(vision: Vision, screen: np.ndarray, clock=time.monotonic) -> list[Found]:
    """The drills and storages on a zoomed-out battle ``screen``, the
    likeliest first: the surest storage and the 3 surest drills at most. Out
    of time, only what was found by then. [] without a screen or pictures."""
    if screen is None:
        return []
    inside = area(screen.shape)
    matches: list[tuple[float, str, Point]] = []
    until = clock() + LOOK_FOR
    kinds = [[(kind, name, picture) for name, picture in vision.library.get(folder)]
             for kind, folder in FOLDERS.items() if vision.library.has(folder)]
    box = _around(inside, [picture for of_kind in kinds for _, _, picture in of_kind])
    # In turns: out of time, neither kind is the one that's never looked for.
    for kind, name, picture in filter(None, itertools.chain(*itertools.zip_longest(*kinds))):
        if clock() > until:
            log.info("Dark elixir: no time to look for every picture (%s and on)", name)
            break
        matches += [(m.score, kind, m.point) for m in match_template(screen, picture, LIKENESS[kind], box, name)]
    found = surest(matches, inside)
    if found:
        log.info("Dark elixir: %s", ", ".join(f"{f.kind} at {f.at} ({f.score:.2f})" for f in found))
    return found


def _around(inside: np.ndarray, pictures: list[np.ndarray]) -> Rect:
    """The part of the screen to search (no need for the rest): the box round
    ``inside``, grown by half the biggest of ``pictures``, so a building in
    the middle of one can be at the area's very edge."""
    x, y, w, h = cv2.boundingRect(inside)
    ph = max((p.shape[0] for p in pictures), default=0) // 2
    pw = max((p.shape[1] for p in pictures), default=0) // 2
    left, top = max(0, x - pw), max(0, y - ph)
    return Rect(left, top, min(inside.shape[1], x + w + pw) - left, min(inside.shape[0], y + h + ph) - top)


def surest(matches: list[tuple[float, str, Point]], inside: np.ndarray) -> list[Found]:
    """What the (score, kind, middle) ``matches`` say is on the base, the
    likeliest first: one building a spot, ``inside`` the base only, and no
    more of a kind than a base has (the rest are something else)."""
    spots: list[Found] = []
    for score, kind, (x, y) in sorted(matches, key=lambda m: -m[0]):
        if inside[y, x] and all(math.dist((x, y), f.at) >= SAME_SPOT for f in spots):
            spots.append(Found(kind, (x, y), score))
    kept = {kind: [f for f in spots if f.kind == kind][:most] for kind, most in MOST.items()}
    return [f for f in spots if f in kept[f.kind]]
