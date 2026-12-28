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
trashed; no other can be started for 10 minutes after. An expired one
has a red frame and a red X instead of a stopwatch. Trashing it frees
the board immediately, without buying more time.

Which challenges the farm can do:

* stars, loot and destroying buildings in multiplayer battles: they go on
  by themselves while it farms;
* Builder Base challenges (told by their card's dark teal frame with
  stars; a home one's is light blue): the bot sails over and fights
  Builder Base battles for them, in any mode, once the builder base is
  unlocked;
* "Earn a Star ... using at least one <unit>": while the army has that
  unit. The unit is told from the challenge's picture (the same as the
  donate window's, in ``templates/donate``), and looked for in the army
  window (Battle, Edit Army).

A challenge is told by its name, read with Windows' OCR (the names read
well; the sentences under them don't), and failing that by words of its
sentence. One it can't tell is left alone. With none it can do, one it
can't is started and trashed for a new one (``trade_in``): it costs
nothing but the 10 minutes.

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
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Collection

import cv2
import numpy as np

from farmbot.game import Game, T
from farmbot.geometry import Rect
from farmbot.text import fraction_by_digits

if TYPE_CHECKING:
    from farmbot.config import ClanGamesConfig
    from farmbot.tasks.search import Loot
    from farmbot.vision import Match

log = logging.getLogger(__name__)

# The games: the 22nd from 08:00 UTC for six days; then a week for the rewards.
START_DAY = 22
START_HOUR = 8
GAMES = timedelta(days=6)
REWARDS = timedelta(days=7)

# Clearing out costs 10 minutes with no challenge: only while the board runs low on ones the farm can do.
CLEAR_OUT_BELOW = 3  # others doable on the board (besides the one started)
TRASH_WAIT = 10 * 60 + 30  # s: no challenge can start for 10 minutes after one is trashed
LOOK_EVERY = 60 * 60  # s between looks at the board while a challenge goes (the caravan's "Choose" says sooner)
LOOK_AGAIN = 30 * 60  # s: the board couldn't be read, or nothing on it could be done
OPEN_WAIT = 5.0  # s for the board to open
POPUP_WAIT = 3.0  # s for a challenge's window (Start or Trash) to show
SCROLL_FROM_MEDAL = (-55, -60)  # where the scroll starts off the lowest row's medal: on its tile's picture
SCROLL_BY = 380  # px up: past the board's end (it stops there), about two rows
SCROLL_BACK_INSIDE = 80  # px: the way back starts this far below where the way down ended
SCROLL_WAIT = 1.2  # s for the board to stop scrolling
CLOSE_SETTLE = 0.6  # s after a challenge's window closes before the board takes taps again

# A tile, from the medal after its points: where its picture is (to tap it,
# and to tell a unit's challenge from it) and where its points are.
TILE_FROM_MEDAL = (-55, -97)
# A Builder Base challenge's card has a dark teal frame (with stars), a home one a light blue one: the frame's
# sides, this far from the card's middle (px), told by their colour (HSV saturation and brightness).
FRAME_SIDE = (67, 74)
FRAME_TALL = 40  # px above and below the middle
BUILDER_FRAME = (190, 170)  # a builder card's frame: saturation at least this, brightness under this
ART_HALF = 72  # px: half the picture's box
POINTS_FROM_MEDAL = (-100, -17, 86, 34)  # x, y, w, h off the medal's middle
GREEN = 80  # least mean saturation of a Start that can be pressed (a greyed one is near 0)

# The challenge's window, from its Start (or Trash): its name, and what it asks.
NAME_BOX = (-300, -238, 430, 38)  # x, y, w, h off the button's middle
TEXT_BOX = (-275, -168, 385, 56)
OCR_ZOOM = 2.5
MEDALS_WAIT = 3.0  # s for a done challenge's medals to fly to the score
TRASH_LOWER = 21  # px a Trash sits below where the Start is
GOING_TO_TILE = (45, 47)  # off the stopwatch: the going challenge's picture
# "Your Score: 0/10000", under the left picture, from the "Clan Games" sign.
SCORE_BOX = (-150, 560, 280, 90)
PROGRESS_FROM_GOING = (-25, 125, 140, 36)  # x, y, w, h off the stopwatch: the going challenge's "2/6"

# Unit pictures: the donate window's, about 1.5 times bigger on a challenge
# and 0.9 times in the army window (1.2 times on a phone, its buttons drawn
# bigger).
UNIT_SIZES = (1.3, 1.4, 1.5, 1.6, 1.7)
UNIT_SURE = 0.8  # the right unit ~0.9, the next best under 0.75
UNIT_AHEAD = 0.1  # ...and this far ahead of any other
ARMY_SIZES = (0.85, 0.9, 0.95, 1.15, 1.2, 1.25)
ARMY_COUNT = 14  # px at a unit picture's top left out: the army's card has its "x8" there
ARMY_LEFT = 25  # px left of the Clan Castle row's label where the army's cards begin (the heroes end before)
HOME_HEROES = ("barbarian_king", "archer_queen", "grand_warden", "royal_champion", "minion_prince", "dragon_duke")
ARMY_SURE = 0.72  # in the army: units there 0.77-0.86, others under 0.66

# What each kind of challenge counts for when picking: points times this.
# Stars and loot come with every battle; buildings of one kind may not all
# fall in time.
FIGHT_FOR = ("stars", "destroy", "unit")  # challenges a battle fought to its end helps
WORTH = {"stars": 1.0, "loot": 1.0, "unit": 0.9, "builder": 0.9, "destroy": 0.8}

# Challenge names, in lower case, and their kinds.
NAMES = {
    "star collector": "stars",
    "gold grab": "loot",
    "elixir embezzlement": "loot",
    "heavy lifting": "loot",
    "dark elixir challenge": "loot",
    "dark elixir heist": "loot",
    "building boom boom": "builder",
    "builder hall blow up": "builder",
    "healing hut havoc": "builder",
    "destroy tesla towers": "destroy",
    "destroy air defenses": "destroy",
    "destroy x bows": "destroy",
    "lord of destruction": "destroy",
    "dark spell factory sabotage": "destroy",
    "spell factory sabotage": "destroy",
    "anger management": "unit",
    "getting over it": "unit",
    "lava is love": "unit",
    "rocking along": "unit",
    "icy onslaught": "unit",
    "battle blimp boogie": "unit",  # (with a Battle Blimp: taken only if the army has the unit it shows)
    "reigning champion": "unit",  # (a star using the Royal Champion)
}
# What each loot challenge fills; its storage (near) full, it's skipped: it
# can hardly go on (a full storage takes nothing in).
LOOT_OF = {
    "gold grab": ("gold",),
    "elixir embezzlement": ("elixir",),
    "heavy lifting": ("dark",),
    "dark elixir challenge": ("dark",),
    "dark elixir heist": ("dark",),
}
CLOSE_TO_FULL = 0.9  # of what a storage holds: from here it counts as full for loot challenges
NAME_ALIKE = 0.75  # how alike a read name and a known one must be (OCR reads "Stan Collect0R")
WORD_ALIKE = 0.8  # the same for single words of the sentence
# Words of a challenge the farm can't do: it's never taken, whatever else it says.
# Buildings a "Destroy ..." challenge names (its "Destroy" doesn't always read).
BUILDINGS = ("factory", "defense", "defenses", "tower", "towers", "mortar", "mortars", "cannon", "cannons",
             "inferno", "eagle", "artillery", "scattershot", "xbow", "bow", "bows", "barracks", "laboratory",
             "storage", "storages", "collector", "collectors", "drill", "drills", "mine", "mines", "monolith",
             "sweeper", "trap", "traps", "buildings", "walls", "hall")
NEVER = ("donate", "donations", "war", "capital", "raid", "obstacles", "gems", "ability", "train", "boost")

# Timings, in seconds (more beside what they're for, above).
UNFOLD_WAIT = 0.8  # after unfolding the event buttons
BOARD_POLL = 0.4  # between looks while the board opens
TILES_POP_IN = 0.6  # the board's tiles pop in
BOARD_CLOSE_WAIT = 0.8  # after closing the board
LOOK_POLL = 0.3  # between quick looks (a note, a window, a tile's popup)
TRASH_OKAY_TIMEOUT = 2  # for Trash's Okay
TRASHED_WAIT = 0.8  # after trashing a challenge
REWARD_TAP_WAIT = 1.0  # after tapping the rewards tab or a reward


@dataclass
class Tile:
    """One challenge on the board."""

    point: tuple[int, int]  # its picture's middle (tapped to open it)
    points: int | None
    art: np.ndarray  # its picture
    unit: str | None = None  # the donate picture it shows ("lava_hound"), for a unit's challenge
    name: str = ""
    text: str = ""
    kind: str | None = None
    page: int = 0  # 0: the board as it opens, 1: scrolled to its end (13 challenges don't fit at once)
    builder: bool = False  # a Builder Base challenge (its card's frame is dark teal)
    size: float = 1.0  # how big it's drawn, against the pictures


@dataclass
class Visit:
    """What a look at the board came to, and when to look again (s)."""

    started: str = ""  # the challenge started
    traded: bool = False  # one was started and trashed for a new one
    going: bool = False  # a challenge was going already
    capped: bool = False  # the player's score is full
    wait: float = LOOK_AGAIN
    kind: str | None = None  # what the challenge going (or started) is: "stars", "destroy"...
    name: str = ""


@dataclass
class Memory:
    """What the bot keeps between looks: challenges told before (by their
    picture and points: tapping each one costs a look with OCR), and what
    the army had."""

    known: list[tuple[np.ndarray, int | None, str, str, str | None]] = field(default_factory=list)
    army: dict[str, bool] = field(default_factory=dict)
    army_read: float | None = None  # game clock when the army was looked at
    hero_levels: dict[str, int] = field(default_factory=dict)  # by the village export ("barbarian_king": 74)
    going: tuple[str, str | None] | None = None  # the challenge going: its name and kind
    going_points: int | None = None  # what it's worth
    sure: bool = False  # ``going`` was seen this run (one kept from before is looked at once: it may be stale)
    score: int | None = None  # your score as last read, plus challenges done since (it doesn't always read)
    first_score: int | None = None  # the first one read off the board since the bot started (not kept)
    progress: int | None = None  # how far the challenge going was, as last seen (its note, or the board)
    idle: int = 0  # its battles since it last went on (no note after them)
    unread: bool = False  # it looked stuck, but the board's count didn't read
    poor: bool = False  # one was just traded in because the board had nothing worth much (``least_rate``)
    ended: bool = False  # the one that was going is over (done, trashed or run out), since this was last put back

    def new_going(self, what: tuple[str, str | None] | None, points: int | None = None) -> None:
        """Another challenge is going (or none): its progress starts over."""
        self.ended = self.ended or (self.going is not None and what != self.going)
        self.sure = False
        self.going, self.going_points, self.progress, self.idle, self.unread = what, points, None, 0, False

    def recall(self, tile: Tile) -> bool:
        """Fills in ``tile``'s challenge from one seen before with the same
        picture and points. False if none was."""
        sig = _signature(tile.art)
        for known, points, name, text, kind in self.known:
            if points == tile.points and float(np.abs(known - sig).mean()) < 6:
                tile.name, tile.text = name, text
                tile.kind = classify(name, text, tile.unit, tile.builder)  # (as now: the rules may have changed since)
                return True
        return False

    def keep(self, tile: Tile) -> None:
        """Remembers ``tile``'s challenge (the last 40 are kept)."""
        self.known.append((_signature(tile.art), tile.points, tile.name, tile.text, tile.kind))
        del self.known[:-40]

    def save(self, path: Path | None, ends: datetime | None) -> None:
        """Kept beside the profile, for these games (``ends``): a restart
        doesn't open every challenge again."""
        if path is None:
            return
        data = {"ends": ends.isoformat() if ends else None, "going": list(self.going) if self.going else None,
                "going_points": self.going_points, "score": self.score, "progress": self.progress,
                "idle": self.idle,
                "known": [{"picture": sig.astype(int).ravel().tolist(), "points": points, "name": name,
                           "text": text, "kind": kind} for sig, points, name, text, kind in self.known]}
        try:
            Path(path).write_text(json.dumps(data), encoding="utf-8")
        except OSError as e:
            log.debug("Clan Games: couldn't keep what's known: %s", e)

    @classmethod
    def load(cls, path: Path | None, ends: datetime | None) -> "Memory":
        """What was kept for these games (``ends``), or nothing."""
        memory = cls()
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8")) if path and Path(path).is_file() else None
        except (OSError, ValueError):
            data = None
        if not data or data.get("ends") != (ends.isoformat() if ends else None):
            return memory  # other games' challenges
        try:
            for k in data.get("known") or []:
                sig = np.array(k["picture"], np.float32).reshape(16, 16)
                memory.known.append((sig, k.get("points"), k.get("name", ""), k.get("text", ""), k.get("kind")))
            going = data.get("going")
            memory.going = (going[0], going[1]) if going else None
            memory.going_points, memory.score = data.get("going_points"), data.get("score")
            memory.progress, memory.idle = data.get("progress"), int(data.get("idle") or 0)
        except (KeyError, TypeError, ValueError):
            return cls()
        return memory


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


def memory_path(village_path: str | Path | None) -> Path | None:
    """Beside the village export: ``x.village.json`` -> ``x.clan_games.json``."""
    if village_path is None:
        return None
    p = Path(village_path)
    return p.with_name(p.name.replace("village", "clan_games") if "village" in p.name else p.stem + ".clan_games.json")


def _signature(art: np.ndarray) -> np.ndarray:
    grey = cv2.cvtColor(art, cv2.COLOR_BGR2GRAY) if art.ndim == 3 else art
    return cv2.resize(grey, (16, 16), interpolation=cv2.INTER_AREA).astype(np.float32)


# -- when ------------------------------------------------------------------
def _start_of(year: int, month: int) -> datetime:
    return datetime(year, month, START_DAY, START_HOUR, tzinfo=timezone.utc)


def phase(now: datetime) -> tuple[str | None, datetime | None]:
    """("games", their end), ("rewards", the end of the week to pick them)
    or (None, None), at ``now`` (UTC if it has no zone)."""
    now = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)
    last = (now.year, now.month) if now.day >= START_DAY else (
        (now.year - 1, 12) if now.month == 1 else (now.year, now.month - 1))
    for year, month in ((now.year, now.month), last):
        start = _start_of(year, month)
        if start <= now < start + GAMES:
            return "games", start + GAMES
        if start + GAMES <= now < start + GAMES + REWARDS:
            return "rewards", start + GAMES + REWARDS
    return None, None


# -- telling challenges ----------------------------------------------------
def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z ]", " ", text.lower().replace("0", "o"))).strip()


def _has(words: list[str], word: str, shortest: int = 4) -> bool:
    """``word`` is among ``words``, or one alike as read (words this short
    or longer: a short one is too like others)."""
    return any(w == word or (len(word) >= shortest and difflib.SequenceMatcher(None, w, word).ratio() >= WORD_ALIKE)
               for w in words)


def known_name(name: str) -> str | None:
    """The known challenge name ``name`` (as read) is, if it's one."""
    plain = _plain(name)
    if not plain:
        return None
    best = max(NAMES, key=lambda known: difflib.SequenceMatcher(None, plain, known).ratio())
    return best if difflib.SequenceMatcher(None, plain, best).ratio() >= NAME_ALIKE else None


def classify(name: str, text: str, unit: str | None = None, builder_card: bool = False) -> str | None:
    """The kind of a challenge from its name and sentence as read (and the
    unit its picture shows, and whether its card is a Builder Base one):
    "stars", "loot", "destroy", "builder", "unit", or ``None`` for one the
    farm can't do or that isn't understood."""
    words = _plain(f"{name} {text}").split()
    if any(_has(words, w, 6) for w in NEVER):  # ("gems" reads alike "golems")
        return None
    if builder_card:  # (whatever it asks, Builder Base battles play it)
        return "builder"
    known = known_name(name)
    if known is not None:
        return NAMES[known]
    if unit is not None:
        return "unit"
    if _has(words, "using"):  # ("... using the Royal Champion", "... using a Battle Blimp"): only with that one
        return "unit"
    builder = _has(words, "builder")
    if _has(words, "destroy") or _has(words, "destruction"):
        return "builder" if builder else "destroy"
    if builder:
        return "builder" if _has(words, "battles") or _has(words, "stars") else None
    if _has(words, "stars") or _has(words, "star"):
        return "stars"
    if any(_has(words, w) for w in ("loot", "gold", "elixir")):
        return "loot"
    if any(_has(words, w, 6) for w in BUILDINGS):
        return "destroy"
    return None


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


# What a battle brings, on average, toward a challenge (loot: as this session's battles brought, when known):
# its points over the battles it takes pick it (the score climbs fastest).
PER_BATTLE = {"stars": 1.5, "destroy": 2.0, "unit": 1.0, "builder": 2.0,
              "gold": 600_000, "elixir": 600_000, "dark": 4_000}
GUESS_BATTLES = 5.0  # a challenge whose number didn't read
# How many of what a "Destroy ..." challenge names fall in one battle (guesses, for a base that mostly
# falls): the first whose word its sentence has; any other building is PER_BATTLE's "destroy" (or "builder").
FALL = (("destruction", 75.0), ("buildings", 60.0), ("factory", 0.8), ("barracks", 0.8), ("laboratory", 0.8),
        ("hall", 0.7), ("castle", 0.8), ("eagle", 0.7), ("monolith", 0.7), ("scattershot", 1.4), ("inferno", 2.0),
        ("tesla", 3.0), ("defense", 3.0), ("defenses", 3.0), ("bow", 3.0), ("bows", 3.0), ("mortar", 3.0),
        ("mortars", 3.0), ("tower", 5.0), ("towers", 5.0), ("cannon", 5.0), ("cannons", 5.0),
        ("collector", 5.0), ("collectors", 5.0), ("mine", 5.0), ("mines", 5.0), ("camp", 3.0), ("camps", 3.0),
        ("drill", 2.0), ("drills", 2.0))
FALL_BUILDER = (("destruction", 90.0), ("buildings", 30.0), ("laboratory", 0.8), ("hall", 0.7), ("mortar", 0.8),
                ("mortars", 0.8), ("cannon", 1.5), ("cannons", 1.5), ("stars", 2.5))


def need_of(text: str) -> int | None:
    """The number a challenge's sentence asks for ("Loot 500,000 Gold": 500000)."""
    found = [int(re.sub(r"\D", "", n)) for n in re.findall(r"\d[\d,.]*", text or "")]
    # ("10x" read "IOX", "1x" "lx", "60x" "GOX": a count before its x)
    for count in re.findall(r"(?<![A-Za-z])([0-9IlOoSG]{1,3})\s?[xX](?![A-Za-z])", text or ""):
        digits = count.translate(str.maketrans("IlOoSG", "110056"))
        if digits.isdigit():
            found.append(int(digits))
    found = [n for n in found if n > 0]
    return max(found) if found else None


def battles_for(tile: "Tile", per_battle: dict | None = None) -> float:
    """About how many battles the challenge takes (1 at least)."""
    rates = {**PER_BATTLE, **(per_battle or {})}
    need = need_of(tile.text)
    if need is None or not tile.kind:
        return GUESS_BATTLES
    if tile.kind == "loot":
        rate = max(rates.get(k, 0) for k in loot_for(tile.name, tile.text))
    else:
        words = _plain(f"{tile.name} {tile.text}").split()
        falls = {"destroy": FALL, "builder": FALL_BUILDER}.get(tile.kind, ())
        rate = next((many for word, many in falls if _has(words, word)), rates.get(tile.kind, 1.0))
    return max(1.0, need / rate) if rate > 0 else GUESS_BATTLES


def loot_for(name: str, text: str = "") -> tuple[str, ...]:
    """The storages a loot challenge fills (any one of them helps): by
    its name, else by the words of its sentence, else any of the three."""
    known = known_name(name)
    if known in LOOT_OF:
        return LOOT_OF[known]
    words = _plain(f"{name} {text}").split()
    if _has(words, "dark"):
        return ("dark",)
    if _has(words, "elixir"):
        return ("elixir",)
    if _has(words, "gold"):
        return ("gold",)
    return ("gold", "elixir", "dark")


def nearly_full(loot: Loot, maxes: dict[str, int]) -> set[str]:
    """The storages full or close to it (``CLOSE_TO_FULL``): ``loot``
    (what's in them) against ``maxes`` (what they hold)."""
    return {k for k, most in maxes.items() if most and getattr(loot, k, 0) >= most * CLOSE_TO_FULL}


def _filled(name: str, text: str, full) -> bool:
    """A loot challenge every storage of which is (near) full."""
    return bool(full) and all(r in full for r in loot_for(name, text))


def unit_on(art: np.ndarray, pictures: dict[str, np.ndarray]) -> str | None:
    """The unit a challenge's picture shows (a ``templates/donate`` name),
    if it clearly shows one."""
    scores = []
    for name, picture in pictures.items():
        best = 0.0
        for size in UNIT_SIZES:
            sized = cv2.resize(picture, None, fx=size, fy=size, interpolation=cv2.INTER_LINEAR)
            if sized.shape[0] > art.shape[0] or sized.shape[1] > art.shape[1]:
                break
            best = max(best, float(cv2.minMaxLoc(cv2.matchTemplate(art, sized, cv2.TM_CCOEFF_NORMED))[1]))
        scores.append((best, name))
    if not scores:
        return None
    scores.sort(reverse=True)
    first, name = scores[0]
    second = scores[1][0] if len(scores) > 1 else 0.0
    return name if first >= UNIT_SURE and first - second >= UNIT_AHEAD else None


def unit_named(text: str, units: Collection[str]) -> str | None:
    """The unit a challenge's sentence names ("... using at least one Super
    Yeti": super_yeti), of ``units`` (``templates/donate`` names)."""
    plain = _plain(text)
    named = [u for u in units if re.search(rf"\b{re.escape(u.replace('_', ' '))}s?\b", plain)]
    return max(named, key=len, default=None)  # (the longest: "super yeti", not "yeti")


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


def in_army(screen: np.ndarray, area: Rect, picture: np.ndarray) -> bool:
    """Whether the army window's ``area`` (the army's rows, not the Clan
    Castle's) shows the unit ``picture``."""
    part = screen[max(0, area.y):area.y + area.h, max(0, area.x):area.x + area.w]
    picture = picture[ARMY_COUNT:]
    for size in ARMY_SIZES:
        sized = cv2.resize(picture, None, fx=size, fy=size, interpolation=cv2.INTER_AREA)
        if sized.shape[0] > part.shape[0] or sized.shape[1] > part.shape[1]:
            continue
        if cv2.minMaxLoc(cv2.matchTemplate(part, sized, cv2.TM_CCOEFF_NORMED))[1] >= ARMY_SURE:
            return True
    return False


def _unit_pictures(game: Game) -> dict[str, np.ndarray]:
    root = game.vision.library.root / T.DONATE_ITEM_DIR
    return {p.stem: game.vision.library._load(p) for p in sorted(root.glob("*.png")) if "@" not in p.stem}


# -- the board -------------------------------------------------------------
def ready(game: Game) -> bool:
    """Whether every picture the Clan Games need is taught."""
    return all(game.has(n) for n in (T.CG_TITLE, T.CG_MEDAL, T.CG_START, T.CG_TRASH, T.CG_CLOSE))


def open_board(game: Game) -> bool:
    """Open the Clan Games board from the village: the event button (the
    event buttons unfolded first if they're folded), or the caravan's
    "Choose". True once it shows."""
    game.refresh()
    if game.find(T.CG_TITLE) is not None:
        return True
    button = game.find(T.CG_ICON) if game.has(T.CG_ICON) else None
    if button is None and game.has(T.CG_UNFOLD) and game.click(T.CG_UNFOLD):
        game.wait(UNFOLD_WAIT)
        game.refresh()
        button = game.find(T.CG_ICON)
    if button is None and game.has(T.CG_CHOOSE):
        button = game.find(T.CG_CHOOSE)
    if button is None:
        return False
    game.tap_match(button)
    game.screen = None
    if game.wait_for(T.CG_TITLE, timeout=OPEN_WAIT, interval=BOARD_POLL) is None:
        return False
    _scroll["page"] = 0  # it opens at its top
    game.wait(TILES_POP_IN)
    game.refresh()
    return True


def close_board(game: Game) -> None:
    """Closes the Clan Games board (a few tries)."""
    from farmbot import screens

    for _ in range(3):
        game.refresh()
        if game.find(T.CG_TITLE) is None and game.find(T.CG_TRASH_TITLE) is None:
            return
        if not game.click(T.CG_CLOSE):
            break
        game.wait(BOARD_CLOSE_WAIT)
    screens.settle(game)


def _title(game: Game):
    return game.find(T.CG_TITLE)


def going(game: Game) -> bool:
    """A challenge is going (its tile shows a stopwatch, in a gold frame)."""
    return _clock(game) is not None


# The stopwatch's hand turns, and the going challenge's picture can reach over
# it (Gold Grab's sack): it scores 0.72 and up, a board without one 0.56 at most.
GOING_SURE = 0.68


def _clock(game: Game):
    """The stopwatch on the going challenge's tile, if one is going."""
    return game.find(T.CG_GOING, threshold=GOING_SURE) if game.has(T.CG_GOING) else None


def _red(image: np.ndarray) -> np.ndarray:
    return cv2.inRange(image, (0, 0, 155), (112, 112, 255))


def _expired_tile(screen: np.ndarray) -> Tile | None:
    """The red frame around a failed challenge and the red X over its picture.
    The picture is square; the progress bar adds about a third to its height."""
    red = _red(screen)
    _, _, stats, _ = cv2.connectedComponentsWithStats(red)
    for x, y, w, h, area in stats[1:]:
        if not (100 <= w <= 190 and 1.2 * w < h < 1.4 * w and 0.18 < area / (w * h) < 0.44):
            continue
        # Look for both sides of the frame and both strokes of the X.
        picture = cv2.resize(red[y:y + w, x:x + w], (16, 16), interpolation=cv2.INTER_AREA)
        if min(picture[2:-2, 0].mean(), picture[2:-2, -1].mean()) < 128:
            continue
        cross = picture[6:10, 6:10]
        if min(cross.diagonal().mean(), cross[:, ::-1].diagonal().mean()) < 100:
            continue
        middle = int(x + w // 2), int(y + w // 2)
        size = int(w) / (2 * FRAME_SIDE[1])
        return Tile(middle, None, _picture(screen, middle, size), size=size)
    return None


# Where the board is scrolled to, and the swipe that scrolled it (from the
# medals: they're only found on a board that opened at its top).
_scroll: dict = {"page": 0, "swipe": None}


def _show_page(game: Game, page: int) -> None:
    """Scroll the board to ``page`` (0 its top, 1 its end)."""
    swipe = _scroll["swipe"]
    if page == _scroll["page"] or swipe is None:
        return
    x, y1, y2 = swipe
    if page:
        game.swipe(x, y1, x, y2, 500)
    else:  # down, from inside the tiles (y2 is above them)
        game.swipe(x, y2 + SCROLL_BACK_INSIDE, x, y1 + SCROLL_BACK_INSIDE, 500)
    game.wait(SCROLL_WAIT, exact=True)
    game.screen = None
    game.refresh()
    _scroll["page"] = page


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


def _drawn(game: Game, match) -> float:
    """How big the board's tiles are drawn, against the pictures' (a phone's
    are smaller than its windows): from a picture on them, as found."""
    pictures = dict(game.vision.library.get(match.name.split("@")[0]))
    image = pictures.get(match.name)
    if image is None:
        return 1.0
    size = (match.w / image.shape[1] + match.h / image.shape[0]) / 2
    return size if abs(size - 1.0) > 0.04 else 1.0  # (a pixel or two is the rounding)


def _off(at: tuple[int, int], by: tuple[int, int], size: float) -> tuple[int, int]:
    return at[0] + round(by[0] * size), at[1] + round(by[1] * size)


def _picture(screen: np.ndarray, middle: tuple[int, int], size: float) -> np.ndarray:
    """A tile's picture, at the size the pictures were taken at."""
    cx, cy = middle
    half = round(ART_HALF * size)
    art = screen[max(0, cy - half):cy + half, max(0, cx - half):cx + half]
    if size == 1.0 or not art.size:
        return art.copy()
    return cv2.resize(art, None, fx=1 / size, fy=1 / size, interpolation=cv2.INTER_LINEAR)


def read_tiles(game: Game, page: int = 0) -> list[Tile]:
    """The challenges in view that can be started (in colour: with one
    going, or just after one was trashed, they're grey), with their points."""
    screen = game.screen if game.screen is not None else game.refresh()
    font = game.vision.font(T.LOOT_FONT)
    tiles = []
    for medal in sorted(game.find_all(T.CG_MEDAL), key=lambda m: (round(m.y / 40), m.x)):
        x, y = medal.point
        bx, by, bw, bh = POINTS_FROM_MEDAL
        points = font.read_number(screen, Rect(x + bx, y + by, bw, bh))
        size = _drawn(game, medal)
        middle = _off(medal.point, TILE_FROM_MEDAL, size)
        tiles.append(Tile(middle, points, _picture(screen, middle, size), page=page,
                          builder=is_builder_card(screen, middle, size), size=size))
    return tiles


def is_builder_card(screen: np.ndarray, middle: tuple[int, int], size: float = 1.0) -> bool:
    """The card around ``middle`` is a Builder Base challenge's: its frame's
    sides are dark teal (a home card's are light blue; a grey card, on a
    board with one going, is neither)."""
    cx, cy = middle
    near, far = (round(side * size) for side in FRAME_SIDE)
    top, bottom = max(0, cy - FRAME_TALL), cy + FRAME_TALL
    sides = [screen[top:bottom, max(0, cx - far):max(0, cx - near)], screen[top:bottom, cx + near:cx + far]]
    sides = [side for side in sides if side.size]
    if not sides:
        return False
    hsv = cv2.cvtColor(np.vstack([side.reshape(-1, 1, 3) for side in sides]), cv2.COLOR_BGR2HSV).reshape(-1, 3)
    saturation, brightness = float(hsv[:, 1].mean()), float(hsv[:, 2].mean())
    return saturation >= BUILDER_FRAME[0] and brightness < BUILDER_FRAME[1]


def _ocr(image: np.ndarray, zoom: float) -> list[str]:
    from farmbot import redact

    return [text for _, text in (redact.read_text(image, zoom) or [])]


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


def _fraction(lines: list[str]) -> tuple[int, int] | None:
    for line in lines:
        found = re.search(r"(\d[\d,. ]*)\s*/\s*(\d[\d,. ]*)", line)
        if found:
            a, b = (int(re.sub(r"\D", "", g)) for g in found.groups())
            if 0 < b <= 100000 and a <= b:
                return a, b
    return None


def read_progress(game: Game) -> tuple[int, int] | None:
    """How far the going challenge is ("2/6" under its picture), if it reads."""
    clock = _clock(game)
    if clock is None:
        return None
    size = _drawn(game, clock)
    bx, by, bw, bh = (round(v * size) for v in PROGRESS_FROM_GOING)
    x, y = clock.point
    return _read_fraction(game, game.screen[max(0, y + by):y + by + bh, max(0, x + bx):x + bx + bw])


def _read_fraction(game: Game, part: np.ndarray) -> tuple[int, int] | None:
    """A white "8/10" on a bar: by its digits, then by the OCR, the white alone
    first (the bar's yellow behind it confuses it), then as it is."""
    if not part.size:
        return None
    if by_digits := fraction_by_digits(part, game.vision.font):
        return by_digits
    hsv = cv2.cvtColor(part, cv2.COLOR_BGR2HSV)
    white = ((hsv[..., 1] < 60) & (hsv[..., 2] > 200)).astype(np.uint8) * 255
    plain = cv2.copyMakeBorder(cv2.cvtColor(255 - white, cv2.COLOR_GRAY2BGR), 10, 10, 10, 10,
                               cv2.BORDER_CONSTANT, value=(255, 255, 255))
    return _fraction(_ocr(plain, 2.0)) or _fraction(_ocr(part, 2.0))


# The note the home village shows for a few seconds after a battle that
# helped the challenge going (bottom right): "Challenge Progress" over its
# bar, "Completed!" on it once it's done (with "New Challenge" under it).
NOTE_WAIT = 4.0  # s after Return Home: the note slides in within ~1 s, ~3 s on a phone (and stays ~2 s)
NOTE_SETTLE = 0.4  # s: it slides in
NOTE_BAR = (-130, 6, 242, 36)  # its bar, from the title's middle: x, y, w, h
NOTE_TITLE = 6  # px at the top of the bar that can hold the lower edge of its title
NOTE_SURE = 0.7  # its title: 0.82 on a phone with a count on the bar (the picture has a little of "Completed!")


def _completed(lines: list[str]) -> bool:
    """ "Completed!" as read ("C0Mp1ete!")."""
    for line in lines:
        plain = re.sub(r"[^a-z]", "", line.lower().replace("0", "o").replace("1", "l"))
        if "complet" in plain or "mplete" in plain or (
                plain and difflib.SequenceMatcher(None, plain, "completed").ratio() >= 0.7):
            return True
    return False


def catch_note(game: Game, wait: float = NOTE_WAIT) -> np.ndarray | None:
    """Right after Return Home: the challenge's note, if one comes (it
    shows only a few seconds, when a challenge is completed): its bar,
    cut out to be read later (:func:`note_says`); ``None`` if none came."""
    if not game.has(T.CG_NOTE):
        return None
    deadline = game.clock() + wait
    while True:
        game.refresh()
        title = game.find(T.CG_NOTE, threshold=NOTE_SURE)
        if title is not None:
            first = _note_bar(game.screen, title)  # (gone again before it has settled: this look is what there is)
            break
        if game.clock() >= deadline:
            return None
        game.wait(LOOK_POLL, exact=True)
    game.wait(NOTE_SETTLE, exact=True)
    game.refresh()
    title = game.find(T.CG_NOTE, threshold=NOTE_SURE)
    return first if title is None else _note_bar(game.screen, title)


def _note_bar(screen: np.ndarray, title: Match) -> np.ndarray:
    x, y, w, h = NOTE_BAR
    return screen[max(0, title.y + y):title.y + y + h, max(0, title.x + x):title.x + x + w].copy()


def note_says(game: Game, part: np.ndarray) -> str | tuple[int, int]:
    """What a note's bar says: "done" ("Completed!"), the progress (3, 10),
    or "" if it doesn't read."""
    if part is None or not part.size:
        return ""
    if said := fraction_by_digits(part, game.vision.font):
        return said
    for bar in (part, part[NOTE_TITLE:]):  # (the title's lower edge, left in the cut, can hide the line under it)
        lines = _ocr(bar, 2.0)
        if _completed(lines):
            return "done"
        if said := _fraction(lines) or _read_fraction(game, bar):
            return said
    return ""


def read_note(game: Game, wait: float = NOTE_WAIT) -> str | tuple[int, int] | None:
    """The challenge's note: "done", its progress, "" for one seen but not
    read, or ``None`` with no note."""
    part = catch_note(game, wait)
    return None if part is None else note_says(game, part)


def read_score(game: Game) -> tuple[int, int] | None:
    """"Your Score": (points, most), if it reads."""
    title = _title(game)
    if title is None:
        return None
    bx, by, bw, bh = SCORE_BOX
    x, y = title.point
    screen = game.screen
    return _read_fraction(game, screen[max(0, y + by):y + by + bh, max(0, x + bx):x + bx + bw])


# A challenge's window lies over other tiles, its Start on one's picture: missed there, the tap meant for that
# tile starts the wrong challenge (seen live: Start scored 0.86 on a phone, against 0.85 asked). A board
# without a window scores under 0.6.
BUTTON_SURE = 0.72
EMPTY_FROM_CLOSE = (-61, 70)  # off the board's X: beside the tabs, over the tiles, where no window reaches
TAB_SURE = 0.7  # the Challenges tab (0.8 on a phone, whose letters are drawn a little differently)
TILE_THERE = 14  # a tile's picture against how it looked when the board was read: mean difference, at most


def _popup_button(game: Game):
    for name in (T.CG_START, T.CG_TRASH):
        found = game.find(name, threshold=BUTTON_SURE)
        if found is not None:
            return found
    return None


def _close_popup(game: Game) -> None:
    """Close the challenge's window, if one is open: a tap on the board's
    empty corner, then on the Challenges tab (already open; a phone's game
    doesn't close it there)."""
    game.refresh()
    if _popup_button(game) is None:
        return
    close = game.find(T.CG_CLOSE)
    empty = _off(close.point, EMPTY_FROM_CLOSE, 1.0) if close is not None else None
    tab = game.find(T.CG_CHALLENGES_TAB, threshold=TAB_SURE) if game.has(T.CG_CHALLENGES_TAB) else None
    for at in (empty, tab.point if tab is not None else None):
        if at is None:
            continue
        game.tap(*at)
        for _ in range(6):
            game.wait(LOOK_POLL, exact=True)
            game.refresh()
            if _popup_button(game) is None:
                game.wait(CLOSE_SETTLE, exact=True)  # a tap while it fades is lost
                return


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


def tell(game: Game, tile: Tile, memory: Memory | None) -> None:
    """Fill in what the challenge is: from memory, or its window."""
    if memory is not None and memory.recall(tile):
        return
    button = _open_tile(game, tile)
    if button is None:
        log.info("Clan Games: a challenge's window didn't open")
        return
    tile.name, tile.text = read_popup(game.screen, button.point, button.name.startswith(T.CG_TRASH))
    tile.kind = classify(tile.name, tile.text, tile.unit, tile.builder)
    log.info("Clan Games: %r (%s points): %s", tile.name or "?", tile.points, tile.kind or "not one to take")
    if memory is not None and tile.name:
        memory.keep(tile)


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


def _green(screen: np.ndarray, match) -> bool:
    part = screen[max(0, match.y - match.h // 2):match.y + match.h // 2, max(0, match.x - match.w // 2):match.x + match.w // 2]
    return part.size > 0 and float(cv2.cvtColor(part, cv2.COLOR_BGR2HSV)[..., 1].mean()) >= GREEN


def start(game: Game, tile: Tile) -> bool:
    """Start the challenge: its Start, then its Trash shows instead."""
    button = _open_tile(game, tile)
    if button is None:
        return False
    if not button.name.startswith(T.CG_START):
        return True  # its Trash: it's the one going already
    name, text = read_popup(game.screen, button.point)
    if tile.name and difflib.SequenceMatcher(None, _plain(f"{name} {text}"),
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


def trash(game: Game) -> bool:
    """Trash the challenge whose window is open: Trash, then Okay."""
    if not game.click(T.CG_TRASH):
        return False
    if game.wait_for(T.CG_TRASH_TITLE, timeout=POPUP_WAIT, interval=LOOK_POLL) is None:
        return False
    if not game.click_when_visible(T.OKAY, timeout=TRASH_OKAY_TIMEOUT):
        return False
    game.wait(TRASHED_WAIT)
    game.refresh()
    return game.find(T.CG_TRASH_TITLE) is None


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
        memory.new_going(None)
    return True


def play(game: Game, cfg: ClanGamesConfig, builder: bool, memory: Memory | None = None, full: Collection[str] = (),
         per_battle: dict | None = None, home: bool = True, ended: Callable[[], None] | None = None,
         left: bool = False) -> Visit:
    """Look at the board (the home village showing) and start the best
    challenge the farm can do; with none, trade one in (``cfg.trade_in``).
    ``builder``, ``home``: that village's battles count (it's farmed).
    ``full``: the storages full or close to it: loot challenges for them
    are skipped (and one going is traded in, ``cfg.trade_in``).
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
                memory.new_going(None)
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


def _while_going(game: Game, cfg, memory: Memory | None, done: tuple[int, int] | None,
                 score: tuple[int, int] | None, full, left: bool = False) -> Visit:
    """A challenge is going: kept on, or traded in when it's stuck, its storage is full or its
    village isn't farmed any more (``left``)."""
    kept = memory.going if memory is not None and memory.sure else None
    what = kept or read_going(game)
    if memory is not None:
        if what and what != memory.going:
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
            memory.new_going(None)
            return Visit(traded=True, wait=TRASH_WAIT)
        log.info("Clan Games: couldn't trade in %r (%s)", name or "?", why)
    if kind == "loot" and name and _filled(name, "", full):
        if not cfg.trade_in:
            log.info("Clan Games: %r is going, but its storage is (nearly) full", name)
            return Visit(going=True, wait=LOOK_EVERY, kind=kind, name=name)
        if trash_going(game):
            log.info("Clan Games: traded in %r: its storage is (nearly) full", name)
            if memory is not None:
                memory.new_going(None)
            return Visit(traded=True, wait=TRASH_WAIT)
        log.info("Clan Games: couldn't trade in %r (its storage is nearly full)", name)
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
    chosen = _choose(game, tiles, builder, memory, pictures, full, per_battle, home)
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
            if open_board(game) and start(game, swap) and trash(game):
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
        if open_board(game) and start(game, swap) and trash(game):
            log.info("Clan Games: traded in %r (one the farm can't do) for a new challenge; %r next",
                     swap.name, chosen.name)
            return Visit(traded=True, wait=TRASH_WAIT)
        log.info("Clan Games: couldn't trade in %r", swap.name)
    if chosen is not None:
        if not open_board(game):  # (closed for the army window)
            return visit
        if start(game, chosen):
            log.info("Clan Games: started %r for %s points", chosen.name or chosen.unit, chosen.points)
            if memory is not None:
                memory.new_going((chosen.name, chosen.kind), chosen.points)
                memory.sure, memory.poor = True, False
            return Visit(started=chosen.name or chosen.unit or "?", wait=LOOK_EVERY, kind=chosen.kind,
                         name=chosen.name)
        log.info("Clan Games: %r didn't start", chosen.name)
        return visit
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
    if start(game, swap) and trash(game):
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


def cant_do(tile: Tile, builder: bool, memory: Memory | None) -> bool:
    """A challenge the farm can't do: not one to take, Builder Base battles
    while the builder base isn't farmed, or a unit the army hasn't (as
    last looked at)."""
    if not tile.kind or (tile.kind == "builder" and not builder):
        return True
    if tile.kind == "unit":
        return memory is None or not memory.army.get(tile.unit or "", False)
    return False


def _choose(game: Game, tiles: list[Tile], builder: bool, memory: Memory | None,
            pictures: dict[str, np.ndarray], full=(), per_battle: dict | None = None,
            home: bool = True) -> Tile | None:
    """The challenge to start, of those the farm can do: the most points
    (by ``WORTH``) for the battles it takes (:func:`battles_for`). Each is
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
    filled = [t for t in doable if t.kind == "loot" and _filled(t.name, t.text, full)]
    if filled:
        log.info("Clan Games: skipping %s: %s storage is (nearly) full", ", ".join(repr(t.name) for t in filled),
                 "/".join(sorted(full)))
        doable = [t for t in doable if t not in filled]
    doable.sort(key=lambda t: -rate(t, per_battle))
    units = [t.unit for t in doable if t.kind == "unit" and t.unit]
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
        if tile.kind == "unit" and not has.get(tile.unit or "", False):
            continue
        return tile
    return None


# -- rewards ---------------------------------------------------------------
LOGS = Path("logs")
REWARD_SURE = 0.75  # an "i" on a reward: greyed ones (locked tiers) score less
COLOURFUL = 60  # mean saturation of a reward that can be picked (locked tiers are grey)
REWARD_COLUMN = 60  # px: rewards this near across are one tier
CONFIRM_WORDS = ("claim", "collect", "select", "choose", "confirm", "okay", "ok")


def _save(game: Game, step: str) -> None:
    from farmbot import imagefile

    try:
        LOGS.mkdir(exist_ok=True)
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
