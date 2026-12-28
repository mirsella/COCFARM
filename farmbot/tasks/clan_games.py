"""Clan Games (beta): take a challenge the farm can do, and pick the rewards.

The games run once a month, from the 22nd 08:00 UTC for six days; the
rewards are picked in the week after. The board opens from the event
buttons at the bottom of the home village (the bearded builder with a log;
the "<" at their end folds them away, and ">" brings them back), or from
the caravan at the top of the village, which says "Choose" while no
challenge is going. It holds eight challenges, each with its points under
it. Tapping one shows its name, what it asks ("Collect a total of 3x Stars
from Multiplayer Battles."), its points and its time, and Start. Only one
runs at a time: it moves to the first place, with a gold frame and its
progress ("0/3"), and the others grey out. A started challenge can be
trashed (only a started one: the board shows no other way to get rid of
one); no other can be started for 10 minutes after.

Which challenges the farm can do:

* stars, loot and destroying buildings in multiplayer battles: they go on
  by themselves while it farms;
* Builder Base challenges (told by their card's dark teal frame with
  stars; a home one's is light blue): the bot sails over and fights
  Builder Base battles for them, in any mode, once the builder base is
  unlocked. Not those for a certain troop, or for walls: the troops there
  aren't changed for a challenge;
* walls, in home battles: with Wall Breakers or Earthquakes in the army;
* "Earn a Star ... using at least one <unit>": while the army has that
  unit. The unit is told from the challenge's picture (the same as the
  donate window's, in ``templates/donate``), and looked for in the army
  window (Battle, Edit Army).

A challenge is told by its name, read with Windows' OCR (the names read
well; the sentences under them don't), and failing that by words of its
sentence. One it can't tell is left alone. With none it can do, one it
can't is started and trashed for a new one (``trade_in``): it costs
nothing but the 10 minutes.

Of those it can do, the one with the most points for the minutes it takes
is started. How long each really took is learned (:mod:`farmbot.gameslearn`).

The rewards: one from each tier the clan unlocked, from the board's Rewards
tab, once the games are over. A magic item first (a reward with an "i" on
it), then gems, then the first one. These screens only show in that week:
each step is saved to ``logs/`` to check on.
"""

from __future__ import annotations

import difflib
import json
import logging
import re
import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Collection
from farmbot.text import fraction_by_digits

import cv2
import numpy as np

from farmbot import gameslearn
from farmbot.clangamesparts.telling import HOME_HEROES, unit_named
from farmbot.clangamesparts.reading import NOTE_TITLE, NOTE_SURE, _note_bar
from farmbot.clangamesparts.board import _expired_tile, _red, _drawn, _off, _picture, TAB_SURE, BUTTON_SURE, EMPTY_FROM_CLOSE
from farmbot.game import Game, T
from farmbot.geometry import Rect
# (What farmbot/clangamesparts holds, and what's imported here only for it, stays
# farmbot.tasks.clan_games.<name>: tests, the bot and other tasks reach it there)
from farmbot.clangamesparts.board import (_clock, _close_popup, _green, _popup_button, _scroll, _show_page, _title,
                                          ART_HALF, BUILDER_FRAME, close_board, FRAME_SIDE, FRAME_TALL, GOING_SURE,
                                          GREEN, is_builder_card, open_board, POINTS_FROM_MEDAL, read_tiles, ready,
                                          SCROLL_BACK_INSIDE, SCROLL_BY, SCROLL_FROM_MEDAL, TILE_FROM_MEDAL, trash)
from farmbot.clangamesparts.memory import _same_picture, _signature, Memory, memory_path, STRETCH, Tile, Visit
from farmbot.clangamesparts.reading import (_completed, _fraction, _glyph_fraction, _ocr, catch_note, FRACTION_FONTS,
                                            FRACTION_LIKENESS, MOST_NEEDED, NOTE_BAR, NOTE_SETTLE, NOTE_WAIT)
from farmbot.clangamesparts.rewards import (_colourful, _save, COLOURFUL, CONFIRM_WORDS, LOGS, REWARD_COLUMN,
                                            reward_picks, REWARD_SURE)
from farmbot.clangamesparts.telling import (_has, _never, _plain, BATTLE_MINUTES, battles_for, BUILDINGS,
                                            BUILDINGS_PER_BATTLE, classify, FIGHT_FOR, GUESS_BATTLES, hero_in,
                                            HERO_WORDS, key_of, known_name, loot_for, LOOT_OF, NAME_ALIKE, NAMES,
                                            need_of, NEVER, PER_BATTLE, PER_BATTLE_OF, per_minute, PERCENT_PER_BATTLE,
                                            SAIL_MINUTES, SINGLE, single, SINGLE_BATTLES, WALL_BREAKERS, WORD_ALIKE,
                                            WORTH)
from farmbot.clangamesparts.timings import (BOARD_CLOSE_WAIT, BOARD_POLL, CLOSE_SETTLE, LOOK_AGAIN, LOOK_EVERY,
                                            LOOK_POLL, OPEN_WAIT, POPUP_WAIT, REWARD_TAP_WAIT, SCROLL_WAIT,
                                            TILES_POP_IN, TRASH_OKAY_TIMEOUT, TRASH_WAIT, TRASHED_WAIT, UNFOLD_WAIT,
                                            UNSURE_WAIT)
from farmbot.clangamesparts.units import (_unit_pictures, ARMY_SIZES, ARMY_SURE, in_army, UNIT_AHEAD, unit_on,
                                          UNIT_SIZES, UNIT_SURE)
from farmbot.clangamesparts.when import _start_of, GAMES, phase, REWARDS, START_DAY, START_HOUR

if TYPE_CHECKING:
    from farmbot.config import ClanGamesConfig

log = logging.getLogger(__name__)

# Clearing out costs 10 minutes with no challenge: only while the board runs low on ones the farm can do.
CLEAR_OUT_BELOW = 3  # others doable on the board (besides the one started)

# The challenge's window, from its Start (or Trash): its name, and what it asks.
NAME_BOX = (-300, -238, 430, 38)  # x, y, w, h off the button's middle
TEXT_BOX = (-275, -168, 385, 56)
OCR_ZOOM = 2.5
AGAIN_ZOOMS = (3.0, 5.0, 2.5)  # more looks, at the sentence alone, while its number doesn't read
MEDALS_WAIT = 3.0  # s for a done challenge's medals to fly to the score
TRASH_LOWER = 21  # px a Trash sits below where the Start is
GOING_TO_TILE = (45, 47)  # off the stopwatch: the going challenge's picture
# "Your Score: 0/10000", under the left picture, from the "Clan Games" sign.
SCORE_BOX = (-150, 560, 280, 90)
PROGRESS_FROM_GOING = (-25, 125, 140, 36)  # x, y, w, h off the stopwatch: the going challenge's "2/6"
ARMY_LEFT = 25  # px left of the Clan Castle row's label where the army's cards begin (the heroes end before)


def left_going(path: Path | None) -> bool:
    """Whether a challenge was still going when the games it was in were
    last looked at (they're over now). Said once: it's forgotten then."""
    if path is None or not path.is_file():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not data.get("going"):
            return False
        path.write_text(json.dumps({**data, "going": None}), encoding="utf-8")
    except (OSError, ValueError) as exc:
        log.warning("Clan Games: couldn't tell from %s whether a challenge was going: %s", path, exc)
        return False
    return True


# -- telling challenges ----------------------------------------------------
def stuck_after(cfg: ClanGamesConfig, memory: "Memory | None" = None) -> int:
    """Battles with no progress after which the challenge going is traded
    in (0: never). Twice as many when the board didn't say how far it is
    (``memory.unread``): it may be getting on all the same."""
    try:
        stuck = max(0, int(getattr(cfg, "stuck_after", 0) or 0))
    except (TypeError, ValueError):
        return 0
    return stuck * 2 if memory is not None and memory.unread else stuck


def goal_of(cfg: ClanGamesConfig) -> int:
    """The score to play up to ("Play up to"): 10,000 unless set lower."""
    try:
        return int(getattr(cfg, "goal", "10000") or 10000)
    except (TypeError, ValueError):
        return 10000


def _name_unit(tile: Tile, pictures: dict[str, np.ndarray]) -> None:
    """Whom a unit's challenge asks for: the hero its sentence names
    ("... using Barbarian King": not the Barbarian), else the unit on its
    picture, else the one named."""
    if tile.kind == "unit":
        tile.unit = unit_named(tile.text, HOME_HEROES) or tile.unit or unit_named(tile.text, pictures)


def heroes_shown(shown: list[str], levels: dict[str, int]) -> set[str]:
    """The heroes whose level stands on the army window's hero cards
    (``shown``: what reads there). Their portraits don't tell them apart:
    a skin changes them altogether. Heroes at the same level count only
    when that level shows for each of them."""
    return {hero for hero, level in levels.items()
            if shown.count(str(level)) >= sum(other == level for other in levels.values())}


# -- the board -------------------------------------------------------------
def going(game: Game) -> bool:
    """A challenge is going (its tile shows a stopwatch, in a gold frame)."""
    return _clock(game) is not None


def read_board(game: Game) -> list[Tile]:
    """All the challenges that can be started: those in view as the board
    opens, then those at its end (scrolled to, and left there)."""
    tiles = read_tiles(game)
    if not tiles:
        return tiles
    lowest = max(tiles, key=lambda t: t.point[1])
    x, y = lowest.point[0], lowest.point[1] - TILE_FROM_MEDAL[1] + SCROLL_FROM_MEDAL[1]
    _scroll["swipe"] = (x, y, y - SCROLL_BY)
    _show_page(game, 1)
    more = [t for t in read_tiles(game, page=1)
            if not any(t.points == o.points and float(np.abs(_signature(t.art) - _signature(o.art)).mean()) < 6
                       for o in tiles)]  # rows seen in both views (or a board that didn't scroll)
    if more:
        log.info("Clan Games: %d more challenge(s) further down the board", len(more))
    return tiles + more  # (left at its end: the challenges there are told first, then those at the top)


def read_popup(screen: np.ndarray, button: tuple[int, int], trash: bool = False) -> tuple[str, str]:
    """A challenge window's name and sentence, read from above its Start
    (or its Trash, which sits lower): both in one look (each look at the
    OCR takes ~1.5 s)."""
    x, y = button
    y -= TRASH_LOWER if trash else 0

    def box(spec):
        bx, by, bw, bh = spec
        return screen[max(0, y + by):y + by + bh, max(0, x + bx):x + bx + bw]

    name, text = box(NAME_BOX), cv2.cvtColor(cv2.cvtColor(box(TEXT_BOX), cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
    if not name.size or not text.size:
        return "", ""
    width = max(name.shape[1], text.shape[1])
    pad = lambda im: cv2.copyMakeBorder(im, 0, 12, 0, width - im.shape[1], cv2.BORDER_CONSTANT, value=(235, 235, 235))
    lines = _ocr(np.vstack([pad(name), pad(text)]), OCR_ZOOM)
    if not lines:
        return "", ""
    return lines[0], " ".join(lines[1:])


def read_progress(game: Game) -> tuple[int, int] | None:
    """How far the going challenge is ("2/6" under its picture), if it reads."""
    clock = _clock(game)
    if clock is None:
        return None
    size = _drawn(game, clock)
    bx, by, bw, bh = (round(v * size) for v in PROGRESS_FROM_GOING)
    x, y = clock.point
    return _read_fraction(game.screen[max(0, y + by):y + by + bh, max(0, x + bx):x + bx + bw], game.vision)


def _read_fraction(part: np.ndarray, vision=None) -> tuple[int, int] | None:
    """A white "8/10" on a bar: by the pictures of its digits, else by the
    OCR, the white alone first (the bar's yellow behind it confuses it)."""
    if not part.size:
        return None
    seen = _glyph_fraction(part, vision) if vision is not None else None
    if seen is not None:
        return seen
    if vision is not None and (by_digits := fraction_by_digits(part, vision.font)):
        return by_digits
    hsv = cv2.cvtColor(part, cv2.COLOR_BGR2HSV)
    white = ((hsv[..., 1] < 60) & (hsv[..., 2] > 200)).astype(np.uint8) * 255
    plain = cv2.copyMakeBorder(cv2.cvtColor(255 - white, cv2.COLOR_GRAY2BGR), 10, 10, 10, 10,
                               cv2.BORDER_CONSTANT, value=(255, 255, 255))
    return _fraction(_ocr(plain, 2.0)) or _fraction(_ocr(part, 2.0))


def note_says(part: np.ndarray, vision=None) -> str | tuple[int, int]:
    """What a note's bar says: "done" ("Completed!"), the progress (3, 10),
    or "" if it doesn't read."""
    if part is None or not part.size:
        return ""
    seen = _glyph_fraction(part, vision) if vision is not None else None
    if seen is not None:
        return seen
    if vision is not None and (said := fraction_by_digits(part, vision.font)):
        return said
    for bar in (part, part[NOTE_TITLE:]):  # (the title's lower edge, left in the cut, can hide the line under it)
        lines = _ocr(bar, 2.0)
        if _completed(lines):
            return "done"
        if said := _fraction(lines) or _read_fraction(bar, vision):
            return said
    return ""


def read_note(game: Game, wait: float = NOTE_WAIT) -> str | tuple[int, int] | None:
    """The challenge's note: "done", its progress, "" for one seen but not
    read, or ``None`` with no note."""
    part = catch_note(game, wait)
    return None if part is None else note_says(part, game.vision)


def read_score(game: Game) -> tuple[int, int] | None:
    """"Your Score": (points, most), if it reads."""
    title = _title(game)
    if title is None:
        return None
    bx, by, bw, bh = SCORE_BOX
    x, y = title.point
    screen = game.screen
    return _read_fraction(screen[max(0, y + by):y + by + bh, max(0, x + bx):x + bx + bw], game.vision)


TILE_THERE = 14  # a tile's picture against how it looked when the board was read: mean difference, at most


def _uncovered(game: Game, tile: Tile) -> bool:
    """The tile's picture shows where it was read: nothing lies over it, and
    the board is scrolled as it was then."""
    if min(tile.art.shape[:2]) < ART_HALF:  # (the challenge going: its tile was just found by its stopwatch)
        return True
    game.refresh()
    now = _picture(game.screen, tile.point, tile.size)
    return bool(now.size) and float(np.abs(_signature(now) - _signature(tile.art)).mean()) <= TILE_THERE


def _open_tile(game: Game, tile: Tile):
    """Tap the tile: its window's Start (or Trash), once it shows. Never
    tapped unless its picture shows there (another's Start may lie over it)."""
    _close_popup(game)
    _show_page(game, tile.page)
    for _ in range(2):  # once more if the tap was lost (the last window still fading)
        if not _uncovered(game, tile):
            log.warning("Clan Games: something lies over a challenge; not tapping there")
            return None
        game.tap(*tile.point)
        game.screen = None
        deadline = game.clock() + POPUP_WAIT / 2
        while game.clock() < deadline:
            game.wait(LOOK_POLL, exact=True)
            game.refresh()
            button = _popup_button(game)
            if button is not None:
                return button
    return None


def _read_sentence(screen: np.ndarray, button: tuple[int, int], trash: bool, zoom: float) -> str:
    """A challenge window's sentence alone (see :func:`read_popup`)."""
    bx, by, bw, bh = TEXT_BOX
    x, y = button[0] + bx, button[1] + by - (TRASH_LOWER if trash else 0)
    part = screen[max(0, y):max(0, y + bh), max(0, x):max(0, x + bw)]
    if not part.size:
        return ""
    return " ".join(_ocr(cv2.cvtColor(cv2.cvtColor(part, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR), zoom))


def _amount_read(tile: Tile) -> bool:
    """Its number read, and can be right (a battle's loot is in the
    thousands: "2(mOO" isn't 2)."""
    need = need_of(tile.text)
    return need is not None and (tile.kind != "loot" or need >= 1000)


def tell(game: Game, tile: Tile, memory: Memory | None) -> None:
    """Fill in what the challenge is: from memory, or its window."""
    if memory is not None and memory.recall(tile):
        return
    if tile.points is not None:
        # Looked for again first: one that's over still holds the first place as the board opens,
        # then goes, and every challenge moves up one (each was told by its neighbour's window, 26 December).
        there = _where_now(game, tile)
        if there is None:
            log.info("Clan Games: a challenge isn't where it was on the board; not told")
            return
        tile.point, tile.page = there.point, there.page
    button = _open_tile(game, tile)
    if button is None:
        log.info("Clan Games: a challenge's window didn't open")
        return
    tile.name, tile.text = read_popup(game.screen, button.point, button.name.startswith(T.CG_TRASH))
    tile.kind = classify(tile.name, tile.text, tile.unit, tile.builder)
    if tile.kind not in (None, "unit") and not _amount_read(tile):  # (a unit's is "a star": it has none)
        for zoom in AGAIN_ZOOMS:
            text = _read_sentence(game.screen, button.point, button.name.startswith(T.CG_TRASH), zoom)
            if _amount_read(replace(tile, text=text)):
                tile.text = text
                break
    log.info("Clan Games: %r (%s points): %s", tile.name or "?", tile.points, tile.kind or "not one to take")
    if memory is not None and tile.name:
        memory.keep(tile)
        if tile.kind is None and memory.learned is not None and not _never(tile.name, tile.text):
            memory.learned.keep_unknown(tile.name, tile.text, tile.points, tile.art)


def read_going(game: Game) -> tuple[str, str | None] | None:
    """The challenge going: its name and kind, from its window."""
    clock = _clock(game)
    if clock is None:
        return None
    size = _drawn(game, clock)
    middle = _off(clock.point, GOING_TO_TILE, size)
    art = _picture(game.screen, middle, size)
    tile = Tile(middle, None, art, unit=unit_on(art, _unit_pictures(game)),
                builder=is_builder_card(game.screen, middle, size), size=size)
    tell(game, tile, None)
    _close_popup(game)
    return (tile.name, tile.kind) if tile.name else None


def _where_now(game: Game, tile: Tile) -> Tile | None:
    """``tile`` where it is on the board now: a swipe back can be lost and the
    board can change, and then another challenge is where it was."""
    _close_popup(game)
    for page in (tile.page, 1 - tile.page):
        _show_page(game, page)
        for there in read_tiles(game, page=page):
            if there.points == tile.points and _same_picture(there.art, tile.art):
                return replace(tile, point=there.point, page=page)
    return None


def start(game: Game, tile: Tile, memory: Memory | None = None) -> bool:
    """Start the challenge: its Start, then its Trash shows instead. Its
    picture is looked for first, and its window's name read: Cold Weather
    Day was started for Destroy Air Sweepers (23 December). A name kept
    wrong is forgotten: the next look opens it again."""
    found = _where_now(game, tile)
    if found is None:  # (what's in view may not be what was scrolled to: from the board's top again)
        close_board(game)
        found = _where_now(game, tile) if open_board(game) else None
    if found is None:
        log.info("Clan Games: %r isn't on the board any more", tile.name or "?")
        return False
    button = _open_tile(game, found)
    if button is None:
        return False
    name, text = read_popup(game.screen, button.point, button.name.startswith(T.CG_TRASH))
    if name and tile.name and key_of(name) != key_of(tile.name) and \
            difflib.SequenceMatcher(None, _plain(name), _plain(tile.name)).ratio() < NAME_ALIKE:
        log.info("Clan Games: %r opened instead of %r: not started", name, tile.name)
        if memory is not None:
            memory.forget(tile)
        _close_popup(game)
        return False
    if not button.name.startswith(T.CG_START):
        return True  # its Trash: it's the one going already
    if tile.text and text and difflib.SequenceMatcher(None, _plain(f"{name} {text}"),
                                                       _plain(f"{tile.name} {tile.text}")).ratio() < NAME_ALIKE:
        log.warning("Clan Games: the window open is %r, not %r; not starting it", name or "?", tile.name)
        _close_popup(game)
        return False
    if not _green(game.screen, button):
        log.info("Clan Games: Start is greyed out (a challenge is going, or one was just trashed)")
        return False
    game.tap_match(button)
    game.screen = None
    return game.wait_for(T.CG_TRASH, timeout=POPUP_WAIT, interval=LOOK_POLL) is not None


def trash_going(game: Game) -> bool:
    """Trash the challenge going (its window opened from its tile)."""
    clock = _clock(game)
    if clock is None:
        return False
    middle = _off(clock.point, GOING_TO_TILE, _drawn(game, clock))
    button = _open_tile(game, Tile(middle, None, np.zeros((1, 1, 3), np.uint8)))
    if button is None or not button.name.startswith(T.CG_TRASH):
        _close_popup(game)
        return False
    return trash(game)


def _trash_expired(game: Game, tile: Tile) -> bool:
    """Out of Time offers Add Time (gems) and Trash. Only Trash is safe.
    There's no Okay: the other challenges come back in colour straight away."""
    button = _open_tile(game, tile)
    if button is None or not button.name.startswith(T.CG_TRASH):
        return False
    # The lower threshold for noticing a popup isn't enough to tap next
    # to Add Time. Check the label and its red background on this frame.
    if button.score < 0.85 or _expired_tile(game.screen) is None:
        return False
    x, y = button.point
    w, h = button.w // 2, button.h // 2
    if _red(game.screen[y - h:y + h, x - w:x + w]).mean() < 0.25 * 255:
        return False
    game.tap_match(button)
    deadline = game.clock() + POPUP_WAIT
    while game.clock() < deadline:
        game.wait(LOOK_POLL, exact=True)
        game.refresh()
        if _expired_tile(game.screen) is None and _title(game) is not None and game.find(T.CG_MEDAL):
            return True
    return False


def army_units(game: Game, wanted: list[str], pictures: dict[str, np.ndarray],
               hero_levels: dict[str, int] | None = None) -> dict[str, bool] | None:
    """Which of ``wanted`` (donate picture names, or ``HOME_HEROES``) the
    army has, from the army window (Battle, Edit Army: its rows above the
    Clan Castle's, and the hero cards left of them, told by
    ``hero_levels``); ``None`` if it couldn't be opened. The board is
    closed first."""
    from farmbot.tasks import clan

    close_board(game)
    band = clan._open_army(game)
    if band is None:
        return None
    try:
        game.refresh()
        left = band.x - ARMY_LEFT
        area = Rect(left, 0, game.size[0] - left, band.y)
        has = {name: in_army(game.screen, area, pictures[name]) for name in wanted if name in pictures}
        heroes = [name for name in wanted if name in HOME_HEROES]
        if heroes:
            shown = heroes_shown(_ocr(game.screen[:band.y, :max(0, left)], 1.0), hero_levels or {})
            has.update({name: name in shown for name in heroes})
        return has
    finally:
        clan._close_army(game)


ARMY_FRESH = 2 * 60 * 60  # s an army reading is kept


def _board_score(game: Game, memory: Memory | None,
                 minimum: tuple[int, int] | None = None) -> tuple[int, int] | None:
    """A completed challenge sets a lower bound while its medals are flying."""
    score = read_score(game)
    if memory is None:
        return score
    if score is not None and memory.first_score is None:
        memory.first_score = score[0]
    if minimum and (score is None or score[0] < minimum[0]):
        log.info("Clan Games: score %s hasn't caught up with the completed challenge; counting %d",
                 score, minimum[0])
        score = minimum if score is None else (min(minimum[0], score[1]), score[1])
    if score is None:
        if memory.score is None:
            return None
        log.info("Clan Games: the score didn't read; using the count (%d)", memory.score)
        return memory.score, 10000
    memory.score = score[0]
    return score


def _at_goal(score: tuple[int, int] | None, cfg: ClanGamesConfig, memory: Memory | None) -> bool:
    if score is None or score[0] < min(goal_of(cfg), score[1]):
        return False
    log.info("Clan Games: your score reached its goal (%d/%d, goal %d)", *score, goal_of(cfg))
    if memory is not None:
        memory.ended(gameslearn.DONE)
        memory.new_going(None)
    return True


def play(game: Game, cfg: ClanGamesConfig, builder: bool, memory: Memory | None = None, full: Collection[str] = (),
         per_battle: dict | None = None, home: bool = True, ended: Callable[[], None] | None = None,
         left: bool = False) -> Visit:
    """Look at the board (the home village showing) and start the best
    challenge the farm can do; with none, trade one in (``cfg.trade_in``).
    ``builder``, ``home``: that village's battles count (it's farmed).
    ``ended``: called from the village once the challenge that was going is
    found over, before the next is chosen (the player's own army put back).
    ``left``: the one going gets no more battles: traded in (``cfg.trade_in``)."""
    visit = Visit()
    _scroll.update(page=0, swipe=None)
    if not ready(game):
        log.warning("Clan Games: pictures missing; see Pictures")
        return Visit(wait=6 * 60 * 60)
    if not open_board(game):
        log.info("Clan Games: the board didn't open (no event button or caravan in view)")
        return visit
    try:
        previous = memory.score if memory is not None else None
        score = _board_score(game, memory)
        if _at_goal(score, cfg, memory):
            return Visit(capped=True, wait=24 * 60 * 60)
        # The alternatives stay grey after expiry. The Out of Time popup
        # has a stopwatch of its own, so check the tile first.
        expired = _expired_tile(game.screen) if game.screen is not None else None
        active = expired is None and going(game)
        done = read_progress(game) if active else None
        remembered = memory is not None and memory.going is not None
        finished = False
        minimum = None
        if expired is not None:
            log.info("Clan Games: the challenge is out of time")
            if memory is not None:
                memory.ended(gameslearn.TIMED_OUT, "its time ran out")
                memory.new_going(None)
            if not cfg.trade_in:
                log.info("Clan Games: trading in is off; leaving the expired challenge alone")
                return visit
            if not _trash_expired(game, expired):
                log.warning("Clan Games: couldn't confirm the board is free after expiry; looking again later")
                return Visit(wait=TRASH_WAIT)
            log.info("Clan Games: trashed the expired challenge")
        elif active or remembered:
            # Coloured alternatives mean the challenge ended, even if the
            # stopwatch is still there. Grey ones alone don't prove expiry.
            if not ((done and done[0] >= done[1]) or game.find_all(T.CG_MEDAL)):
                if not active:
                    log.info("Clan Games: no other challenge can be started: %r is taken to be going still",
                             memory.going[0])
                    _keep_board(game)
                return _while_going(game, cfg, memory, done, score, full, left)
            log.info("Clan Games: %r is done: its points go to your score",
                     memory.going[0] if remembered else "the challenge")
            if memory is not None:
                if active and score is not None and previous is not None and memory.going_points:
                    # The animation can finish before the first read. Count
                    # from the saved score, in case the second read fails.
                    memory.score = min(score[1], max(score[0], previous + memory.going_points))
                    minimum = memory.score, score[1]
                if active:
                    memory.ended(gameslearn.DONE)
                    memory.new_going(None)
                else:
                    _over(memory, score)
            finished = True
            game.wait(MEDALS_WAIT)

        # Restore the player's army once, before choosing a replacement.
        if active or (ended is not None and (finished or expired is not None)):
            close_board(game)
            if ended is not None:
                ended()
            if not open_board(game):
                return visit
        elif finished:
            game.refresh()
        if finished:
            score = _board_score(game, memory, minimum)
            if _at_goal(score, cfg, memory):
                return Visit(capped=True, wait=24 * 60 * 60)
            if going(game):
                return _while_going(game, cfg, memory, read_progress(game), score, full, left)
        return _from_board(game, cfg, builder, memory, full, per_battle, finished, visit, home)
    finally:
        close_board(game)


BOARD_SCREENS = Path("screens/clan_games")  # the last few boards whose going challenge wasn't found, for a look later


def _keep_board(game: Game) -> None:
    from farmbot.tasks.village import _keep_screen
    _keep_screen(BOARD_SCREENS, game.screen)


def _over(memory: Memory, score: tuple[int, int] | None) -> None:
    """The challenge that was going isn't on the board any more: done, or
    its time ran out (the score then is what it was when it started)."""
    was = memory.attempt.get("score") if memory.attempt is not None else None
    if score is not None and was is not None and score[0] <= was and memory.completed is False:
        memory.ended(gameslearn.TIMED_OUT, "its time ran out" if memory.progress is None else
                     f"its time ran out at {memory.progress}")
    else:
        memory.ended(gameslearn.DONE)
    if score is not None:
        memory.score = score[0]
    memory.new_going(None)


def _while_going(game: Game, cfg, memory: Memory | None, done: tuple[int, int] | None,
                 score: tuple[int, int] | None, full=(), left: bool = False) -> Visit:
    """A challenge is going: kept on, or traded in when it's stuck or its
    village isn't farmed any more (``left``)."""
    kept = memory.going if memory is not None and memory.sure else None
    what = kept or read_going(game)
    if what and memory is not None and memory.going is not None and \
            key_of(what[0], memory.learned) == key_of(memory.going[0], memory.learned):
        what = (memory.going[0], what[1])  # (the same, read a little differently: its points are kept)
    if memory is not None:
        if what and what != memory.going:
            if memory.attempt is not None and memory.attempt["key"] != key_of(what[0], memory.learned):
                memory.ended(gameslearn.TRASHED, f"{what[0]!r} is going instead")
            memory.new_going(what)  # (another than was kept: its points aren't known)
        memory.sure = what is not None  # a missed read doesn't erase the name or confirm a stale one
    name, kind = what or ("", None)
    if memory is not None and done is not None:
        if done[0] > (memory.progress or 0):
            memory.idle = 0  # (it went on: its note was missed)
        memory.progress = done[0]
    if memory is not None:
        memory.unread = done is None and memory.idle >= stuck_after(cfg) > 0
    stuck = stuck_after(cfg, memory)
    if memory is not None and memory.unread and memory.idle < stuck:
        log.info("Clan Games: %r: no note in %d battles, but how far it is doesn't read: kept until %d",
                 name or "?", memory.idle, stuck)
    if cfg.trade_in and memory is not None and (left or stuck and memory.idle >= stuck):
        why = "its village is done for now" if left else f"no progress in {memory.idle} of its battles"
        if trash_going(game):
            log.info("Clan Games: traded in %r: %s", name or "the challenge", why)
            memory.ended(gameslearn.TRASHED if left else gameslearn.STUCK, why, TRASH_WAIT)
            memory.new_going(None)
            return Visit(traded=True, wait=TRASH_WAIT)
        log.info("Clan Games: couldn't trade in %r (%s)", name or "?", why)
    log.info("Clan Games: %s is going%s%s", repr(name) if name else "a challenge",
             f", {done[0]}/{done[1]} done" if done else "", f" (score {score[0]}/{score[1]})" if score else "")
    return Visit(going=True, wait=LOOK_EVERY, kind=kind, name=name)


def _from_board(game: Game, cfg, builder: bool, memory: Memory | None, full, per_battle: dict | None,
                finished: bool, visit: Visit, home: bool = True) -> Visit:
    """None going: start the best challenge on the board, or trade one in. ``finished``: one
    was just done (one the farm can't do may be cleared out first); ``visit``: returned when
    nothing happens."""
    tiles = read_board(game)
    if not tiles:
        log.info("Clan Games: no challenge can be started now (one was trashed lately?)")
        return Visit(wait=TRASH_WAIT)
    pictures = _unit_pictures(game)
    for tile in tiles:
        tile.unit = unit_on(tile.art, pictures)
    chosen = _choose(game, tiles, builder, memory, pictures, full, per_battle, home=home)
    # (One for a village that's done for now is kept for another day: it isn't one the farm can't do.)
    boat = builder or not home
    cant = [t for t in tiles if t.name and cant_do(t, boat, memory)]
    others = [t for t in tiles if t is not chosen and t.name and not cant_do(t, boat, memory)]
    least = getattr(cfg, "least_rate", 0.0)
    if chosen is not None and cfg.trade_in and least and not (memory is not None and memory.poor):
        best = rate(chosen, per_battle)
        if best < least:
            swap = max(cant, key=lambda t: t.points or 0) if cant else min(
                [t for t in tiles if t.name], key=lambda t: rate(t, per_battle), default=chosen)
            if open_board(game) and start(game, swap, memory) and trash(game):
                log.info("Clan Games: the best challenge, %r, is worth %d points a battle: traded in %r for a new "
                         "one", chosen.name, best, swap.name)
                if memory is not None:
                    memory.poor = True  # (the best one is taken next time, whatever it's worth)
                return Visit(traded=True, wait=TRASH_WAIT)
            log.info("Clan Games: couldn't trade in %r", swap.name)
    if (chosen is not None and finished and cant and cfg.trade_in and getattr(cfg, "clear_out", False)
            and len(others) < CLEAR_OUT_BELOW):
        # One the farm can't do takes a place on the board for good: traded in, a new one comes in
        # (none can start for 10 minutes then; the best one is started after).
        swap = max(cant, key=lambda t: t.points or 0)
        if open_board(game) and start(game, swap, memory) and trash(game):
            log.info("Clan Games: traded in %r (one the farm can't do) for a new challenge; %r next",
                     swap.name, chosen.name)
            return Visit(traded=True, wait=TRASH_WAIT)
        log.info("Clan Games: couldn't trade in %r", swap.name)
    if chosen is not None:
        if not open_board(game):  # (closed for the army window)
            return visit
        if start(game, chosen, memory):
            log.info("Clan Games: started %r for %s points", chosen.name or chosen.unit, chosen.points)
            if memory is not None:
                memory.new_going((chosen.name, chosen.kind), chosen.points)
                memory.began(chosen)
                memory.sure, memory.poor = True, False
            return Visit(started=chosen.name or chosen.unit or "?", wait=LOOK_EVERY, kind=chosen.kind,
                         name=chosen.name)
        log.info("Clan Games: %r didn't start", chosen.name)
        return replace(visit, wait=UNSURE_WAIT)
    if not cfg.trade_in:
        log.info("Clan Games: none of the challenges is one the farm can do; looking again later")
        return visit
    if not all(t.name for t in tiles):  # one wasn't read: it may be doable, so nothing is thrown away
        log.info("Clan Games: not every challenge could be read; looking again later")
        return visit
    if not open_board(game):
        return visit
    useless = tiles if home and builder else cant  # (the rest can be done once their village is farmed again)
    if not useless:
        log.info("Clan Games: no challenge for the village being farmed; looking again later")
        return visit
    swap = min(useless, key=lambda t: t.points or 0)
    if start(game, swap, memory) and trash(game):
        log.info("Clan Games: traded in %r (none could be done) for a new challenge", swap.name or "?")
        return Visit(traded=True, wait=TRASH_WAIT)
    log.info("Clan Games: couldn't trade a challenge in")
    return visit


def swap_out(game: Game, cfg: ClanGamesConfig, memory: Memory | None = None) -> bool:
    """Trash a challenge the farm can't do, none being started after it (the bot is stopping):
    the one with the most points. True if one was."""
    _scroll.update(page=0, swipe=None)
    if not ready(game) or not open_board(game):
        return False
    try:
        if going(game):
            log.info("Clan Games: a challenge is going: nothing is trashed for the next run")
            return False
        tiles = read_board(game)
        pictures = _unit_pictures(game)
        for tile in tiles:
            tile.unit = unit_on(tile.art, pictures)
            tell(game, tile, memory)
            _name_unit(tile, pictures)
        _close_popup(game)
        # (A unit the army hasn't today may be in it by then: only what's never done.)
        cant = [t for t in tiles if t.name and not t.kind]
        if not cant:
            log.info("Clan Games: nothing on the board to trash for the next run")
            return False
        swap = max(cant, key=lambda t: t.points or 0)
        if start(game, swap) and trash(game):
            log.info("Clan Games: trashed %r (one the farm can't do): a new one for the next run", swap.name)
            return True
        log.info("Clan Games: couldn't trash %r", swap.name)
        return False
    finally:
        close_board(game)


def rate(tile: Tile, per_battle: dict | None = None) -> float:
    """Points a battle, by ``WORTH`` and :func:`battles_for`."""
    return (tile.points or 0) * WORTH.get(tile.kind or "", 0.8) / battles_for(tile, per_battle)


def _army_has(tile: Tile, army: dict[str, bool], memory: Memory | None) -> bool:
    """The unit the challenge asks for is in the army; a hero: in the last two battles."""
    if tile.kind == "walls":
        return any(army.get(u, False) for u in WALL_BREAKERS)
    if tile.unit and tile.unit not in HOME_HEROES:
        return army.get(tile.unit, False)
    # A recent deployment also identifies a hero whose portrait or level
    # can't be distinguished in the army window.
    return bool(tile.unit and army.get(tile.unit)) or (
        memory is not None and hero_in(tile.name, tile.text) in memory.heroes)


def cant_do(tile: Tile, builder: bool, memory: Memory | None) -> bool:
    """A challenge the farm can't do: not one to take, Builder Base battles
    while the builder base isn't farmed, or a unit the army hasn't (as
    last looked at): for walls, anything that breaks them."""
    if not tile.kind or (tile.kind == "builder" and not builder):
        return True
    if tile.kind in ("unit", "walls"):
        return memory is None or not _army_has(tile, memory.army, memory)
    return False


def _choose(game: Game, tiles: list[Tile], builder: bool, memory: Memory | None,
            pictures: dict[str, np.ndarray], full=(), per_battle: dict | None = None,
            home: bool = True) -> Tile | None:
    """The challenge to start, of those the farm can do: the most points
    for the minutes it takes (:func:`per_minute`). Each is
    opened (or recalled) only as needed, best first."""
    def worth(tile: Tile, kind: str | None) -> float:
        return (tile.points or 0) * WORTH.get(kind or "", 0.8)

    # Those in view first (the board is left where it was read last), so it scrolls once at most.
    here = _scroll["page"]
    def guess(tile: Tile) -> str | None:  # (its kind before it's opened)
        return "unit" if tile.unit else "builder" if tile.builder else None

    for tile in sorted(tiles, key=lambda t: (t.page != here, -worth(t, guess(t)))):
        tell(game, tile, memory)
        _name_unit(tile, pictures)
    _close_popup(game)
    doable = [t for t in tiles if t.kind and (builder if t.kind == "builder" else home)]
    if memory is not None and memory.learned is not None:
        memory.learned.refresh()
    rates = {id(t): per_minute(t, memory, per_battle) for t in doable}
    doable.sort(key=lambda t: -rates[id(t)])
    log.debug("Clan Games: points a minute: %s", ", ".join(f"{t.name!r} {rates[id(t)]:.0f}" for t in doable))
    units = [t.unit for t in doable if t.kind == "unit" and t.unit
             and (t.unit not in HOME_HEROES or (memory is not None and t.unit in memory.hero_levels))]
    if any(t.kind == "walls" for t in doable):
        units += [u for u in WALL_BREAKERS if u not in units]
    has: dict[str, bool] = {}
    if units:
        fresh = memory is not None and memory.army_read is not None and game.clock() - memory.army_read < ARMY_FRESH
        if fresh and all(u in memory.army for u in units):
            has = memory.army
        else:
            read = army_units(game, units, pictures, memory.hero_levels if memory is not None else None)
            if read is not None:
                has = read
                if memory is not None:
                    memory.army.update(read)
                    memory.army_read = game.clock()
            log.info("Clan Games: the army has %s", ", ".join(u for u, there in has.items() if there) or "none of "
                     + ", ".join(units))
    for tile in doable:
        if tile.kind in ("unit", "walls") and not _army_has(tile, has, memory):
            continue
        return tile
    return None


# -- rewards ---------------------------------------------------------------
def collect_rewards(game: Game) -> bool | None:
    """Pick a reward from each tier the clan unlocked (the Rewards tab,
    once the games are over). True once picked, False if there was none
    to pick, ``None`` if it couldn't be done (each step is saved to logs/)."""
    from farmbot import wordbuttons

    if not (game.has(T.CG_TITLE) and game.has(T.CG_REWARDS_TAB)):
        return None
    if not open_board(game):
        log.info("Clan Games rewards: the board didn't open")
        return None
    try:
        game.click(T.CG_REWARDS_TAB)
        game.wait(REWARD_TAP_WAIT)
        _save(game, "rewards")
        screen = game.refresh()
        infos = game.find_all(T.CG_INFO, threshold=REWARD_SURE) if game.has(T.CG_INFO) else []
        # The rewards: tiles in colour in the tiers' columns, found from their
        # "i"s and from colour along the same rows.
        rows = sorted({round(m.y / 20) * 20 for m in infos})
        columns = sorted({round(m.x / 20) * 20 for m in infos})
        tiers: list[list[tuple[int, int]]] = []
        for cx in columns:
            rewards = [(cx - 35, ry + 35) for ry in rows if _colourful(screen, cx - 35, ry + 35) >= COLOURFUL]
            if rewards:
                tiers.append(rewards)
        if not tiers:
            log.info("Clan Games rewards: none to pick (or not told apart: see logs/)")
            return False
        picked = 0
        for x, y in reward_picks(screen, infos, tiers):
            game.tap(x, y)
            game.wait(REWARD_TAP_WAIT)
            found = wordbuttons.read(game.refresh())
            for rect, text in found:
                if wordbuttons._plain(text) in CONFIRM_WORDS:
                    game.tap(rect.x + rect.w // 2, rect.y + rect.h // 2)
                    game.wait(REWARD_TAP_WAIT)
                    break
            picked += 1
        _save(game, "rewards_after")
        log.info("Clan Games rewards: picked %d (check them in the game: these screens are new to the bot)", picked)
        return True
    finally:
        close_board(game)
