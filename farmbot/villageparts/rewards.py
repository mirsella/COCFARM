"""The reward cards offered in battle ("Pick a Reward!"): found, and the one the game recommends."""

from __future__ import annotations

import cv2
import numpy as np

from farmbot.game import Game, T
from farmbot.villageparts.timings import REWARD_LOOK, REWARD_PICK_SETTLE

# "Pick a Reward!": event cards offered in battle (at 30%, 50% and 100%
# damage). The rightmost card is always taken; cards are found by their
# frames (light grey, or gold for a special one), which run their full
# height (the rewards themselves vary).
REWARD_CARDS = (150, 480)  # band below the banner centre the frames usually span, bot px (30% and 50%)
# The 100% popup sits under the Victory ribbon: a smaller banner, its cards starting just 46 px
# below it and running taller (live, 12 Dec 2026). So the frames are measured on the screen:
# columns light for one long unbroken run, anywhere in this band below the banner's centre.
REWARD_FRAMES_SEARCH = (20, 560)
REWARD_FRAME_RUN = 250  # px a frame column's light run is at least (cards are 360-390 tall)
REWARD_FRAME_LIGHT = 190  # a frame pixel's lowest channel
REWARD_FRAME_SHARE = 0.9  # of the band a frame column is light for
REWARD_RIGHTMOST = (315, 315)  # fallback: rightmost card's centre from the banner's
# "Recommended": the card the game marks with its thumbs-up, an orange corner at its top
# right (from PR 47, kachauu: one 0.21 orange, a card's own art at most 0.09).
REWARD_THUMB = (70, 140, -5, 60)  # the corner: x from a card's centre, y from the frames' top (bot px)
REWARD_FRAMES_TOP = REWARD_CARDS[0] - 20  # the frames' top below the banner's centre when not measured
REWARD_THUMB_SHARE = 0.12  # of that corner orange for a thumbs-up


def _frame_light(band: np.ndarray) -> np.ndarray:
    """Where ``band`` looks like a card's frame: light grey, or gold on a special reward."""
    hsv = cv2.cvtColor(band, cv2.COLOR_BGR2HSV)
    gold = (hsv[:, :, 0] >= 15) & (hsv[:, :, 0] <= 30) & (hsv[:, :, 1] > 100) & (hsv[:, :, 2] > 220)
    return (band.min(axis=2) > REWARD_FRAME_LIGHT) | gold


def reward_frames(screen: np.ndarray, banner_y: int) -> tuple[int, int] | None:
    """The top and bottom of the reward cards' frames (screen rows), measured: the
    columns light for one long unbroken run below the banner. None if none is."""
    top = max(0, banner_y + REWARD_FRAMES_SEARCH[0])
    bottom = min(screen.shape[0], banner_y + REWARD_FRAMES_SEARCH[1])
    if bottom - top < REWARD_FRAME_RUN:
        return None
    light = _frame_light(screen[top:bottom])
    run = np.zeros(light.shape[1], int)
    best, start = np.zeros_like(run), np.zeros_like(run)
    for y, row in enumerate(light):  # (each column's longest run of light rows)
        run = np.where(row, run + 1, 0)
        longer = run > best
        best, start = np.where(longer, run, best), np.where(longer, y - run + 1, start)
    cols = np.flatnonzero(best >= REWARD_FRAME_RUN)
    if not cols.size:
        return None
    return top + int(np.median(start[cols])), top + int(np.median(start[cols] + best[cols]))


def reward_cards(screen: np.ndarray, banner_x: int, banner_y: int) -> list[tuple[int, int]]:
    """Centres of the reward cards (left to right) under the banner."""
    frames = reward_frames(screen, banner_y)
    if frames is None:
        top, bottom = banner_y + REWARD_CARDS[0], min(banner_y + REWARD_CARDS[1], screen.shape[0])
    else:  # (a few px in from the frames' ends: their corners are round)
        top, bottom = frames[0] + 15, frames[1] - 15
    if bottom - top < 50:
        return []
    light = _frame_light(screen[top:bottom]).mean(axis=0) >= REWARD_FRAME_SHARE
    edges = []
    xs = np.flatnonzero(light)
    for run in np.split(xs, np.flatnonzero(np.diff(xs) > 1) + 1) if xs.size else []:
        edges.append(int(run.mean()))
    # Frames come in pairs (a card's left and right side), cards 150+ px wide.
    cards = []
    i = 0
    while i + 1 < len(edges):
        if edges[i + 1] - edges[i] >= 150:
            cards.append(((edges[i] + edges[i + 1]) // 2, (top + bottom) // 2))
            i += 2
        else:
            i += 1
    return cards


def recommended_card(screen: np.ndarray, cards: list[tuple[int, int]], banner_y: int) -> int | None:
    """Which card the game marks with its thumbs-up (the rightmost if several do), or None if none does.
    A card greyed out "Full!" isn't among ``cards``, so the one taken is never full."""
    frames = reward_frames(screen, banner_y)
    top = frames[0] if frames is not None else banner_y + REWARD_FRAMES_TOP
    marked = []
    for i, (x, _) in enumerate(cards):
        x1, x2 = max(0, x + REWARD_THUMB[0]), min(screen.shape[1], x + REWARD_THUMB[1])
        y1, y2 = max(0, top + REWARD_THUMB[2]), min(screen.shape[0], top + REWARD_THUMB[3])
        if x2 <= x1 or y2 <= y1:
            continue
        hsv = cv2.cvtColor(screen[y1:y2, x1:x2], cv2.COLOR_BGR2HSV)
        orange = (hsv[..., 0] >= 5) & (hsv[..., 0] <= 22) & (hsv[..., 1] > 120) & (hsv[..., 2] > 150)
        if orange.mean() >= REWARD_THUMB_SHARE:
            marked.append(i)
    return marked[-1] if marked else None


def reward_choice(game: Game) -> str:
    """Which card this battle's next popup takes (attack.reward_first/second/final,
    put on the game by the battle; "recommended" outside one)."""
    picks = getattr(game, "reward_picks", None) or ("recommended",)
    seen = getattr(game, "rewards_seen", 0)
    return picks[min(seen, len(picks) - 1)]


def _reward_gone(game: Game) -> bool:
    """The popup closed within REWARD_PICK_SETTLE s of the tap (looked at often)."""
    until = game.clock() + REWARD_PICK_SETTLE
    while True:
        game.wait(REWARD_LOOK)
        game.refresh()
        if game.find(T.PICK_REWARD) is None:
            return True
        if game.clock() >= until:
            return False
