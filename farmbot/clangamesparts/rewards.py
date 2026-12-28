"""The rewards that can be picked, one a tier."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from farmbot.game import Game

log = logging.getLogger("farmbot.tasks.clan_games")  # (its lines keep the name they had in clan_games.py)

LOGS = Path("logs")
PICTURES_KEPT = 20  # of the rewards' steps: the last ten times or so, every account's
REWARD_SURE = 0.75  # an "i" on a reward: greyed ones (locked tiers) score less
COLOURFUL = 60  # mean saturation of a reward that can be picked (locked tiers are grey)
REWARD_COLUMN = 60  # px: rewards this near across are one tier
CONFIRM_WORDS = ("claim", "collect", "select", "choose", "confirm", "okay", "ok")


def _save(game: Game, step: str) -> None:
    from farmbot import imagefile

    try:
        LOGS.mkdir(exist_ok=True)
        old = sorted(LOGS.glob("clan_games_" + "[0-9]" * 8 + "-" + "[0-9]" * 6 + "_*.png"))  # only the bot's own
        for stale in old[:max(0, len(old) - PICTURES_KEPT + 1)]:
            stale.unlink()
        imagefile.write(str(LOGS / f"clan_games_{datetime.now():%Y%m%d-%H%M%S}_{step}.png"), game.refresh())
    except Exception as exc:  # noqa: BLE001 - only a record
        log.debug("Clan Games: couldn't save the %s picture: %s", step, exc)


def _colourful(screen: np.ndarray, x: int, y: int, half: int = 30) -> float:
    part = screen[max(0, y - half):y + half, max(0, x - half):x + half]
    return float(cv2.cvtColor(part, cv2.COLOR_BGR2HSV)[..., 1].mean()) if part.size else 0.0


def reward_picks(screen: np.ndarray, infos: list, tiers: list[list[tuple[int, int]]]) -> list[tuple[int, int]]:
    """For each tier (its rewards' middles, top down), the one to pick:
    the first with an "i" on it (a magic item, potion or book), then gems
    (green), then the first."""
    picks = []
    for rewards in tiers:
        def has_info(p):
            return any(abs(m.x - (p[0] + 35)) < 25 and abs(m.y - (p[1] - 35)) < 25 for m in infos)

        def gem(p):
            part = screen[p[1] - 25:p[1] + 15, p[0] - 25:p[0] + 25]
            if not part.size:
                return False
            hsv = cv2.cvtColor(part, cv2.COLOR_BGR2HSV)
            green = (hsv[..., 0] > 40) & (hsv[..., 0] < 80) & (hsv[..., 1] > 120)
            return float(green.mean()) > 0.15

        best = next((p for p in rewards if has_info(p)), None) or next((p for p in rewards if gem(p)), None) or rewards[0]
        picks.append(best)
    return picks
