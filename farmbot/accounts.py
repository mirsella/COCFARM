"""Settings per Clash of Clans account, picked by the player name.

The village shows the player's name at the top left (the same spot in both
villages). A profile keeps a picture of it, the white letters cut out of the
scenery behind them, and accounts are told apart by that picture. A new
account's profile is named after it: Windows' own OCR reads the name once
(``ocr.ps1``). Each profile is ``profiles/<name>.toml`` (a whole settings
file) plus ``<name>.png`` next to the main settings file. What belongs to
the PC rather than the account (the emulator, the screen regions,
notifications, the window's look) stays in the main file.
"""

from __future__ import annotations

import copy
import itertools
import json
import logging
import os
import re
import subprocess
import tempfile
import threading
from dataclasses import fields
from functools import lru_cache
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from farmbot import identity, imagefile
from farmbot.config import Config, load_config, save_config

log = logging.getLogger(__name__)

BASE_HEIGHT = 672  # names are compared at this screen height (the HUD scales with it)
NAME_AREA = (92, 38, 220, 26)  # x, y, w, h at BASE_HEIGHT: just right of the level badge
WHITE_SAT, WHITE_VAL = 60, 200  # the letters: near white
LEAST_PIXELS = 25  # fewer letter pixels than this: no name in view (a window over it)
MOST_FILL = 0.7  # letters leave gaps; a solid block is something else
START_SLACK = 12  # the name starts at the left of the area
WORD_GAP = 9  # wider gaps end the name (scenery further right)
NUDGES = (0, 1, -1, 2, -2)  # px: the villages place the name this much apart, and letters shrunk from there differ
# The dark rim around the name's letters: this grey or darker, over this share of it (0.51 to
# 0.76 around a name on the phone's screenshots, 0.10 at most around the snow and rocks beside it).
RIM_DARK, RIM_SHARE = 90, 0.3
SAME = 0.85  # this alike: the same name (one letter apart in a short name is about 0.7-0.9)
DIFFERENT = 0.7  # less alike than this: another name (in between: not sure)
# Names one letter apart ("Ivan 1.0", "Ivan 2.0") are over 0.85 alike as a
# whole: they're told apart letter by letter, in windows this share of the
# name's height wide (about a narrow letter). The same name's worst window
# stays over 0.8; one letter changed puts it under 0.55.
LETTER_WIDTH = 0.4
LETTERS_SAME = 0.72  # each window at least this alike: maybe the same name
LETTERS_DIFFERENT = 0.62  # a window less alike than this: another name
# A name half faded in, drawn thicker, or at another size: a pixel off a 12 px
# letter halves its likeness. Such a picture only backs up a name read the same.
SHAPE_ASPECT = 0.2  # widths to heights at most this share apart
SHAPE_SAME = 0.4  # alike at least this much once made one size (other names of that length: 0.4-0.65)
SHAPE_SHORT = 0.6  # ...and for a name read as a letter or two
PART_WIDTH = 15  # px: a name at least this wide is looked for at the start of a longer one
NEAR = 0.5  # a profile's picture this alike is named in the log
MOST_PICTURES = 4  # of one name, kept per profile (the first, and other ways it was drawn)
# The screen height the HUD is drawn for, when it isn't the screen's own: the phone sets
# it (its screenshots are scaled by the measured UI scale, so the HUD shows at the
# pictures' size, game.REFERENCE_HEIGHT, on a shorter screen). None: the screen's height.
hud_height: int | None = None
# The phone's: names are cut from the raw screenshot scaled by this fixed UI scale, not the
# measured one. A measured scale 0.02 apart (another button, a recalibration) resampled the
# name enough to read as "not sure" (0.85 to 0.79), and one phone must always give the same
# picture of the same name. None (Windows): the bot's own screen, as before.
name_ui_scale: float | None = None


# A screen whose measured scale is further than this from name_ui_scale (a tablet's 0.98)
# draws its HUD elsewhere at that scale: cut at the fixed one, the name lost a letter and
# took in the clan tag. There, the first scale measured on that screen size is kept.
NAME_SCALE_REACH = 0.12
_size_scales: dict[tuple[int, int], float] = {}


def name_screen(game) -> np.ndarray:
    """The screen a player name is cut from (see ``name_ui_scale``)."""
    raw = getattr(game, "raw", None)
    if name_ui_scale and raw is not None:
        from farmbot.game import normalize

        scale = name_ui_scale
        measured = getattr(game, "ui_scale", 0.0) or 0.0
        if measured and abs(measured - name_ui_scale) > NAME_SCALE_REACH:
            scale = _size_scales.setdefault(raw.shape[:2], measured)
            if abs(measured - scale) > NAME_SCALE_REACH:  # another screen at this size
                scale = _size_scales[raw.shape[:2]] = measured
        return normalize(raw, ui_scale=scale)
    return game.screen

OCR_SCRIPT = Path(__file__).parent / "ocr.ps1"
OCR_ZOOM = 4  # the letters are about 12 px tall: Windows reads them better bigger
PICTURE_ZOOM = 3  # (the name as it shows: read best a little less big)
NAME_ROOM = 12  # px either side of the name in its picture
OCR_TIMEOUT = 30.0

# Kept in the main settings file, shared by every profile.
SHARED_SECTIONS = ("device", "regions", "notify", "profiles", "ai", "web")  # (this PC's: every account's)
SHARED_BOT = ("theme", "language", "templates", "threshold", "update_repo", "check_updates")


def name_mask(screen: np.ndarray) -> np.ndarray | None:
    """The player name's letters as a 0/255 mask trimmed to them, or None
    when no name shows there."""
    found = _name(screen)
    return found[0] if found else None


def name_picture(screen: np.ndarray) -> np.ndarray | None:
    """The player name as it shows (grey, a little room around it): what
    the name is read from. The mask loses thick letters' insides (a W or
    an H reads as something else); this doesn't."""
    found = _name(screen)
    return found[1] if found else None


def still_shows(screen: np.ndarray, known: np.ndarray) -> bool:
    """Whether the name at the top left is ``known`` (a mask of its letters),
    whatever is behind it: snow or a building's bubble right beside the
    letters joins them in :func:`name_mask`. Only the letters and the dark
    rim the game draws round them are compared, then what's right of them:
    more letters there, with that rim too, make it a longer name."""
    h, w = known.shape
    rim = cv2.dilate(known, np.ones((3, 3), np.uint8))
    for nudge in NUDGES:
        area = _name_area(screen, nudge)
        if area is None or h > area[1].shape[0] or w > area[1].shape[1]:
            return False
        picture, seen = area
        alike = cv2.matchTemplate(seen, known, cv2.TM_CCOEFF_NORMED)[:, :START_SLACK + 1]
        x, y = cv2.minMaxLoc(alike)[3]
        if likeness(seen[y:y + h, x:x + w] & rim, known) >= SAME:
            break
    else:
        return False
    dark = cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY) < RIM_DARK
    count, pieces, boxes, _ = cv2.connectedComponentsWithStats(seen)
    end = x + w
    for piece in sorted(range(1, count), key=lambda n: boxes[n][0]):
        left, _, width, height, _ = boxes[piece]
        if not 0 <= left - end <= WORD_GAP:
            continue
        letter = (pieces == piece).astype(np.uint8)
        around = cv2.dilate(letter, np.ones((5, 5), np.uint8)) > cv2.dilate(letter, np.ones((3, 3), np.uint8))
        if dark[around].mean() >= RIM_SHARE:
            if height >= h / 2:
                return False
            end = left + width  # a dash or a dot: letters may follow it
    return True


def _name_area(screen: np.ndarray, nudge: int = 0) -> tuple[np.ndarray, np.ndarray] | None:
    """Where the name shows (``nudge`` px further right), at BASE_HEIGHT's size, and what's near white in it."""
    scale = (hud_height or screen.shape[0]) / BASE_HEIGHT
    x, y, w, h = (round(v * scale) for v in NAME_AREA)
    if hud_height:  # a phone: a camera hole's HUD inset moves the name right
        from farmbot import hud

        x += hud.measure(screen) or 0
    x += nudge
    area = screen[y:y + h, x:x + w]
    if area.size == 0:
        return None
    if scale != 1:
        area = cv2.resize(area, (NAME_AREA[2], NAME_AREA[3]), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(area, cv2.COLOR_BGR2HSV)
    return area, ((hsv[..., 1] < WHITE_SAT) & (hsv[..., 2] > WHITE_VAL)).astype(np.uint8) * 255


def _name(screen: np.ndarray) -> tuple[np.ndarray, np.ndarray] | None:
    found = _name_area(screen)
    if found is None:
        return None
    area, mask = found
    columns = np.flatnonzero(mask.any(axis=0))
    if not len(columns) or columns[0] > START_SLACK:
        return None
    end = columns[0]
    for col in columns[1:]:
        if col - end > WORD_GAP:
            break
        end = col
    left, right = columns[0], end + 1
    mask = mask[:, left:right]
    rows = np.flatnonzero(mask.any(axis=1))
    if rows[0] == 0 or rows[-1] == mask.shape[0] - 1:
        return None  # running off the area: a window or a white wall, not one line of letters
    mask = mask[rows[0]:rows[-1] + 1]
    if not LEAST_PIXELS <= np.count_nonzero(mask) <= MOST_FILL * mask.size:
        return None
    grey = cv2.cvtColor(area, cv2.COLOR_BGR2GRAY)[:, max(left - NAME_ROOM, 0):right + NAME_ROOM]
    return mask, grey


def likeness(a: np.ndarray, b: np.ndarray) -> float:
    """0-1: how alike two name masks are: the letters' overlap (shared over
    either's), at the best of a pixel's shift either way; and no more than
    their least alike letter allows (see ``LETTER_WIDTH``): a letter
    plainly another puts it under DIFFERENT, one unsure under SAME."""
    return _likeness(*_compare(a, b))


def _likeness(whole: float, letters: float) -> float:
    if letters < LETTERS_DIFFERENT:
        return min(whole, DIFFERENT * letters / LETTERS_DIFFERENT)
    if letters < LETTERS_SAME:
        return min(whole, (SAME + DIFFERENT) / 2)
    return whole


def _look(mask: np.ndarray, known: np.ndarray) -> tuple[str, float]:
    """How ``mask`` compares with a profile's picture, and how alike: "same";
    "unsure"; "letter" (all alike but a letter: another name); "part" (one is
    the start of the other: something white beside the name, or a longer
    name); "shape" (much alike once made one size: thinner, thicker or
    smaller letters, or another name of that length); else "other"."""
    return _look_at(mask.shape, mask.tobytes(), known.shape, known.tobytes())


@lru_cache(maxsize=1024)  # (one name is held against every profile's pictures a few times in telling it)
def _look_at(size: tuple[int, int], letters: bytes, known_size: tuple[int, int], known_letters: bytes) -> tuple[str, float]:
    mask = np.frombuffer(letters, np.uint8).reshape(size)
    known = np.frombuffer(known_letters, np.uint8).reshape(known_size)
    whole, least = _compare(mask, known)
    score = _likeness(whole, least)
    if score >= SAME:
        return "same", score
    if score >= DIFFERENT:
        return "unsure", score
    if whole >= DIFFERENT:
        return "letter", score
    short, long = sorted((mask, known), key=lambda m: m.shape[1])
    if short.shape[1] >= PART_WIDTH and long.shape[1] > short.shape[1] + 3:
        start = long[:, :short.shape[1]]
        rows = np.flatnonzero(start.any(axis=1))
        if len(rows) and likeness(start[rows[0]:rows[-1] + 1], short) >= DIFFERENT:
            return "part", score
    wide, known_wide = mask.shape[1] / mask.shape[0], known.shape[1] / known.shape[0]
    if abs(wide - known_wide) <= SHAPE_ASPECT * max(wide, known_wide):
        sized = cv2.resize(mask, (known.shape[1], known.shape[0]), interpolation=cv2.INTER_AREA)
        whole = _compare((sized > 100).astype(np.uint8), known)[0]
        if whole >= SHAPE_SAME:
            return "shape", whole
    return "other", score


def _compare(a: np.ndarray, b: np.ndarray) -> tuple[float, float]:
    """How alike two name masks are as a whole, and in their least alike
    window of a letter's width (both 0-1)."""
    if abs(a.shape[1] - b.shape[1]) > max(3, 0.08 * max(a.shape[1], b.shape[1])):
        return 0.0, 0.0
    if abs(a.shape[0] - b.shape[0]) > 2:
        return 0.0, 0.0
    # Softened edges: a letter's outline a pixel wider (another screen
    # size's resampling) costs little.
    h, w = max(a.shape[0], b.shape[0]) + 2, max(a.shape[1], b.shape[1]) + 2
    fixed = np.zeros((h, w), np.float32)
    fixed[1:1 + a.shape[0], 1:1 + a.shape[1]] = a > 0
    fixed = cv2.GaussianBlur(fixed, (3, 3), 0)
    best, aligned = -1.0, fixed
    for dy in range(3):
        for dx in range(3):
            moved = np.zeros((h, w), np.float32)
            moved[dy:dy + b.shape[0], dx:dx + b.shape[1]] = b > 0
            moved = cv2.GaussianBlur(moved, (3, 3), 0)
            whole = float(np.minimum(fixed, moved).sum() / max(1e-6, np.maximum(fixed, moved).sum()))
            if whole > best:
                best, aligned = whole, moved
    width = max(5, round(LETTER_WIDTH * h))
    worst = 1.0
    for x in range(0, w - width + 1, max(1, width // 3)):
        union = np.maximum(fixed[:, x:x + width], aligned[:, x:x + width]).sum()
        if union < 0.15 * width * h:
            continue  # (a gap between words)
        worst = min(worst, float(np.minimum(fixed[:, x:x + width], aligned[:, x:x + width]).sum() / union))
    return best, worst


def namer_for(picture: np.ndarray | None) -> Callable[[np.ndarray], str]:
    """Reads a name: from ``picture`` (:func:`name_picture`), else (or if
    that reads nothing) from the mask it's given."""
    def read(mask: np.ndarray) -> str:
        return (read_name(picture) if picture is not None else "") or read_name(mask)
    return read


_RESERVED = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)(?=\.|$)", re.I)  # Windows' own: no file can be called that


def _safe(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name).strip().rstrip(". ")
    return _RESERVED.sub(r"\1_", name) if _RESERVED.match(name) else name


def read_name(mask: np.ndarray) -> str:
    """The player name in ``mask`` (or, better, its :func:`name_picture`),
    read by Windows' OCR ("" if it can't: unusual letters, or not Windows
    10 or later)."""
    if len(np.unique(mask)) > 2:  # the name as it shows
        picture = cv2.resize(mask, None, fx=PICTURE_ZOOM, fy=PICTURE_ZOOM, interpolation=cv2.INTER_CUBIC)
        picture = cv2.copyMakeBorder(picture, 30, 30, 30, 30, cv2.BORDER_REPLICATE)
    else:
        picture = 255 - cv2.resize(mask, None, fx=OCR_ZOOM, fy=OCR_ZOOM, interpolation=cv2.INTER_CUBIC)
        picture = cv2.copyMakeBorder(picture, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=255)  # dark letters on white
    out = _ocr(picture)
    if out is None:
        return ""
    name = " ".join(out.split())
    log.info("Player name read as %r", name)
    return name


def read_text(picture: np.ndarray) -> str:
    """The text Windows' OCR reads in ``picture`` ("": none, or it can't)."""
    return _ocr(picture) or ""


def _ocr(picture: np.ndarray, lines: bool = False) -> str | None:
    """What the OCR reads in ``picture``, or None if it couldn't run: ``redact.reader``'s
    own text recognition when one is set (no Windows here), else Windows' (``ocr.ps1``).
    ``lines``: each line after its place, as :func:`parse_lines` takes it."""
    from farmbot import redact

    if redact.reader is not None:
        try:
            found = sorted(redact.reader(picture) or [], key=lambda line: (line[0].y, line[0].x))
        except Exception as exc:
            log.info("Couldn't read the text: %s", exc)
            return None
        return "\n".join(f"{r.x} {r.y} {r.w} {r.h}\t{words}" if lines else words for r, words in found)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "text.png"
        imagefile.write(str(path), picture)
        try:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                 str(OCR_SCRIPT), str(path), *(["-Lines"] if lines else [])],
                capture_output=True, timeout=OCR_TIMEOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired) as exc:
            log.info("Couldn't read the text: %s", exc)
            return None
    return out.stdout.decode("utf-8", "replace") if out.returncode == 0 else None


def parse_lines(out: str, zoom: float = 1.0) -> list[tuple[int, int, int, int, str]]:
    """``ocr.ps1 -Lines``'s output: each line's (x, y, w, h, text), divided
    by ``zoom`` (the picture was read that much bigger)."""
    found = []
    for row in out.splitlines():
        box, _, text = row.partition("\t")
        numbers = box.split()
        if len(numbers) != 4 or not text.strip():
            continue
        try:
            x, y, w, h = (round(int(n) / zoom) for n in numbers)
        except ValueError:
            continue
        found.append((x, y, w, h, text.strip()))
    return found


def read_lines(picture: np.ndarray, zoom: float = 1.0) -> list[tuple[int, int, int, int, str]]:
    """The lines of text Windows' OCR reads in ``picture`` (read ``zoom``
    times bigger: small letters read better), each (x, y, w, h, text) in
    ``picture``'s pixels. [] if it read none or can't (before Windows 10)."""
    if zoom != 1:
        picture = cv2.resize(picture, None, fx=zoom, fy=zoom, interpolation=cv2.INTER_CUBIC)
    out = _ocr(picture, lines=True)
    return parse_lines(out, zoom) if out else []


class Profiles:
    """The profiles kept in ``folder``."""

    def __init__(self, folder: str | Path):
        self.folder = Path(folder)

    @classmethod
    def beside(cls, config_path: str | Path) -> Profiles:
        """The profiles folder for the settings file ``config_path`` (shared by
        every farm's window)."""
        folder = Path(config_path).resolve().parent
        if folder.parent.name == "instances":  # another window's (farmbot/instances.py): they're shared
            folder = folder.parent.parent
        return cls(folder / "profiles")

    def names(self) -> list[str]:
        """Every profile's name, sorted without regard to case."""
        if not self.folder.is_dir():
            return []
        return sorted((p.stem for p in self.folder.glob("*.toml")), key=str.lower)

    def path(self, name: str) -> Path:
        """The profile's settings file."""
        return self.folder / f"{name}.toml"

    def picture_path(self, name: str) -> Path:
        """The profile's picture (what tells its account apart on screen)."""
        return self.folder / f"{name}.png"

    def village_path(self, name: str) -> Path:
        """The account's village export (``farmbot/townhall.py``)."""
        return self.folder / f"{name}.village.json"

    def army_path(self, name: str) -> Path:
        """The account's kept army and army space (``farmbot/armydata.py``)."""
        return self.folder / f"{name}.army.json"

    def learned_path(self, name: str) -> Path:
        """What was learned from the account's battles (``farmbot/tuner.py``)."""
        return self.folder / f"{name}.tuner.json"

    def modes_path(self, name: str) -> Path:
        """The account's saved modes (``farmbot/playmodes.py``)."""
        return self.folder / f"{name}.modes.json"

    def searches_path(self, name: str) -> Path:
        """The bases the account's searches offered (``farmbot/searchlog.py``)."""
        return self.folder / f"{name}.searches.jsonl"

    def mask(self, name: str) -> np.ndarray | None:
        """The profile's picture as a grey image, or None if it has none."""
        return self._picture(self.picture_path(name))

    @staticmethod
    def _picture(path: Path) -> np.ndarray | None:
        if not path.is_file():
            return None
        picture = cv2.imdecode(np.fromfile(str(path), np.uint8), cv2.IMREAD_GRAYSCALE)
        return picture if picture is not None and picture.size else None

    def more_pictures(self, name: str) -> list[Path]:
        """Where the profile's other pictures go: its name as drawn other times (:meth:`learn`)."""
        return [self.folder / f"{name}.look{n}.png" for n in range(2, MOST_PICTURES + 1)]

    def pictures(self, name: str) -> list[np.ndarray]:
        """Every picture kept of the account's name, the first one first."""
        found = (self._picture(path) for path in (self.picture_path(name), *self.more_pictures(name)))
        return [picture for picture in found if picture is not None]

    def look(self, mask: np.ndarray, name: str) -> tuple[str, float]:
        """How ``mask`` compares with the profile's pictures (:func:`_look`):
        the nearest one's answer; "none" if it has no picture."""
        order = ("same", "unsure", "letter", "part", "shape", "other")
        looks = [_look(mask, picture) for picture in self.pictures(name)]
        return min(looks, key=lambda k: (order.index(k[0]), -k[1])) if looks else ("none", 0.0)

    def learn(self, name: str, mask: np.ndarray) -> None:
        """The account of profile ``name``, known by its Supercell ID, shows
        its name as ``mask``: kept beside its first picture, so it's known by
        it too. Not one that another account's name could be taken for."""
        if not self.pictures(name):
            self.set_picture(name, mask)
            return
        if self.look(mask, name)[0] == "same" or any(
                self.look(mask, n)[0] in ("same", "unsure") and not _related(self, n, name, name)
                for n in self.names() if n != name):
            return
        paths = self.more_pictures(name)
        path = next((p for p in paths if not p.exists()), None) or min(paths, key=lambda p: p.stat().st_mtime)
        self._write_picture(path, mask)
        log.info("Profile %s: its name shows a little differently, so that's kept too", name)

    def reads(self, name: str, text: str) -> int:
        """How alike ``text`` and the profile's name read (or the names it
        had before it was renamed): see :func:`identity.names_alike`."""
        return max(identity.names_alike(text, known) for known in (name, *self._former().get(name, ())))

    def used_at(self, name: str) -> float:
        """When the profile was last used (saved: each switch to it does)."""
        try:
            return self.path(name).stat().st_mtime
        except OSError:
            return 0.0

    def copies(self, name: str) -> list[str]:
        """The profiles that look like copies of ``name``, made for the same
        account by mistake: those with its player tag in their village data,
        and "Ava", "Ava 2", "Ava 3" with one name's pictures, and not two
        Supercell IDs'. A guess: only ever said, never acted on."""
        tags = self.player_tags
        tag = tags.of(name)
        tagged = [n for n in self.names() if n != name and tag and identity.same_tag(tags.of(n), tag)]
        return tagged + [n for n in self._numbered(name) if n not in tagged and n not in tags.apart(tag)]

    def _numbered(self, name: str) -> list[str]:
        """:meth:`copies` told by their names and pictures."""
        base, names = identity.without_number(name).lower(), self.names()
        first = next((n for n in names if n.lower() == base), None)
        if first is None:
            return []
        # (Each one's picture shows the name without the number: "Ava 1" and "Ava 2" may be two accounts' own names.)
        family = [first] + [n for n in names if n != first and identity.without_number(n).lower() == base
                            and any(self.look(p, first)[0] in ("same", "unsure", "shape") for p in self.pictures(n))]
        ids = self.supercell_ids
        return [n for n in family if n != name and not ids.apart(n, ids.key_of(name))] if name in family else []

    def match(self, mask: np.ndarray) -> tuple[str | None, float]:
        """The profile whose name picture is most like ``mask``, and how alike."""
        best, score = None, 0.0
        for name in self.names():
            known = self.mask(name)
            if known is None:
                continue
            s = likeness(mask, known)
            if s > score:
                best, score = name, s
        return best, score

    def new_name(self, wanted: str = "") -> str:
        """``wanted`` (or Account 1, 2…), numbered if a profile has it already."""
        taken = {n.lower() for n in self.names()}
        wanted = _safe(wanted)
        if wanted and wanted.lower() not in taken:
            return wanted
        base = wanted or "Account"
        n = 2 if wanted else 1
        while f"{base} {n}".lower() in taken:
            n += 1
        return f"{base} {n}"

    def create(self, name: str, config: Config, mask: np.ndarray | None = None) -> str:
        """Makes a profile from ``config`` (and ``mask``, its picture). Returns its
        name: ``name`` made safe, or a new one."""
        name = _safe(name) or self.new_name()
        self.folder.mkdir(parents=True, exist_ok=True)
        save_config(config, self.path(name))
        if mask is not None:
            self.set_picture(name, mask)
        log.info("Made profile %s", name)
        return name

    def set_picture(self, name: str, mask: np.ndarray) -> None:
        """Saves ``mask`` as the profile's picture."""
        self._write_picture(self.picture_path(name), mask)

    @staticmethod
    def _write_picture(path: Path, mask: np.ndarray) -> None:
        ok, data = cv2.imencode(".png", mask)
        if ok:
            path.write_bytes(data.tobytes())

    def load(self, name: str, shared: Config) -> Config:
        """Profile ``name``'s settings, with the PC's own from ``shared``."""
        config = load_config(self.path(name))
        share(shared, config)
        return config

    def save(self, name: str, config: Config) -> None:
        """Saves ``config`` as the profile's settings."""
        self.folder.mkdir(parents=True, exist_ok=True)
        save_config(config, self.path(name))

    def copied(self, source: str, target: str, shared: Config) -> tuple[Config, Config]:
        """Profile ``target``'s settings as they are, and as a copy of
        ``source``'s would make them (nothing saved). What's only true of
        ``target``'s account (its storage sizes) stays."""
        settings = self.load(source, shared)
        before = self.load(target, shared)
        after = copy.deepcopy(before)
        take(settings, after)
        after.storage = copy.deepcopy(before.storage)
        return before, after

    def copy(self, source: str, target: str, shared: Config) -> None:
        """Give profile ``target`` the settings of ``source`` (see :meth:`copied`)."""
        self.save(target, self.copied(source, target, shared)[1])
        log.info("Copied profile %s's settings to %s", source, target)

    @property
    def player_tags(self) -> PlayerTags:
        """Which player tag each profile's account has."""
        return PlayerTags(self)

    @property
    def supercell_ids(self) -> SupercellIds:
        """Which profile each Supercell ID of the game's Switch ID list loads."""
        return SupercellIds(self.folder / SUPERCELL_IDS)

    def rename(self, old: str, new: str) -> str:
        """Renames the profile, with its picture, village export and army. Returns the
        new name; raises ValueError if it's empty or taken."""
        new = _safe(new)
        if not new or new.lower() in {n.lower() for n in self.names() if n != old}:
            raise ValueError(f"there's already a profile called {new}" if new else "give it a name")
        for path, renamed in ((self.path(old), self.path(new)), (self.picture_path(old), self.picture_path(new)),
                              (self.village_path(old), self.village_path(new)),
                              (self.army_path(old), self.army_path(new)),
                              (self.learned_path(old), self.learned_path(new)),
                              (self.searches_path(old), self.searches_path(new)),
                              (self.modes_path(old), self.modes_path(new)),
                              *zip(self.more_pictures(old), self.more_pictures(new))):
            if path.exists():
                path.rename(renamed)
        self._renamed(old, new)
        self.supercell_ids.rename(old, new)
        self.player_tags.rename(old, new)
        return new

    def delete(self, name: str) -> None:
        """Deletes the profile, its picture, village export and army."""
        for path in (self.path(name), self.picture_path(name), self.village_path(name),
                     self.army_path(name), self.learned_path(name), self.searches_path(name), self.modes_path(name),
                     *self.more_pictures(name)):
            path.unlink(missing_ok=True)
        self._renamed(name, None)
        self.supercell_ids.rename(name, None)
        self.player_tags.rename(name, None)

    def _former(self) -> dict[str, list[str]]:
        """The names each profile had before it was renamed (the account's
        name in the game, most likely: it was made with it)."""
        try:
            kept = json.loads((self.folder / FORMER_NAMES).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {k: v for k, v in kept.items() if isinstance(v, list)} if isinstance(kept, dict) else {}

    def _renamed(self, old: str, new: str | None) -> None:
        """Profile ``old`` is now ``new`` (None: deleted): what it was called is kept."""
        kept = self._former()
        names = kept.pop(old, [])
        if new is not None and not FALLBACK_NAME.fullmatch(old):
            names = [n for n in names if n != old] + [old]
        if new is not None and names:
            kept[new] = names
        if kept == self._former():
            return
        try:
            (self.folder / FORMER_NAMES).write_text(json.dumps(kept, indent=1, ensure_ascii=False), encoding="utf-8")
        except OSError as exc:  # (renamed all the same: it's known by its picture)
            log.info("Couldn't keep the profile's earlier name: %s", exc)


FORMER_NAMES = "former_names.json"
SUPERCELL_IDS = "supercell_ids.json"
PLAYER_TAGS = "player_tags.json"
ASK = "?"  # for_account, for_card: only the player tag can tell (no profile can be called this)
_LOOK_ALIKE = str.maketrans({"0": "o", "1": "i", "l": "i", "|": "i"})


def supercell_key(key: str) -> str:
    """A Supercell ID name's key with the letters OCR mixes up made one (0
    and O; 1, l and I): "001KitBox" reads "OOIKitBox" one look and "001KitBox"
    the next. Matched exactly after that: names a digit apart stay apart."""
    return key.lower().translate(_LOOK_ALIKE)
_ids_lock = threading.Lock()  # (every farm's bot runs in this program, sharing the file)


class SupercellIds:
    """Which profile each Supercell ID loads: the first line of its card in
    the game's Switch ID list (plain letters), learned when the bot switches
    to that card and sees which account came. The card's account name under
    it may be emoji, which OCR reads badly, so this is what tells the cards
    apart from one run to the next. Kept in the profiles folder, not shown."""

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def load(self) -> dict[str, str]:
        try:
            links = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {str(k): str(v) for k, v in links.items()} if isinstance(links, dict) else {}

    def get(self, key: str) -> str | None:
        if not key:
            return None
        key = supercell_key(key)
        return next((v for k, v in self.load().items() if supercell_key(k) == key), None)

    def key_of(self, profile: str) -> str:
        """The Supercell ID that loads ``profile`` ("": none known)."""
        return next((supercell_key(k) for k, v in self.load().items() if v == profile), "")

    def apart(self, profile: str, key: str, beside: tuple[str, ...] = ()) -> bool:
        """``profile`` is loaded by another Supercell ID than ``key``: one
        that can't be ``key`` read a little differently, or one shown on a
        card of its own ``beside`` it."""
        known, key = self.key_of(profile), supercell_key(key)
        if not known or not key or known == key:
            return False
        return known in map(supercell_key, beside) or not identity.keys_alike(known, key)

    def link(self, key: str, profile: str) -> None:
        """The card ``key`` loads ``profile`` (and no other Supercell ID does)."""
        if not key or not profile:
            return
        key = supercell_key(key)
        with _ids_lock:
            links = self.load()
            if links.get(key) == profile and list(links.values()).count(profile) == 1:
                return
            # (one key a Supercell ID: an older one, kept before look-alikes were made one, goes)
            links = {k: v for k, v in links.items() if v != profile and supercell_key(k) != key}
            links[key] = profile
            self._save(links)

    def rename(self, old: str, new: str | None) -> None:
        """Profile ``old`` is now ``new`` (None: deleted)."""
        with _ids_lock:
            links = self.load()
            if old not in links.values():
                return
            self._save({k: new if v == old else v for k, v in links.items() if v != old or new})

    def _save(self, links: dict[str, str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(f".{os.getpid()}.tmp")  # (another COCFARM may be writing its own)
        temp.write_text(json.dumps(links, indent=1, ensure_ascii=False, sort_keys=True), encoding="utf-8")
        os.replace(temp, self.path)


class PlayerTags:
    """Which account each profile is for, by its player tag: the one name an
    account has that never changes, is no other's and has no emoji. Exact
    from the game's village export ("#2PP"), else as read in its Settings
    ("~...", :func:`identity.same_tag`). What decides before a profile is
    made. Kept in the profiles folder, not shown."""

    def __init__(self, profiles: Profiles):
        self.profiles = profiles
        self.path = profiles.folder / PLAYER_TAGS

    def load(self) -> dict[str, str]:
        """Tag -> profile, as kept."""
        try:
            kept = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {str(k): str(v) for k, v in kept.items()} if isinstance(kept, dict) else {}

    def missing(self) -> bool:
        """A profile's tag isn't known: it may be the account playing's."""
        return not all(self.of(n) for n in self.profiles.names())

    def any(self) -> bool:
        """A profile's account is known by its tag."""
        return bool(self.load()) or any(self._exported(n) for n in self.profiles.names())

    def kept(self, profile: str) -> str:
        """The profile's tag, read while it was played ("": not yet)."""
        return next((tag for tag, name in self.load().items() if name == profile), "")

    def of(self, profile: str) -> str:
        """The profile's tag: the one kept, else the one in its village data."""
        return self.kept(profile) or self._exported(profile)

    def _exported(self, profile: str) -> str:
        from farmbot import townhall

        read = townhall.load_export(self.profiles.village_path(profile))
        return identity.player_tag(read[0].get("tag")) if read and isinstance(read[0], dict) else ""

    def get(self, tag: str, active: str = "", mask: np.ndarray | None = None) -> str | None:
        """The profile of the account ``tag``: the one it's kept for, else one
        whose village data has it (copies made before tags were kept: those
        whose name looks like ``mask``, the one showing, first; of them the
        one in use, ``active``, else the one used last)."""
        if not tag:
            return None
        kept = self.load()
        name = self.holder(tag)
        if name and self.profiles.path(name).is_file():
            return name
        found = [n for n in self.profiles.names()
                 if n not in kept.values() and identity.same_tag(self._exported(n), tag)]
        if mask is not None:  # (data saved while another account was taken for this profile's has that one's tag)
            found = [n for n in found if self.profiles.look(mask, n)[0] in ("same", "unsure")] or found
        return active if active in found else max(found, key=self.profiles.used_at) if found else None

    def holder(self, tag: str) -> str | None:
        """The profile ``tag`` is kept for, if any."""
        near = {known: name for known, name in self.load().items() if identity.same_tag(known, tag)}
        if tag in near:
            return near[tag]
        return next((name for known, name in near.items() if identity.reads_as(known, tag)), next(iter(near.values()), None))

    def apart(self, tag: str) -> set[str]:
        """The profiles known to be another account's than ``tag``."""
        known = {n: self.of(n) for n in self.profiles.names()} if tag else {}
        return {n for n, t in known.items() if t and not identity.same_tag(t, tag)}

    def link(self, tag: str, profile: str) -> None:
        """Profile ``profile`` is for the account ``tag`` (one each)."""
        if not tag or not profile:
            return
        exact = self.of(profile)
        if tag.startswith(identity.READ) and identity.same_tag(exact, tag):
            tag = exact  # (known better already)
        with _ids_lock:
            kept = self.load()
            if kept.get(tag) == profile and list(kept.values()).count(profile) == 1:
                return
            self._save({**{t: n for t, n in kept.items() if n != profile and not identity.same_tag(t, tag)}, tag: profile})

    def rename(self, old: str, new: str | None) -> None:
        """Profile ``old`` is now ``new`` (None: deleted)."""
        with _ids_lock:
            kept = self.load()
            if old in kept.values():
                self._save({t: new if n == old else n for t, n in kept.items() if n != old or new})

    def _save(self, kept: dict[str, str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(f".{os.getpid()}.tmp")
        temp.write_text(json.dumps(kept, indent=1, ensure_ascii=False, sort_keys=True), encoding="utf-8")
        os.replace(temp, self.path)


def share(source: Config, target: Config) -> None:
    """Copy the PC's own settings (not the account's) from ``source``."""
    for section in SHARED_SECTIONS:
        setattr(target, section, getattr(source, section))
    for key in SHARED_BOT:
        setattr(target.bot, key, getattr(source.bot, key))


def take(source: Config, target: Config) -> None:
    """Put the account's settings of ``source`` into ``target`` in place
    (the bot and the window hold on to ``target``)."""
    kept = {key: getattr(target.bot, key) for key in SHARED_BOT}
    for f in fields(Config):
        if f.name not in SHARED_SECTIONS:
            setattr(target, f.name, copy.deepcopy(getattr(source, f.name)))
    for key, value in kept.items():
        setattr(target.bot, key, value)


def for_account(profiles: Profiles, config: Config, mask: np.ndarray | None,
                namer: Callable[[np.ndarray], str] = read_name, create: bool = True, tag: str = "",
                ask: bool = False) -> tuple[str | None, bool]:
    """The profile for the account whose name is ``mask``: a known one (by
    its picture, else by the name read, where the picture allows it: see
    :func:`_judge`), or a new one named after the account, made from the
    starred profile's settings (``profiles.default``), else from ``config``.
    The first profile keeps its storage sizes (the settings were this
    account's); later ones read their own. (None, False) when it can't be
    told, or (``create`` off) no profile's picture is this name.

    ``tag``: the player tag of the account playing, if it was read. It
    decides: the profile it's kept for, whatever the name looks like, and
    never one kept for another tag. ``ask``: it can be read, so (ASK, False)
    rather than make a profile, or give up, on what the name looks like: an
    emoji in it reads as another letter each time. A profile whose tag isn't
    kept yet asks too (once: it may be a copy made before tags were kept).
    Returns (name, made)."""
    return _tagged(profiles, tag, ask, _for_account(profiles, config, mask, namer, create, tag, ask))


def _tagged(profiles: Profiles, tag: str, ask: bool, told: tuple[str | None, bool]) -> tuple[str | None, bool]:
    """``told``, its profile kept as the one for ``tag``; ASK if its tag isn't known yet and can be read."""
    if ask and told[0] and told[0] != ASK and not profiles.player_tags.kept(told[0]):
        return ASK, False
    if tag and told[0]:
        profiles.player_tags.link(tag, told[0])
    return told


def _by_tag(profiles: Profiles, mask: np.ndarray | None, tag: str, active: str) -> str | None:
    """The profile of the account ``tag`` (its name as it shows now is
    learnt, so it's known at a glance next time), or None."""
    name = profiles.player_tags.get(tag, active, mask)
    if name is not None:
        if mask is not None:
            profiles.learn(name, mask)
        log.info('Account told by its player tag: profile "%s"', name)
    return name


def _two_accounts(profiles: Profiles, names: list[str]) -> bool:
    """The profiles ``names`` are known to be for more than one account."""
    return len(names) > 1 and any(
        not identity.same_tag(a, b) for a, b in itertools.combinations(filter(None, map(profiles.player_tags.of, names)), 2))


def _for_account(profiles: Profiles, config: Config, mask: np.ndarray | None, namer: Callable[[np.ndarray], str],
                 create: bool, tag: str, ask: bool) -> tuple[str | None, bool]:
    active = config.profiles.active
    name = _by_tag(profiles, mask, tag, active)
    if name is not None:
        return name, False
    if mask is None:  # (no name in view: only its tag could tell)
        return (new_profile(profiles, config, "", None), True) if tag and create else (None, False)
    apart = profiles.player_tags.apart(tag)
    same = [n for n in profiles.names() if n not in apart and profiles.look(mask, n)[0] == "same"]
    if same:
        if ask and _two_accounts(profiles, same):
            return ASK, False
        name = _pick(profiles, same, active)
        if name is None and create:
            if ask:
                return ASK, False
            _say(profiles, mask, "", "not told: accounts with one name, and no Supercell ID to go by")
        return name, False
    if not create:
        return None, False
    text = _safe(namer(mask))
    sure, maybe = _judge(profiles, mask, text, apart)
    name = _pick(profiles, sure, active) if sure else active if active in maybe else None
    if name is None and tag and len(maybe) == 1:
        name = maybe[0]  # (every account whose tag is known is ruled out)
    if name is not None:
        if not profiles.pictures(name):
            profiles.set_picture(name, mask)
        _say(profiles, mask, text, f'taken as "{name}"')
        return name, False
    if ask:
        return ASK, False
    if (sure or maybe) and not tag:
        _say(profiles, mask, text, "not told: no profile used, none made")
        return None, False
    _say(profiles, mask, text, "no profile's: a new one")
    return new_profile(profiles, config, text, mask), True


def for_card(profiles: Profiles, config: Config, mask: np.ndarray | None, linked: str | None, card_name: str,
             namer: Callable[[np.ndarray], str] = read_name, key: str = "",
             beside: tuple[str, ...] = (), tag: str = "", ask: bool = False) -> tuple[str | None, bool]:
    """The profile for the account just switched to with a Switch ID card:
    ``linked``, the profile the card's Supercell ID loaded before, unless the
    name in the village plainly is another one's; else the one whose picture
    is ``mask``; else the one named as the card (``card_name``, its
    village's name); never one that another Supercell ID than the card's
    (``key``; ``beside``: the other cards' on that screen) loads. Else a new
    profile named after the card. With no name in the village to read
    (``mask`` None: emoji), it's told by the card alone. (None, False) when
    it can't be told. ``tag``, ``ask``: as :func:`for_account`. Returns
    (name, made)."""
    return _tagged(profiles, tag, ask, _for_card(profiles, config, mask, linked, card_name, namer, key, beside, tag, ask))


def _for_card(profiles: Profiles, config: Config, mask: np.ndarray | None, linked: str | None, card_name: str,
              namer: Callable[[np.ndarray], str], key: str, beside: tuple[str, ...], tag: str,
              ask: bool) -> tuple[str | None, bool]:
    name = _by_tag(profiles, mask, tag, config.profiles.active)
    if name is not None:
        return name, False
    others = profiles.player_tags.apart(tag)
    wanted, ids = _safe(card_name), profiles.supercell_ids
    names = profiles.names()
    same = [n for n in names if n not in others and profiles.look(mask, n)[0] == "same"] if mask is not None else []
    if linked and linked not in others and profiles.path(linked).is_file():
        if ask and mask is not None and linked not in same:
            return ASK, False  # (its card may have been linked to the wrong profile)
        other = [n for n in same if n != linked and not _related(profiles, n, linked, wanted)]
        if linked in same or not other:
            if mask is not None and linked not in same:
                _learn(profiles, linked, mask, namer, wanted)
            return linked, False
        return _pick(profiles, other), False
    keys = {n: ids.key_of(n) for n in names}
    apart = others | {n for n in names if key and ids.apart(n, key, beside)}
    if same:
        free = [n for n in same if n not in apart]
        if free:
            if ask and _two_accounts(profiles, free):
                return ASK, False
            return _pick(profiles, free), False
        if ask:
            return ASK, False
        if not tag and not any(profiles.reads(n, wanted) for n in same):
            return _pick(profiles, same), False  # (the card's name isn't the one that shows: the game didn't switch)
        # Another account with the very same name: its Supercell ID says so.
        _say(profiles, mask, wanted, "another Supercell ID's account of that name: a new profile")
        return new_profile(profiles, config, wanted, mask), True
    near = [n for n in names if key and keys[n] and n not in apart]  # its Supercell ID, read a little differently
    if len(near) == 1 and (profiles.reads(near[0], wanted) or (
            abs(len(keys[near[0]]) - len(supercell_key(key))) <= 1 if mask is None
            else profiles.look(mask, near[0])[0] not in ("other", "letter"))):
        name = near[0]
    else:
        # (Two accounts named alike, emoji aside: each its own profile.)
        skip = apart if key else others | {n for n in names if keys[n]}
        text = wanted or (_safe(namer(mask)) if mask is not None else "")
        sure, maybe = _judge(profiles, mask, text, skip, carded=True)
        name = _pick(profiles, sure) if sure else maybe[0] if tag and len(maybe) == 1 else None
        if name is None and ask:
            return ASK, False
        if name is None and (sure or maybe) and not tag:
            _say(profiles, mask, text, "not told: no profile used, none made")
            return None, False
        if name is None:
            _say(profiles, mask, text, "no profile's: a new one")
            return new_profile(profiles, config, text, mask), True
    if mask is not None:
        _learn(profiles, name, mask, namer, wanted)
    return name, False


def _learn(profiles: Profiles, name: str, mask: np.ndarray, namer: Callable[[np.ndarray], str], wanted: str) -> None:
    """Profile ``name``'s account, told by its card, shows its name another
    way this time: kept (:meth:`Profiles.learn`) if it reads as its name or
    its card's (else it may be the last village, still showing)."""
    if profiles.pictures(name):
        if profiles.look(mask, name)[0] == "same":
            return
        text = _safe(namer(mask))
        if not (profiles.reads(name, text) or identity.names_alike(wanted, text)):
            return
    profiles.learn(name, mask)


def _judge(profiles: Profiles, mask: np.ndarray | None, text: str, skip: set[str] | frozenset = frozenset(),
           carded: bool = False) -> tuple[list[str], list[str]]:
    """With no picture plainly this name: the profiles it is all the same,
    and those it may be. The name read (``text``) and how the pictures
    compare (:meth:`Profiles.look`) are weighed together: a name read the
    same and drawn thinner, thicker or with something beside it is the same
    account; a letter plainly another is another account's. ``carded``: read
    on a card, black on white (better than in the village), so it counts for
    more. ``skip``: profiles known to be another account's."""
    sure: list[str] = []
    maybe: list[str] = []
    letters = sum(ch.isalnum() for ch in text)
    for name in profiles.names():
        if name in skip:
            continue
        look, score = profiles.look(mask, name) if mask is not None else ("none", 0.0)
        words = profiles.reads(name, text)
        if words == identity.SAME:
            if look == "other" and not carded:
                if letters >= 4:
                    maybe.append(name)
            elif look == "shape" and letters < 3 and score < SHAPE_SHORT:
                maybe.append(name)  # (a stray mark or two: unusual letters all read so)
            else:
                sure.append(name)
        elif words:
            if look == "unsure" or carded and look in ("none", "part", "shape"):
                sure.append(name)
            elif carded and words == identity.MARKS and look == "other" and not any(ch.isdigit() for ch in text):
                sure.append(name)  # (a name with emoji, drawn as noise in the village)
            elif look in ("none", "part", "shape"):
                maybe.append(name)
        elif identity.names_alike(text, identity.without_number(name)) == identity.SAME and look in ("unsure", "shape"):
            sure.append(name)  # ("Ava 2", made for a second Ava: "Ava" itself is gone)
        elif look == "unsure" or not text and look == "part":
            maybe.append(name)
    return sure, maybe


def _pick(profiles: Profiles, names: list[str], active: str = "") -> str | None:
    """Of the profiles ``names`` that all are this name: the one in use
    (``active``), else the one used last (copies made for one account by
    mistake); None if they're two accounts' by their Supercell IDs."""
    if len(names) == 1 or active in names:
        return active if active in names else names[0]
    ids = profiles.supercell_ids
    keys = [k for k in map(ids.key_of, names) if k]
    if any(not identity.keys_alike(a, b) for i, a in enumerate(keys) for b in keys[i + 1:]):
        return None
    return max(names, key=profiles.used_at)


def _related(profiles: Profiles, name: str, linked: str, wanted: str) -> bool:
    """Profile ``name`` is called as ``linked`` or as its card (``wanted``):
    a copy made for the same account, or another account of the same name.
    Either way its picture says nothing against the card."""
    return bool(profiles.reads(name, wanted)) or name in profiles.copies(linked)


def _say(profiles: Profiles, mask: np.ndarray | None, text: str, outcome: str) -> None:
    """One line on how a name was told: what was read, and the profiles it
    was nearest to (names in double quotes: logshare.py takes them out)."""
    near = []
    for name in profiles.names():
        look, score = profiles.look(mask, name) if mask is not None else ("none", 0.0)
        words = profiles.reads(name, text)
        if words or look not in ("other", "none") or score >= NEAR:
            read = ("", ", reads alike", ", reads alike but for marks", ", reads the same")[words]
            near.append((words, score, f'"{name}" (picture {look} {score:.2f}{read})'))
    near.sort(key=lambda n: n[:2], reverse=True)
    size = f"{mask.shape[1]} x {mask.shape[0]}" if mask is not None else "none"
    log.info('Account name read as "%s" (picture %s): %s; nearest: %s', text.replace('"', ""), size, outcome,
             ", ".join(line for _, _, line in near[:4]) or "none")


def new_profile(profiles: Profiles, config: Config, name: str, mask: np.ndarray | None) -> str:
    """A new profile named ``name`` (numbered if taken, "Account N" if
    empty) with ``mask`` as its picture: see :func:`for_account`."""
    return profiles.create(profiles.new_name(name), fresh_settings(profiles, config), mask)


def fresh_settings(profiles: Profiles, config: Config) -> Config:
    """A new account's settings: the starred profile's (``profiles.default``),
    else ``config``'s. The first profile keeps its storage sizes (the
    settings were this account's); later ones read their own."""
    starred = config.profiles.default
    if starred and profiles.path(starred).is_file():
        fresh = profiles.load(starred, config)
    else:
        fresh = copy.deepcopy(config)
    fresh.profiles = copy.deepcopy(config.profiles)
    fresh.profiles.active = ""
    if not profiles.names():
        return fresh
    fresh.storage.gold = fresh.storage.elixir = fresh.storage.dark = 0
    fresh.storage.builder_gold = fresh.storage.builder_elixir = 0
    fresh.storage.read_on = fresh.storage.builder_read_on = ""
    fresh.storage.read = fresh.storage.builder_read = True
    return fresh


FALLBACK_NAME = re.compile(r"Account \d+")  # a profile named while the account's name couldn't be read


def read_later(profiles: Profiles, name: str, mask: np.ndarray,
               namer: Callable[[np.ndarray], str] = read_name) -> str | None:
    """Profile ``name`` is still "Account 1" (or 2...): the account's name
    couldn't be read when it was made. Read it again now; the name read,
    if it's one no other profile has, else None."""
    if not FALLBACK_NAME.fullmatch(name):
        return None
    read = _safe(namer(mask))
    if not read or FALLBACK_NAME.fullmatch(read):
        return None
    if read.lower() in {n.lower() for n in profiles.names() if n != name}:
        log.info("Player name read as %s, but another profile has that name: keeping %s", read, name)
        return None
    return read


def load_active(path: str | Path) -> Config:
    """The settings in use: the main file's, or its active profile's."""
    config = load_config(path)
    name = config.profiles.active
    profiles = Profiles.beside(path)
    if name and profiles.path(name).is_file():
        return profiles.load(name, config)
    config.profiles.active = ""
    return config


def save_active(config: Config, path: str | Path) -> None:
    """Save ``config``: the PC's settings to the main file, and the rest to
    the active profile (or, with none, all of it to the main file). The
    account's mode in use keeps its new settings (``farmbot/playmodes.py``)."""
    from farmbot import playmodes

    name = config.profiles.active
    if not name:
        save_config(config, path)
    else:
        Profiles.beside(path).save(name, config)
        main = load_config(path)
        share(config, main)
        save_config(main, path)
    try:
        playmodes.capture(config, playmodes.path_for(path, name, config))
    except OSError as exc:  # (the settings are saved: only the mode is behind)
        log.warning("The mode in use couldn't keep the new settings: %s", exc)
