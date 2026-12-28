"""A row told again by its name's look."""

from __future__ import annotations

from typing import Iterable, TYPE_CHECKING

import cv2
import numpy as np

if TYPE_CHECKING:
    from farmbot.buildlistparts.layout import Row

# A row's name line: this many icon heights from the screen's right edge
# (from, to: clear of the timer) and above the price line (from, to).
LOOK_X = (20.0, 5.0)
LOOK_Y = (1.65, 0.6)
LOOK_SIZE = (120, 12)  # the name line shrunk to this many pixels across, down
LOOK_SHIFT = 3  # columns a look may slide either way and still be the same
LOOK_ALIKE = 0.3  # how far apart two looks of one name are at most (rows seen: <0.1 alike, >0.6 not)


def row_look(screen: np.ndarray, y: int, h: int) -> tuple:
    """The name over the price at ``y`` (its icon ``h`` tall): how much
    white lettering each column of it has, shrunk to LOOK_SIZE; () if off
    the screen."""
    height, width = screen.shape[:2]
    x0, x1 = max(width - round(LOOK_X[0] * h), 0), width - round(LOOK_X[1] * h)
    y0, y1 = max(y - round(LOOK_Y[0] * h), 0), y - round(LOOK_Y[1] * h)
    if x1 <= x0 or y1 <= y0:
        return ()
    hsv = cv2.cvtColor(screen[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)
    white = ((hsv[..., 2] >= 200) & (hsv[..., 1] <= 70)).astype(np.uint8) * 255
    grid = cv2.resize(white, LOOK_SIZE, interpolation=cv2.INTER_AREA) >= 96
    return tuple(int(n) for n in grid.sum(axis=0))


def same_look(a: tuple, b: tuple) -> bool:
    """Whether two rows' looks are one name (slid a little either way).
    Either not known: as good as."""
    if not a or not b or len(a) != len(b):
        return True
    va, vb = np.array(a, float), np.array(b, float)
    n = len(va)
    for s in range(-LOOK_SHIFT, LOOK_SHIFT + 1):
        pa, pb = va[max(s, 0):n + min(s, 0)], vb[max(-s, 0):n + min(-s, 0)]
        if np.abs(pa - pb).sum() <= LOOK_ALIKE * max(pa.sum(), pb.sum(), 1):
            return True
    return False


def passed_over(row: Row, skip: Iterable[tuple] | None) -> bool:
    """Whether ``row`` is one in ``skip``: (resource, price, look) of the
    rows that wouldn't upgrade. Another row of the same price isn't."""
    return any(kind == row.kind and price == row.price and same_look(look, row.look)
               for kind, price, *rest in (skip or ()) for look in [rest[0] if rest else ()])


def skip_key(row: Row) -> tuple:
    """What tells a row apart, for remembering the ones to pass over."""
    return row.kind, row.price, row.look
