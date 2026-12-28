"""A screenshot brought to the size the pictures were cut at."""

from __future__ import annotations

import cv2
import numpy as np

from farmbot.gameparts.names import T
from farmbot.vision import _scale_pool, match_template, Vision

# Screens are scaled to this height before any matching, so templates and
# coordinates (all taken at this height) work on any device resolution.
REFERENCE_HEIGHT = 920


# The game draws its buttons bigger on some screens than on the one the
# templates came from (about 1.2x on a 16:9 BlueStacks window). Screens are
# scaled to ``REFERENCE_HEIGHT / ui_scale`` so the buttons come out the size
# of the templates; the UI is anchored to the screen edges, so edge-relative
# coordinates still line up.
UI_SCALES = [round(0.6 + 0.05 * i, 2) for i in range(19)]  # 0.6 .. 1.5
COARSE_MARGIN = 0.1  # how far below the threshold the half-size search may score and still be worth refining


def normalize(image: np.ndarray, height: int = REFERENCE_HEIGHT, ui_scale: float = 1.0) -> np.ndarray:
    """Scale a screenshot to the reference height every coordinate is given in."""
    h, w = image.shape[:2]
    if ui_scale > 0:
        height = round(height / ui_scale)
    if not height or h == height:
        return image
    interpolation = cv2.INTER_AREA if height < h else cv2.INTER_LINEAR
    return cv2.resize(image, (round(w * height / h), height), interpolation=interpolation)


def detect_ui_scale(image: np.ndarray, vision: Vision, names: list[str], threshold: float | None = None) -> float | None:
    """The UI scale at which any of ``names`` matches best on a raw screenshot,
    or ``None`` if none of them is on the screen at any scale."""
    threshold = vision.default_threshold if threshold is None else threshold
    screen = normalize(image)
    small = cv2.resize(screen, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
    templates = [image_ for name in names if vision.library.has(name) for _, image_ in vision.library.get(name)]

    def score(scale: float, coarse: bool = False) -> float:
        area, factor = (small, scale / 2) if coarse else (screen, scale)
        best = 0.0
        for template in templates:
            t = cv2.resize(template, None, fx=factor, fy=factor, interpolation=cv2.INTER_AREA if coarse else cv2.INTER_LINEAR)
            if t.shape[0] <= area.shape[0] and t.shape[1] <= area.shape[1]:
                best = max(best, float(cv2.minMaxLoc(cv2.matchTemplate(area, t, cv2.TM_CCOEFF_NORMED))[1]))
        return best

    # Each size is its own match, and matchTemplate lets go of the GIL: tried side by side.
    pool = _scale_pool()
    coarse_score, coarse = max(zip(pool.map(lambda s: score(s, coarse=True), UI_SCALES), UI_SCALES))
    # Not even close at half size: the button isn't there, so skip the slow
    # full-size search. (On the real screenshots in tests/fixtures, a button
    # that is there scores 0.89 or more here, one that isn't 0.81 at most.)
    if coarse_score < threshold - COARSE_MARGIN:
        return None
    # The match falls off within a couple of hundredths, so finish in fine steps.
    sizes = [round(coarse + 0.01 * i, 2) for i in range(-4, 5)]
    scores = list(pool.map(score, sizes))
    fine = sizes[scores.index(max(scores))]  # the first of equal bests, as max() gives
    # Verify the way the bot will actually see it: the screen rescaled, templates as they are.
    rescaled = normalize(image, ui_scale=fine)
    found = any(match_template(rescaled, t, threshold) for t in templates)
    return fine if found else None


def normalize_screen(image: np.ndarray, vision: Vision, ui_scale: float = 0.0) -> np.ndarray:
    """``normalize`` with a configured UI scale, or one worked out from the
    buttons the bot uses when ``ui_scale`` is 0 (falling back to 1)."""
    if not ui_scale:
        ui_scale = detect_ui_scale(image, vision, ANCHORS) or 1.0
    return normalize(image, ui_scale=ui_scale)


# HUD buttons, drawn at the same scale as the loot numbers and troop bar,
# used to work out the UI scale. (Windows such as the army screen are sized
# differently; Vision finds their buttons' sizes on its own.)
ANCHORS = [T.BATTLE, T.NEXT, T.END_BATTLE]
