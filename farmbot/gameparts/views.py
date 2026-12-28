"""Two views of the map compared: moved, zoomed, slid or still."""

from __future__ import annotations

import math
import threading

import cv2
import numpy as np

VIEW_GREY = 40
VIEW_STILL = 0.12


# A pinch the emulator turned into a one-finger drag (LDPlayer, once its
# multi-touch stops working: its ctrl+scroll zoom fails then too): the map
# moves over instead of shrinking. Told apart by how much of the view simply
# slid over (a zoom slides nothing): further than PAN_LEAST of the screen's
# width, and plainly a slide (phase correlation's peak, PAN_SURE: a slide
# reads 0.5-0.85, a zoom under 0.35).
PAN_LEAST = 0.04
PAN_SURE = 0.42


def pinch_slid(before: np.ndarray, after: np.ndarray) -> tuple[int, int] | None:
    """How far the map slid between two screens (dx, dy), if it plainly
    slid (rather than zoomed, or hardly moved); else None."""
    if before.shape != after.shape:
        return None
    h, w = before.shape[:2]

    def middle(screen: np.ndarray) -> np.ndarray:
        part = cv2.resize(screen[h // 6:h * 5 // 6, w // 6:w * 5 // 6], None, fx=0.5, fy=0.5)
        return cv2.cvtColor(part, cv2.COLOR_BGR2GRAY).astype(np.float32)

    a, b = middle(before), middle(after)
    (dx, dy), sure = cv2.phaseCorrelate(a, b, cv2.createHanningWindow(a.shape[::-1], cv2.CV_32F))
    dx, dy = round(dx * 2), round(dy * 2)
    if sure < PAN_SURE or math.hypot(dx, dy) < PAN_LEAST * w:
        return None
    return dx, dy


def view_change(before: np.ndarray, after: np.ndarray) -> float:
    """How much the map moved between two screens: the share (0-1) of the
    middle of the screen that changed."""
    if before.shape != after.shape:
        return 1.0
    h, w = before.shape[:2]
    a, b = (cv2.cvtColor(s[h // 6:h * 5 // 6, w // 6:w * 5 // 6], cv2.COLOR_BGR2GRAY) for s in (before, after))
    return float((cv2.absdiff(a, b) > VIEW_GREY).mean())


# Matching two pictures of the map by features (they only need to overlap
# in part): how far the camera moved between them.
VIEW_AREA = (150, 240, 1000, 760)
VIEW_FEATURES = 1500
VIEW_RATIO = 0.75  # Lowe's ratio test
VIEW_AGREE = 15  # matches that must agree on the shift (within VIEW_NEAR px)
VIEW_NEAR = 6


# A reference view is matched against several screens in a row (putting the
# camera back, checking it's still zoomed out): its features are kept, by
# its memory and shape and a sprinkling of its pixels (so one drawn on since
# is seen), for the last few looked at.
_VIEW_KEPT = 4
_view_features: dict[tuple, tuple[bytes, object, object]] = {}
_view_features_lock = threading.Lock()


def view_area(image: np.ndarray) -> tuple[int, int, int, int]:
    """:data:`VIEW_AREA` on ``image``."""
    h, w = image.shape[:2]
    # The phone sets the public game.VIEW_AREA when the runner starts.
    from farmbot import game

    x0, y0, x1, y1 = game.VIEW_AREA
    return x0, y0, x1 if x1 > 0 else w + x1, y1 if y1 > 0 else h + y1


def _features(image: np.ndarray):
    """ORB keypoints and descriptors of the map area of ``image``."""
    key = (image.__array_interface__["data"][0], image.shape, image.strides)
    sample = image[::53, ::59].tobytes()
    with _view_features_lock:
        kept = _view_features.get(key)
        if kept is not None and kept[0] == sample:
            return kept[1], kept[2]
    x0, y0, x1, y1 = view_area(image)
    mask = np.zeros(image.shape[:2], np.uint8)
    mask[y0:y1, x0:x1] = 255
    keys, descriptors = cv2.ORB_create(VIEW_FEATURES).detectAndCompute(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), mask)
    with _view_features_lock:
        _view_features.pop(key, None)
        while len(_view_features) >= _VIEW_KEPT:
            del _view_features[next(iter(_view_features))]
        _view_features[key] = (sample, keys, descriptors)
    return keys, descriptors


# A village zoomed out measures 0.96-1.0x the one zoomed out at load, and
# 1.03-1.04x back from a battle (the game zooms in a little): further in
# than ZOOMED_IN, a zoom-out didn't happen.
ZOOMED_IN = 1.12


def view_scale(reference: np.ndarray, screen: np.ndarray) -> float | None:
    """How much bigger the map shows on ``screen`` than on ``reference``
    (2.0: zoomed in twice as close), or ``None`` if they don't overlap
    enough to tell (another base, a window over the map)."""
    if reference.shape != screen.shape:
        return None
    k1, d1 = _features(reference)
    k2, d2 = _features(screen)
    if d1 is None or d2 is None or len(k1) < 2 or len(k2) < 2:
        return None
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(d1, d2, k=2)
    good = [p[0] for p in pairs if len(p) == 2 and p[0].distance < VIEW_RATIO * p[1].distance]
    if len(good) < VIEW_AGREE:
        return None
    src = np.float32([k1[m.queryIdx].pt for m in good])
    dst = np.float32([k2[m.trainIdx].pt for m in good])
    fit, inliers = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=4)
    if fit is None or inliers is None or int(inliers.sum()) < VIEW_AGREE:
        return None
    return float(math.hypot(fit[0, 0], fit[1, 0]))


def view_shift(reference: np.ndarray, screen: np.ndarray) -> tuple[int, int] | None:
    """How far the map has moved from ``reference`` to ``screen`` (what was
    at p is now at p + shift), or ``None`` if they don't overlap enough."""
    k1, d1 = _features(reference)
    k2, d2 = _features(screen)
    if d1 is None or d2 is None or len(k1) < 2 or len(k2) < 2:
        return None
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(d1, d2, k=2)
    good = [p[0] for p in pairs if len(p) == 2 and p[0].distance < VIEW_RATIO * p[1].distance]
    if len(good) < VIEW_AGREE:
        return None
    shifts = np.array([np.subtract(k2[m.trainIdx].pt, k1[m.queryIdx].pt) for m in good])
    shift = np.median(shifts, axis=0)
    if int(np.sum(np.all(np.abs(shifts - shift) <= VIEW_NEAR, axis=1))) < VIEW_AGREE:
        return None
    return round(shift[0]), round(shift[1])


CENTRE_NEAR = 20  # px: a village view this close to the centred one is left alone


def off_centre(reference: np.ndarray, screen: np.ndarray) -> tuple[int, int] | None:
    """How far the map on ``screen`` has moved from ``reference``, if more
    than CENTRE_NEAR px; None if not, or if the two can't be matched."""
    shift = view_shift(reference, screen)
    if shift is None or max(map(abs, shift)) <= CENTRE_NEAR:
        return None
    return shift
