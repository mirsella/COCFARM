"""Template matching and glyph-based number reading.

Templates are PNG crops of game UI taken from your own screenshots
(see ``farmbot crop``). A template is addressed by its path relative to
the template root without the extension, e.g. ``buttons/attack``. A
directory name addresses every PNG in it, e.g. ``troops``. ``name@phone.png``
beside ``name.png`` is another look of the same button (drawn differently
on phones), matched as well.
"""

from __future__ import annotations

import logging
import os
import threading
import weakref
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from farmbot import imagefile, native
from farmbot.geometry import Rect
from farmbot.text import Font, TextStyle

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Match:
    name: str
    x: int  # centre, screen coordinates
    y: int
    score: float
    w: int
    h: int

    @property
    def point(self) -> tuple[int, int]:
        """Where the match is, as a point."""
        return (self.x, self.y)


class TemplateLibrary:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        self._cache: dict[Path, tuple[float, np.ndarray, np.ndarray | None]] = {}

    def _read(self, path: Path) -> tuple[np.ndarray, np.ndarray | None]:
        # Keyed on the file's time stamp so a picture re-captured in the
        # GUI is picked up by a bot that is already running.
        stamp = path.stat().st_mtime
        cached = self._cache.get(path)
        if cached is None or cached[0] != stamp:
            image = imagefile.read(str(path), cv2.IMREAD_UNCHANGED)
            if image is None:
                raise FileNotFoundError(f"cannot read template {path}")
            mask = None
            if image.ndim == 2:
                image = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
            elif image.shape[2] == 4:
                # A see-through picture (an object cut out of the ground) is
                # matched on its solid pixels only: what's behind it differs.
                alpha = image[..., 3]
                if (alpha < 255).any():
                    mask = np.where(alpha > 0, 255, 0).astype(np.uint8)
                image = np.ascontiguousarray(image[..., :3])
            self._cache[path] = cached = (stamp, image, mask)
        return cached[1], cached[2]

    def _load(self, path: Path) -> np.ndarray:
        return self._read(path)[0]

    def mask(self, name: str) -> np.ndarray | None:
        """The solid pixels of picture ``name`` (a relative path without
        suffix, as ``get`` names them), or ``None`` for a plain picture."""
        return self._read(self.root / f"{name}.png")[1]  # (a name may hold a dot)

    def paths(self, name: str) -> list[Path]:
        """The picture files for ``name``: ``name.png`` and any in a ``name/``
        folder (other looks of the same thing)."""
        target = self.root / name
        # ``name.png``, and any other looks of it in a ``name/`` directory
        # (a button drawn a little differently on another emulator or theme).
        file = target.with_suffix(".png")
        found = [file] if file.exists() else []
        if target.is_dir():
            found += sorted(target.glob("*.png"))
        if file.exists():
            # name@phone.png: the same button as drawn somewhere else (phones draw some bigger)
            found += sorted(target.parent.glob(f"{target.name}@*.png"))
        return found

    def has(self, name: str) -> bool:
        """Whether there's any picture for ``name``."""
        return bool(self.paths(name))

    def get(self, name: str) -> list[tuple[str, np.ndarray]]:
        """``(name, image)`` pairs; names are relative paths without suffix."""
        found = self.paths(name)
        if not found:
            raise FileNotFoundError(f"no template named {name!r} under {self.root}")
        return [(p.relative_to(self.root).with_suffix("").as_posix(), self._load(p)) for p in found]


def _crop(screen: np.ndarray, region: Rect | None) -> tuple[np.ndarray, int, int]:
    if region is None:
        return screen, 0, 0
    h, w = screen.shape[:2]
    x0, y0 = max(region.x, 0), max(region.y, 0)
    x1, y1 = min(region.x + region.w, w), min(region.y + region.h, h)
    return screen[y0:y1, x0:x1], x0, y0


def match_template(
    screen: np.ndarray,
    template: np.ndarray,
    threshold: float,
    region: Rect | None = None,
    name: str = "",
    min_distance: int | None = None,
    mask: np.ndarray | None = None,
) -> list[Match]:
    """All matches of one template above ``threshold``, best first.

    Overlapping hits are collapsed: a hit closer than ``min_distance``
    (default: half the template's smaller side) to a better one is dropped.
    ``mask``: only its non-zero pixels of the template are compared.
    """
    area, ox, oy = _crop(screen, region)
    th, tw = template.shape[:2]
    if area.shape[0] < th or area.shape[1] < tw:
        return []
    if mask is not None:
        scores = cv2.matchTemplate(area, template, cv2.TM_CCOEFF_NORMED, mask=cv2.merge([mask] * 3))
        scores[~np.isfinite(scores)] = -1  # flat spots divide by zero
        ys, xs = np.where(scores >= threshold)
        hits = [(float(scores[y, x]), int(x), int(y)) for y, x in zip(ys, xs)]
    else:
        hits = _coarse_hits(area, template, threshold)
    if hits is None:
        scores = cv2.matchTemplate(area, template, cv2.TM_CCOEFF_NORMED)
        ys, xs = np.where(scores >= threshold)
        hits = [(float(scores[y, x]), int(x), int(y)) for y, x in zip(ys, xs)]
    hits.sort(key=lambda h: -h[0])
    spacing = min_distance if min_distance is not None else max(1, min(tw, th) // 2)
    kept: list[Match] = []
    for score, x, y in hits:
        cx, cy = x + ox + tw // 2, y + oy + th // 2
        if all(abs(cx - m.x) >= spacing or abs(cy - m.y) >= spacing for m in kept):
            kept.append(Match(name, cx, cy, score, tw, th))
    return kept


# Coarse to fine: a picture is looked for on a half-size screen first (about
# a sixth of the work), and only the spots that come near are scored at full
# size, so the scores (and what passes) are the full-size ones. A picture
# that's there scores well above COARSE_DROP below the threshold at half
# size; small pictures (blurred to nothing at half size) are matched in full.
#
# The half-size look is itself in two steps: in grey first (a third of a
# colour match's work), then in colour at the grey spots only. On real
# screens a picture that's there scores the same in grey as in colour to
# within a few hundredths, so grey is given GREY_DROP more room; a picture
# with little light and dark in it (told apart by its colours) skips grey.
# (14: a picture 16 px high is 15 at a window size of 0.94, and a full match costs ten times the coarse one)
COARSE_MIN = 14  # px: a picture's smaller side for the coarse look
COARSE_DROP = 0.2
COARSE_PAD = 3  # px around a coarse spot (full size) searched again in full
COARSE_MAX_SPOTS = 150  # more than this near: match in full (each spot is a tiny match, so many are still quicker)
GREY_DROP = 0.07  # below the colour look's bar
GREY_MIN_CONTRAST = 12.0  # a half-size picture's grey levels (standard deviation) for the grey look
GREY_MAX_SPOTS = 400  # more grey spots than this: the colour look over the whole half-size screen instead
_KERNEL = np.ones((3, 3), np.uint8)

# The half-size screen (colour and grey) of the areas looked at lately: a
# screen check looks at one screenshot for dozens of pictures. Kept by the
# area's memory and shape, with the array itself (so its memory can't be
# reused) and a sprinkling of its pixels (so one drawn on since is seen).
#
# The screenshot is held weakly: once nothing else has it (the bot has moved
# on to the next), it can't be looked at again, so its entries go with it
# rather than keeping up to a dozen old screenshots alive (~50 MB). Its
# memory can't be reused while an entry is kept: the entry goes first.
_HALVES_KEPT = 12
_halves: dict[tuple, tuple[object, bytes, np.ndarray, np.ndarray]] = {}
_halves_lock = threading.RLock()  # RLock: a screenshot freed while it's held drops its entries


def _owner(area: np.ndarray) -> np.ndarray:
    while isinstance(area.base, np.ndarray):
        area = area.base
    return area


def _half(area: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """``area`` at half size, in colour and in grey."""
    key = (area.__array_interface__["data"][0], area.shape, area.strides)
    sample = area[::53, ::59].tobytes()
    with _halves_lock:
        kept = _halves.get(key)
        if kept is not None and kept[1] == sample:
            return kept[2], kept[3]
    small = cv2.resize(area, (area.shape[1] // 2, area.shape[0] // 2), interpolation=cv2.INTER_AREA)
    grey = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY) if small.ndim == 3 and small.shape[2] == 3 else small

    def forget(_ref, key=key) -> None:
        with _halves_lock:
            entry = _halves.get(key)
            if entry is not None and entry[0] is _ref:
                del _halves[key]

    try:
        holder: object = weakref.ref(_owner(area), forget)
    except TypeError:  # memory not owned by an array: held as before
        holder = area
    with _halves_lock:
        _halves.pop(key, None)
        while len(_halves) >= _HALVES_KEPT:
            del _halves[next(iter(_halves))]
        _halves[key] = (holder, sample, small, grey)
    return small, grey


def _scores(image: np.ndarray, picture: np.ndarray, bar: float) -> np.ndarray:
    """The score of ``picture`` at every place in ``image``; with the Rust search, 0 for those under ``bar``."""
    # The Rust matcher shrinks this already half-size picture again. If a
    # one-pixel shift changes it as much as its entire contrast, that extra
    # reduction can miss a perfect match (End Battle on a narrow screen).
    search = native.search(image)
    if search is None:
        return cv2.matchTemplate(image, picture, cv2.TM_CCOEFF_NORMED)
    if np.diff(picture.astype(np.int16), axis=0).std() >= picture.std():
        log.debug("Matching detailed %s template with OpenCV to avoid further downsampling", picture.shape)
        return cv2.matchTemplate(image, picture, cv2.TM_CCOEFF_NORMED)
    scores = np.zeros((image.shape[0] - picture.shape[0] + 1, image.shape[1] - picture.shape[1] + 1), np.float32)
    hits = search.hits(picture, bar)
    scores[hits["y"], hits["x"]] = hits["score"]
    return scores


def _coarse_spots(small: np.ndarray, grey: np.ndarray, tsmall: np.ndarray, bar: float) -> list[tuple[int, int]] | None:
    """Half-size positions ``(x, y)`` where ``tsmall`` scores ``bar`` or
    more in colour, one per neighbourhood; ``None`` for too many."""
    tgrey = cv2.cvtColor(tsmall, cv2.COLOR_BGR2GRAY) if tsmall.ndim == 3 and tsmall.shape[2] == 3 else None
    spots: list[tuple[int, int]] | None = None
    if tgrey is not None and grey is not small and float(tgrey.std()) >= GREY_MIN_CONTRAST:
        first = _scores(grey, tgrey, bar - GREY_DROP)
        near = first >= bar - GREY_DROP
        if not near.any():
            return []
        ys, xs = np.nonzero(near & (first == cv2.dilate(first, _KERNEL)))
        if len(xs) <= GREY_MAX_SPOTS:
            # Each grey spot in colour, with its neighbours: the best of them, if it passes.
            h, w = tsmall.shape[:2]
            found = set()
            for gx, gy in zip(xs.tolist(), ys.tolist()):
                x0, y0 = max(gx - 1, 0), max(gy - 1, 0)
                scores = cv2.matchTemplate(small[y0:gy + 2 + h, x0:gx + 2 + w], tsmall, cv2.TM_CCOEFF_NORMED)
                _, best, _, (bx, by) = cv2.minMaxLoc(scores)
                if best >= bar:
                    found.add((x0 + bx, y0 + by))
            spots = sorted(found)
    if spots is None:  # the colour look over all of it
        coarse = cv2.matchTemplate(small, tsmall, cv2.TM_CCOEFF_NORMED)
        near = coarse >= bar
        if not near.any():
            return []
        # One spot per neighbourhood: the best of each 3 x 3 block of coarse positions.
        ys, xs = np.nonzero(near & (coarse == cv2.dilate(coarse, _KERNEL)))
        spots = list(zip(xs.tolist(), ys.tolist()))
    return None if len(spots) > COARSE_MAX_SPOTS else spots


def _coarse_hits(area: np.ndarray, template: np.ndarray, threshold: float) -> list[tuple[float, int, int]] | None:
    """``(score, x, y)`` of every full-size position scoring ``threshold``
    or more (top-left corners in ``area``), found coarse to fine; ``None``
    when the picture is too small for it, or too much comes near."""
    th, tw = template.shape[:2]
    if min(th, tw) < COARSE_MIN or min(area.shape[:2]) < 2 * min(th, tw):
        return None
    small, grey = _half(area)
    tsmall = cv2.resize(template, (tw // 2, th // 2), interpolation=cv2.INTER_AREA)
    spots = _coarse_spots(small, grey, tsmall, threshold - COARSE_DROP)
    if not spots:
        return spots
    found: dict[tuple[int, int], float] = {}
    h, w = area.shape[:2]
    for sx, sy in spots:
        x0, y0 = max(2 * sx - COARSE_PAD, 0), max(2 * sy - COARSE_PAD, 0)
        x1, y1 = min(2 * sx + COARSE_PAD + 2 + tw, w), min(2 * sy + COARSE_PAD + 2 + th, h)
        scores = cv2.matchTemplate(area[y0:y1, x0:x1], template, cv2.TM_CCOEFF_NORMED)
        for y, x in zip(*np.nonzero(scores >= threshold)):
            found[(x0 + int(x), y0 + int(y))] = float(scores[y, x])
    return [(score, x, y) for (x, y), score in found.items()]


# Most buttons are drawn at the HUD's scale, but some windows (such as the
# army screen) keep their own size, so on a screen whose UI scale isn't 1
# they come out smaller than the HUD. A template that doesn't match at the
# HUD's scale is tried at the window size too, and whichever matches is
# remembered for it. Only these two sizes are tried, so a window caught
# mid-animation can't lock in a wrong one.
def _resized(image: np.ndarray, scale: float) -> np.ndarray:
    if scale == 1.0:
        return image
    return cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)


ADAPTIVE_NEAR = 0.15  # a picture this close to matching at the window size gets the fine size search
ADAPTIVE_REST = 20  # near misses before a fine size search that found nothing is tried again
ADAPTIVE_NEARER = 0.03  # ... or sooner, once the picture comes this much nearer
# Phones draw some panels between those sizes (Buildings & Heroes at 0.95x,
# the clan chat at 1.06x on a 2340 x 1080 screen): sizes this far apart are
# tried in between, so the fine search (each +-0.03) leaves no gaps.
WINDOW_STEP = 0.06
# Tablets draw windows smaller or bigger than their buttons (the army window
# at 0.86x, the builder Start Attack window at 1.3x on a 2000 x 1200 one): sizes across
# this range are tried too.
WINDOW_RANGE = (0.84, 1.32)


def _score(screen: np.ndarray, template: np.ndarray, region: Rect | None = None) -> float:
    """Best match score of ``template`` anywhere in ``screen`` (or ``region``)."""
    area, _, _ = _crop(screen, region)
    if template.shape[0] > area.shape[0] or template.shape[1] > area.shape[1] or min(template.shape[:2]) < 4:
        return 0.0
    return float(cv2.minMaxLoc(cv2.matchTemplate(area, template, cv2.TM_CCOEFF_NORMED))[1])


def _native_score(search: native.Image, area: np.ndarray, region: Rect | None, template: np.ndarray, floor: float) -> float:
    """``_score`` by the Rust search of ``area``, ``region`` of ``search``; ``floor`` for less than that."""
    (h, w), (th, tw) = area.shape[:2], template.shape[:2]
    if th > h or tw > w or min(th, tw) < 4:
        return floor
    x, y = (max(region.x, 0), max(region.y, 0)) if region is not None else (0, 0)
    return search.best(template, floor, (x, y, w, h))


def best_scale(screen: np.ndarray, template: np.ndarray, sizes: list[float], region: Rect | None = None,
               floor: float | None = None) -> tuple[float, float]:
    """``(scale, score)`` of the template size near one of ``sizes`` that
    matches ``screen`` best. ``floor``: lower scores don't matter, and may
    come out as it (quicker, with the Rust search)."""
    area, _, _ = _crop(screen, region)
    search = native.Image(area) if floor is not None and native.LIBRARY is not None else None

    def score(scale: float) -> float:
        small = _resized(template, scale)
        return _score(area, small) if search is None else _native_score(search, area, None, small, floor)

    candidates = sorted({round(size + 0.01 * i, 2) for size in sizes for i in range(-3, 4)})
    # matchTemplate lets go of the GIL: the sizes are tried side by side.
    scores = list(_scale_pool().map(score, candidates)) if len(candidates) > 4 else [score(c) for c in candidates]
    i = max(range(len(candidates)), key=lambda k: (scores[k], -k))  # the first of equal bests, as max() gives
    return candidates[i], scores[i]


SCALE_THREADS = max(2, min(8, (os.cpu_count() or 2) // 2))
_scale_executor: ThreadPoolExecutor | None = None
_scale_lock = threading.Lock()


def _scale_pool() -> ThreadPoolExecutor:
    """Threads for ``best_scale``'s sizes (apart from the game's find
    threads, which call it: a pool waiting on itself could stall)."""
    global _scale_executor
    with _scale_lock:
        if _scale_executor is None:
            _scale_executor = ThreadPoolExecutor(SCALE_THREADS, thread_name_prefix="farmbot-scale")
        return _scale_executor


# A name with a folder of pictures (the Air Defense at each level, the dark elixir
# storage) is looked for picture by picture; over much of a screen that is a third
# of a second, so they are looked for side by side. Threads of their own: Game's
# (game.find_pool) wait for these, and these for _scale_pool's, never the other way.
SIDE_BY_SIDE = 4  # pictures at least
SIDE_BY_SIDE_AREA = 200_000  # px looked at, at least: a small region is done sooner than handed out
_picture_executor: ThreadPoolExecutor | None = None


def picture_pool() -> ThreadPoolExecutor:
    global _picture_executor
    with _scale_lock:
        if _picture_executor is None:
            _picture_executor = ThreadPoolExecutor(SCALE_THREADS, thread_name_prefix="farmbot-picture")
        return _picture_executor


class Vision:
    def __init__(self, library: TemplateLibrary, default_threshold: float = 0.85, adaptive: bool = True):
        self.library = library
        self.default_threshold = default_threshold
        self._fonts: dict[str, Font] = {}
        # Window size relative to the HUD (1 / UI scale; see ``best_scale``),
        # and template name -> the size it matched at.
        self.adaptive = adaptive
        self.window_scale = 1.0
        self.building_size: float | None = None  # a base's buildings against their pictures (farmbot/buildings.py), once known
        self.scales: dict[str, float] = {}
        self.fixed_scales: set[str] = set()  # set in the config: never second-guessed
        # template name -> (near misses left before its next fine size search, how near the failed one was)
        self._rest: dict[str, tuple[int, float]] = {}
        # (screen, a half-size copy of it, and that in grey)
        self._half: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None
        self._nearly: set[str] = set()  # resting after a near miss (a button popping in, say)
        # Pictures (or directories) shown at both sizes, such as the Okay of a
        # small window and of a big one: on a miss the other size is always tried.
        self.two_sizes: set[str] = set()

    def font(self, name: str) -> Font:
        """The digit font in the folder ``name`` (loaded once). Raises
        FileNotFoundError if there's no such folder."""
        if name not in self._fonts:
            directory = self.library.root / name
            if not directory.is_dir():
                raise FileNotFoundError(f"no font directory {directory}; see 'farmbot learn-digits'")
            self._fonts[name] = Font.load(directory)
        return self._fonts[name]

    def find_all(
        self,
        screen: np.ndarray,
        name: str,
        threshold: float | None = None,
        region: Rect | None = None,
        first: bool = False,
    ) -> list[Match]:
        """Every place ``name``'s pictures match ``screen`` (within ``region``),
        best first. Each picture is looked for at the size it was last seen
        at, then its own, then the window's. ``first``: stop at the first of
        ``name``'s pictures found (the rest, not on screen, would each be
        ruled out at a dozen sizes)."""
        threshold = self.default_threshold if threshold is None else threshold
        pictures = self.library.get(name)
        if first:
            for tname, image in pictures:
                hits = self._find_picture(screen, tname, image, threshold, region)
                if hits:
                    return hits
            return []
        area = _crop(screen, region)[0]
        if len(pictures) < SIDE_BY_SIDE or area.shape[0] * area.shape[1] < SIDE_BY_SIDE_AREA:
            found = [self._find_picture(screen, tname, image, threshold, region) for tname, image in pictures]
        else:
            _half(area)  # (once, for all of them)
            found = list(picture_pool().map(
                lambda p: self._find_picture(screen, p[0], p[1], threshold, region), pictures))
        return sorted((m for hits in found for m in hits), key=lambda m: -m.score)

    def _find_picture(self, screen: np.ndarray, tname: str, image: np.ndarray, threshold: float,
                      region: Rect | None) -> list[Match]:
        """Where one of a name's pictures matches (what is kept from look to look is kept
        per picture, so several can be looked for at once)."""
        mask = getattr(self.library, "mask", lambda _: None)(tname)
        if mask is not None:
            # A cut-out (map objects, seen at the map's one size): its own size only.
            return match_template(screen, image, threshold, region, tname, mask=mask)
        cached = self.scales.get(tname, 1.0)
        found = match_template(screen, _resized(image, cached), threshold, region, tname)
        if found and tname not in self.scales:
            # Seen at its own size: later misses mean it isn't there, so
            # they skip the look at the window size below (half the work).
            self.scales[tname] = 1.0
        if not found and cached != 1.0 and tname not in self.fixed_scales:
            # A size learned once (say, mid-animation) can be wrong for
            # good: fall back to the picture's own size.
            found = match_template(screen, image, threshold, region, tname)
            if found:
                self.scales[tname] = 1.0
        if not found and self.scales.get(tname) == 1.0 and self.window_scale != 1.0 and self._two_sizes(tname):
            found = match_template(screen, _resized(image, self.window_scale), threshold, region, tname)
            if found:
                self.scales[tname] = self.window_scale
        # Seen at its own size once, it may still really be the window size: a
        # button that only just passes at its own size (the Next button on an
        # 860 x 672 screen, popping in) mustn't lock that size in. Looked at
        # again now and then (each look costs a match).
        relook = self.scales.get(tname) == 1.0 and tname not in self.fixed_scales
        # Nor may a size learned as a window popped in (Find Now! at 1.06x, drawn at 1.10x
        # once open): it's measured again when the picture comes nearer at it, and now and then.
        learned = cached != 1.0 and tname not in self.fixed_scales
        if not found and self.adaptive and self.window_scale != 1.0 and (
                relook or tname not in self.scales
                or (learned and self._ready(
                    tname, at_learned := self._near_size(screen, image, region, threshold, [cached])[0]))):
            sizes, near = None, 0.0
            if relook:
                # One look at the window size, between rests.
                if self._ready(tname) or self._there_now(screen, image, tname, threshold, region):
                    if match_template(screen, _resized(image, self.window_scale), threshold - ADAPTIVE_NEAR, region):
                        sizes = [1.0, self.window_scale]
                    else:
                        # ... or at any other size (caught popping in, on a phone).
                        near, size = self._near_size(screen, image, region, threshold)
                        if near >= threshold - ADAPTIVE_NEAR:
                            sizes = [size]
                        else:
                            self._rest[tname] = (ADAPTIVE_REST, 0.0)
            else:
                # Most misses are buttons that simply aren't on screen: a quick
                # look at each likely size, on a half-size screenshot, rules
                # them out before the fine search. (Some screens, phones among
                # them, draw windows a little off these sizes: close to one is
                # worth the search, around the size that came closest.)
                near, size = self._near_size(screen, image, region, threshold)
                if near >= threshold - ADAPTIVE_NEAR and (
                        self._ready(tname, near) or self._there_now(screen, image, tname, threshold, region)):
                    sizes = [size]
                elif learned and near < threshold - ADAPTIVE_NEAR:
                    if native.LIBRARY is not None:  # (near may be higher than it came: _near_size)
                        near = min(near, at_learned)
                    self._rest[tname] = (ADAPTIVE_REST, near)
            if sizes:
                scale, score = best_scale(screen, image, sizes, region, threshold - 0.01)
                if score >= threshold:
                    self.scales[tname] = scale
                    found = match_template(screen, _resized(image, scale), threshold, region, tname)
        return found

    def _near_size(self, screen: np.ndarray, image: np.ndarray, region: Rect | None, threshold: float,
                   sizes: list[float] | None = None) -> tuple[float, float]:
        """``(score, size)``: the window size (or one of ``sizes``) at which
        ``image`` comes closest to matching, from a half-size copy of
        ``screen`` (made once per screenshot). The best of several sizes
        may come out higher than it is when it's too far below ``threshold``
        to be worth a search."""
        sizes = sizes or self.window_sizes()
        if self._half is None or self._half[0] is not screen:
            half = cv2.resize(screen, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
            grey = cv2.cvtColor(half, cv2.COLOR_BGR2GRAY) if half.ndim == 3 and half.shape[2] == 3 else half
            self._half = (screen, half, grey)
        _, half, grey = self._half
        part = region and Rect(region.x // 2, region.y // 2, region.w // 2, region.h // 2)
        # In grey (a third of the work) when the picture has the contrast for it. Grey can
        # score a little under colour (by 0.067 at most over every picture on every phone
        # screenshot, 17 Nov 2026): it gets GREY_DROP back, so nothing near is ruled out.
        tgrey = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 and image.shape[2] == 3 else None
        if tgrey is not None and grey is not half and float(tgrey.std()) >= GREY_MIN_CONTRAST:
            score, size = self._closest(grey, tgrey, sizes, part, threshold - GREY_DROP)
            return min(score + GREY_DROP, 1.0), size
        return self._closest(half, image, sizes, part, threshold)

    def _closest(self, half: np.ndarray, image: np.ndarray, sizes: list[float], part: Rect | None,
                 threshold: float) -> tuple[float, float]:
        """``(score, size)`` of the best of ``sizes`` on the half-size screen ``half``."""
        # (One size, the learned one: _ready looks at how much its score rose, however low it is.)
        search = native.search(half) if len(sizes) > 1 else None
        if search is None:
            return max((_score(half, _resized(image, size / 2), part), size) for size in sizes)
        area, _, _ = _crop(half, part)
        # find_all makes nothing of a score lower than ADAPTIVE_NEAR below the threshold.
        best = (threshold - ADAPTIVE_NEAR - ADAPTIVE_NEARER, sizes[0])
        for size in sizes:
            score = _native_score(search, area, part, _resized(image, size / 2), best[0])
            if score > best[0]:
                best = (score, size)
        return best

    def window_sizes(self) -> list[float]:
        """Sizes a window's picture may show at: the HUD's, the window size,
        and its inverse. Pictures taken where a window was shrunk come out
        that much bigger on screens wider than 16:9 (phones), which don't
        shrink it; tablets draw them anywhere in WINDOW_RANGE. Sizes in
        between are tried too (see WINDOW_STEP)."""
        ends = sorted({1.0, self.window_scale, round(1 / self.window_scale, 2), *WINDOW_RANGE})
        low, high = ends[0], ends[-1]
        steps = max(1, -int(-(high - low) // WINDOW_STEP))  # rounded up
        return sorted(set(ends) | {round(low + (high - low) * i / steps, 2) for i in range(steps + 1)})

    def likeness(self, screen: np.ndarray, image: np.ndarray) -> float:
        """Best score of ``image`` at its own size or the window's."""
        return max(_score(screen, _resized(image, s)) for s in {1.0, self.window_scale})

    def _two_sizes(self, tname: str) -> bool:
        return any(tname == n or tname.startswith(n + "/") for n in self.two_sizes)

    def _there_now(self, screen: np.ndarray, image: np.ndarray, tname: str, threshold: float,
                   region: Rect | None) -> bool:
        """Resting after a near miss, whether the picture now passes at the
        window size: a button caught popping in mustn't go unseen for the
        whole rest (the search's Next is only waited for so long)."""
        return tname in self._nearly and bool(
            match_template(screen, _resized(image, self.window_scale), threshold, region))

    def _ready(self, tname: str, near: float | None = None) -> bool:
        """Whether a fine size search for ``tname`` may run now: after one
        found nothing, it rests for a number of misses, unless the picture
        comes clearly nearer than it was (``near``: the screen changed, a
        list scrolled, say)."""
        left, failed = self._rest.get(tname, (0, 0.0))
        if left and (near is None or near < failed + ADAPTIVE_NEARER):
            self._rest[tname] = (left - 1, failed)
            return False
        self._nearly.discard(tname)
        return True

    def find(
        self,
        screen: np.ndarray,
        name: str,
        threshold: float | None = None,
        region: Rect | None = None,
    ) -> Match | None:
        """The best place ``name`` matches ``screen``, or None."""
        matches = self.find_all(screen, name, threshold, region)
        return matches[0] if matches else None

    def read_number(
        self,
        screen: np.ndarray,
        region: Rect,
        font: str,
        style: TextStyle = TextStyle(),
    ) -> int | None:
        """Read the number in ``region`` with the digit glyphs in ``font/``
        (made by ``farmbot learn-digits``). ``None`` if it can't be read
        with confidence."""
        return self.font(font).read_number(screen, region, style)
