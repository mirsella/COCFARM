"""Filling the clan's war bases (their war Clan Castles) on preparation day.

From the home village the war button opens the war; on preparation day it
shows the clan's own map. A tapped base's panel says what's in its war Clan
Castle ("15/55", a bar, and a card for each kind of unit with how many), has
a Donate button (Request on the account's own base), and arrows that step
through every base. Donate opens the same window as in clan chat, troops
only, elsewhere on the screen (``WAR``); it stays open while the arrows step
on, so the whole clan is gone through in one pass, from the first base down.

Each base gets the army picked for it (``war.donate_army``, or the one for
its castle's room, ``war.donate_presets``), one entry after another, less
what's in it already, whoever gave it: with an Ice Golem, a Furnace, an Ice
Golem and Archers picked, a base holding an Ice Golem gets the Furnace, one
more Ice Golem, and Archers in the room left. What doesn't fit is passed
over. Full bases aren't opened.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

import cv2
import numpy as np

from farmbot.castle import parse_entry
from farmbot.config import WarConfig
from farmbot.game import Game, T
from farmbot.geometry import Rect
from farmbot.tasks import donate, war
from farmbot.text import TextStyle, segment
from farmbot.units import BY_NAME

log = logging.getLogger(__name__)

# The donate window over the war map, in bot coordinates with its title at 212.
WAR = donate.Layout(title_y=212, troop_rows=((298, 410), (418, 530)), panel_x=(205, 972), gap=(181, 191, 198),
                    counters=((850, 266, 124, 28),))  # "Donate Reinforcements: 1/60" (units given by this account)

# On a base's panel.
FILL_TEXT = Rect(495, 732, 50, 26)  # "15/55"
FILL_BAR = Rect(549, 741, 117, 9)  # the bar right of it: green as far as it's full
FILL_STYLES = (TextStyle(), TextStyle(min_value=170, min_area=4))
READ = 0.65  # a character's likeness to be taken as read
ROOMS = range(10, 101, 5)  # a Clan Castle's troop space
SLOTS = Rect(340, 780, 495, 112)  # the cards of what's inside
SLOT_W = (72, 90)  # px: a card's width
SLOT_HEAD = 20  # px: the coloured strip at a card's top, with its "x2"
SLOT_EDGE = 4  # px of it at its foot, under the text: all in colour
SAME_SLOT = 0.6  # picture likeness to name a card

DONATE_AREA = Rect(330, 720, 180, 55)  # where the panel's Donate button is
MAP_SPOT = (596, 602)  # bare map between the donate window and the panel: a tap there closes both
OPEN_TIMEOUT = 3  # s for the donate window to open
OPEN_POLL = 0.2
CLOSE_WAIT = 0.8
GREEN = 60  # mean saturation of a Donate button that can be tapped at least (grey: next to none)
MOST_REOPENED = 5  # times a panel that closed is opened again in one visit


@dataclass(frozen=True)
class Fill:
    """What a war base's Clan Castle holds, in housing space."""

    given: int
    room: int

    @property
    def full(self) -> bool:
        return self.given >= self.room


class NotPreparationDay(Exception):
    """The war isn't on its preparation day: nothing can be donated."""


class NotInWar(Exception):
    """It's preparation day, but this account isn't in the war (the game lets
    it watch only): nothing to donate to until the next one."""


# -- a base's panel ----------------------------------------------------------
def bar_share(screen: np.ndarray) -> float:
    """How far the panel's bar is green, 0 to 1."""
    r = FILL_BAR
    hsv = cv2.cvtColor(screen[r.y:r.y + r.h, r.x:r.x + r.w], cv2.COLOR_BGR2HSV)
    green = (hsv[..., 0] >= 30) & (hsv[..., 0] <= 80) & (hsv[..., 1] > 130) & (hsv[..., 2] > 90)
    return float((green.mean(axis=0) > 0.5).mean())


def read_fill(game: Game, screen: np.ndarray) -> Fill | None:
    """The base's "15/55", or ``None`` if its room can't be read. What's
    given is taken from the bar where the text's digits aren't sure."""
    digits, slash = game.vision.font("fonts/army"), game.vision.font(donate.ROOM_FONT)
    for style in FILL_STYLES:
        read = []
        for piece in segment(screen, FILL_TEXT, style):
            name, score = slash.classify(piece)
            if name != "slash":  # (its font hasn't every digit)
                name, score = max((name, score), digits.classify(piece), key=lambda r: r[1])
            read.append((name if score >= READ else "?"))
        if read.count("slash") != 1:
            continue
        at = read.index("slash")
        given, room = "".join(read[:at]), "".join(read[at + 1:])
        if not room.isdigit() or int(room) not in ROOMS:
            continue
        by_bar = round(bar_share(screen) * int(room))
        # (the two agree to a few px of the bar; a misread digit doesn't)
        if given.isdigit() and abs(int(given) - by_bar) <= 3:
            by_bar = int(given)
        return Fill(by_bar, int(room))
    return None


def _slots(screen: np.ndarray) -> list[tuple[int, int]]:
    """Left and right edge of each card of what's inside: under its coloured
    strip (blue, or red for a super troop); an empty place is a dashed line."""
    r = SLOTS
    strip = cv2.cvtColor(screen[r.y + SLOT_HEAD - SLOT_EDGE:r.y + SLOT_HEAD, r.x:r.x + r.w], cv2.COLOR_BGR2HSV)
    out, start = [], None
    for x, lit in enumerate(np.append((strip[..., 1] > 110).mean(axis=0) > 0.5, False)):
        if lit and start is None:
            start = x
        elif not lit and start is not None:
            if SLOT_W[0] <= x - start <= SLOT_W[1]:
                out.append((r.x + start, r.x + x))
            start = None
    return out


def inside(game: Game, screen: np.ndarray, pictures: Sequence[tuple[str, np.ndarray]]) -> dict[str, int]:
    """The units in the base's castle and how many of each, whoever gave
    them, as far as their cards can be told."""
    font = game.vision.font("fonts/army")
    out: dict[str, int] = {}
    for left, right in _slots(screen):
        card = cv2.cvtColor(screen[SLOTS.y + SLOT_HEAD:SLOTS.y + SLOTS.h, left:right], cv2.COLOR_BGR2GRAY)
        name = _name_slot(card, pictures)
        if name is None:
            continue
        head = segment(screen, Rect(left, SLOTS.y, right - left, SLOT_HEAD + 2))
        read = [font.classify(piece) for piece in head[1:]]  # (the first is the "x")
        count = "".join(char for char, score in read if score >= READ)
        out[name] = out.get(name, 0) + (int(count) if count.isdigit() and len(count) == len(read) else 1)
    return out


def _name_slot(card: np.ndarray, pictures: Sequence[tuple[str, np.ndarray]]) -> str | None:
    best, best_score = None, SAME_SLOT
    for name, picture in pictures:
        for scale in (0.84, 0.9, 0.96, 1.0):
            w = int(card.shape[1] * scale)
            h = int(picture.shape[0] * w / picture.shape[1])
            if h > card.shape[0]:
                continue
            score = float(cv2.matchTemplate(card, cv2.resize(picture, (w, h)), cv2.TM_CCOEFF_NORMED).max())
            if score > best_score:
                best, best_score = name, score
    return best


# -- what to give ------------------------------------------------------------
Army = list[tuple[str, int | None]]  # units and counts (None: as many as fit), in the order given


def army_for(cfg: WarConfig, room: int | None) -> Army:
    """The army picked for a base with ``room`` troop space (``None``: not read)."""
    entries = cfg.donate_army
    if cfg.donate_by == "room" and room is not None:
        entries = cfg.donate_presets.get(str(room), entries)
    return [entry for entry in map(parse_entry, entries) if entry and BY_NAME[entry[0]].kind == "troop"]


def still_wanted(army: Army, has: dict[str, int]) -> Army:
    """``army`` less what the base holds already, the first entries first."""
    left, out = dict(has), []
    for name, n in army:
        if n is not None:
            there = min(n, left.get(name, 0))
            left[name] = left.get(name, 0) - there
            n -= there
        if n != 0:
            out.append((name, n))
    return out


# -- the map -----------------------------------------------------------------
def donate_button(game: Game):
    """The panel's Donate button, or None (the account's own base has
    Request there)."""
    return game.find(T.WAR_DONATE, region=game.region(DONATE_AREA))


def can_donate(screen: np.ndarray, button) -> bool:
    """Whether the Donate button is green (grey: the base is full, or this
    account can't give to it)."""
    patch = screen[button.y - 12:button.y + 12, button.x - 60:button.x + 60]
    return float(cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)[..., 1].mean()) > GREEN


def _window_open(game: Game) -> bool:
    return game.find(T.DONATE_WINDOW) is not None


def _open_window(game: Game) -> bool:
    """The donate window of the base whose panel shows."""
    if _window_open(game):
        return True
    button = donate_button(game)
    if button is None:
        return False
    game.tap_match(button)
    game.screen = None
    return bool(game.wait_for(T.DONATE_WINDOW, timeout=OPEN_TIMEOUT, interval=OPEN_POLL))


def show_home_map(game: Game) -> None:
    """The clan's own side of the map."""
    if game.best_score(T.WAR_TO_HOME) > game.best_score(T.WAR_TO_ENEMY) and game.click(T.WAR_TO_HOME):
        game.wait(war.MAP_SWITCH_WAIT, exact=True)
        game.refresh()


def _nothing_fits(game: Game, pictures: Sequence[tuple[str, np.ndarray]], dy: int, name: str) -> bool:
    """Before giving ``name``: its card brought on show if the row was left
    past it (the base before leaves it part way along too). True if every
    card on show is grey: the base is full, or the window closed."""
    def cards() -> list[donate.DonateCard]:
        screen = game.refresh()
        return donate.read_cards(screen, WAR.troop_rows, pictures, dy, WAR)

    if not _window_open(game):
        return True
    shown = cards()
    if any(c.name == name for c in shown):
        return not any(c.available for c in shown)
    donate._flick_along(game, WAR.troop_rows, dy, back=True, win=WAR)
    return not any(c.available for c in cards())


def give(game: Game, cfg: WarConfig, base: int, pictures: Sequence[tuple[str, np.ndarray]],
         dry_run: bool = False) -> int:
    """Fill the base whose panel shows, as far as there's anything to give
    it. Returns the units given."""
    screen = game.screen if game.screen is not None else game.refresh()
    button = donate_button(game)
    if button is None:
        log.info("War base %d: no Donate button (your own base)", base)
        return 0
    fill = read_fill(game, screen)
    if fill is not None and fill.full:
        log.info("War base %d: full (%d/%d)", base, fill.given, fill.room)
        return 0
    if not can_donate(screen, button):
        log.info("War base %d: its Donate button is grey: this account can't give to it", base)
        return 0
    has = inside(game, screen, pictures) if fill is None or fill.given else {}
    army = army_for(cfg, fill.room if fill else None)
    wanted = still_wanted(army, has)
    holds = (f"{fill.given}/{fill.room}" if fill else "fill not read") + (
        f", holds {', '.join(f'{n} {name}' for name, n in has.items())}" if has else "")
    if not wanted:
        log.info("War base %d: %s: has what's picked already", base, holds)
        return 0
    log.info("War base %d: %s: to give: %s", base, holds, ", ".join(
        name if n is None else f"{n} {name}" for name, n in wanted))
    if dry_run:
        return 0
    if not _open_window(game):
        log.info("War base %d: its donate window didn't open", base)
        return 0
    dy = donate.wait_for_cards(game, WAR)
    if dy is None:
        return 0
    if donate.pays_with_gems(game.screen, donate.read_cards(game.screen, WAR.troop_rows, pictures, dy, WAR)):
        raise war.WarError("the donate window is set to pay with gems: not donating (switch it back to elixir)")
    given = 0
    try:
        # One unit at a time: given together, one whose card comes first in the row would go
        # before one picked ahead of it (the Archers would take the Ice Golems' room).
        for name, n in wanted:
            if given >= donate.MAX_TAPS or _nothing_fits(game, pictures, dy, name):
                continue
            given += donate._give(game, WAR.troop_rows, [name], False, pictures, donate.MAX_TAPS - given,
                                  {name: n}, win=WAR)
    except donate.Refused as refused:
        given += refused.given
        log.info("War base %d: the game turned a unit down (others filled it, or no more can be given)", base)
    after = read_fill(game, game.refresh())
    if after is not None:
        log.info("War base %d: now %d/%d", base, after.given, after.room)
    return given


def _to_base(game: Game, base: int) -> None:
    """The panel of base ``base``, from the war map however it is: a panel
    opened, stepped to the first base, then down."""
    if not war.open_panel(game):
        raise war.WarError("no base's panel opened on the clan's war map")
    for _ in range(war.MOST_BASES):
        if not war.step(game, war.PREVIOUS):
            break
    war.go_to(game, 1, base)


def donate_to_all(game: Game, cfg: WarConfig, dry_run: bool = False) -> int:
    """Fill every war base of the clan, from the home village and back to
    it. Returns the units given. Raises :class:`NotPreparationDay` when the
    war isn't on it, :class:`NotInWar` when this account isn't in it. ``dry_run``: looks at every base, gives nothing."""
    if not cfg.donate_army and not (cfg.donate_by == "room" and any(cfg.donate_presets.values())):
        return 0
    pictures = donate._pictures(str(Path(game.vision.library.root) / T.DONATE_ITEM_DIR))
    total = bases = 0
    try:
        if not war.open_war(game, any_day=True):
            raise war.WarError("the war didn't open")
        if game.find(T.WAR_PREPARATION_DAY) is None:
            log.info("War donations: it isn't preparation day")
            raise NotPreparationDay
        if game.find(T.WAR_SPECTATOR) is not None:
            log.info("War donations: this account isn't in the war (War Spectator), and only those in it can donate")
            raise NotInWar
        show_home_map(game)
        _to_base(game, 1)
        reopened = 0
        for base in range(1, war.MOST_BASES + 1):
            given = give(game, cfg, base, pictures, dry_run)
            total += given
            bases += given > 0
            game.refresh()
            if not war.panel_open(game):
                reopened += 1
                if reopened > MOST_REOPENED:
                    raise war.WarError(f"base {base}'s panel keeps closing")
                log.info("War base %d: its panel closed: opened again", base)
                _to_base(game, base)
            if not war.step(game, war.NEXT):
                break
    finally:
        if _window_open(game) or war.panel_open(game):
            game.tap(*MAP_SPOT)
            game.wait(CLOSE_WAIT, exact=True)
        war.leave(game)
    if total:
        log.info("War donations: %d unit(s) to %d base(s)", total, bases)
    return total
