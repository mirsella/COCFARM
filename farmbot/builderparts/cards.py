"""The builder battle's troop bar: each card's state and count, the first troop placed, abilities."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable

import cv2
import numpy as np

from farmbot import text
from farmbot.builderparts.timings import PLACE_WAIT
from farmbot.config import BuilderConfig
from farmbot.game import Game
from farmbot.geometry import Rect
from farmbot.vision import Vision

log = logging.getLogger(__name__)

CARD_DETAIL = (
    25.0  # grey-level spread of a card's picture (cards ~50, empty slots under 10)
)
PLACE_OUT = 3  # steps a refused drop point is first moved out by, to the edge
PLACE_STEPS = 6  # tries from the drop point in towards the base
PLACE_STEP = 0.15  # share of the way to the base each move covers


# ------------------------------------------------------------------ cards
@dataclass
class Slot:
    index: int  # 0 = hero, 1.. = troops
    x: int


def slot_x(index: int, cfg: BuilderConfig) -> int:
    """The x of army card ``index`` (0: the hero)."""
    return (
        cfg.hero_x
        if index == 0
        else round(cfg.first_troop_x + (index - 1) * cfg.card_step)
    )


def card_state(screen: np.ndarray, x: int, cfg: BuilderConfig) -> str:
    """ "ready", "out", "dead" or "empty" for the card centred on ``x``, from
    the band across its top: purple (fresh) or dark blue (carried over from
    the first base) = ready, green = on the field, grey = dead, anything
    else = no card."""
    y = cfg.card_y
    patch = screen[y - 34 : y - 18, max(x - 30, 0) : x + 30]
    if patch.size == 0:
        return "empty"
    # A card shows a detailed troop picture; an empty slot is a dashed
    # outline over the map (sometimes water, the same blue as some cards).
    picture = cv2.cvtColor(
        screen[y - 10 : y + 30, max(x - 30, 0) : x + 30], cv2.COLOR_BGR2GRAY
    )
    if float(picture.std()) < CARD_DETAIL:
        return "empty"
    h, s, v = (
        float(np.median(c)) for c in cv2.split(cv2.cvtColor(patch, cv2.COLOR_BGR2HSV))
    )
    if 38 <= h <= 60 and s > 150:
        return "out"
    if 130 <= h <= 155 and s > 100 and v > 200:
        return "ready"  # fresh troop
    if 100 <= h <= 125 and s > 120 and v >= 60:
        return "ready"  # blue: counted ordinary troops, or carried-over troops
    if (
        _health_bar(screen[y - 34 : y - 18, max(x - 44, 0) : max(x - 24, 0)])
        >= HURT_BAR
    ):
        return "out"  # hurt: a shorter green, yellow, orange or red bar on its dark track (half of each: grey)
    if s < 30 and v > 80:
        return "dead"
    return "empty"


HURT_BAR = 2  # px of health bar a hurt troop's card band shows at the least


def _health_bar(patch: np.ndarray) -> int:
    """How long the health bar (green, yellow, orange or red) in ``patch`` is,
    in px: the left end of a card's band, where the bar starts however short
    it is. It fills the band's height. (A card still to be sent has its number
    there, red or pink on some: told by its own colour first.)"""
    if patch.size == 0:
        return 0
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    lit = (
        (hsv[..., 1] > 150)
        & (hsv[..., 2] > 110)
        & ((hsv[..., 0] <= 60) | (hsv[..., 0] >= 170))
    )
    return int((lit.mean(axis=0) > 0.6).sum())


def troop_count(
    screen: np.ndarray, slot: Slot, cfg: BuilderConfig, vision: Vision
) -> int | None:
    """Ordinary blue cards show Nx; purple/remaining single-unit cards hold one."""
    patch = screen[cfg.card_y - 34 : cfg.card_y - 18, slot.x - 30 : slot.x + 30]
    h, _, v = np.median(cv2.cvtColor(patch, cv2.COLOR_BGR2HSV), axis=(0, 1))
    if not (100 <= h <= 125 and v > 170):
        return 1
    # Selecting a card raises its header eight pixels; keep both positions in view.
    pieces = text.segment(screen, Rect(slot.x + 5, cfg.card_y - 51, 43, 36))
    if len(pieces) < 2:
        return None
    digits = [vision.font("fonts/count").classify(p) for p in pieces[:-1]]  # trailing x
    if any(not char.isdigit() or score < 0.7 for char, score in digits):
        return None
    count = int("".join(char for char, _ in digits))
    return count if 0 < count <= 400 else None


def ready_troops(screen: np.ndarray, cfg: BuilderConfig) -> list[Slot]:
    """The troop cards that can still be dropped."""
    slots = [Slot(i, slot_x(i, cfg)) for i in range(1, cfg.max_troop_cards + 1)]
    return [s for s in slots if card_state(screen, s.x, cfg) == "ready"]


def _tap_card(game: Game, slot: Slot, cfg: BuilderConfig) -> None:
    game.tap(slot.x, cfg.card_y)
    game.wait(cfg.tap_gap)


def _toward(
    point: tuple[int, int], target: tuple[int, int], share: float
) -> tuple[int, int]:
    return (
        round(point[0] + (target[0] - point[0]) * share),
        round(point[1] + (target[1] - point[1]) * share),
    )


def _drop_points(
    start: tuple[int, int], centre: tuple[int, int], edge: tuple[int, int] | None
) -> list[tuple[int, int]]:
    """``start``, then on out to ``edge`` (a wide base's red line can go
    round ``start``), then in towards the base (the edge is rock or water on
    some maps)."""
    points = [start]
    if (
        edge is not None
        and np.hypot(edge[0] - start[0], edge[1] - start[1]) > PLACE_OUT * 10
    ):
        points += [_toward(start, edge, k / PLACE_OUT) for k in range(1, PLACE_OUT + 1)]
    point = start
    for _ in range(PLACE_STEPS - 1):
        point = _toward(point, centre, PLACE_STEP)
        points.append(point)
    return points


def place_first(
    game: Game,
    slot: Slot,
    start: tuple[int, int],
    centre: tuple[int, int],
    placed: Callable[[np.ndarray], bool],
    cfg: BuilderConfig,
    edge: tuple[int, int] | None = None,
) -> tuple[int, int] | None:
    """Drop the unit on ``slot`` at ``start``; where the game refuses, try
    further out, up to ``edge``, then closer to the base. Returns the point
    that worked, or ``None``."""
    for attempt, point in enumerate(_drop_points(start, centre, edge)):
        if (
            attempt % 3 == 0
        ):  # (re)select the card now and then; it normally stays selected
            _tap_card(game, slot, cfg)
        game.tap(*point, jitter=3)
        game.wait(PLACE_WAIT)
        if placed(game.refresh()):
            if attempt:
                log.info("The drop was refused at %s; it went in at %s", start, point)
            return point
    return None


def _fire_abilities(game: Game, batch: list[Slot], cfg: BuilderConfig) -> int:
    """Tap each card's ability; a card whose troop is gone is skipped."""
    screen = game.refresh()
    fired = 0
    for slot in batch:
        if card_state(screen, slot.x, cfg) != "out":
            continue
        _tap_card(game, slot, cfg)
        fired += 1
    return fired
