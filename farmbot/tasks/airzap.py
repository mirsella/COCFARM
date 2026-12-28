"""Lightning on the Air Defenses, before the army goes in.

How many Lightnings one takes depends on its level and the spell's, and
neither can be read. So the first few go together, then one at a time, and
after each the bot looks whether the Air Defense still stands: gone, the
next one's turn, the nearest to the push first. In a war or ranked battle
with an air army; when farming, with attack.zap_air_defenses on."""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field

import cv2

from farmbot import armybar, plan
from farmbot.config import Config
from farmbot.game import Game, T
from farmbot.geometry import Point
from farmbot.tasks import attack, darkrun

log = logging.getLogger(__name__)

FIRST = 3  # Lightnings on one before the first look (none falls to fewer at a level where Lightning is worth bringing)
MOST_ON_ONE = 8  # ...and at most: standing still, it's passed over
STANDS = 0.45  # likeness at its spot while it stands, whichever way its launcher points (189 on 85 kept bases:
# 99% at least this by a picture other than the one it was found by; 4% of other spots)
SLACK = 10  # px round its spot the look searches


@dataclass
class Struck:
    """What :func:`zap` did."""
    zapped: darkrun.Zapped = field(default_factory=darkrun.Zapped)
    gone: list[Point] = field(default_factory=list)  # the Air Defenses destroyed


def stands(game: Game, at: Point) -> bool:
    """Whether the Air Defense at ``at`` is still there, on the screen last taken."""
    x, y = at
    h, w = game.screen.shape[:2]
    for _, picture in game.vision.library.get(T.AIR_DEFENSE):
        ph, pw = picture.shape[:2]
        top, left = max(0, y - ph // 2 - SLACK), max(0, x - pw // 2 - SLACK)
        around = game.screen[top:min(h, y + ph // 2 + SLACK), left:min(w, x + pw // 2 + SLACK)]
        if (around.shape[0] >= ph and around.shape[1] >= pw
                and cv2.matchTemplate(around, picture, cv2.TM_CCOEFF_NORMED).max() >= STANDS):
            return True
    return False


def _gone(game: Game, cfg: Config, at: Point) -> bool:
    """Two looks in a row without it: smoke, or a troop flying over, hides it for one."""
    game.refresh()
    if stands(game, at):
        return False
    attack._wait(game, cfg, 0.5, attack.SETTLE)
    game.refresh()
    return not stands(game, at)


def in_order(air_defenses: list[Point], front: list[Point]) -> list[Point]:
    """The Air Defenses, the nearest to where the army goes in first."""
    if not front:
        return list(air_defenses)
    middle = plan.middle(front)
    return sorted(air_defenses, key=lambda a: math.dist(a, middle))


def zap(game: Game, cfg: Config, air_defenses: list[Point], front: list[Point], use_all: bool) -> Struck:
    """Lightning on the ``air_defenses`` in turn, until each is gone.
    ``use_all`` (war, ranked): the last ones go even where they're too few
    to destroy it; else they're kept for the next battle. The troop bar is
    back at its start after; a failure ends the Lightnings, not the attack."""
    struck = Struck()
    if not air_defenses:
        log.info("Lightning: no Air Defense found")
        return struck
    struck.zapped = darkrun.lightnings(
        game, cfg, lambda cast: _zap(game, cfg, in_order(air_defenses, front), use_all, cast, struck.gone),
        "the Lightning on the Air Defenses")
    return struck


def _zap(game: Game, cfg: Config, targets: list[Point], use_all: bool, cast: list, gone: list[Point]) -> None:
    game.refresh()  # (the buttons as they are now)
    clear = [at for at in targets if darkrun.aimable(at, game, cfg)]
    if not clear:
        log.info("Lightning: the Air Defenses found are under a button or at the screen's edge")
        return
    card = darkrun._lightning_card(game, cfg)
    if card is None:
        log.info("Lightning: none in the army for the Air Defenses")
        return
    # (read once: the card, once selected, isn't found by its frame)
    count = attack.read_count(game, card, cfg)
    needed = FIRST  # how many the last one destroyed took: about what the next will

    def spent() -> bool:
        return (count is not None and len(cast) >= count) or armybar.is_spent(game.screen, card, cfg.bar)

    for at in clear:
        if spent():
            break
        if not use_all and count is not None and count - len(cast) < needed:
            log.info("Lightning: %d left, too few for another Air Defense: kept", count - len(cast))
            break
        here, down = 0, False
        while here < MOST_ON_ONE and not spent():
            for _ in range(FIRST if not here else 1):
                if count is not None and len(cast) >= count:
                    break
                cast.append((card, getattr(game, "bar_page", 0)))
                attack.cast_one(game, card, at, cfg)
                here += 1
            attack._wait(game, cfg, darkrun.STRIKE_WAIT, attack.SETTLE)
            if _gone(game, cfg, at):
                down = True
                break
        if down:
            gone.append(at)
            needed = max(here, 1)
        log.info("Lightning: %d on the Air Defense at %s: %s", here, at, "destroyed" if down else "still standing")
