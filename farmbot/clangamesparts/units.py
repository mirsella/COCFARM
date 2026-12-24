"""The unit a challenge's picture shows, and whether the army has it."""

from __future__ import annotations

import cv2
import numpy as np

from farmbot.game import Game, T
from farmbot.geometry import Rect

# Unit pictures: the donate window's, about 1.5 times bigger on a challenge
# and 0.9 times in the army window.
UNIT_SIZES = (1.3, 1.4, 1.5, 1.6, 1.7)
UNIT_SURE = 0.8  # the right unit ~0.9, the next best under 0.75
UNIT_AHEAD = 0.1  # ...and this far ahead of any other
ARMY_SIZES = (0.85, 0.9, 0.95, 1.15, 1.2, 1.25)
ARMY_COUNT = 14  # px at a unit picture's top left out: the army's card has its "x8" there
ARMY_SURE = 0.72  # in the army: units there 0.77-0.86, others under 0.66


def unit_on(art: np.ndarray, pictures: dict[str, np.ndarray]) -> str | None:
    """The unit a challenge's picture shows (a ``templates/donate`` name),
    if it clearly shows one."""
    scores = []
    for name, picture in pictures.items():
        best = 0.0
        for size in UNIT_SIZES:
            sized = cv2.resize(picture, None, fx=size, fy=size, interpolation=cv2.INTER_LINEAR)
            if sized.shape[0] > art.shape[0] or sized.shape[1] > art.shape[1]:
                break
            best = max(best, float(cv2.minMaxLoc(cv2.matchTemplate(art, sized, cv2.TM_CCOEFF_NORMED))[1]))
        scores.append((best, name))
    if not scores:
        return None
    scores.sort(reverse=True)
    first, name = scores[0]
    second = scores[1][0] if len(scores) > 1 else 0.0
    return name if first >= UNIT_SURE and first - second >= UNIT_AHEAD else None


def in_army(screen: np.ndarray, area: Rect, picture: np.ndarray) -> bool:
    """Whether the army window's ``area`` (the army's rows, not the Clan
    Castle's) shows the unit ``picture``."""
    part = screen[max(0, area.y):area.y + area.h, max(0, area.x):area.x + area.w]
    picture = picture[ARMY_COUNT:]
    for size in ARMY_SIZES:
        sized = cv2.resize(picture, None, fx=size, fy=size, interpolation=cv2.INTER_AREA)
        if sized.shape[0] > part.shape[0] or sized.shape[1] > part.shape[1]:
            continue
        if cv2.minMaxLoc(cv2.matchTemplate(part, sized, cv2.TM_CCOEFF_NORMED))[1] >= ARMY_SURE:
            return True
    return False


def _unit_pictures(game: Game) -> dict[str, np.ndarray]:
    root = game.vision.library.root / T.DONATE_ITEM_DIR
    return {p.stem: game.vision.library._load(p) for p in sorted(root.glob("*.png")) if "@" not in p.stem}
