"""The picture search in Rust (``native/``): the scores of OpenCV's ``matchTemplate`` with
``TM_CCOEFF_NORMED``, many times faster where a picture isn't there, which most looks find.

The phone's app brings the library. A computer has none and uses OpenCV (``LIBRARY`` is None),
unless ``COCFARM_NATIVE`` names one.
"""

from __future__ import annotations

import ctypes
import logging
import os
from ctypes import POINTER, Structure, byref, c_double, c_int32, c_size_t, c_uint32, c_void_p

import numpy as np

log = logging.getLogger(__name__)

NAME = "libcocfarm_native.so"
ROOM = 4096  # places found that fit in one call (more: called again)
MOST = 4 * (0xFFFFFFFF // 255 ** 2)  # bytes in a picture (as in lib.rs)


class _Pixels(Structure):
    _fields_ = [("data", c_void_p), ("row", c_size_t), ("width", c_uint32), ("height", c_uint32),
                ("channels", c_uint32)]


class _Hit(Structure):
    _fields_ = [("score", c_double), ("x", c_int32), ("y", c_int32)]


_Area = c_uint32 * 4
_HIT = np.dtype([("score", "f8"), ("x", "i4"), ("y", "i4")])


def _load() -> ctypes.CDLL | None:
    path = os.environ.get("COCFARM_NATIVE", NAME if hasattr(os, "getandroidapilevel") or "ANDROID_ROOT" in os.environ
                          else "")
    if not path:
        return None
    try:
        lib = ctypes.CDLL(path)
    except OSError as e:
        log.warning("The fast picture search can't be loaded, so OpenCV looks for the pictures (slower): %s", e)
        return None
    lib.cocfarm_image.argtypes, lib.cocfarm_image.restype = [POINTER(_Pixels)], c_void_p
    lib.cocfarm_image_free.argtypes, lib.cocfarm_image_free.restype = [c_void_p], None
    lib.cocfarm_hits.argtypes = [c_void_p, POINTER(_Area), POINTER(_Pixels), c_double, c_void_p, c_size_t]
    lib.cocfarm_hits.restype = c_size_t
    lib.cocfarm_best.argtypes = [c_void_p, POINTER(_Area), POINTER(_Pixels), c_double, POINTER(_Hit)]
    lib.cocfarm_best.restype = None
    return lib


LIBRARY = _load()


def _pixels(image: np.ndarray) -> _Pixels:
    """``image`` as the library takes it. The array must outlive the call."""
    h, w = image.shape[:2]
    channels = image.shape[2] if image.ndim == 3 else 1
    if image.dtype != np.uint8 or channels not in (1, 3) or image.strides[1:] != ((channels, 1)[:image.ndim - 1]):
        raise ValueError(f"not a picture the search can take: {image.dtype} {image.shape} {image.strides}")
    return _Pixels(image.ctypes.data, image.strides[0], w, h, channels)


class Image:
    """A screenshot, or part of one, ready to be looked at for any number of pictures."""

    def __init__(self, image: np.ndarray):
        self.size = (image.shape[1], image.shape[0])
        self._free = LIBRARY.cocfarm_image_free
        pixels = _pixels(image)
        self._channels = pixels.channels
        self._at = LIBRARY.cocfarm_image(byref(pixels))

    def __del__(self) -> None:
        if at := getattr(self, "_at", None):
            self._free(at)

    def _picture(self, picture: np.ndarray) -> _Pixels:
        pixels = _pixels(picture)
        if pixels.channels != self._channels or picture.size > MOST:
            raise ValueError(f"not a picture this search can take: {picture.shape}")
        return pixels

    def hits(self, picture: np.ndarray, bar: float) -> np.ndarray:
        """Every place ``picture`` scores ``bar`` or more: records of ``score``, ``x`` and ``y`` (its
        top left corner)."""
        room = ROOM
        while True:
            hits = np.empty(room, _HIT)
            found = LIBRARY.cocfarm_hits(self._at, _Area(0, 0, *self.size), byref(self._picture(picture)), bar,
                                         hits.ctypes.data, room)
            if found <= room:
                return hits[:found]
            room = found

    def best(self, picture: np.ndarray, floor: float, area: tuple[int, int, int, int] | None = None) -> float:
        """The best score of ``picture`` in ``area`` (x, y, width, height), or ``floor`` if none beats it."""
        hit = _Hit()
        LIBRARY.cocfarm_best(self._at, _Area(*(area or (0, 0, *self.size))), byref(self._picture(picture)), floor, byref(hit))
        return hit.score


_searches: list[tuple[np.ndarray, Image]] = []


def search(image: np.ndarray) -> Image | None:
    """``image`` ready to be looked at, kept for the next look at it; None without the library."""
    global _searches
    if LIBRARY is None:
        return None
    ready = next((ready for kept, ready in _searches if kept is image), None)
    if ready is None:
        ready = Image(image)
        # The last few, and one of a size: a half-size screenshot takes 10 MB.
        # (A new list: other threads may be going through it.)
        _searches = [(kept, one) for kept, one in _searches if kept.shape != image.shape][-11:] + [(image, ready)]
    return ready
