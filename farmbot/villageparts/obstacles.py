"""Obstacles: found on the map, their panel's title and price read."""

from __future__ import annotations

from typing import TYPE_CHECKING

import cv2
import numpy as np

from farmbot import redact
from farmbot.game import Game, T, view_scale, view_shift
from farmbot.geometry import Rect
from farmbot.text import TextStyle

if TYPE_CHECKING:
    from farmbot.vision import Match

OBSTACLE_VIEW = (1177, 920)
# The whole zoomed-out village, down to its southern tip. The map pictures
# are cut out of the ground (see-through around the obstacle), so the
# scenery's grass doesn't count; its trees and rocks outside the village
# are left out by the village's own diamond.
OBSTACLE_MAP = Rect(100, 55, 977, 790)
# The game doesn't put the loaded village in quite the same place on every
# emulator (one had it some 60 px higher than another), so the diamond has
# that much room all round; the boat and the airship beyond it stay out.
OBSTACLE_VILLAGE = np.array([(588, 14), (1185, 468), (588, 922), (-9, 468)], np.int32)
OBSTACLE_HUD = (Rect(0, 395, 130, 230), Rect(1050, 395, 127, 130), Rect(0, 760, 160, 160),
                Rect(270, 820, 240, 100), Rect(800, 820, 377, 100))
HUD_MARGIN = 8  # an obstacle this near a button is left (its tap could land on the button)
OBSTACLE_TITLE = Rect(445, 646, 288, 46)
# Remove sits in the middle of the panel, or on its left when a Move
# button (with an obstacle-moving Magic Item) is beside it.
OBSTACLE_ACTION = Rect(460, 750, 175, 50)
OBSTACLE_CURRENCY = Rect(480, 703, 136, 66)
OBSTACLE_CONFIDENCE = .90
GEM_BOX_MAP_CONFIDENCE = .80  # The selected title and payment controls still use the stricter check.
# A Bush is a plain round blob: grass in sunny sceneries came to .88 of it
# (a real one .94 to 1; a Tree's crown, .90, is told apart by the Tree's picture).
# A Trunk in a hazy scenery (Max's teal one: tinted over) came to .84 to .86
# of its picture; the selected panel's title still decides it is a Trunk.
OBSTACLE_MAP_CONFIDENCE = {"gem_box": GEM_BOX_MAP_CONFIDENCE, "bush": .92, "trunk": .84}
# A hazy scenery (Max's teal one) drifts its fog over the village: the same
# small pine or Mushroom is tinted differently each time, .62 to 1 of its
# picture (none of the village's other spots came above .55). Its own
# pictures (named "haze") count from here; the selected panel's title still
# decides it is that obstacle before anything is paid.
OBSTACLE_HAZE_CONFIDENCE = .60
# The Gem Box's own (averaged over the fog's tints): .80 to .91 on it, .53
# at most anywhere else; one more candidate and no Gem Box is removed.
GEM_BOX_HAZE_CONFIDENCE = .70
SAME_SPOT = 12  # px: two pictures matching this near each other found the same obstacle
MAP_KINDS = ("gem_box", "stone", "tree", "bush", "trunk", "mushroom")
OBSTACLE_REMOVE = "obstacles/remove"
OBSTACLE_PRICES = {"Gem Box": (1_000,), "Stone": (500, 10_000, 20_000),
                   "Tree": (2_000, 7_500, 10_000), "Bush": (250,), "Trunk": (1_000,), "Mushroom": (100,)}
MUSHROOM_PRICE_STYLE = TextStyle(max_saturation=60, min_value=225)


def obstacle_pictures(game: Game, kind: str) -> bool:
    return all(game.has(key) for key in (f"obstacles/map/{kind}", f"obstacles/title/{kind}",
                                         OBSTACLE_REMOVE, "obstacles/gold", "obstacles/elixir"))


def _obstacle_view_offset(before: np.ndarray, after: np.ndarray) -> tuple[int, int] | None:
    if before.shape != after.shape:
        return None
    shift, scale = view_shift(before, after), view_scale(before, after)
    if shift is None or max(map(abs, shift)) > 6 or scale is None or not .99 <= scale <= 1.01:
        return None
    return shift


def _obstacle_title_line(image: np.ndarray, zoom: float) -> tuple[Rect, str] | None:
    lines = redact.read_text(image, zoom)
    if lines and len(lines) == 1:
        box, text = lines[0]
        return box, text.strip().casefold()
    return None


def _same_title_bounds(box: Rect, other: Rect) -> bool:
    return max(abs(other.x - box.x), abs(other.y - box.y),
               abs(other.x + other.w - box.x - box.w),
               abs(other.y + other.h - box.y - box.h)) <= 4


def _obstacle_bright_title(band: np.ndarray, light: np.ndarray, box: Rect, label: str) -> bool:
    """Read the whole ordinary obstacle title when the first mask confuses its letters."""
    # Inspect the middle of the title line for additional letters. The map
    # behind the title can show bright foliage above it or isolated specks.
    ink = (light[:, :, 0] == 0).astype(np.uint8)
    ink = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    line = ink[box.y + 4:box.y + box.h - 4]
    if not line.any():
        return False
    outside = line.copy()
    outside[:, max(0, box.x - 4):box.x + box.w + 4] = 0
    if outside.any():
        if label != "Tree":
            return False
        # On south-edge Trees, small foliage highlights can show beside the
        # title. Keep refusing anything tall enough to be part of a letter.
        _, _, components, _ = cv2.connectedComponentsWithStats(outside)
        if any(components[1:, cv2.CC_STAT_HEIGHT] > 5):
            return False

    hsv = cv2.cvtColor(band, cv2.COLOR_BGR2HSV)
    zoom = 2.5 if label == "Tree" else 1.5
    expected = label.casefold()
    for minimum_value in ((210, 200) if label == "Tree" else (210,)):
        bright = np.where((hsv[..., 2] > minimum_value) & (hsv[..., 1] < 120), 0, 255).astype(np.uint8)
        title = _obstacle_title_line(cv2.cvtColor(bright, cv2.COLOR_GRAY2BGR), zoom)
        if title is not None and title[1] == expected and _same_title_bounds(box, title[0]):
            return True
    return False


def _obstacle_payment(game: Game, title_key: str, label: str, currency: str) -> tuple[Match, int] | None:
    """Prove the full title, unique action, currency and amount in one frame."""
    if game.size != OBSTACLE_VIEW:
        return None
    titles = game.find_all(title_key, OBSTACLE_CONFIDENCE, OBSTACLE_TITLE)
    actions = game.find_all(OBSTACLE_REMOVE, OBSTACLE_CONFIDENCE, OBSTACLE_ACTION)
    if len(titles) != 1 or len(actions) != 1:
        return None
    action = actions[0]
    if min(action.w, action.h) < 10:
        return None
    icons = [(kind, icon) for kind in ("gold", "elixir")
             for icon in game.find_all(f"obstacles/{kind}", OBSTACLE_CONFIDENCE, OBSTACLE_CURRENCY)
             if abs(icon.x - action.x) <= 6 and 27 <= action.y - icon.y <= 43]
    if len(icons) != 1 or icons[0][0] != currency:
        return None
    r = OBSTACLE_TITLE
    band = game.screen[r.y:r.y + r.h, r.x:r.x + r.w]
    light = redact.light_text(band)
    if _title_alone(light, titles[0]):
        title = None  # the title picture is the whole line: no reading needed
    else:
        title = _obstacle_title_line(light, 2.0)
        if title is None:
            return None
    if title is not None and not _ocr_title_ok(band, light, title, label):
        return None
    return _obstacle_price(game, action, icons[0][1], label)


TITLE_SURE = .97  # a cut-out title this sure is the word itself


def _title_alone(light: np.ndarray, title: Match) -> bool:
    """Whether the selected obstacle's title is just the word its picture
    shows: the picture all but certain, centred, its letters filling it,
    and no other letter-sized pale mark beside it on the line (a seasonal
    name has another word there). Reading the letters can fail on a short
    word (Bush reads "busy", or nothing); labels and glowing buildings
    further off on the map don't count."""
    r = OBSTACLE_TITLE
    if title.score < TITLE_SURE or abs(title.x - (r.x + r.w / 2)) > 6:
        return False
    x0, x1 = title.x - title.w // 2 - r.x, title.x + (title.w + 1) // 2 - r.x
    y0, y1 = title.y - title.h // 2 - r.y, title.y + (title.h + 1) // 2 - r.y
    ink = (light[:, :, 0] == 0).astype(np.uint8)
    _, _, marks, _ = cv2.connectedComponentsWithStats(ink)
    inside, beside = [], []
    for left, top, width, height, _ in marks[1:]:
        if height < .5 * title.h or top < y0 - 4 or abs(top + height - y1) > 4:
            continue  # not a letter on the title's line (its letters share the baseline)
        if left >= x0 - 5 and left + width <= x1 + 5:
            inside.append((left, left + width))
        elif left + width > x0 - TITLE_WORD_GAP and left < x1 + TITLE_WORD_GAP:
            beside.append((left, left + width))
    if beside or not inside:
        return False
    return abs(min(a for a, _ in inside) - x0) <= 5 and abs(max(b for _, b in inside) - x1) <= 5


TITLE_WORD_GAP = 30  # px: another word of the same title starts this close


def _ocr_title_ok(band: np.ndarray, light: np.ndarray, title: tuple[Rect, str], label: str) -> bool:
    """The read title line is the whole, plain ``label``."""
    r = OBSTACLE_TITLE
    box, text = title
    if abs(box.x + box.w / 2 - r.w / 2) > 6:
        return False
    expected = label.casefold()
    if text != expected and not (
            label in ("Stone", "Tree", "Trunk") and _obstacle_bright_title(band, light, box, label)):
        if label not in ("Stone", "Tree"):
            return False
        # A short match can sit inside a longer seasonal title. The fallback
        # must cover the same band, with no pale glyphs outside the first OCR box.
        pale = light[:, :, 0] == 0
        line = pale[max(0, box.y - 4):box.y + box.h + 4, max(0, box.x - 4):box.x + box.w + 4]
        if not pale.any() or pale.sum() != line.sum():
            return False
        gray = cv2.cvtColor(band, cv2.COLOR_BGR2GRAY)
        # Gray OCR can read the same whole line, with a zero on an ordinary Stone.
        title = _obstacle_title_line(cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR), 2.0)
        gray_title = "st0ne" if label == "Stone" else expected
        if label == "Stone" and (title is None or title[1] != gray_title):
            raised = cv2.createCLAHE(clipLimit=6, tileGridSize=(16, 16)).apply(gray)
            title = _obstacle_title_line(cv2.cvtColor(raised, cv2.COLOR_GRAY2BGR), 2.5)
            gray_title = expected
        if title is None or title[1] != gray_title or not _same_title_bounds(box, title[0]):
            return False
    return True


def _obstacle_price(game: Game, action: Match, icon: Match, label: str) -> tuple[Match, int] | None:
    """The Remove button and its quoted price, if the price is one ``label`` costs."""
    price_line = Rect(icon.x - 49, icon.y - 43, 98, 26)
    if label == "Mushroom":
        # The price is white. Ignore colored panel detail beside the digits.
        price = game.read_number(price_line, T.LOOT_FONT, MUSHROOM_PRICE_STYLE)
    else:
        price = game.read_number(Rect(icon.x - 49, icon.y - 49, 98, 30), T.LOOT_FONT)
        if price is None and label == "Stone":
            # Keep the full width of the quote and exclude the nearby title pixels.
            price = game.read_number(price_line, T.LOOT_FONT)
    expected_prices = OBSTACLE_PRICES.get(label, ())
    return (action, price) if price is not None and price in expected_prices else None


def _in_village(match: Match, shift: tuple[int, int] = (0, 0)) -> bool:
    """On the village (not the scenery round it), and not under a button.
    ``shift``: how far the map has been dragged from the centred view (the
    buttons stay where they are)."""
    village = OBSTACLE_VILLAGE + np.array(shift, np.int32)
    if cv2.pointPolygonTest(village, (float(match.x), float(match.y)), False) < 0:
        return False
    # Its whole box, and a margin round it, clear of the buttons: a Mushroom
    # tucked against the Free! gems button (its middle just outside) had
    # the tap open the shop (a button's touch area is a little bigger).
    left, top = match.x - match.w // 2 - HUD_MARGIN, match.y - match.h // 2 - HUD_MARGIN
    right, bottom = match.x + (match.w + 1) // 2 + HUD_MARGIN, match.y + (match.h + 1) // 2 + HUD_MARGIN
    return not any(left < r.x + r.w and r.x < right and top < r.y + r.h and r.y < bottom for r in OBSTACLE_HUD)


def _hazy(match: Match) -> bool:
    """A map picture cut in a hazy scenery (its name says "haze")."""
    return "haze" in match.name.rsplit("/", 1)[-1]


def obstacles_on_map(game: Game, kind: str, shift: tuple[int, int] = (0, 0)) -> list[Match]:
    """``kind``'s obstacles on the zoomed-out Home village, best first. A
    spot another kind's picture matches better is that other kind (a
    Bush's round blob also fits inside a Tree's crown)."""
    found = []
    for m in sorted(game.find_all(f"obstacles/map/{kind}", _lowest(kind), OBSTACLE_MAP), key=lambda m: -m.score):
        # (Each picture's matches come on their own: two pictures on one
        # obstacle are one, the better kept.)
        if _in_village(m, shift) and _passes(kind, m) and not any(
                abs(m.x - f.x) <= SAME_SPOT and abs(m.y - f.y) <= SAME_SPOT for f in found):
            found.append(m)
    others = [other for other in MAP_KINDS if other != kind and game.has(f"obstacles/map/{other}")]
    kept = []
    for match in found:
        around = Rect(match.x - match.w // 2 - 12, match.y - match.h // 2 - 12, match.w + 24, match.h + 24)
        # Only another kind's picture that passes its own cutoff counts: a
        # Stone's .68 (the haze's rocks all came to .77 to .80 of one) had
        # thrown out a pine's .60.
        if not any(other_match.score > match.score and _passes(other, other_match)
                   for other in others
                   for other_match in game.find_all(f"obstacles/map/{other}", max(match.score, _lowest(other)), around)):
            kept.append(match)
    return kept


def _lowest(kind: str) -> float:
    return min(OBSTACLE_MAP_CONFIDENCE.get(kind, OBSTACLE_CONFIDENCE), OBSTACLE_HAZE_CONFIDENCE)


def _passes(kind: str, match: Match) -> bool:
    """Whether a map match is sure enough for ``kind`` (its haze pictures
    have a cutoff of their own)."""
    if _hazy(match):
        return match.score >= (GEM_BOX_HAZE_CONFIDENCE if kind == "gem_box" else OBSTACLE_HAZE_CONFIDENCE)
    return match.score >= OBSTACLE_MAP_CONFIDENCE.get(kind, OBSTACLE_CONFIDENCE)
