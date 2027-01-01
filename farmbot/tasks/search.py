"""Find a base worth attacking."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Callable

import cv2

from farmbot import hud, human
from farmbot.config import SEARCH_TOP, RegionsConfig, SearchConfig
from farmbot.game import Game, T
from farmbot.geometry import Rect
from farmbot.text import SCENERY, SNOW, YELLOW, TextStyle

if TYPE_CHECKING:
    import random
    import numpy as np

log = logging.getLogger(__name__)

# Timings, in seconds.
ARMY_ATTACK_TIMEOUT = 4  # for the army window's Attack to show
OBSTRUCTED_WAIT = 1.0  # before answering the obstructed-layout question
SEARCH_POLL = 0.5  # between looks while a match is looked for, or a base waited for
RETURN_HOME_WAIT = 1.0  # after Return Home
NEXT_RETRY_WAIT = 1.0  # Next not found: looked for once more after this
LOOT_SETTLE = 0.5  # let the loot counters finish animating
LOOT_AGAIN = 0.3  # between two readings of a base's loot
PAUSE_LOOK = 0.25  # between looks for the next base during the pause after Next

UNREAD_SCREENS = Path("screens/loot_unread")  # the last few bases whose loot couldn't be read, to learn it from


class SearchError(RuntimeError):
    pass


class SearchBlocked(SearchError):
    """"Unable to attack Village! Try again later.": a battle left without
    surrendering still runs on the server. Only closing the game for a few
    minutes clears it."""


class NextNotFound(SearchError):
    """No base showed: its Next button never came (or went away)."""


class GameRefreshed(SearchError):
    """The game's "New Content" window showed instead of a base: Refresh was
    pressed and the game reloaded to the village. Searching again is all it takes."""


class ConnectionLost(SearchError):
    """The game lost the server while scouting ("Connection lost"): Try Again
    was tapped and the village loaded again. Searching again is all it takes."""


class LootUnreadable(SearchError):
    """The bases showed, but their loot couldn't be read."""


class NextDidNothing(SearchError):
    """Next was tapped (twice) and the same base is still showing."""


@dataclass(frozen=True)
class Loot:
    gold: int
    elixir: int
    dark: int


# Called for every scouted base with its loot and whether it was accepted.
BaseCallback = Callable[[Loot, bool], None]


DARK_WORTH = 100  # one dark elixir counts as this much gold or elixir


def loot_value(loot: Loot, criteria: SearchConfig | None = None) -> int:
    """Gold + elixir + dark elixir, dark counted ``DARK_WORTH`` times."""
    return loot.gold + loot.elixir + loot.dark * DARK_WORTH


def is_worth_attacking(loot: Loot, criteria: SearchConfig) -> bool:
    """Whether ``loot`` meets the minimums: every one, or any one with
    ``match_any``."""
    checks = [getattr(loot, kind) >= least for kind, least in criteria.minimums().items()]
    enough = any(checks) if criteria.match_any and checks else all(checks)  # (none set: any base)
    return enough


NEVER = 10**12  # a minimum no base meets


def without_full(criteria: SearchConfig, full: set[str]) -> SearchConfig:
    """The minimums without those of the ``full`` storages: that loot would
    be lost, so it neither rules a base out nor (with ``match_any``) makes it
    worth attacking. As they are if none would be left for the others."""
    kinds = ("gold", "elixir", "dark")
    if not any(getattr(criteria, f"min_{k}") for k in kinds if k not in full):
        return criteria
    return replace(criteria, **{f"min_{k}": NEVER if criteria.match_any else 0 for k in kinds if k in full})


PACKED_PASSES = 8  # bases into a daily search from which a well defended Town Hall is taken too


@dataclass(frozen=True)
class DailyTargets:
    """Space left before matchmaking and the cost of reaching this base's Hall."""

    room: Loot
    stars_left: int
    approach: Callable[[], float | None]
    exposed: Callable[[], bool] | None = None
    rate: object | None = None  # optional daily search history
    packed: Callable[[], bool] | None = None  # strong defenses all round its Hall

    def _floor(self, count: int) -> float:
        """Minimum share of each useful resource, even with a deep Hall."""
        if self.stars_left == 1:  # 50% destruction alone finishes the bonus
            if count >= 16:
                return 0.60
            if count >= 8:
                return 0.75
            if count >= 3:
                return 0.90
        elif count >= 8:
            return 0.75 if count >= 16 else 0.85
        return 1.0

    def accepts(self, loot: Loot, wanted: SearchConfig, count: int, boost: int = 1) -> bool:
        if not self._worth(loot, wanted, count, boost):
            return False
        # Such a base gives one star. That's all the last one needs, and a long search costs more than it.
        if self.packed and self.stars_left > 1 and count < min(PACKED_PASSES, wanted.max_searches) and self.packed():
            log.info("Daily search: too many strong defenses round the Town Hall; on to another base")
            return False
        return True

    def _worth(self, loot: Loot, wanted: SearchConfig, count: int, boost: int) -> bool:
        # Give rich bases first pick. From opponent four, let a confirmed
        # event boost cover up to a quarter extra, before capping at room.
        if boost > 1 and count >= 4:
            loot = Loot(loot.gold * 5 // 4, loot.elixir * 5 // 4, loot.dark)
        gold, elixir = min(loot.gold, self.room.gold), min(loot.elixir, self.room.elixir)
        dark = min(loot.dark, self.room.dark)
        need_gold = min(wanted.min_gold, self.room.gold)
        need_elixir = min(wanted.min_elixir, self.room.elixir)
        total = need_gold + need_elixir
        last = self.stars_left == 1
        if total:
            enough = (gold >= need_gold and elixir >= need_elixir
                      or gold + elixir >= wanted.min_gold + wanted.min_elixir and dark >= 10_000)
            share = (gold + elixir) / total
            floor = self._floor(count)
            # Only soften the automatic middle of the search. Retain the
            # early difficulty checks, late guarantees and stronger offers.
            if (self.rate and not enough and 3 <= count < 16
                    and gold >= 0.75 * need_gold and elixir >= 0.75 * need_elixir
                    and self.rate.worth(gold, elixir, count)):
                log.info("Daily search: useful loot meets the measured rate at opponent %d", count)
                return True
            if not enough and gold >= floor * need_gold and elixir >= floor * need_elixir:
                log.info("Daily search: taking at least %.0f%% of each useful target after %d bases",
                         floor * 100, count)
                return True
        else:
            # Only dark elixir still fits. Give it a few offers, then
            # finish the bonus even if every opponent has little to steal.
            need = min(10_000, self.room.dark)
            enough = dark >= need or count >= min(4, wanted.max_searches)
            share = dark / need if need else 1.0
        # Save the building search for plausible offers. An exposed Hall
        # can finish the bonus for slightly less loot. A deep Hall only
        # vetoes a marginal offer early; never pass up a windfall for it.
        if not enough and share < (0.70 if last else 0.90):
            return False
        can_pass = count < min(3, wanted.max_searches) and share < 1.2
        if enough and not can_pass:
            return True
        cost = self.approach()
        if cost is not None:
            log.info("Daily search: dragon route %.0f, %d star(s) left, usable %d gold, %d elixir, %d dark",
                     cost, self.stars_left, gold, elixir, dark)
            if cost <= (340 if last else 285):
                return True
        if last and self.exposed and self.exposed():
            log.info("Daily search: exposed resource buildings for the last star")
            return True
        if cost is None:
            log.info("Daily search: no reliable dragon route; deciding by usable loot")
            return enough
        # With nothing left to store, give a short route one extra chance.
        if not total and not self.room.dark and cost > 400 and count == 1 and can_pass:
            return False
        if cost >= 520 and can_pass:
            return False
        return enough


def daily_targets(wanted: SearchConfig, before: Loot | None, sizes: dict[str, int],
                  stars_left: int, approach: Callable[[], float | None],
                  exposed: Callable[[], bool] | None = None,
                  packed: Callable[[], bool] | None = None) -> DailyTargets | None:
    """Only the automatic high-Town-Hall minimums can be traded against stars."""
    if (wanted.minimums_by_hand or wanted.match_any or wanted.min_dark
            or wanted.min_gold != SEARCH_TOP or wanted.min_elixir != SEARCH_TOP):
        return None
    if before is None or any(sizes.get(k, 0) <= 0 for k in ("gold", "elixir", "dark")):
        log.info("Daily search: storage room unknown; keeping normal minimums")
        return None
    room = Loot(*(max(0, sizes[k] - getattr(before, k)) for k in ("gold", "elixir", "dark")))
    log.info("Daily search: room for %d gold, %d elixir, %d dark", room.gold, room.elixir, room.dark)
    return DailyTargets(room, stars_left, approach, exposed, packed=packed)


LOWEST_SHARE = 0.5  # a long search lowers the minimums to half of them at most


def eased(criteria: SearchConfig, count: int) -> SearchConfig:
    """The minimums for base ``count`` of a search: lowered by
    ``lower_by`` after each ``lower_after`` bases (see SearchConfig)."""
    if criteria.lower_after <= 0 or criteria.lower_by <= 0:
        return criteria
    steps = (count - 1) // criteria.lower_after
    share = max(LOWEST_SHARE, 1 - steps * criteria.lower_by)
    if share >= 1:
        return criteria
    return criteria.scaled(share)


# How far out a base's loot sits (0 middle, 1 edge; see farmbot/basescore.py),
# given its loot; None when it can't be told.
ReachJudge = Callable[[Loot], "float | None"]


def too_deep(judge: ReachJudge | None, loot: Loot, criteria: SearchConfig) -> float | None:
    """How far out the loot sits, when that's under ``min_loot_reach``
    (the base is passed over), else None."""
    if judge is None or not criteria.min_loot_reach:
        return None
    try:
        out = judge(loot)
    except Exception as exc:  # noqa: BLE001 - a judge's fault never stops the search
        log.debug("Loot reach not measured: %s", exc)
        return None
    return out if out is not None and out < criteria.min_loot_reach else None


def near_miss(rng: random.Random, loot: Loot, criteria: SearchConfig, accepted: bool) -> bool | None:
    """"Imperfect choices": True to attack a base up to NEAR under the
    minimums after all, False to pass over one up to NEAR over them, None
    to leave the choice as it is (nearly always)."""
    scaled = criteria.scaled
    if not any(criteria.minimums().values()):
        return None  # no minimums: every base is taken
    if accepted:
        just = not is_worth_attacking(loot, scaled(1 + human.NEAR))
        return False if just and rng.random() < human.SKIP_OVER else None
    just = is_worth_attacking(loot, scaled(1 - human.NEAR))
    return True if just and rng.random() < human.TAKE_UNDER else None


def asked(criteria: SearchConfig) -> str:
    """The minimums in words, for the log: "gold 400,000, elixir 320,000, dark 0"."""
    kinds = {"gold": criteria.min_gold, "elixir": criteria.min_elixir, "dark": criteria.min_dark}
    # (one a full storage has no use for is NEVER, less what a long search takes off it)
    return ", ".join(f"{kind} not looked for" if least >= NEVER // 100 else f"{kind} {least:,}"
                     for kind, least in kinds.items())


def closeness(loot: Loot, criteria: SearchConfig) -> float:
    """How near ``loot`` comes to the minimums (1: it meets them): what a
    person weighs when deciding how long to look at a base."""
    shares = [getattr(loot, kind) / least for kind, least in criteria.minimums().items()]
    if not shares:
        return 1.0
    return max(shares) if criteria.match_any else min(shares)


def look_at_base(game: Game, loot: Loot, criteria: SearchConfig, picked: bool, on: bool) -> None:
    """"Look at each base": a quick look at a poor one, longer at one close
    to the minimums, a moment at the one picked."""
    centre = human.look_centre(closeness(loot, criteria), picked)
    seconds = human.look(game.rng, centre) if on else 0.0
    game.note("look_at_bases", human.look_extra(centre), seconds)
    if seconds:
        game.wait(seconds, exact=True)


# The most loot a base can offer, boosted (3x) included: a reading over it is
# scenery read as digits (1 Dec: dark read 55,555,555,555; any read in battle
# then looked like 99% taken, and the battle was ended 23 s in).
LOOT_MOST = {"loot_gold": 30_000_000, "loot_elixir": 30_000_000, "loot_dark": 1_500_000}


def hud_region(game: Game, regions: RegionsConfig, name: str, measure: bool = True) -> Rect:
    """A loot or resource region, moved in by the HUD's inset: one placed from
    the left edge further right, one placed from the right edge further left."""
    r = game.region(regions.rect(name))
    inset = hud.inset(game, measure)
    return Rect(r.x - inset if getattr(regions, name)[0] < 0 else r.x + inset, r.y, r.w, r.h)


def _loot_number(game: Game, regions: RegionsConfig, name: str) -> int | None:
    region = hud_region(game, regions, name)
    most = LOOT_MOST.get(name)

    def read(*style) -> int | None:
        got = game.read_number(region, T.LOOT_FONT, *style)
        if got is not None and most is not None and got > most:
            log.debug("%s read as %d: more than any base holds; not taken", name, got)
            return None
        return got

    found = read()
    if found is None:
        # Snow behind the digits passes for their white and joins them: again without its blue.
        found = read(SNOW)
    # A snow drift beside the digits, taller than they are, taken for their
    # height hides them (or leaves itself, read as a "5"): read again with
    # the height most pieces stand, and the longer reading is the number.
    beside = read(SCENERY)
    if beside is not None and (found is None or len(str(beside)) > len(str(found))):
        found = beside
    # With "Loot Available 2x" the digits are yellow (white reads bits of the
    # cupcake beside them, "15"): the longer of the two readings is the number.
    yellow = read(YELLOW)
    if yellow is not None and (found is None or len(str(yellow)) > len(str(found))):
        return yellow
    return found


def read_loot(game: Game, regions: RegionsConfig, reads: list | None = None) -> Loot | None:
    """The base's Available Loot, or None if gold or elixir can't be read
    (dark elixir unread counts as 0: low Town Halls have none). ``reads``: each
    number as read (None: not read) is added to it, for the log when it fails."""
    gold = _loot_number(game, regions, "loot_gold")
    elixir = _loot_number(game, regions, "loot_elixir")
    known = gold is not None and elixir is not None
    dark = _loot_number(game, regions, "loot_dark") if known or reads is not None else None
    if reads is not None:
        reads.append((gold, elixir, dark))
    if gold is None or elixir is None:
        # A HUD inset remembered from a misleading screen: measured again here, and read again if it changed.
        if hud.remeasure(game):
            return read_loot(game, regions, reads)
        return None
    # Dark elixir is absent on low town halls; treat unreadable as zero.
    return Loot(gold, elixir, dark or 0)


def describe_reads(reads: list) -> str:
    """"985,746 / ? / 7,698; ...": each reading of gold / elixir / dark, for a failure's log line."""
    def one(n):
        return "?" if n is None else f"{n:,}"
    return "; ".join(" / ".join(one(n) for n in read) for read in reads) or "none"


# A loot boost (a food item, 16 Nov 2026) shows "Loot Available 2x:" over a
# base's loot, the numbers in yellow and already multiplied: a base is judged
# on what it holds, the shown loot divided by the boost.
BOOST_LABEL = 50  # px above the gold row the label sits in, at most
BOOST_WORDS = ("loot", "ailable", "avail")  # (OCR reads the label loosely: "Loot·ailable 2k:")
BOOST_NUMBER = re.compile(r"(\d+)\s*[x×k]")
BOOST_USUAL = 2  # the boost when its label shows but its number can't be read


def loot_boost(game: Game, regions: RegionsConfig, elixir: int | None = None) -> int:
    """How many times the shown loot is multiplied: 1 without a boost, else
    the label's number. The elixir row tells: white (pinkish) without one,
    yellow with one (gold's digits are a little yellow either way). With the
    base's ``elixir`` read, its yellow digits alone must read that number: a
    yellow building behind white digits reads as a stray digit or two."""
    row = hud_region(game, regions, "loot_elixir")
    yellow = game.read_number(row, T.LOOT_FONT, YELLOW)
    if yellow is None or (elixir is not None and yellow != elixir):
        return 1
    gold = hud_region(game, regions, "loot_gold")
    from farmbot import wordbuttons

    top = max(gold.y - BOOST_LABEL, 0)
    try:
        lines = wordbuttons.read(game.screen[top:gold.y + gold.h // 2, 0:gold.x + gold.w + 150])
    except Exception as exc:  # (no OCR on this Windows: the usual boost)
        log.debug("Couldn't read the loot boost's label: %s", exc)
        lines = []
    for _, text in lines:
        low = text.lower()
        if any(w in low for w in BOOST_WORDS):
            found = BOOST_NUMBER.search(low.split("ailable")[-1])
            if found and 1 < int(found.group(1)) <= 10:
                return int(found.group(1))
            if "av" in low and "loot" in low[low.index("av"):]:  # "Available Loot:", no boost
                return 1
            return BOOST_USUAL
    return BOOST_USUAL  # yellow loot digits are the boost's


def unboosted(loot: Loot, boost: int) -> Loot:
    """What a base holds, from the loot shown under a ``boost``."""
    if boost <= 1:
        return loot
    return Loot(loot.gold // boost, loot.elixir // boost, loot.dark // boost)


SETTLE_READS = 4  # tries at a steady reading of a base's loot


def read_settled_loot(game: Game, regions: RegionsConfig, interval: float = LOOT_AGAIN,
                      tries: int = SETTLE_READS, reads: list | None = None, last: Loot | None = None) -> Loot | None:
    """The base's loot once two readings in a row agree: the counters
    count up when a base loads, and a reading mid-way is wrong. ``None``
    if it never reads the same twice in ``tries``. ``reads``: as for :func:`read_loot`."""
    for attempt in range(tries):
        if attempt:
            game.wait(interval)
            game.refresh()
        loot = read_loot(game, regions, reads)
        if loot is not None and loot == last:
            return loot
        last = loot
    return None


def _own(game: Game, regions: RegionsConfig, name: str, shift: int = 0) -> int | None:
    r = hud_region(game, regions, name, measure=not shift)
    return game.read_number(Rect(r.x - shift, r.y, r.w, r.h), T.LOOT_FONT)


def own_gold(game: Game, regions: RegionsConfig, shift: int = 0) -> int | None:
    """Your gold, read from the home village's resource bar (``shift``
    pixels further left: a window open on the right pushes the bar over)."""
    return _own(game, regions, "own_gold", shift)


def own_resources(game: Game, regions: RegionsConfig, shift: int = 0) -> Loot | None:
    """Your gold, elixir and dark elixir from the home village's resource bar."""
    gold = own_gold(game, regions, shift)
    elixir = _own(game, regions, "own_elixir", shift)
    if gold is None or elixir is None:
        return None
    dark = _own(game, regions, "own_dark", shift) if has_dark(game, regions, shift) else 0
    if dark is None and getattr(game, "mobile", None):
        # A later readable bar would otherwise count the entire balance as loot.
        log.debug("Phone balance excluded: dark elixir unreadable")
        return None
    return Loot(gold, elixir, dark or 0)


# Tapping a resource bar opens a box under it, "Max: 21 000 000" first; tapping
# it again closes it (in the builder base too). The "Max:" label is
# smaller than the number, so pieces shorter than the digits are left out.
MAX_STYLE = TextStyle(min_height_ratio=0.85)
# The box's look and place change with the game's updates (November 2026:
# light, wider, with "Production per hour" and "In treasury" rows under
# "Max:"), so "Max:" is looked for anywhere in a wide area under the bar
# (any look of it in icons/storage_max/) and its number read on its row.
MAX_AREA = (10, 100)  # top and height of where "Max:" may be, below the bar's middle
MAX_SPAN = (430, 40)  # the area reaches this far left of the bar's number and right of it
MAX_ROW_HEIGHT = 30  # the "Max:" row's number, centred on the label
LEAST_STORAGE = 1000  # no storage holds less (a town hall 1's gold storage holds 1 500)
ROUND_SIZE = 500  # what storages hold comes in steps of this at least
OVER_FULL = 3  # a storage holding more than its size holds at most this many times it


def _max_region(game: Game, regions: RegionsConfig, kind: str) -> Rect:
    """Where the box's "Max:" label can be, under the ``kind`` bar."""
    r = hud_region(game, regions, f"own_{kind}")
    middle = r.y + r.h // 2
    left = max(r.x + r.w - MAX_SPAN[0], 0)
    return Rect(left, middle + MAX_AREA[0], r.x + r.w + MAX_SPAN[1] - left, MAX_AREA[1])


def _max_number_region(label, area: Rect) -> Rect:
    """The "Max:" row's number: right of its label, to the area's right edge."""
    x = label.x + label.w // 2 + 2
    return Rect(x, label.y - MAX_ROW_HEIGHT // 2, area.x + area.w - x, MAX_ROW_HEIGHT)


def has_dark(game: Game, regions: RegionsConfig, shift: int = 0) -> bool:
    """Whether the home village's third bar is dark elixir. Below town hall
    7 there's none, and the gems' bar is there (with a gem by its number):
    read as dark elixir it'd be the gems, and a tap on it opens the Shop."""
    if not game.has(T.GEM):
        return True
    r = hud_region(game, regions, "own_dark", measure=not shift)
    # The bar's icon, right of its number (a window open on the right pushes it ``shift`` over),
    # and no taller than its bar: the next bar down (the gems', from town hall 7) isn't it.
    x = r.x - shift
    icons = game.find_all(T.GEM, region=Rect(x, max(r.y - r.h, 0), game.size[0] - x, 3 * r.h))
    return not any(r.y - r.h // 4 <= m.y <= r.y + r.h + r.h // 4 for m in icons)  # (its middle in the bar)


def storage_max(game: Game, regions: RegionsConfig, kind: str) -> int | None:
    """How much the ``kind`` storages hold, from the box tapping its bar
    opens (closed again after). ``None`` without the "Max:" picture."""
    if not game.has(T.STORAGE_MAX):
        return None
    r = hud_region(game, regions, f"own_{kind}")
    bar = (r.x + r.w // 2, r.y + r.h // 2)
    where = _max_region(game, regions, kind)

    def label():
        # The topmost "Max:" (the box's first row).
        found = game.find_all(T.STORAGE_MAX, region=where)
        return min(found, key=lambda m: m.y) if found else None

    def is_open() -> bool:
        game.refresh()
        return label() is not None

    most = None
    for _ in range(2):  # a second tap if the game missed the first
        game.tap(*bar)
        if _soon(game, is_open, MAX_OPENS):
            m = label()
            if m is not None:
                most = game.vision.read_number(game._current(), _max_number_region(m, where), T.LOOT_FONT,
                                               MAX_STYLE)
            break
    # Close it. The home village's light box (November 2026) stays open on a
    # second tap on the bar: a tap on the box itself closes it (it takes the
    # tap), so it gets that tap first, not a wasted one on the bar (seen as a
    # double tap on each bar). The dark, see-through box (the builder base's)
    # closes from the bar: never tapped first, a tap on it reaches what's
    # under it (the builder base's boat: home).
    game.refresh()
    m = label()
    order = ("box", "bar") if m is not None and _light_box(game, m) else ("bar", "box", "bar")
    for close in order:
        game.refresh()
        m = label()
        if m is None:
            break
        game.tap(*((m.x, m.y) if close == "box" else bar))
        if _soon(game, lambda: not is_open(), MAX_CLOSES):
            break
    return most


LIGHT_BOX = 0.5  # share of bright pixels around "Max:" in the light box (about 0.76); the see-through one far less


def _light_box(game: Game, label) -> bool:
    """Whether the storage's box is the light one, which a tap closes."""
    area = game.screen[max(label.y - label.h, 0):label.y + label.h, max(label.x - 2 * label.w, 0):label.x + 2 * label.w]
    if area.size == 0:
        return False
    return float((cv2.cvtColor(area, cv2.COLOR_BGR2HSV)[:, :, 2] >= 200).mean()) >= LIGHT_BOX


MAX_OPENS = 1.2  # seconds the storage's box takes to open at most (it's looked for as it does)
MAX_CLOSES = 0.9


def _soon(game: Game, done, timeout: float, first: float = 0.25, interval: float = 0.2) -> bool:
    """``done()`` comes true within ``timeout`` seconds, looked at every
    ``interval`` (a screenshot takes ~0.2 s itself)."""
    deadline = game.clock() + timeout
    game.wait(first)
    while not done():
        if game.clock() >= deadline:
            return False
        game.wait(interval)
    return True


def storage_maxes(game: Game, regions: RegionsConfig, kinds: tuple[str, ...] = ("gold", "elixir", "dark")
                  ) -> dict[str, int]:
    """What each storage holds (no dark elixir on low town halls). The
    builder base has only ``("gold", "elixir")``: its third bar is gems."""
    game.refresh()
    maxes = {}
    if "dark" in kinds and not has_dark(game, regions):
        log.info("No dark elixir in this village yet (town hall 7): not reading its storages")
        kinds = tuple(k for k in kinds if k != "dark")
    for kind in kinds:
        held = _own(game, regions, f"own_{kind}")
        if held is None:
            continue  # no such bar
        most = storage_max(game, regions, kind)
        # A misread size (say, numbers read at the wrong place before the
        # UI's scale is known) would make that storage look full, or keep
        # nothing of it: only a size that can hold what's in it is kept.
        # A storage can hold more than its size, though (rewards go in over
        # it: 7 071 000 gold seen in 6 500 000, 12 724 973 elixir too): a
        # round size, as storages' are, not far under what's in it is then
        # believed all the same.
        over = most and most % ROUND_SIZE == 0 and held <= most * OVER_FULL
        if most and most >= LEAST_STORAGE and (most >= held or over):
            maxes[kind] = most
        elif most:
            log.info("Storage size read as %s for %s holding %s: not believed", f"{most:,}", kind, f"{held:,}")
    return maxes


FULL_AMOUNT = 0.99  # of what a storage holds: a little short of it is full enough


def full_by_amount(loot: Loot, maxes: dict[str, int], share: float = FULL_AMOUNT) -> set[str]:
    """Which storages are full (hold ``share`` of what they can), from what's in them and what they hold."""
    return {k for k, most in maxes.items() if getattr(loot, k) >= most * share}


def start_search(game: Game, super_troops: bool = False, dark: int | None = None) -> int:
    """Home village → Battle → Find a Match → Attack! (army screen).
    ``super_troops``: on the army screen, boost the super troops showing
    Activate first, with ``dark``, the dark elixir you have. Returns how
    many were boosted."""
    game.refresh()
    # The battle menu may already be open (e.g. after a failed round).
    if not game.find(T.FIND_MATCH) and not game.click(T.BATTLE):
        # A window over the village (an event's page opens by itself): closed, and looked for once more.
        from farmbot.tasks.village import clear_popups

        closed = clear_popups(game, rounds=2)
        if closed:
            log.info("A window covered the village before the search: closed it")
            game.refresh()
        if not closed or not (game.find(T.FIND_MATCH) or game.click(T.BATTLE)):
            raise SearchError("battle button not visible; is the home village showing?")
    if not _find_a_match(game, timeout=5):
        # A tap on Battle can go unanswered (the village just back from an
        # attack, say), or open a window first (the game's news, "League
        # Overview" after an update): closed, and Battle tapped once more.
        from farmbot.tasks.village import clear_popups

        if clear_popups(game):
            log.info("A window opened instead of the battle menu: closed it")
            game.refresh()
        if not (game.find(T.FIND_MATCH) or game.click(T.BATTLE)) or not _find_a_match(game, timeout=5):
            raise SearchError("find-a-match button did not appear")
    # Newer versions confirm the army first; older ones go straight to scouting.
    boosted = 0
    if super_troops and game.has(T.ARMY_ATTACK) and game.wait_for(T.ARMY_ATTACK, timeout=ARMY_ATTACK_TIMEOUT):
        from farmbot.tasks.super_troops import activate_super_troops

        boosted = activate_super_troops(game, dark)
    if game.has(T.ARMY_ATTACK) and game.click_when_visible(T.ARMY_ATTACK, timeout=ARMY_ATTACK_TIMEOUT):
        log.debug("Confirmed army")
    if game.has(T.LAYOUT_OBSTRUCTED):
        from farmbot.tasks.village import attack_despite_obstructed_layout

        game.wait(OBSTRUCTED_WAIT)
        game.refresh()
        attack_despite_obstructed_layout(game)
    return boosted


# The battle menu has two "Find a Match" buttons: the regular Battle card's
# (x about 227 on the bot's screen) and Ranked Battle's (about 586), which
# spends one of the day's ranked attacks. Only one left of this is tapped:
# while a battle left midway still runs, the regular card shows a countdown
# instead, and as the menu opens Ranked Battle's can be drawn first, so
# "the leftmost one" alone would be Ranked Battle's.
REGULAR_MATCH_RIGHT = 407


def _find_a_match(game: Game, timeout: float) -> bool:
    """Tap the regular Battle's Find a Match, never Ranked Battle's. Raises
    :class:`SearchBlocked` if its card shows "Attack available in" (the
    lockout, shown in the menu). True if it was tapped."""
    deadline = game.clock() + timeout
    while True:
        game.refresh()
        if game.has(T.ATTACK_COOLDOWN) and game.find(T.ATTACK_COOLDOWN):
            log.warning("Attack countdown in the battle menu: %s", _screen_state(game))
            raise SearchBlocked("lockout screen detected (attack countdown): the Battle card says \"Attack "
                                "available in\" (a battle left without surrendering still runs)")
        regular = Rect(0, 0, REGULAR_MATCH_RIGHT + hud.inset(game), game.size[1])  # (the menu moves in with the HUD)
        if game.click(T.FIND_MATCH, region=regular, leftmost=True):
            return True
        if game.clock() >= deadline:
            return False
        game.wait(SEARCH_POLL, exact=True)


NEXT_TIMEOUT = 40  # s for a base to show (slow emulators and networks take a while on the clouds)
# ...and at most this long while the game still says "Searching for opponents...": offline,
# it says so for about a minute before "Connection lost" (MuMu, 24 Nov 2026: 62 s).
SEARCHING_MOST = 90
ARMY_RETAP = 3  # s the army window may stay up after Attack! before it's tapped again
RECALIBRATE_AFTER = 10  # s without Next before the UI scale is measured again on this screen
# "Unable to attack Village!" is drawn a little differently on some emulators:
# looked for less strictly than other pictures (it's only looked for here).
UNABLE_THRESHOLD = 0.72
# ...and the screen it's on is nearly all white: what's left when the picture misses.
WHITE_PIXEL = (40, 215)  # saturation at most, value at least
LOCKOUT_WHITE = 0.6  # share of the screen that white


def white_share(screen: np.ndarray) -> float:
    """Share of ``screen`` that is plain white (the "Unable to attack" screen)."""
    import cv2

    small = cv2.resize(screen, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    white = (hsv[..., 1] <= WHITE_PIXEL[0]) & (hsv[..., 2] >= WHITE_PIXEL[1])
    return float(white.mean())


def _searching(game: Game) -> bool:
    """Still "Searching for opponents...": the white clouds of a search, not
    the lockout's white screen."""
    return game.has(T.SEARCHING) and game.find(T.SEARCHING) is not None


def _unable_to_attack(game: Game) -> bool:
    return game.has(T.UNABLE_TO_ATTACK) and game.find(T.UNABLE_TO_ATTACK, threshold=UNABLE_THRESHOLD) is not None


def _screen_state(game: Game) -> str:
    """What the screen looks like, for the log: each picture's score, the UI
    scale and how much of it is white."""
    return (f"{game.scores(T.NEXT, T.UNABLE_TO_ATTACK, T.RETURN_HOME)}; UI scale {game.ui_scale or 1.0:.2f}; "
            f"white {white_share(game.screen):.0%}")


def _blocked(game: Game, why: str) -> SearchBlocked:
    """The lockout: Return Home first if it's there, then the error that
    closes the game for a few minutes."""
    log.warning("Lockout screen (%s): %s", why, _screen_state(game))
    for button in (T.LOCKOUT_RETURN_HOME, T.RETURN_HOME):
        if game.has(button) and game.click(button):
            log.info("Pressed Return Home on the lockout screen")
            game.wait(RETURN_HOME_WAIT)
            break
    return SearchBlocked(f"lockout screen detected ({why}): Clash of Clans says \"Unable to attack Village! "
                         "Try again later.\" (a battle left without surrendering still runs)")


def _connection_lost(game: Game) -> bool:
    """The phone's "Connection lost" dialog over the scouting screen: its
    button tapped, and the village waited for. True if it showed."""
    from farmbot.tasks.village import DISCONNECTS, wait_for_reload

    for name in DISCONNECTS:
        if game.has(name) and game.find(name):
            log.warning("The game lost its connection while scouting (%s showing): tapped it",
                        name.rsplit("/", 1)[-1])
            game.click(name)
            game.wait(1.5)
            wait_for_reload(game)
            return True
    return False


def _begun(game: Game) -> bool:
    """Whether the base on screen is being fought: End Battle without Next."""
    return bool(game.has(T.END_BATTLE) and game.find(T.END_BATTLE) and not game.find(T.NEXT))


def _wait_for_base(game: Game, timeout: float = NEXT_TIMEOUT) -> bool:
    """Until a base shows (its Next button), or its battle, begun by itself as the countdown
    ran out (:func:`_begun`: a phone somebody used meanwhile). Raises :class:`SearchBlocked`
    if the game says it can't attack. Halfway through a long wait the UI
    scale is measured again, in case Next is there at another size. While
    the game still says "Searching for opponents..." it's waited on up to
    :data:`SEARCHING_MOST`: offline, "Connection lost" comes next."""
    from farmbot.tasks.village import DISCONNECTS

    start = game.clock()
    deadline = start + timeout
    recalibrated = False
    still_searching = False
    tapped = start
    while True:
        game.refresh()
        if game.find(T.NEXT):  # (on its own first: a base that's there isn't kept waiting)
            return True
        # Then the step's other looks at once (each a slow phone's second when missed; 1.5x
        # sooner with an A04s's threads). Not Return Home: only looked for without the clouds.
        game.prefetch([(T.UNABLE_TO_ATTACK, None, UNABLE_THRESHOLD), (T.SEARCHING, None), (T.NEW_CONTENT, None),
                       *((name, None) for name in DISCONNECTS)])
        if _unable_to_attack(game):
            raise _blocked(game, "its words")
        if _connection_lost(game):
            raise ConnectionLost("the game lost its connection while scouting: tapped Try Again")
        searching = _searching(game)
        if not searching and game.clock() - tapped >= ARMY_RETAP and game.has(T.ARMY_ATTACK):
            # Looked for once every ARMY_RETAP, and not under the search's clouds (the army
            # window gone): Attack! is looked for at several sizes, a slow phone's second
            # or more each time it's not there.
            found = game.click(T.ARMY_ATTACK)
            tapped = game.clock()
            if found:
                # the army window still up: its Attack! tap went unanswered (18 Nov 2026)
                log.info("The army window's Attack! didn't answer: tapped it again")
                continue
        if refresh_for_new_content(game):
            raise GameRefreshed("the game's \"New Content\" window showed instead of a base: refreshed")
        if not searching and game.has(T.RETURN_HOME) and game.find(T.RETURN_HOME):
            # A result screen instead of a base: the lockout's own Return
            # Home (its words drawn too differently to match), or a battle
            # left on its result.
            if white_share(game.screen) >= LOCKOUT_WHITE:
                raise _blocked(game, "a white screen with Return Home")
            log.warning("A battle result showed instead of a base: going home (%s)", _screen_state(game))
            game.click(T.RETURN_HOME)
            game.wait(RETURN_HOME_WAIT)
            raise NextNotFound("next button never appeared: a battle result showed instead of a base")
        if not recalibrated and game.clock() - start >= RECALIBRATE_AFTER:
            recalibrated = True
            if game.recalibrate(T.NEXT) and game.find(T.NEXT):
                return True
        if recalibrated and _begun(game):
            return True
        if game.clock() >= deadline:
            if searching and game.clock() < start + max(timeout, SEARCHING_MOST):
                # The clouds, not the lockout: a slow or lost connection.
                # Waited on: "Connection lost" comes next if it's gone.
                if not still_searching:
                    still_searching = True
                    log.warning("Still \"Searching for opponents\" after %ds: waiting up to %ds for the game",
                                timeout, max(timeout, SEARCHING_MOST))
                game.wait(0.5, exact=True)
                continue
            if searching:
                log.warning("Still \"Searching for opponents\" after %ds: the game's connection looks lost",
                            max(timeout, SEARCHING_MOST))
                return False
            if white_share(game.screen) >= LOCKOUT_WHITE:
                raise _blocked(game, "a white screen where a base should be")
            log.warning("Next not detected after %ds: %s", timeout, _screen_state(game))
            return False
        game.wait(SEARCH_POLL, exact=True)


NEW_CONTENT_RELOAD = 120  # s the game takes at most to reload to the village after Refresh


def refresh_for_new_content(game: Game) -> bool:
    """The game's "New Content" window ("Builder needs a moment to add new
    game data to the village... Choose Refresh to reload"): Refresh pressed,
    and the village waited for. Cancel would only bring it back. True if the
    window showed."""
    if not (game.has(T.NEW_CONTENT) and game.find(T.NEW_CONTENT)):
        return False
    log.info("The game has new content to load: pressing Refresh")
    if not game.click(T.NEW_CONTENT_REFRESH):
        return False
    if not game.wait_for(T.BATTLE, timeout=NEW_CONTENT_RELOAD):
        log.warning("The village didn't show within %ds of Refresh", NEW_CONTENT_RELOAD)
    return True


def _press_next(game: Game, regions: RegionsConfig, delay: float, loot: Loot | None, view: np.ndarray) -> Loot | None:
    """Tap Next (looked for once more if it's gone a moment), then wait
    ``delay``, looking for the next base meanwhile (see :func:`_pause_for_next`)."""
    if not game.click(T.NEXT):
        game.wait(NEXT_RETRY_WAIT, exact=True)
        game.refresh()
        if _begun(game):
            return  # (:func:`_wait_for_base` makes sure of it)
        if not game.click(T.NEXT):
            log.warning("Next not detected to tap: %s", _screen_state(game))
            raise NextNotFound("next button disappeared")
    return _pause_for_next(game, regions, game.lingered(delay), loot, view)


def _pause_for_next(game: Game, regions: RegionsConfig, pause: float, loot: Loot | None,
                    view: np.ndarray) -> Loot | None:
    """The ``pause`` after a tap on Next, never cut short, with the next base
    looked for during it: its loot then settles while the pause runs, not
    after it. Returns a first reading of that loot, at least LOOT_SETTLE after
    the base showed, with a new screenshot at least LOOT_AGAIN later to check
    it on. ``None``: not sure of a new base yet, nothing was read.

    The base before (``loot`` as shown, ``view``) stays up a moment after the
    tap: only a Next that went away (the clouds) and came back is a new
    base's, and one that looks or reads like the base before isn't taken."""
    tapped = game.clock()
    end = tapped + pause
    gone = False
    gap = PAUSE_LOOK
    while True:
        left = end - game.clock()
        if left < gap:
            game.wait(max(left, 0.0), exact=True)
            return None
        game.wait(gap, exact=True)
        began = game.clock()
        game.refresh()
        up = game.find(T.NEXT) is not None
        gap = max(PAUSE_LOOK, game.clock() - began)  # (a slow PC, busy loading the base, isn't looked at all the time)
        if up and gone:
            break
        gone = gone or not up
    showed = game.clock() - tapped
    game.wait(LOOT_SETTLE, exact=True)
    game.refresh()
    first = read_loot(game, regions) if game.find(T.NEXT) else None
    if first is None or first == loot or same_base(view, _view(game.screen)):
        game.wait(max(end - game.clock(), 0.0), exact=True)
        return None
    game.wait(max(end - game.clock(), LOOT_AGAIN), exact=True)
    game.refresh()
    if not game.find(T.NEXT):
        return None
    log.debug("The next base showed %.1fs after Next; its loot is checked after %.1fs", showed, game.clock() - tapped)
    return first


SAME_VIEW = 8.0  # mean grey difference (of 255) below which two looks at a base are the same base


def _view(screen):
    """A small grey picture of the screen: enough to tell two bases apart."""
    import cv2

    small = cv2.resize(screen, None, fx=0.125, fy=0.125, interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype("int16")


def same_base(before: np.ndarray | None, after: np.ndarray | None) -> bool:
    """Whether two small views (see :func:`_view`) show the same base: the
    loot alone can be the same on two bases."""
    if before is None or after is None or before.shape != after.shape:
        return False
    return float(abs(after - before).mean()) < SAME_VIEW


MAX_UNREADABLE = 3  # bases in a row whose loot can't be read before giving up


def _unread_loot(game: Game, regions: RegionsConfig, reads: list) -> str:
    """What the loot reader saw, for the log: each reading (gold / elixir / dark,
    "?" not read), where it looked on the screen, and what the screen was."""
    gold = hud_region(game, regions, "loot_gold")
    shape = getattr(game.screen, "shape", None)
    size = f"{shape[1]}x{shape[0]}" if shape is not None else "?"
    try:
        from farmbot import screens

        seen = screens.identify(game, refresh=False).value
    except Exception:  # (only for the log)
        seen = "?"
    return (f"reads {describe_reads(reads)}; gold looked for at {gold.x},{gold.y} {gold.w}x{gold.h} "
            f"on {size} (HUD inset {hud.inset(game, measure_now=False)}); the screen: {seen}")


def search(game: Game, criteria: SearchConfig, regions: RegionsConfig, on_base: BaseCallback | None = None,
           zoom_out: bool = False, look: bool = False, near: bool = False, judge: ReachJudge | None = None,
           daily: DailyTargets | None = None) -> Loot:
    """Press Next until a base meets ``criteria``; returns its loot.
    ``zoom_out``: the village was left zoomed in (on an upgrade), and the
    battle opens at its zoom: zoom out on the first base. ``look``: look at
    each base a while first, as a person would ("Look at each base").
    ``near``: "Imperfect choices": a base just under the minimums is
    sometimes attacked, one just over them sometimes passed over.
    ``judge``: how far out a base's loot sits, for ``min_loot_reach``.
    ``daily``: balance usable loot and a short route to the Star Bonus
    in place of random near misses for automatic high-level minimums.

    Must be called after :func:`start_search`. Raises :class:`SearchError`
    if the search gets stuck or exceeds ``criteria.max_searches``.
    """
    last: Loot | None = None
    last_view = None
    repeats = unreadable = 0
    zoomed = zoom_out
    boost: int | None = None  # the loot boost, read on the first base whose loot reads
    first: Loot | None = None  # the base's loot as read during the pause after Next, and still to be checked
    wanted = criteria
    for count in range(1, criteria.max_searches + 1):
        lowered = eased(criteria, count)
        if lowered != wanted and any(criteria.minimums().values()):
            log.info("%d bases without a match: now taking %s", count - 1, asked(lowered))
        wanted = lowered
        begun = False
        if first is None:
            if not _wait_for_base(game):
                raise NextNotFound(f"next button never appeared in {NEXT_TIMEOUT}s; search screen not loaded")
            begun = _begun(game)
            game.wait(LOOT_SETTLE)
            if count == 1 and zoom_out:
                game.zoom_out()
            game.refresh()
            begun = begun and _begun(game)  # (seen twice: End Battle may show a moment before Next)
        reads: list = []
        loot, zoomed = _read_loot(game, regions, zoomed, criteria.settle_reads, reads, first)
        if begun:
            # Nothing to choose any more: leaving would lose the battle.
            log.info("Base %d: its battle began by itself (the countdown ran out): attacking it (%s)", count,
                     "loot not read" if loot is None else
                     f"gold {loot.gold:,}, elixir {loot.elixir:,}, dark {loot.dark:,}")
            loot = loot or Loot(0, 0, 0)
            if on_base:
                on_base(loot, True)
            return loot
        if loot is None:
            unreadable += 1
            _keep_unread(game)
            said = _unread_loot(game, regions, reads)
            if unreadable >= MAX_UNREADABLE:
                raise LootUnreadable(f"could not read available loot on {unreadable} bases in a row (UI scale "
                                     f"{game.ui_scale or 1.0:.2f}; {said}); check regions and the loot font")
            log.warning("Base %d: loot not read, skipping it (%s)", count, said)
            first = _press_next(game, regions, criteria.next_delay, None, _view(game.screen))
            continue
        unreadable = 0
        if boost is None:
            boost = loot_boost(game, regions, loot.elixir)
            if boost > 1:
                log.info("Loot boost %dx on: reporting unboosted amounts%s", boost,
                         "; daily targets count 25% extra from base four" if daily else "")
        held = unboosted(loot, boost)
        accepted = _judge(game, count, held, boost, wanted, near, judge, daily)
        if on_base:
            on_base(held, accepted)
        look_at_base(game, held, wanted, accepted, look)
        if accepted:
            return loot
        view = _view(game.screen)
        if loot == last and same_base(last_view, view):
            repeats += 1
            if repeats >= 2:
                raise NextDidNothing("next tap did not change the base (tapped again, still the same); "
                                     "search is stuck")
            log.info("Base %d is the one before: the Next tap didn't take; tapping it again", count)
        else:
            repeats = 0
        last, last_view = loot, view
        first = _press_next(game, regions, criteria.next_delay, loot, view)
    raise SearchError(f"no base matched after {criteria.max_searches} searches")


def _keep_unread(game: Game) -> None:
    """Keep the screen of a base whose loot couldn't be read (the last few), so the reading can be improved."""
    from farmbot.tasks.village import _keep_screen

    _keep_screen(UNREAD_SCREENS, game.screen)


def _read_loot(game: Game, regions: RegionsConfig, zoomed: bool,
               tries: int = SETTLE_READS, reads: list | None = None, last: Loot | None = None) -> tuple[Loot | None, bool]:
    """The base's loot (None: unreadable), and whether the battle is zoomed out now. ``last``: a first reading made during the pause after Next."""
    loot = read_settled_loot(game, regions, tries=tries, reads=reads, last=last)
    if loot is None and not zoomed:
        # The battle opens at the village's zoom: left zoomed in on an
        # upgrade, the base's health bars can sit over the numbers.
        zoomed = True
        game.zoom_out()
        loot = read_settled_loot(game, regions, tries=tries, reads=reads)
    return loot, zoomed


def _judge(game: Game, count: int, held: Loot, boost: int, wanted: SearchConfig, near: bool,
           judge: ReachJudge | None, daily: DailyTargets | None = None) -> bool:
    """Whether to attack base ``count``, whose loot (boost taken off) is ``held``; logs the verdict."""
    accepted = daily.accepts(held, wanted, count, boost) if daily else is_worth_attacking(held, wanted)
    slip = near_miss(game.rng, held, wanted, accepted) if near and not daily else None
    if slip is not None:
        accepted = slip
    deep = too_deep(judge, held, wanted) if accepted else None
    if deep is not None:
        accepted = False
    log.info("Base %d: gold %s, elixir %s, dark %s%s%s%s%s", count, f"{held.gold:,}", f"{held.elixir:,}",
             f"{held.dark:,}", f" ({boost}x shown)" if boost > 1 else "", "  → attack" if accepted else "",
             "" if slip is None else " (a little under the minimums: taken anyway)" if slip else
             " (meets the minimums, only just: passed over)",
             "" if deep is None else f" (its loot sits deep, {deep:.0%} of the way out, under "
                                     f"{wanted.min_loot_reach:.0%}: passed over)")
    return accepted
