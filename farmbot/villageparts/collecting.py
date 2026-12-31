"""The collectors' bubbles, the loot cart, and where the Clan Castle is."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import cv2
import numpy as np

from farmbot import bubbles, redact
from farmbot.game import Game, T
from farmbot.villageparts.timings import CART_COLLECT_TIMEOUT, CART_SETTLE, CASTLE_LOOK_GAP, COLLECT_SETTLE

if TYPE_CHECKING:
    from farmbot.vision import TemplateLibrary

log = logging.getLogger("farmbot.tasks.village")  # (its lines keep the name they had in village.py)

COLLECTOR_PICTURES = {"gold": T.COLLECT_GOLD, "elixir": T.COLLECT_ELIXIR, "dark": T.COLLECT_DARK}
COLLECTOR_THRESHOLD = 0.8  # the bubbles sit over busy village art


# The village's own buttons (clan chat, the attack log, Battle, Build, the
# shop, the profile, the resource bars): boxes as shares of the screen, x0, y0, x1, y1.
SIDE_BUTTONS = ((0.0, 0.0, 0.12, 1.0), (0.88, 0.0, 1.0, 1.0), (0.0, 0.80, 1.0, 1.0),
                (0.0, 0.0, 0.25, 0.15), (0.74, 0.0, 1.0, 0.30))


def near_side_buttons(x: int, y: int, width: int, height: int) -> bool:
    """(x, y) is on or beside one of the village's own buttons: a bubble
    there is left for one nearer the middle (19 Nov: a Dark Elixir
    bubble beside the chat button opened the clan chat)."""
    fx, fy = x / width, y / height
    return any(x0 <= fx <= x1 and y0 <= fy <= y1 for x0, y0, x1, y1 in SIDE_BUTTONS)


def collect_resources(game: Game, kinds: tuple[str, ...] = ("gold", "elixir", "dark")) -> list[str]:
    """Empty full collectors (and the ice cube): one tap on a bubble
    collects every collector of that kind, so each kind in ``kinds`` with a
    bubble showing is tapped once. Bubbles are found by their pale frame
    and the loot's colour in it (farmbot/bubbles.py, the same for every
    player); a kind's picture, if taught, is the fallback. Returns the
    kinds collected."""
    collected = []
    for kind in kinds:
        screen = game.refresh()
        h, w = screen.shape[:2]
        seen = [b for b in bubbles.find(screen) if b.kind == kind and not near_side_buttons(b.x, b.y, w, h)]
        if seen:
            # The one nearest the middle (any one collects them all).
            best = min(seen, key=lambda b: abs(b.x - w / 2) + abs(b.y - h / 2))
            game.tap(best.x, best.y)
            game.wait(COLLECT_SETTLE)
            collected.append(kind)
            continue
        name = COLLECTOR_PICTURES.get(kind)
        if name is None or not game.has(name):
            continue
        found = [m for m in game.find_all(name, threshold=COLLECTOR_THRESHOLD)
                 if not near_side_buttons(m.x, m.y, w, h)]
        if not found:
            continue
        bubble = min(found, key=lambda m: abs(m.x - w / 2) + abs(m.y - h / 2))
        game.tap_match(bubble)
        game.wait(COLLECT_SETTLE)
        collected.append(kind)
    if collected:
        log.info("Collected %s", ", ".join(collected))
    return collected


CART_BELOW_LABEL = 1.9  # the cart sits this many label heights below its label
# A phone draws the label bigger than its picture, at a size that changes with the
# zoom: seen from 0.65 there, with nothing else on 115 screenshots above 0.58.
PHONE_CART_THRESHOLD = 0.62


def cart_threshold(ui_scale: float) -> float:
    """How alike the loot cart's label must be to its picture."""
    return PHONE_CART_THRESHOLD if ui_scale > PHONE_UI_SCALE else COLLECTOR_THRESHOLD


def collect_loot_cart(game: Game) -> bool:
    """Empty the loot cart (what defences won back) if its "Collect" label
    shows: tap the cart, then the Collect button under it. What doesn't
    fit in full storages stays in the cart. True if it was collected."""
    if not (game.has(T.LOOT_CART) and game.has(T.LOOT_CART_COLLECT)):
        return False
    game.refresh()
    label = game.find(T.LOOT_CART, threshold=cart_threshold(game.ui_scale))
    if label is None:
        return False
    game.tap(label.x, label.y + round(CART_BELOW_LABEL * label.h))
    if not game.click_when_visible(T.LOOT_CART_COLLECT, timeout=CART_COLLECT_TIMEOUT):
        log.info("Loot cart tapped but its Collect button didn't show")
        return False
    game.wait(CART_SETTLE)
    log.info("Collected the loot cart")
    return True


# Where the Clan Castle's ground is, from its badge's centre, in badge
# heights: the badge floats over the castle, and a tap on it (or too low)
# picks a trap or hero by it. Tried in turn until Treasury shows.
CASTLE_LOOKS = 3
CASTLE_TAPS = ((0.2, 0.8), (1.0, 0.6), (0.2, 1.1), (-0.6, 0.8))  # (on a 20 px badge: 16 px below it)
# The castle's own label, the same in every clan: "Full!" (troops in it) or
# "Request". "Full!" also shows over full storages, so each is only a spot to
# try: Treasury showing under the selected building is the proof. The
# castle's middle is 3 label heights below the label (measured: TH16).
LABEL_TAPS = ((0, 3.0), (0.5, 3.4))
LABEL_LIKENESS = 0.55  # on the label's white letters (the sky or base behind them varies)
MAX_SPOTS = 8  # labels tried at most (each storage that's full shows "Full!" too)
PHONE_UI_SCALE = 1.1
PHONE_LABEL_ZOOM = 1.1
SCALED_LABEL_LIKENESS = 0.45


def _white_letters(image: np.ndarray) -> np.ndarray:
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    return ((hsv[:, :, 2] > 190) & (hsv[:, :, 1] < 70)).astype(np.float32)


def label_zoom(ui_scale: float) -> float:
    """How much bigger than the pictures labels over buildings are drawn."""
    return PHONE_LABEL_ZOOM if ui_scale > PHONE_UI_SCALE else 1.0


def castle_labels(screen: np.ndarray, library: TemplateLibrary, zoom: float = 1.0) -> list[tuple[float, float, int]]:
    """Each "Full!" or "Request" label on ``screen`` (``buttons/castle_label``
    pictures), as (x, y, height) of its middle: "Request" first (only the
    castle shows it; "Full!" shows over full storages too), then best match
    first."""
    if not library.has(T.CASTLE_LABEL):
        return []
    letters = _white_letters(screen)
    likeness = LABEL_LIKENESS if zoom == 1.0 else SCALED_LABEL_LIKENESS
    found: list[tuple[int, float, float, float, int]] = []
    for name, picture in library.get(T.CASTLE_LABEL):
        if zoom != 1.0:
            picture = cv2.resize(picture, None, fx=zoom, fy=zoom, interpolation=cv2.INTER_LINEAR)
        h, w = picture.shape[:2]
        pattern = _white_letters(picture)
        if pattern.max() == 0 or letters.shape[0] < h or letters.shape[1] < w:
            continue
        rank = 0 if name.rsplit("/", 1)[-1].startswith("request") else 1
        scores = cv2.matchTemplate(letters, pattern, cv2.TM_CCOEFF_NORMED)
        ys, xs = np.where(scores >= likeness)
        for x, y in zip(xs, ys):
            found.append((rank, -float(scores[y, x]), x + w / 2, y + h / 2, h))
    spots: list[tuple[float, float, int]] = []
    for _, _, x, y, h in sorted(found):
        if all(abs(x - sx) > 2 * h or abs(y - sy) > h for sx, sy, _ in spots):
            spots.append((x, y, h))
    return spots


def _castle_spots(game: Game) -> list[tuple[float, float, float, tuple]]:
    """Where to look for the Clan Castle: its label's spots, then its badge
    (the user's picture), as (x, y, unit, taps): taps in units from (x, y)."""
    library = game.vision.library
    for look in range(CASTLE_LOOKS):  # a troop or hero walking past can cover it a moment
        if look:
            game.wait(CASTLE_LOOK_GAP)
        screen = game.refresh()
        spots = [(x, y, h, LABEL_TAPS) for x, y, h in castle_labels(screen, library, label_zoom(game.ui_scale))[:MAX_SPOTS]]
        if library.has(T.TREASURY_BUBBLE):
            chest = game.find(T.TREASURY_BUBBLE)
            if chest:
                spots.insert(0, (chest.x, chest.y, chest.h, ((0, 1.5),)))
        if library.has(T.CASTLE_BADGE):
            spots += [(b.x + b.w / 2, b.y + b.h / 2, b.h, CASTLE_TAPS)
                      for _, b in redact.matches(screen, library, T.CASTLE_BADGE)[:1]]
        spots = [(x, y, unit, taps) for x, y, unit, taps in spots
                 if not any(in_hud(screen, x + dx * unit, y + dy * unit) for dx, dy in taps)]
        if spots:
            return spots
    return []


HUD_AREAS = (
    (0, 0, 175, None),          # left column: profile, builders, shield, Clan War, Battle
    (0, 0, 300, 255),           # top left: name, Builder Base boat
    (-330, 0, None, 290),       # top right: gold, elixir, dark, gems (its + opens the shop), shield
    (-150, 0, None, None),      # right column: Shop, Free! offer, Build
    (0, -100, 640, None),       # bottom left row: clan, events, news
    (-400, -100, None, None),   # bottom right row: chests, forge
)


def in_hud(screen: np.ndarray, x: float, y: float) -> bool:
    """Whether (x, y) on ``screen`` is on one of the game's own buttons
    round the village (``HUD_AREAS``)."""
    height, width = screen.shape[:2]
    for left, top, right, bottom in HUD_AREAS:
        x0 = left if left >= 0 else width + left
        y0 = top if top >= 0 else height + top
        x1 = width if right is None else right
        y1 = height if bottom is None else bottom
        if x0 <= x < x1 and y0 <= y < y1:
            return True
    return False
