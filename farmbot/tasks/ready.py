"""A look at the army before a war or ranked attack, which can't be taken back.

From the home village (Battle, Edit Army) the army window says all there is
to know, and nothing in it is tapped: how full the troops', spells' and siege
machines' rows are and how many heroes are in, by their "n/m" labels; the
units, by their cards; and whether the Clan Castle holds anything. The
castle's own labels don't say that: they count what was asked for too
("45/45" with nothing there), and only the cards of what has come are in
colour, the others are faded.

Whatever can't be read is None ("not known"), and never keeps an attack from
being made.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import cv2
import numpy as np

from farmbot import strategies
from farmbot import army as units
from farmbot.game import T
from farmbot.geometry import Rect
from farmbot.tasks import army

if TYPE_CHECKING:
    from farmbot.config import AttackConfig
    from farmbot.game import Game
    from farmbot.vision import Match

log = logging.getLogger(__name__)

READ_TRIES = 2  # looks at a window whose labels can't be read (it may still be sliding in)
READ_GAP = 0.7  # s between them
# Room left that says a row is part empty (less may be all its units leave: 37 Valkyries fill 296 of 300).
TROOP_ROOM_LEFT = 0.05  # of the troops' room
SPELL_ROOM_LEFT = 1  # spaces
CASTLE_CARDS = Rect(-14, 22, 360, 84)  # the Clan Castle's cards, from the middle of its row's first icon: x, y, w, h
CASTLE_LABELS = (12, 260)  # its labels ("45/45", "3/3", "1/1"): this far above or below that icon, this far right of it
LIT = 215  # brighter than any faded card (162 at most)
LIT_SHARE = 0.03  # of the cards' pixels that bright: some are in colour (none: 0.01; one of seven: 0.08; all: 0.40)
BAT_SPELL = 26000028
ALWAYS_CAST = ("Totem Spell", "Revive Spell")  # whichever spells are picked (attack.spells_to_cast)


@dataclass(frozen=True)
class Look:
    """What the army window showed; None, or a row that isn't in ``rows``: not known."""

    rows: dict[str, tuple[int, int]] = field(default_factory=dict)  # "troop", "spell", "siege", "hero": n of m
    units: tuple[tuple[int, int], ...] | None = None  # (id, count) of the troops, spells and siege machines
    asleep: bool = False  # a super troop in it isn't active (its card says Activate)
    castle: bool | None = None  # whether the Clan Castle holds anything
    unmade: str = ""  # the army it was to be, if the bot couldn't make it (told by the bot)

    def part_empty(self, row: str) -> bool:
        """Whether the ``row`` is known to have room for more."""
        if row not in self.rows:
            return False
        n, room = self.rows[row]
        return room - n > (SPELL_ROOM_LEFT if row == "spell" else TROOP_ROOM_LEFT * room)

    def differs(self, other: Look) -> bool:
        """Whether this is known to be another army than ``other``, or less of
        it (heroes and Clan Castle left out: they come and go by themselves)."""
        if self.units is not None and other.units is not None:
            return sorted(self.units) != sorted(other.units)
        return any(self.rows[row][0] < other.rows[row][0] for row in army.ROWS
                   if row in self.rows and row in other.rows)

    def missing(self) -> list[str]:
        """What's known to be missing, in words."""
        out = []
        if self.unmade:
            out.append(f"its own army \"{self.unmade}\" couldn't be made")
        if self.part_empty("troop"):
            out.append("only {} of {} troop spaces are filled".format(*self.rows["troop"]))
        if self.asleep:
            out.append("a super troop in it isn't active (its card says Activate)")
        if self.part_empty("spell"):
            out.append("only {} of {} spell spaces are filled".format(*self.rows["spell"]))
        if self.rows.get("siege", (1, 1))[0] == 0:
            out.append("no siege machine")
        heroes, room = self.rows.get("hero", (0, 0))
        if heroes < room:
            out.append(f"only {heroes} of {room} heroes (the others are being upgraded, or not picked)")
        if self.castle is False:
            out.append("the Clan Castle is empty")
        return out

    def left_out(self, attack: AttackConfig) -> list[str]:
        """What it holds that a battle fought with ``attack`` doesn't make use of, in words."""
        held = [unit for unit, _ in self.units or ()]
        out = []
        if not attack.use_siege and any(units.kind_of(unit) == "siege" for unit in held):
            out.append("the siege machine stays in the bar: Use siege machines is off")
        if attack.spells == "bat" and BAT_SPELL not in held and any(
                units.kind_of(unit) == "spell" and units.name_of(unit) not in ALWAYS_CAST for unit in held):
            out.append("it has no Bat Spells, and Spells to cast is Bat Spells only: the others stay in the bar")
        strategy = strategies.matching(attack)
        troops = [units.name_of(unit) for unit in held if units.kind_of(unit) == "troop"]
        if strategy is not None and strategy.kind == strategies.WAR and troops and not any(
                name in strategy.army for name in troops):
            out.append(f"it isn't the army for \"{strategy.name}\" (train: {strategy.army})")
        return out

    def __str__(self) -> str:
        names = {"troop": "troops", "spell": "spells", "siege": "siege machines", "hero": "heroes"}
        rows = [f"{names[row]} {'{}/{}'.format(*self.rows[row]) if row in self.rows else 'not read'}" for row in names]
        castle = {None: "not read", True: "holds something", False: "empty"}[self.castle]
        return ", ".join(rows + [f"Clan Castle {castle}"])


def look(game: Game) -> Look | None:
    """The army, looked at from the home village and back to it. None if the
    army window didn't open."""
    from farmbot.tasks import clan

    if clan._open_army(game) is None:
        return None
    try:
        return read(game)
    finally:
        clan._close_army(game)


def read(game: Game) -> Look:
    """The army window as it shows now (nothing is tapped; a row with more cards than fit is swiped along)."""
    for tries in range(READ_TRIES):
        try:
            screen, _, labels, _ = army._layout(game)
            break
        except (army.ArmyReadError, cv2.error, ArithmeticError, LookupError, ValueError) as exc:
            log.info("The army window can't be read (%s)", exc)
            if tries < READ_TRIES - 1:
                game.wait(READ_GAP)
    else:
        return Look()
    found = _glyphs(screen, game)
    asleep = bool(game.has(T.SUPER_ACTIVATE) and game.find(T.SUPER_ACTIVATE))
    castle = holds(screen, game.find(T.CASTLE_ROW), found)
    # (A label counts only as its digits read: the OCR alone takes one for another now and then.)
    rows = {row: (n, room) for row, (rect, n, room) in labels.items()
            if 0 <= n <= room and room and any((n, room) == said and _overlap(rect, at) for at, said in found)}
    if "hero" in rows and len(army._hero_columns(screen, labels["troop"][0])) != rows["hero"][0]:
        del rows["hero"]
    try:
        held = tuple((e["id"], e["count"]) for e in army.read_army(game, heroes=False)[0])
    except (army.ArmyReadError, cv2.error, ArithmeticError, LookupError, ValueError) as exc:
        log.info("The army's units can't be read (%s)", exc)
        held = None
    return Look(rows, held, asleep, castle)


def _glyphs(screen: np.ndarray, game: Game) -> list[tuple[Rect, tuple[int, int]]]:
    """Every "n/m" on ``screen``, read from its digits."""
    said = ((rect, army.LABEL.match(re.sub(r"\s+", "", text)))
            for rect, text in army._glyph_labels(screen, getattr(game, "vision", None)))
    return [(rect, (int(m.group(1)), int(m.group(2)))) for rect, m in said if m]


def _overlap(a: Rect, b: Rect) -> bool:
    return a.x < b.x + b.w and b.x < a.x + a.w and a.y < b.y + b.h and b.y < a.y + a.h


def holds(screen: np.ndarray, icon: Match | None, labels: list[tuple[Rect, tuple[int, int]]]) -> bool | None:
    """Whether the Clan Castle, whose row starts with ``icon``, holds
    anything: a card in colour. (The faded ones were asked for and haven't
    come, or were there before the last battle.) None if that can't be told."""
    if icon is None:
        return None
    off, far = CASTLE_LABELS
    said = [n for rect, n in labels if abs(rect.y + rect.h // 2 - icon.y) <= off and 0 < rect.x - icon.x <= far]
    if not said or not any(room for _, room in said):
        return None
    x, y = icon.x + CASTLE_CARDS.x, icon.y + CASTLE_CARDS.y
    cards = screen[y:y + CASTLE_CARDS.h, x:x + CASTLE_CARDS.w]
    if cards.shape[:2] != (CASTLE_CARDS.h, CASTLE_CARDS.w):
        return None
    lit = float((cards.max(axis=2) > LIT).mean()) >= LIT_SHARE
    if lit and not any(n for n, _ in said):
        return None  # (cards in colour, and labels saying there are none: not the row it's taken for)
    return lit
