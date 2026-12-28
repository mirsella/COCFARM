"""Signs the game in to another of the accounts saved on this device:
profile (the level badge, top left) → Settings → the round arrows beside
Supercell ID's "Open" → Switch ID. That list has a white card per account
(its Supercell ID name, the village's name, its Town Hall), and tapping one
loads that account at once.

The cards are found by their shape (white and wide on the list's grey) and
their words read with Windows' OCR, so no wording is needed. Only a card
with its names read (two lines or more) is ever tapped: never the pencil
above the list (it edits the list) nor "Log in to Supercell ID" below it
(one line). The list is left with its X, never Back."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field, replace
from typing import Callable

import cv2
import numpy as np

from farmbot import accounts
from farmbot.game import Game, T
from farmbot.tasks.village import close_all_windows

log = logging.getLogger(__name__)

PROFILE_AT = (68, 75)  # the player's level badge, top left (as tasks/export.py)
NEEDED = (T.SETTINGS_TAB, T.SWITCH_ACCOUNT, T.SWITCH_CLOSE)

CARD_WHITE = 250  # the cards' white (the list around them is a light grey)
CARD_MIN_WIDTH = 0.3  # of the screen's width
CARD_HEIGHT = (0.08, 0.3)  # of the screen's height
OCR_HEIGHT = 1344  # the list is read at this height: its small grey names are missed smaller
NAME_SATURATION = 40  # above it a pixel is colour (emoji, icons), not the names' black and grey
EMOJI_PAD = 2  # px around an emoji's coloured parts also made white
NAME_GREY = 153  # the grey a village's name and Town Hall are written in (every letter; the ground is white)
# How far off it a letter's darkest point is, at most, on screens of any size (measured: 124-173 for most
# letters, up to 215 for an "l" or a dot, its stroke a pixel wide).
GREY_DARKER, GREY_LIGHTER, GREY_THIN = 35, 25, 77
THIN = 0.17  # of the line's height: no wider than this, it's an "l", an "i" or a dot
EMOJI_TALLEST = 0.06  # of the screen's height: anything bigger isn't an emoji in a name
MAX_SWIPES = 6  # the list scrolls with many accounts (Supercell ID keeps up to about 20)
MORE_BELOW = 0.7  # the last account's card ends below this share of the screen: the list may go on
# A card's lines sit in three rows (share of its height, at their middle): the
# Supercell ID name (about 0.28), the village's name (0.53), the Town Hall (0.79).
TOP_ROW = 0.4  # above it: the Supercell ID name
BOTTOM_ROW = 0.66  # below it: the Town Hall line

# Timings, in seconds.
SETTINGS_TIMEOUT = 4  # for the profile window, then the list, to show
LIST_WAIT = 1.5  # the list sliding in
LIST_POLL = 0.5  # between looks for it
SWIPE_WAIT = 1.0  # the list coming to rest after a swipe
CLOSE_WAIT = 1.0


@dataclass(frozen=True)
class Card:
    """One account in the list: where it is, and the lines read on it."""

    x: int
    y: int
    w: int
    h: int
    lines: tuple[str, ...]
    # Where each line sits on the card (its middle, as a share of the card's
    # height), or nothing (a card made without them: its lines in the usual order).
    rows: tuple[float, ...] = ()
    beside: tuple[str, ...] = field(default=(), compare=False)  # the keys of the other cards on that screen

    @property
    def key(self) -> str:
        """What tells it apart across looks: its Supercell ID name (the top
        line, plain letters), letters OCR mixes up made one (:func:`same_key`).
        "" if the top line wasn't read."""
        if self.rows:  # (every piece of it, as OCR may split it)
            return same_key("".join(line for line, row in zip(self.lines, self.rows) if row < TOP_ROW))
        return same_key(self.lines[0])

    @property
    def whole(self) -> bool:
        """Read enough to be told apart: its Supercell ID name and its Town
        Hall line (the village's name between may be emoji, read as nothing)."""
        if not self.rows:
            return len(self.lines) >= 3
        return bool(self.key) and self.rows[-1] > BOTTOM_ROW

    @property
    def village(self) -> str:
        """The village's name: the line under the Supercell ID name (with
        rows: every piece read in that row, as OCR may split it at an emoji;
        "" if none was), else the first line when fewer were read."""
        if self.rows:
            return " ".join(line for line, row in zip(self.lines, self.rows) if TOP_ROW <= row <= BOTTOM_ROW)
        return self.lines[1] if len(self.lines) >= 3 else self.lines[0]

    @property
    def name(self) -> str:
        """What to call it: the village's name, else its Supercell ID name."""
        return self.village or self.lines[0]

    @property
    def label(self) -> str:
        return " · ".join(self.lines[:2])

    def names(self, name: str) -> bool:
        """One of its lines is ``name`` (a profile's, named after the village)."""
        wanted = simple(name)
        return bool(wanted) and any(simple(line) == wanted for line in self.lines)


def simple(text: str) -> str:
    """``text`` lowercased, without spaces or marks: OCR's spacing and dots vary."""
    return re.sub(r"[\W_]+", "", text.lower())


def same_key(text: str) -> str:
    """A Supercell ID name as :func:`simple`, with the letters OCR mixes up
    made one (:func:`accounts.supercell_key`)."""
    return accounts.supercell_key(simple(text))


def card_boxes(screen: np.ndarray) -> list[tuple[int, int, int, int]]:
    """The list's white cards (x, y, w, h), top to bottom."""
    height, width = screen.shape[:2]
    grey = cv2.cvtColor(screen, cv2.COLOR_BGR2GRAY) if screen.ndim == 3 else screen
    white = (grey >= CARD_WHITE).astype(np.uint8)
    contours, _ = cv2.findContours(white, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    boxes = []
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if w >= CARD_MIN_WIDTH * width and CARD_HEIGHT[0] * height <= h <= CARD_HEIGHT[1] * height:
            if cv2.contourArea(contour) >= 0.8 * w * h:  # a card is a filled box (rounded corners)
                boxes.append((x, y, w, h))
    return sorted(boxes, key=lambda b: b[1])


def cards_in(boxes: list[tuple[int, int, int, int]], lines: list[tuple[int, int, int, int, str]]) -> list[Card]:
    """The cards with the lines read inside them; only those with two
    lines or more (an account's: names, not a lone "Log in")."""
    cards = []
    for x, y, w, h in boxes:
        inside = [((ly + lh / 2 - y) / h, lx, text) for lx, ly, lw, lh, text in lines
                  if x <= lx + lw / 2 <= x + w and y <= ly + lh / 2 <= y + h]
        # By row, then left to right in a row (a name OCR split, in order).
        inside.sort(key=lambda r: (0 if r[0] < TOP_ROW else 2 if r[0] > BOTTOM_ROW else 1,
                                   r[1] if r[0] <= BOTTOM_ROW else r[0]))
        if len(inside) >= 2:
            cards.append(Card(x, y, w, h, tuple(text for _, _, text in inside),
                              tuple(round(row, 3) for row, _, _ in inside)))
    return cards


def without_emoji(screen: np.ndarray) -> np.ndarray:
    """``screen`` with each coloured thing (an emoji, the game's icon, the
    avatar) made white over its whole box: the names' letters are black and
    grey. Read so, a name of emoji keeps its words, with a space where each
    emoji was (an emoji beside the letters reads as a stray letter, or makes
    OCR miss the whole line)."""
    if screen.ndim != 3:
        return screen
    colour = (cv2.cvtColor(screen, cv2.COLOR_BGR2HSV)[:, :, 1] > NAME_SATURATION).astype(np.uint8)
    colour = cv2.dilate(colour, np.ones((3, 3), np.uint8))  # (an emoji's parts as one)
    plain = screen.copy()
    _, _, stats, _ = cv2.connectedComponentsWithStats(colour)
    for x, y, w, h, _ in stats[1:]:  # (its grey parts too: a sword's blade, a cup's rim)
        plain[max(0, y - EMOJI_PAD):y + h + EMOJI_PAD, max(0, x - EMOJI_PAD):x + w + EMOJI_PAD] = 255
    # What's grey of an emoji mostly grey sticks out of that box (a white cup round its brown coffee:
    # read as an "e" one time and a "v" the next). It's one piece with the colour; a letter never is.
    drawn = (cv2.cvtColor(screen, cv2.COLOR_BGR2GRAY) < CARD_WHITE).astype(np.uint8)
    _, pieces, stats, _ = cv2.connectedComponentsWithStats(drawn, connectivity=4)
    tallest = EMOJI_TALLEST * screen.shape[0]
    for piece in np.unique(pieces[(colour > 0) & (drawn > 0)]):
        x, y, w, h, _ = stats[piece]
        if piece and h <= tallest and w <= tallest:  # (not the list's own grey, nor the blue beside it)
            plain[y:y + h, x:x + w][pieces[y:y + h, x:x + w] == piece] = 255
    return plain


def only_letters(line: np.ndarray, thin: float | None = None) -> np.ndarray:
    """``line`` (a village's name on its card) with only what's written in
    the letters' own grey left. Whatever else is drawn there is an emoji,
    known or not: this asks what a letter looks like, never what an emoji does.
    ``thin``: the width up to which a letter may be paler (px)."""
    thin = THIN * line.shape[0] if thin is None else thin
    level = cv2.cvtColor(line, cv2.COLOR_BGR2GRAY) if line.ndim == 3 else line
    drawn = (level < CARD_WHITE).astype(np.uint8)
    count, pieces, stats, _ = cv2.connectedComponentsWithStats(drawn, connectivity=8)
    darkest = np.full(count, 255, np.int32)
    np.minimum.at(darkest, pieces.ravel(), level.ravel())
    palest = np.where(stats[:, cv2.CC_STAT_WIDTH] <= thin, GREY_THIN, GREY_LIGHTER)
    other = (darkest < NAME_GREY - GREY_DARKER) | (darkest > NAME_GREY + palest)
    other[0] = False
    plain = line.copy()
    plain[other[pieces]] = 255
    return plain


def tidy(text: str) -> str:
    """A line read without the marks left of an emoji (a lone "—", "•" or
    "*"): only its words, one space apart."""
    return " ".join(word for word in text.split() if any(ch.isalnum() for ch in word))


def read_cards(game: Game) -> list[Card]:
    """The accounts the list shows now, read with the emoji taken out. A card
    read so with a line missing is read again as it shows."""
    screen = game.refresh()
    boxes = card_boxes(screen)
    if not boxes:
        return []
    left = min(b[0] for b in boxes)
    zoom = OCR_HEIGHT / screen.shape[0]

    def read(picture: np.ndarray) -> list[Card]:
        lines = [(x + left, y, w, h, tidy(text))
                 for x, y, w, h, text in accounts.read_lines(picture[:, left:], zoom)]
        return cards_in(boxes, [line for line in lines if line[4]])

    plain = without_emoji(screen)
    for x, y, w, h in boxes:
        rows, columns = slice(y + round(TOP_ROW * h), y + round(BOTTOM_ROW * h)), slice(x, x + w)
        plain[rows, columns] = only_letters(plain[rows, columns])
    cards = read(plain)
    if any(not c.whole or not c.village for c in cards):
        again = {(c.x, c.y): c for c in read(screen)}
        # Only a card already found (two lines or more) is completed: never "Log in" made one.
        cards = [_better(c, again.get((c.x, c.y))) for c in cards]
    return [replace(c, beside=tuple(o.key for o in cards if o is not c and o.key)) for c in cards]


def _better(card: Card, again: Card | None) -> Card:
    """``card`` or, read again as it shows, ``again``: whichever is whole,
    then has a village's name, then more lines."""
    if again is None:
        return card
    rank = lambda c: (c.whole, bool(c.village), len(c.lines))  # noqa: E731
    return again if rank(again) > rank(card) else card


def open_list(game: Game) -> bool:
    """Profile → Settings → the round arrows: the Switch ID list shows. False
    (with the windows closed) if it didn't."""
    tab = None
    for _ in range(2):  # (a popup may take the first tap)
        game.tap(*PROFILE_AT)
        tab = game.wait_for(T.SETTINGS_TAB, timeout=SETTINGS_TIMEOUT)
        if tab is not None:
            break
    if tab is None:
        log.info("Switch account: the profile didn't open")
        return False
    game.tap_match(tab)
    arrows = game.wait_for(T.SWITCH_ACCOUNT, timeout=SETTINGS_TIMEOUT)
    if arrows is None:
        log.info("Switch account: no switch button in Settings (no Supercell ID on this device?)")
        close_all_windows(game)
        return False
    game.tap_match(arrows)
    deadline = game.clock() + SETTINGS_TIMEOUT
    while not _list_open(game):
        if game.clock() >= deadline:
            log.info("Switch account: the list of accounts didn't open")
            close_all_windows(game)
            return False
        game.wait(LIST_POLL, exact=True)
    game.wait(LIST_WAIT)
    return True


def _list_open(game: Game) -> bool:
    """The Switch ID list shows: its X, or its white cards (Supercell's own
    window, drawn at its own size: the X may not match on every screen)."""
    screen = game.refresh()
    return game.find(T.SWITCH_CLOSE) is not None or bool(card_boxes(screen))


def close_list(game: Game) -> None:
    """The list's X, then the profile window's."""
    game.refresh()
    if game.click(T.SWITCH_CLOSE):
        game.wait(CLOSE_WAIT)
    close_all_windows(game)


def read_list(game: Game) -> list[Card] | None:
    """Every account in the list, in its order (opened, read to its end and
    closed again: nothing tapped), or None if it didn't open."""
    if not all(game.has(n) for n in NEEDED) or not open_list(game):
        return None
    cards: list[Card] = []
    _pick(game, lambda card: True, cards, reading=True)
    return cards


def switch(game: Game, avoid: Callable[[Card], bool], seen_cards: list[Card] | None = None) -> Card | None:
    """Opens the list and taps the first account ``avoid`` doesn't turn
    down (scrolling down for more): the game then loads it. Returns that
    card, or None (no other account, or the list didn't open: closed again).
    ``seen_cards`` gets every card read on the way, in the list's order."""
    if not all(game.has(n) for n in NEEDED) or not open_list(game):
        return None
    return _pick(game, avoid, seen_cards)


def _pick(game: Game, avoid: Callable[[Card], bool], seen_cards: list[Card] | None,
          reading: bool = False) -> Card | None:
    """The list open: taps the first account ``avoid`` doesn't turn down, or
    (none) closes the list. Returns the card tapped."""
    seen: set[str] = set()
    for i in range(MAX_SWIPES + 1):
        cards = read_cards(game)
        if seen_cards is not None:
            seen_cards.extend(c for c in cards if c.key not in {s.key for s in seen_cards})
        for card in cards:
            if card.key not in seen and not avoid(card):
                log.info("Switch account: to %s", card.label)
                game.tap(card.x + card.w // 2, card.y + card.h // 2)
                return card
        new = {c.key for c in cards} - seen
        seen |= new
        bottom, top = (cards[-1], cards[0]) if cards else (None, None)
        if not new or i == MAX_SWIPES or bottom.y + bottom.h < MORE_BELOW * game.size[1]:
            break  # (every account in view: the list doesn't scroll)
        x = bottom.x + bottom.w // 2
        game.swipe(x, bottom.y + bottom.h // 2, x, top.y, 700)  # (a long drag: not a tap)
        game.wait(SWIPE_WAIT)
    log.info("Switch account: %d account(s) in the list%s", len(seen), "" if reading else ", none to switch to")
    close_list(game)
    return None
