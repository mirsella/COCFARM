"""Buttons found by their words, for screens no picture knows.

Each game update can bring a screen the bot has no picture for (a new chest
room, an event's window, a news page), and the bot used to wait on it until
the round failed. The buttons that get past such screens say the same few
words whatever they look like, so when a screen stays unknown its text is
read (Windows' own OCR) and a button whose words mean "go on" or "close" is
tapped. Only words that never spend, buy or quit are on the list: "Okay" is
left out (it confirms quitting the game, and buying).

"Tap!" is the one that's no button: an event's chest or card pack waits under it.
"""

from __future__ import annotations

import difflib
import logging
import re
from typing import TYPE_CHECKING

from farmbot.geometry import Rect

if TYPE_CHECKING:
    import numpy as np
    from farmbot.game import Game

log = logging.getLogger(__name__)

# Lower case, letters and spaces only. Tried in this order when several show.
SAFE_WORDS = ("skip", "tap to continue", "continue", "claim reward", "claim", "collect", "return home", "close",
              "got it", "not now", "later", "cancel")
TAP = "tap"  # over whatever a new event gives, in the middle of the screen: tapped in a quick burst
TAP_TIMES, TAP_GAP = 5, 0.1  # (chests and card packs open after 3 or 4)
CLOSE_ENOUGH = 0.8  # how alike a read and a word must be: the OCR reads "Battle" as "Baffle"
OCR_ZOOM = 1.5  # the screen made bigger first: small words read better
WORDS_MAX = 3  # a button says this many words at most (a sentence is never one)


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z ]", "", text.lower())).strip()


def safe_word(text: str) -> str | None:
    """The safe word ``text`` (a line the OCR read) says, if it says one and nothing else."""
    plain = _plain(text)
    if not plain or len(plain.split()) > WORDS_MAX:
        return None
    for word in SAFE_WORDS:
        if plain == word or (len(word) >= 5 and difflib.SequenceMatcher(None, plain, word).ratio() >= CLOSE_ENOUGH):
            return word
    return None


def _stacked(lines: list[tuple[Rect, str]]) -> list[tuple[Rect, str]]:
    """Two lines one right under the other, about centred on each other, as one:
    a narrow button's words wrap ("Return" over "Home" on a phone's result screen)."""
    out = []
    for top, upper in lines:
        for under, lower in lines:
            if under is top:
                continue
            gap = under.y - (top.y + top.h)
            middle = (top.x + top.w / 2) - (under.x + under.w / 2)
            if -top.h / 2 <= gap <= top.h and abs(middle) <= max(top.w, under.w) / 2:
                x, y = min(top.x, under.x), top.y
                out.append((Rect(x, y, max(top.x + top.w, under.x + under.w) - x, under.y + under.h - y),
                            f"{upper} {lower}"))
    return out


def find(lines: list[tuple[Rect, str]]) -> tuple[str, Rect] | None:
    """The first safe word's button among the OCR's ``lines`` (or two of them stacked)."""
    found = [(word, rect) for rect, text in lines + _stacked(lines) if (word := safe_word(text))]
    if not found:
        return None
    return min(found, key=lambda f: SAFE_WORDS.index(f[0]))


def read(image: np.ndarray) -> list[tuple[Rect, str]]:
    """The text lines in ``image`` and where each is ([] if nothing can be read)."""
    from farmbot import redact

    return redact.read_text(image, OCR_ZOOM) or []


def tap_safe_word(game: Game) -> str | None:
    """On a screen no picture knows: tap the button saying a safe word, if
    one shows. Returns the word tapped."""
    from farmbot import gameupdate

    try:
        lines = read(game.refresh())
    except Exception as exc:  # (no OCR on this Windows, say: the bot carries on without it)
        log.debug("Couldn't read the screen's words: %s", exc)
        return None
    update = gameupdate.find_button(lines)  # the game's update window: Update, never its Later
    if update is not None:
        gameupdate.update(game, update)
        return "update"
    hit = find(lines)
    if hit is None:
        if not any(_plain(text) == TAP for _, text in lines):
            return None
        log.info("Unknown screen: it says \"Tap!\" (no picture for this screen yet): tapping its middle")
        width, height = game.size
        for _ in range(TAP_TIMES):
            game.tap(width // 2, height // 2, jitter=5)
            game.wait(TAP_GAP, exact=True)
        game.screen = None
        return TAP
    word, r = hit
    log.info("Unknown screen: tapped the words \"%s\" on it (no picture for this screen yet)", word)
    game.tap(r.x + r.w // 2, r.y + r.h // 2)
    game.screen = None
    return word
