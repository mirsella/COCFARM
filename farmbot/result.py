"""A battle's stars and Total damage, off its result screen.

The three stars sit over the "Victory"/"Defeat" ribbon: an earned one is
bright silver, one not earned a dark see-through shape. The middle star
carries "Total damage:" and the percentage in green. Both count up as the
screen opens, so a reading is taken once two in a row agree.

Where they sit can move: a war's "New Best" banner pushes them down, and an
update can too. So when the usual spots don't read, ``anchor`` finds the
"Total damage:" label over the percentage and reads relative to it.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

import cv2
import numpy as np

from farmbot import redact, text
from farmbot.geometry import STANDARD_WIDTH, Rect

# On a screen STANDARD_WIDTH (860) wide: a spot on each star's body (left,
# the middle one's top point clear of its text, right).
STARS = ((325, 140), (430, 64), (535, 140))
STAR_HALF = 5
EARNED, UNEARNED = 200, 120  # a star's brightness: earned above, not earned below; between: no stars shown
DAMAGE = (390, 110, 475, 140)  # x0, y0, x1, y1 of the green "88%"
# The result screen grows from the screen's middle by the smaller of the
# width over 860 and the height over this: on a screen as narrow as the PC's
# (860 x 672) its width sets the size; on a phone's wide one, its height.
# Measured: the stars are 1.26x on a phone's 2340 x 1080 screen (1690 x 780 once
# scaled to the pictures), as big as the width alone would make them at 860.
LAYOUT_HEIGHT = 619
# A clan war's result screen has its stars and damage this much lower ("New Best"
# over them, the war's rewards either side): measured on the PC's and a phone's.
WAR_DROP = 36
STANDARD_HEIGHT = 672


def _layout(screen: np.ndarray) -> tuple[float, float, float]:
    """How the 860 x 672 result layout sits on ``screen``: its size and middle."""
    height, width = screen.shape[:2]
    return min(width / STANDARD_WIDTH, height / LAYOUT_HEIGHT), width / 2, height / 2


def _at(screen: np.ndarray, x: float, y: float) -> tuple[int, int]:
    """A point of the 860 x 672 result layout, on ``screen``."""
    size, mid_x, mid_y = _layout(screen)
    return round(mid_x + (x - STANDARD_WIDTH / 2) * size), round(mid_y + (y - STANDARD_HEIGHT / 2) * size)
GREEN = ((35, 80, 120), (85, 255, 255))
LABEL = (432, 104)  # the centre of "Total damage:" (over the percentage), where the spots above are
LABEL_WORD = "damage"  # the word looked for: the OCR reads "Total" as "Toba'" or "Yoeal", "damage" as "danage"
LABEL_ALIKE = 0.8
MOVED = 3  # px (at 860 wide) the label must be off its usual place to count as moved
Shift = tuple[int, int]  # (x, y) px at STANDARD_WIDTH the stars and damage are from their usual spots


@dataclass(frozen=True)
class Result:
    stars: int
    damage: int | None  # % (None: not read)


def stars(screen: np.ndarray, shift: Shift = (0, 0)) -> int | None:
    """Stars earned, or None if the three stars aren't plainly there."""
    s = _layout(screen)[0]
    value = cv2.cvtColor(screen, cv2.COLOR_BGR2HSV)[..., 2]
    count = 0
    for x, y in STARS:
        (x, y), h = _at(screen, x + shift[0], y + shift[1]), max(2, round(STAR_HALF * s))
        if not (h <= x <= value.shape[1] - h and h <= y <= value.shape[0] - h):
            return None  # (moved off the screen)
        level = float(value[y - h:y + h, x - h:x + h].mean())
        if level >= EARNED:
            count += 1
        elif level > UNEARNED:
            return None
    return count


def split(mask: np.ndarray) -> list[np.ndarray]:
    """``mask`` as one digit, or as two where it is wider than tall: two
    digits touching ("71"), cut at the thinnest column of its middle half."""
    height, width = mask.shape
    if width <= height:
        return [mask]
    columns = (mask > 0).sum(axis=0)
    cut = width // 4 + int(np.argmin(columns[width // 4:width - width // 4]))
    halves = []
    for half in (mask[:, :cut], mask[:, cut:]):
        filled = np.flatnonzero((half > 0).any(axis=0))
        if filled.size:
            halves.append(half[:, filled[0]:filled[-1] + 1])
    return halves


def damage(screen: np.ndarray, font: text.Font, shift: Shift = (0, 0)) -> int | None:
    """The Total damage %, or None if it can't be read."""
    (x0, y0), (x1, y1) = (_at(screen, DAMAGE[i] + shift[0], DAMAGE[i + 1] + shift[1]) for i in (0, 2))
    if x0 < 0 or y0 < 0 or x1 > screen.shape[1] or y1 > screen.shape[0]:
        return None
    hsv = cv2.cvtColor(screen[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)
    green = cv2.inRange(hsv, *GREEN)
    white = np.zeros((y1 - y0, x1 - x0, 3), np.uint8)
    white[green > 0] = 255  # the font knows white digits
    found = sorted(text.pieces(white, Rect(0, 0, x1 - x0, y1 - y0)), key=lambda p: p[0])
    if len(found) < 2:
        return None
    digits = ""
    masks = [half for _, mask in found[:-1] for half in split(mask)]  # the last is the % sign (it passes for an 8)
    for mask in masks:
        char, score = font.classify(mask)
        if not char.isdigit() or score < 0.4:
            return None
        digits += char
    return int(digits) if digits and int(digits) <= 100 else None


def read(screen: np.ndarray, font: text.Font | None, shift: Shift = (0, 0)) -> Result | None:
    """The stars and damage on a result ``screen``, or None (no stars there)."""
    earned = stars(screen, shift)
    if earned is None:
        return None
    return Result(earned, damage(screen, font, shift) if font is not None else None)


def _is_label(line: str) -> bool:
    words = re.sub(r"[^a-z ]", " ", line.lower()).split()
    return any(difflib.SequenceMatcher(None, word, LABEL_WORD).ratio() >= LABEL_ALIKE for word in words)


def anchor(screen: np.ndarray) -> Shift | None:
    """How far the stars and damage are from their usual spots, from where
    Windows' OCR finds "Total damage:" in the top middle of the screen; None
    if it doesn't find it (no OCR, or not a result screen). Its white letters
    sit on a silver or see-through star: read as dark on white first (best),
    then as they are, bigger."""
    size, mid_x, mid_y = _layout(screen)
    h, w = screen.shape[:2]
    left = w // 4
    top = screen[:h // 2, left:w - w // 4]
    for image, zoom in ((redact.light_text(top), 2), (top, 3)):
        for rect, line in redact.read_text(image, zoom) or []:
            if _is_label(line):
                x, y = left + rect.x + rect.w / 2, rect.y + rect.h / 2
                return (round((x - mid_x) / size + STANDARD_WIDTH / 2) - LABEL[0],
                        round((y - mid_y) / size + STANDARD_HEIGHT / 2) - LABEL[1])
    return None


def moved(shift: Shift | None) -> bool:
    """``shift`` (from ``anchor``) is a real move, not the OCR's own wobble."""
    return shift is not None and max(abs(shift[0]), abs(shift[1])) > MOVED


# During a battle, bottom right over the troop bar: "Overall Damage" and,
# under it, the stars so far and the damage ("25%"): white digits with a dark
# outline, right-aligned. On a screen STANDARD_WIDTH (860) wide, 672 high:
# the box this looks in, from the right and from the bottom (a taller screen
# keeps the bar and the box at its bottom).
OVERALL_BOX = (110, 146, 108, 34)  # x from the right, y from the bottom, width, height (under the label)
OVERALL_HEIGHT = (11, 24)  # px a digit is tall (at 860 wide): shorter or taller is something else
OVERALL_SURE = 0.6  # each digit's least match
# The words "Overall Damage" over it: small white letters, many in a row (the
# scouting screen's Next button has its cost there instead, "50", which read
# as 5%). x from the right, y from the bottom, width, height; letters at least.
OVERALL_LABEL = (110, 166, 108, 22)
OVERALL_LETTERS = 7


def overall_damage(screen: np.ndarray, font: text.Font, ui_scale: float = 0.0, inset: int = 0,
                   most: int = 100) -> int | None:
    """The Overall Damage % during a battle, or None if it can't be read
    (``most``: the highest it goes, 200 on the Builder Base: both bases).
    The number is the last run of digits left of the "%" sign, the right
    end of the box. ``ui_scale``: the game's measured one (Game.ui_scale).
    The game's buttons go with the screen's height times it, not with its
    width: a wide phone's screen is far wider than a PC's for the same buttons.
    ``inset``: a camera hole's HUD inset (see farmbot.hud), the box that much further left."""
    s, w, h = _hud_corner(screen, ui_scale, inset)
    dx, dy, bw, bh = OVERALL_BOX
    if most == 200 and ui_scale:
        # On the Builder phone HUD the top strokes of 6 and 8 sit just
        # above the standard crop. Preserve the bottom edge and star scale.
        dy, bh = dy + 5, bh + 5
    region = Rect(w - round(dx * s), h - round(dy * s), round(bw * s), round(bh * s))
    if not _overall_label(screen, ui_scale, inset):
        return None  # no "Overall Damage" over it: not a battle's damage
    low, high = OVERALL_HEIGHT[0] * s, OVERALL_HEIGHT[1] * s
    found = [(x, m) for x, m in text.pieces(screen, region) if low <= m.shape[0] <= high and m.shape[1] >= 3 * s]
    if len(found) < 2:
        return None
    found.sort(key=lambda p: p[0])
    masks = [half for _, mask in found[:-1] for half in split(mask)]  # the last is the % sign
    digits = ""
    for mask in masks[-3:]:
        char, score = font.classify(mask)
        if not char.isdigit() or score < OVERALL_SURE:
            return None
        digits += char
    value = int(digits) if digits else None
    return value if value is not None and value <= most else None


def _hud_corner(screen: np.ndarray, ui_scale: float, inset: int) -> tuple[float, int, int]:
    """What's placed from the bottom right corner in a battle: its size, and
    the corner's x (moved in by the HUD's ``inset``) and y."""
    h, w = screen.shape[:2]
    return h * ui_scale / STANDARD_HEIGHT if ui_scale else w / STANDARD_WIDTH, w - inset, h


def _overall_label(screen: np.ndarray, ui_scale: float = 0.0, inset: int = 0) -> bool:
    """The words "Overall Damage" show bottom right: a battle is on."""
    s, w, h = _hud_corner(screen, ui_scale, inset)
    lx, ly, lw, lh = OVERALL_LABEL
    label = Rect(w - round(lx * s), h - round(ly * s), round(lw * s), round(lh * s))
    return len(text.pieces(screen, label)) >= OVERALL_LETTERS


# The stars earned so far sit left of the damage, under the label, one
# five-pointed star each. Home: white, none shown before the first. Builder
# Base: three places, dark until earned; the first base's stars light bronze,
# and each of the second base's turns one of those silver (so all six show as
# three silver). x from the right, y from the bottom, width, height (at 860
# wide), from left of the label to short of the damage's digits ("124%").
BATTLE_STARS_BOX = (200, 152, 120, 30)
BATTLE_STAR_SIZE = (14, 28)  # px a star is wide and tall (at 860 wide; 20-22 seen)
BATTLE_STAR_LIT = 150  # brightness of an earned star (an unearned one, Builder Base's, is far darker)
BATTLE_STAR_ALIKE = 0.65  # least overlap with a drawn star (the icons: 0.77-0.83; scenery, digits lower)
BATTLE_STAR_INNER = 0.5  # a drawn star's inner points, from its centre (outer points 1)
BRONZE_HUE = (5, 30)  # a bronze star's hue (OpenCV's 0-180): orange
BRONZE_SATURATION = 120  # and at least this saturated (silver and white stars: under 90)


def _drawn_star(width: int, height: int) -> np.ndarray:
    """A filled five-pointed star, point up, filling ``width`` x ``height``."""
    angles = -np.pi / 2 + np.arange(10) * np.pi / 5
    reach = np.where(np.arange(10) % 2 == 0, 1.0, BATTLE_STAR_INNER)
    points = np.stack([reach * np.cos(angles), reach * np.sin(angles)], axis=1)
    points -= points.min(axis=0)
    points *= [(width - 1) / points[:, 0].max(), (height - 1) / points[:, 1].max()]
    star = np.zeros((height, width), np.uint8)
    cv2.fillPoly(star, [np.round(points).astype(np.int32)], 1)
    return star


def battle_stars(screen: np.ndarray, ui_scale: float = 0.0, inset: int = 0) -> list[str] | None:
    """The stars lit so far during a battle, left to right, each "bronze"
    or "silver" (Home's white ones are "silver"); None if no battle's
    "Overall Damage" shows. See :func:`stars_earned`; ``ui_scale`` and
    ``inset`` as for :func:`overall_damage`."""
    if not _overall_label(screen, ui_scale, inset):
        return None
    s, w, h = _hud_corner(screen, ui_scale, inset)
    dx, dy, bw, bh = BATTLE_STARS_BOX
    x0, y0 = max(w - round(dx * s), 0), max(h - round(dy * s), 0)
    patch = screen[y0:y0 + round(bh * s), x0:x0 + round(bw * s)]
    if not patch.size:
        return None
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    count, labels, stats, _ = cv2.connectedComponentsWithStats((hsv[..., 2] > BATTLE_STAR_LIT).astype(np.uint8))
    low, high = BATTLE_STAR_SIZE[0] * s, BATTLE_STAR_SIZE[1] * s
    found = []
    for i in range(1, count):
        x, y, sw, sh, _ = stats[i]
        if not (low <= sw <= high and low <= sh <= high):
            continue
        shape = labels[y:y + sh, x:x + sw] == i
        drawn = _drawn_star(sw, sh) > 0
        if (shape & drawn).sum() / max((shape | drawn).sum(), 1) < BATTLE_STAR_ALIKE:
            continue
        hue, saturation = np.median(hsv[y:y + sh, x:x + sw][shape][:, :2], axis=0)
        bronze = BRONZE_HUE[0] <= hue <= BRONZE_HUE[1] and saturation >= BRONZE_SATURATION
        found.append((x, "bronze" if bronze else "silver"))
    return [kind for _, kind in sorted(found)][:3]


def stars_earned(lit: list[str], builder: bool = False) -> int:
    """The stars ``lit`` (:func:`battle_stars`) as the battle's stars: one
    each at home; on the Builder Base a silver one is a bronze one (the first
    base's) and a second base's star on it (0-6)."""
    return len(lit) + (lit.count("silver") if builder else 0)
