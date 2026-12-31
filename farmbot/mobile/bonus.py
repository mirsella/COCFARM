"""When a village's next Star Bonus starts, by the countdown the game shows once the day's is earned."""

from __future__ import annotations

import logging
import re

from farmbot import hud, redact, screens
from farmbot.game import T
from farmbot.mobile import jobs
from farmbot.tasks import builder, ranked, village

log = logging.getLogger(__name__)

# Where it's written, in shares of the screen: left, right, top, bottom. Home: "Next in: 5h 3m", in the strip
# under the battle menu's cards. Builder Base: "Star Bonus available in: 23m 30s", under Start Attack.
COUNTDOWN = {"home": (0.14, 0.49, 0.88, 1.0), "builder": (0.28, 0.72, 0.9, 1.0)}
SLIDE = 0.5  # s for the window to be all there


def _open(game, where: str) -> bool:
    if where == "home":
        return ranked.open_menu(game)
    game.refresh()
    if not game.click(T.BB_BATTLE, region=hud.from_left(game, game.region(builder.BATTLE_AREA))):
        return False
    if not game.wait_for(T.BB_FIND_NOW, timeout=builder.FIND_NOW_TIMEOUT):
        return False
    game.wait(SLIDE, exact=True)
    game.refresh()
    return True


def countdown(texts: list[str]) -> int | None:
    """The seconds told by the one timer among ``texts``, None without one or with several."""
    found = [seconds for text in texts if (seconds := jobs.duration(re.split(r"\bin\b\W*", text, flags=re.I)[-1]))]
    return found[0] if len(found) == 1 else None


def next_in(game, where: str) -> int | None:
    """Seconds to the next Star Bonus of the village on screen, None if that can't be read."""
    seconds = None
    if _open(game, where):
        left, right, top, bottom = COUNTDOWN[where]
        height, width = game.screen.shape[:2]
        area = game.screen[round(top * height):round(bottom * height), round(left * width):round(right * width)]
        texts = [text for _, text in redact.read_text(area, 2.0) or []]
        seconds = countdown(texts)
        log.info("Star Bonus: the next one in %s (read %r)", f"{seconds} s" if seconds else "an unknown time", texts)
    village.clear_popups(game)
    screens.settle(game)
    return seconds
