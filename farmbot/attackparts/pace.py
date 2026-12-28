"""The battle's rhythm: its waits and bursts, and its speed button."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import cv2

from farmbot import human
from farmbot.config import Config
from farmbot.game import Game, T
from farmbot.geometry import Rect

if TYPE_CHECKING:
    from farmbot.vision import Match

log = logging.getLogger("farmbot.tasks.attack")  # (its lines keep the name they had in attack.py)


def _rhythm(cfg: Config) -> bool:
    """The "Battle rhythm varies" habit is on."""
    return cfg.human.uses("battle_rhythm")


def _wait(game: Game, cfg: Config, seconds: float, shortest: float = human.SHORTEST, note: bool = True) -> None:
    """Wait about ``seconds``: exactly, or, with the battle rhythm varying,
    give or take (``shortest`` 1: a wait for the game to show something,
    which may run long but never short). ``note``: count what it adds to
    the battle (not for a poll while the battle plays itself out)."""
    varied = human.pause(game.rng, seconds, _rhythm(cfg), shortest=shortest)
    if note:
        game.note("battle_rhythm", human.pause_extra(seconds, shortest=shortest), varied - seconds)
    game.wait(varied, exact=True)


def _beat(game: Game, cfg: Config, seconds: float, plain: float = 0.0, shortest: float = human.SHORTEST) -> None:
    """A person's pause of about ``seconds`` with the battle rhythm varying;
    ``plain`` (often none) without it."""
    on = _rhythm(cfg)
    varied = human.pause(game.rng, seconds, shortest=shortest) if on else plain
    game.note("battle_rhythm", seconds + human.pause_extra(seconds, shortest=shortest) - plain, varied - plain)
    if varied:
        game.wait(varied, exact=True)


def _burst(game: Game, cfg: Config, taps: int, gap: float) -> float | list[float]:
    """The pauses between a burst's ``taps``: ``gap`` each, or each its own."""
    pause = human.pauses(game.rng, taps, gap, _rhythm(cfg))
    added = sum(pause[:-1]) - gap * (taps - 1) if isinstance(pause, list) else 0.0
    game.note("battle_rhythm", human.pauses_extra(taps, gap), added)
    return pause


SPEED_SETTLE = 2.5  # s after tapping the speed button before it's looked at again (it changes a moment later)
SPEED_GREEN = 0.3  # share of the button that's green, at least (grey: just pressed, not to be tapped)


def speed_up(game: Game, cfg: Config) -> bool:
    """Tap the speed button if it shows "1x" on the screen last taken, so the
    battle plays at 4x. It usually shows only in a battle's last minute;
    during some events, from the start. Asked once the whole army is down,
    heroes and siege too, and their abilities fired (sped up sooner, the
    troops walk in before the rest are placed), then on each look while the
    battle runs. The button toggles: tapped again it goes back to 1x. So it
    is tapped only when it reads "1x" (not "4x", which the 1x picture
    matches nearly as well), is green (grey: just pressed), and wasn't
    tapped in the last SPEED_SETTLE seconds."""
    if not cfg.attack.speed_up or not game.has(T.SPEED):
        return False
    if game.clock() - getattr(game, "speed_tapped_at", -SPEED_SETTLE) < SPEED_SETTLE:
        return False
    one = game.find(T.SPEED)
    if one is None:
        return False
    if game.has(T.SPEED_ON):
        four = game.find(T.SPEED_ON, threshold=0.3, region=Rect(one.x - one.w, one.y - one.h, one.w * 2, one.h * 2))
        if four is not None and four.score >= one.score:
            return False  # already 4x
    if not _speed_green(game, one):
        return False  # grey: pressed a moment ago, changing
    game.tap_match(one)
    game.speed_tapped_at = game.clock()
    log.info("Battle speed: 4x")
    return True


def _speed_green(game: Game, button: Match) -> bool:
    """The speed button found is green: it can be tapped (grey: just pressed)."""
    box = game.screen[max(button.y - button.h // 2, 0):button.y + button.h // 2,
                      max(button.x - button.w // 2, 0):button.x + button.w // 2]
    hsv = cv2.cvtColor(box, cv2.COLOR_BGR2HSV) if box.size else None
    return hsv is not None and float(((hsv[:, :, 0] >= 30) & (hsv[:, :, 0] <= 90)
                                      & (hsv[:, :, 1] >= 90)).mean()) >= SPEED_GREEN


def slow_down(game: Game, cfg: Config) -> bool:
    """Back to 1x, while the commander still has orders to give: the speed
    button is tapped only when it reads "4x" (:func:`speed_up`, the other way
    round)."""
    if not cfg.attack.speed_up or not (game.has(T.SPEED) and game.has(T.SPEED_ON)):
        return False
    if game.clock() - getattr(game, "speed_tapped_at", -SPEED_SETTLE) < SPEED_SETTLE:
        return False
    four = game.find(T.SPEED_ON)
    if four is None:
        return False
    one = game.find(T.SPEED, threshold=0.3, region=Rect(four.x - four.w, four.y - four.h, four.w * 2, four.h * 2))
    if (one is not None and one.score >= four.score) or not _speed_green(game, four):
        return False
    game.tap_match(four)
    game.speed_tapped_at = game.clock()
    log.info("Battle speed: 1x, while there are orders to give")
    return True
