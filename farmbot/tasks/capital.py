"""Clan Capital raids on Raid Weekends.

Raid Weekend runs from Friday 07:00 to Monday 07:00 UTC. While raid attacks
are left, a red badge with a sword shows over the capital airship (bottom
left of the home village, under the event buttons, which the arrow at their
end folds away). The airship opens the capital, or the last raid's summary
whose Next Raid leads straight to the raid map. There the district furthest
along is picked, and its Attack opens "Attack Now?". The army is the
player's own, set in the game (it must be full to attack), and is read from
the troop bar once the raid starts:

* the troops are dropped in one clump, quickly once a card's count is
  known (from the raid before), so they arrive together, inside one heal;
* Super Miners (and other ground troops) are healed on a schedule: the
  first heal 25 s after the drop (sooner if one falls under
  ``miner_heal_at``), the next 17 s later, each just ahead of them over the
  buildings they'll dig through (they stay there longest). A heal waits a
  little while they read healthy. They're mostly underground, so their bars
  show only a quarter of the time: in between they're taken to be under
  the buildings whose own (purple) bars show, the ones being hit. When they
  near the screen's edge, or are lost near it, the view is dragged after
  them;
* Flying Fortresses are healed once one falls under ``fortress_heal_at``;
* skeleton spells go in the middle of the base at the start;
* lightning goes at the start where the most buildings stand close
  together (the walled middle, where the defences are), so its splash hits
  them all; of two such places, the one nearer the troops. So does any
  spell it has no picture of.

Capital Gold is never spent.
"""

from __future__ import annotations

import logging
import math
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

import cv2
import numpy as np

from farmbot.game import Game, T
from farmbot.tasks import capital_army

if TYPE_CHECKING:
    from pathlib import Path

    from farmbot.config import CapitalConfig
    from farmbot.text import Font

log = logging.getLogger(__name__)

# Friday 07:00 UTC to Monday 07:00 UTC.
WEEKEND_START = (4, 7)  # weekday (Monday 0), hour
WEEKEND_HOURS = 72
MAX_RAIDS = 6  # raid attacks a weekend (5, and a bonus one)
# The last raid_capital's raids: (district, % before, % after), None where unread.
results: list[tuple[str, int | None, int | None]] = []
# What kept the last raid_capital from raiding, when it's for the player to know ("" for nothing).
problem = ""
ARMY_NOT_FULL = ("The capital army isn't full, so the game won't raid with it. Fill it in the game: "
                 "Clan Capital, a district's Attack, Edit army.")
MAP_NOT_OPEN = "The raid map didn't open, so no raids were made. It's tried again every hour."

# The raid map is drawn the same for every clan: each district's stars (the
# middle one) and the district's building, which is tapped to pick it.
DISTRICTS = {
    "Capital Peak": ((585, 222), (555, 310)),
    "Barbarian Camp": ((760, 364), (730, 460)),
    "Wizard Valley": ((588, 440), (560, 530)),
    "Balloon Lagoon": ((440, 578), (410, 670)),
    "Builder's Workshop": ((700, 605), (670, 700)),
    "Dragon Cliffs": ((885, 537), (855, 630)),
    "Golem Quarry": ((281, 694), (255, 790)),
    "Skeleton Park": ((542, 738), (515, 830)),
    "Goblin Mines": ((826, 735), (800, 830)),
}
STAR_GAP = 33  # px between a district's stars
STAR_HALF = 11  # px: half the box looked at for each star
# Left of a district's stars, its destruction so far ("88%"): white digits,
# right-aligned against the stars, read with the font in ``PERCENT_FONT``.
PERCENT_FONT = "fonts/capital"
PERCENT_BOX = (-125, -14, 77, 28)  # x, y off the middle star, width, height
PERCENT_SURE = 0.75  # each digit's least match (true ones read 0.8+; a 6 before it was learnt read 0 at 0.65)
PERCENT_PAIR = 1.2  # a piece this many times wider than high is two touching digits (one is ~0.9)

AIRSHIP_LIKENESS = 0.8  # the village's zoom varies a little: ~0.93 seen, other places under 0.7

COLOURFUL = 70  # mean saturation of a card in colour; greyed ones are near 0
SLOT_LIT = 25  # a bar card with units left: greyed ones are near 0, pale ones (Frost, Raid Cart) 40-70

# Timings, in seconds.
SETTLE = 1  # after a tap or a drag, for the screen to settle (and between looks while waiting)
BADGE_DRAG_SETTLE = 1.5  # after dragging the village up to find the airship
START_RAID_TIMEOUT = 10  # for the capital to open after the airship's tapped
START_RAID_WAIT = 2  # after starting the clan's raid
RAID_MAP_TIMEOUT = 15  # for the raid map to open
RAID_MAP_WAIT = 2  # after tapping a raid map button
RETURN_HOME_WAIT = 4  # after Return Home, for the village to load
LEAVE_WAIT = 2.5  # after leaving a raid map or a result
CLOSE_WAIT = 1.5  # after closing a window
DISTRICT_ATTACK_TIMEOUT = 4  # for a district's Attack to show
ATTACK_NOW_TIMEOUT = 5  # for Attack Now to show
ATTACK_NOW_WAIT = 0.5  # before tapping Attack Now
RESULT_GRACE = 30  # seconds past the battle's own time for its result to show
RESULT_POLL = 1  # between looks for the result
# The raid map can open scrolled down, past the districts' places (live
# 2026-12-20): a drag down brings its top, where they're read, in view.
MAP_TOP_DRAG = ((590, 205), (590, 685))
MAP_DRAG_MS = 800
SURRENDER_TIMEOUT = 4  # for Surrender's Okay
SURRENDER_RESULT_TIMEOUT = 15  # for the result after surrendering
LEAVE_RAID_TIMEOUT = 10  # for the raid map's Leave after a battle
BATTLE_START_TIMEOUT = 15  # for the battle to begin
CARD_TAP_WAIT = 0.3  # after selecting a card, before its count corner is read
BURST_WAIT = 0.4  # after a burst of quick taps
DROP_WAIT = 0.3  # the card greys a moment after its last unit; sooner, a tap more drops the next card
PAN_WAIT = 0.5  # after dragging the view after the miners
HEAL_POLL = 0.3  # between looks while the miners are watched for heals

# The raid's troop bar: card slots from the left, troops then spells, in the
# order they were added to the army. The cards' pictures (from the army
# editor's list) show smaller there.
# The cards are ~89 px wide, ~99 apart, with ~11 px more between the
# troops and the spells: where each is, is read off the bar (``card_xs``).
BAR_Y = 850
BAR_FIRST_X = 88  # where the cards would be when the bar can't be read
BAR_STEP = 100
CARD_WIDTH = (70, 110)  # px: a lit card header's width (the count "x2" splits it: joined over gaps)
CARD_SPLIT = 8  # px: widest gap within one header
BAR_SLOTS = 10
BAR_CARD_SCALES = (0.6, 0.65, 0.7, 0.75, 0.8)
CARD_HEADER = 120  # brightness of a card's top (~195); an empty slot's ~55
BAR_CARD_LIKENESS = 0.75  # the right card ~0.95, another ~0.55, an empty slot under 0.4
ALL = 30  # "every one the card has": more than any army holds; also a count that couldn't be read
COUNT_FONT = "fonts/capital_count"  # the "xN" on a raid card (3 and 8 borrowed from the home village's)
COUNT_SURE = 0.78  # each digit's least match: true ones read 0.82+, the nearest wrong one 0.73
COUNT_BOX = (-5, -82, 60, 52)  # x and y off the card's middle and BAR_Y, w, h: the count over an unpicked card
MAIN_TROOPS = ("super_miner", "flying_fortress")
# "skeleton" is the Graveyard Spell (its card shows a skull).
SPELLS = ("heal", "skeleton", "lightning", "rage", "jump", "frost")
# Two cards alike in shape (Rage and Graveyard, Jump and Lightning are the
# same barrel and bottle) but not in colour: of matches this close, the one
# whose colours are nearer the card's wins.
CARD_RIVALS = 0.12
# A match this far off the card's colours is a look-alike of a card with no
# picture (each channel's mean, 0-255: the right card ~10-13, Jump on
# Lightning ~36): it's left unknown.
CARD_COLOUR_GAP = 25

# Health bars over the units: a thin bright green fill (and a dark rest).
BAR_AREA = (60, 760)  # y range looked at: under the top banner, above the troop bar (a 920-high screen)
SHIP_FROM_BOTTOM = 120  # (800 on a 920-high screen)
BAR_FROM_BOTTOM = 160  # the troop bar's height: a phone's screen is shorter (780), the bar as tall


def bar_area(height: int) -> tuple[int, int]:
    """BAR_AREA on a screen ``height`` high: the troop bar is measured from the bottom."""
    return BAR_AREA[0], height - BAR_FROM_BOTTOM
BAR_BORDER = 2  # px of dark end a full health bar still has after its fill
BAR_EDGE = 45  # drop in green from a smoky bar's fill to its frame (seen 45-100; grass to a ring's glow is softer)
BAR_LOST = 100  # brightest a bar's lost part gets (clear ~50, under smoke up to ~90; grass and smoke 150+)
PALE_BLUE = 62  # % of green a smoky bar's blue stays under (seen 49-59; the rings' glow 67-83)
HEAL_LEAD = 1.0  # s: a heal lands where the units will be this much later
HEAL_GAP = 5.0  # s between two heals
# Super Miners (raids of 2026-11-08): heals ahead over the buildings, on a
# schedule, took Barbarian Camp from 68% to 3 stars and Wizard Valley from
# 49% to 98%; healing only on low readings left them unhealed (rarely seen).
FIRST_HEAL_BY = 25.0  # s after the drop
HEAL_EVERY = 17.0  # s between heals (10 s apart, the second landed on a fresh clump)
SEEN_LATELY = 6.0  # s: a sighting older than this is too stale to heal on (raid 4's guess was wasted)
STILL_FINE = 0.9  # an on-time heal waits while every recent reading is this healthy...
FINE_FOR = 3.0  # ...over this many s...
FINE_WAIT = 8.0  # ...for at most this long past its time
HEAL_REACH = 70  # px: a heal's circle at the raid's zoom
MINER_REACH = 150  # px from the miners: how far ahead a heal may go
# The buildings the miners are hitting show their own (purple) health bars:
# seen three times as often as the miners' (recordings of 2026-11-08).
FIGHT_NEAR = 260  # px from where the miners were last: bars further off are another fight (or the lightning's)
FIGHT_GROUP = 120  # px: bars this near each other are one fight
FIGHT_AFTER = 10.0  # s after the drop before bars count with no miner seen yet (the lightning's marks fade)
LIGHTNING_FAR = 0.35  # how much less a spot the whole screen away from the troops counts
BURST_GAP = 0.06  # s between the quick taps of a card whose count is known
PAN_EDGE = 110  # px: miners seen this near the screen's edge are followed
PAN_LOST = 8.0  # s unseen, last seen off-centre: followed too
PAN_GAP = 6.0  # s between two drags of the view
MAX_PANS = 3  # drags a battle
PAN_MOST = 260  # px: the longest drag
PAN_MS = 700  # slow, so the view doesn't fling on
BATTLE_LENGTH = 200.0  # s: a raid battle is 3 minutes
DROP_MARGINS = (31, 15)  # px across kept off the deploy ground's edge (the second for a narrow strip)
DROP_TRIES = 4  # spots tried before giving up on dropping a card
DROP_APART = 80  # px between two spots tried
HEAL_TRIES = 3  # miners' heal drops that land nothing before the card is given up
# Somewhere on the usual raid map when no deploy ground is seen: under,
# left and right of the base (a tap that drops nothing costs only a look).
GUESSES = ((590, 660), (230, 520), (950, 520))
DEPLOYED = 4.0  # mean change of the card's count corner when a unit left it (the same card ~1)
LIGHTNING_REACH = 45  # px: the splash's radius at the raid's zoom
# The skeleton spell goes on buildings this near the drop: the first the troops
# fight (live 2026-11-14, a fresh district: picked over the whole screen, it
# went on the base's core 430 px away, where the troops never got).
SKELETON_NEAR = 200  # px
# Where the troops go down: the deploy ground with the most of the base still
# standing within this reach (recordings of 2026-11-07/08: the ground nearest
# the base's middle was, in later raids, next to rubble or bare grass, the
# troops walking a while before they hit anything).
DROP_REACH = 150  # px
DROP_MIDDLE = 0.5  # how much nearer the middle counts: buildings' share (0-1) per screen-width nearer
# Fortresses: a heal not cast yet by then goes on the first reading under
# LATE_HEAL_AT (raids of 2026-11-07: three times in four the heal was never
# cast, the fortresses never read under 0.5).
LATE_HEAL_AFTER = 45.0  # s after the drop (60 s left the one extra heal of the recordings to 101 s; 45 s puts it at 52 s)
LATE_HEAL_AT = 0.85
# Hog Raiders: few of their bars show (1-4 of 14), and they fall fast:
# healed once any one is hurt, or this many s after the drop at the latest
# (live 2026-12-20: the heal waited for the group's average and was never
# cast; they were all down 40 s in).
HOGS_HEAL_BY = 12.0
MAX_STRIKES = 6  # of one spell card: more than an army holds
# Each army played its own way (guides of 2025-2026: tanks first to take the
# fire and set off the traps, the damage behind them, a cleanup troop held
# back; Jump over the first wall, Frost on the defences they reach, Rage on
# the fight). Super Miners and Flying Fortresses alone are played as before.
TANKS = ("mountain_golem", "super_giant", "power_pekka", "flying_fortress", "raid_cart", "battle_ram",
         "skeleton_barrels")
HELD_BACK = ("minion_horde",)  # cleanup: after the rest, where the fight is
AIR = ("super_dragon", "inferno_dragon", "minion_horde", "rocket_balloons", "skeleton_barrels", "flying_fortress")
TANK_LEAD = 2.0  # s the tanks go ahead of the rest
# A Mountain Golem walks in this long before its Super Wizards follow, so
# the defences lock onto it first (live 2026-12-20: 2 s behind it, the
# wizards walked into the splash and died first).
GOLEM_LEAD = 6.0
# Armies that go in as one group at one place: miners and fortresses as
# always; Hog Raiders and a Golem's Wizards too (live 2026-12-20: 14 hogs
# in four groups of 3-5 fell to the defences one group at a time, +19%).
ONE_CLUMP = ("miners", "fortress", "hogs", "golem")
HELD_BACK_AFTER = 12.0  # s after the drop
JUMP_AFTER = 4.0  # s after the drop: the troops reach the first wall
JUMP_WAY = 0.35  # of the way from the drop to the base's middle
JUMP_NEXT = (6.0, 0.25)  # a next Jump: this many s later, this much further in (the next wall)
FROST_AFTER = 6.0  # s after the drop: the first defences open fire
FROST_GAP = 4.0  # s between two Frosts (each holds the defences a few s)
RAGE_AFTER = 7.0  # s after the drop: the troops are at work
RAGE_WAY = 0.2  # with no fight seen: this share of the way in from the drop
TIMED = ("jump", "frost", "rage")
# One clump dies to one splash (live 2026-12-19: all of a ground army at one spot, 19%): each
# wave goes down over a few spots near the best one, and part of the biggest swarm is kept back for
# another side, sent once no building has been hit for a while, or at the latest by RESERVE_BY.
CANDIDATES = 16  # drop spots looked at
SPREAD_SPOTS = 3
SPREAD_REACH = 320  # px from the best spot
SPREAD_GAP = 120  # px at least between two spots (closer, live 2026-12-19, they made one clump)
SPREAD_BATCH = 2  # units a spot at a time, round the spots, when a card's count wasn't read
SIDE_APART = 250  # px: a second side is at least this far off the first
RESERVE_SHARE = 1 / 3
RESERVE_LEAST = 6  # units a card needs before some are kept back
RESERVE = "reserve"  # its event in the battle's plan
STALL_FROM = 6.0  # s after the drop: before this the troops are still walking in
STALL_FOR = 4.0  # s without a building's health bar: the attack has stalled (or its troops are gone)
STALL_POLL = 2.0
RESERVE_BY = 12.0  # s after the drop: the reserve goes in by then whatever happens, while the first
# wave still fights (live 2026-12-19, it went in at 17 s, as the last of them died)
SCENERY_NEAR = 8  # px: a bar this near one seen before the battle is the base's scenery (purple roofs)


class NotAllowed(Exception):
    """The game refused the raid: joined the clan after the weekend began."""


@dataclass
class Army:
    troops: list[tuple[str, int]] = field(default_factory=list)  # (card, how many), in the bar's order
    spells: list[tuple[str, int]] = field(default_factory=list)
    xs: list[int] = field(default_factory=list)  # each card's middle in the bar, as read

    @property
    def style(self) -> str:
        """How the army is played: "miners", "fortress", "golem", "hogs",
        "air" (mostly flying) or "ground" (a swarm: Super Barbarians,
        Sneaky Archers, rams and giants, the first troops a clan has)."""
        names = [n for n, _ in self.troops]
        for troop, style in (("super_miner", "miners"), ("mountain_golem", "golem"), ("hog_raiders", "hogs")):
            if troop in names:
                return style
        air = [n for n in names if n in AIR and n != "flying_fortress"]
        if names and len(air) * 2 > len(names):
            return "air"
        return "fortress" if "flying_fortress" in names else "ground"

    def waves(self) -> list[list[str]]:
        """The troops in the order they go down: the tanks, then the rest,
        then the ones held back to clean up (each wave may be empty)."""
        names = [n for n, _ in self.troops]
        if self.style in ("miners", "fortress"):
            return [[], names, []]  # as before: all in one clump
        tanks = [n for n in names if n in TANKS]
        held = [n for n in names if n in HELD_BACK]
        rest = [n for n in names if n not in tanks and n not in held]
        if not rest:  # nothing to go behind them
            rest, tanks = tanks, []
        return [tanks, rest, held]

    def known(self, name: str) -> bool:
        """Whether how many of ``name`` there are was read."""
        return 0 < self.count(name) < ALL

    def reserve(self) -> tuple[str, int] | None:
        """The card part of which is kept back, and how many of it: a
        third of the biggest swarm. None for an army played as one clump,
        or with no count read (a share of "all" can't be kept back)."""
        if self.style in ONE_CLUMP:
            return None
        _, rest, _ = self.waves()
        big = max(filter(self.known, rest), key=self.count, default=None)
        if big is None or self.count(big) < RESERVE_LEAST:
            return None
        return big, max(1, round(self.count(big) * RESERVE_SHARE))

    @property
    def main(self) -> str:
        """The troop the heals are timed for."""
        names = [n for n, _ in self.troops]
        return next((n for n in MAIN_TROOPS if n in names), names[0] if names else "")

    def slot(self, name: str) -> int | None:
        """Where ``name`` sits in the army bar (troops, then spells), or None."""
        names = [n for n, _ in self.troops + self.spells]
        return names.index(name) if name in names else None

    def x(self, name: str) -> int | None:
        """The middle of that card in the bar, None without one."""
        slot = self.slot(name)
        if slot is None:
            return None
        return self.xs[slot] if slot < len(self.xs) else slot_x(slot)

    def count(self, name: str) -> int:
        """How many of ``name`` the army has."""
        return dict(self.troops + self.spells).get(name, 0)


def raid_weekend(now: datetime) -> bool:
    """True from Friday 07:00 to Monday 07:00 UTC."""
    return weekend_end(now) is not None


def weekend_end(now: datetime) -> datetime | None:
    """When the Raid Weekend ``now`` falls in ends, or None outside one."""
    now = now.astimezone(timezone.utc)
    day, hour = WEEKEND_START
    start = (now - timedelta(days=(now.weekday() - day) % 7)).replace(hour=hour, minute=0, second=0, microsecond=0)
    if start > now:
        start -= timedelta(days=7)
    end = start + timedelta(hours=WEEKEND_HOURS)
    return end if now < end else None


def ready(game: Game) -> bool:
    """Whether every picture Raid Weekend needs is taught."""
    names = (T.CAPITAL_BADGE, T.CAPITAL_LEAVE_RAID, T.CAPITAL_DISTRICT_ATTACK, T.CAPITAL_ATTACK_NOW,
             T.CAPITAL_ATTACK_GO, T.CAPITAL_RESULT_MAP)
    return all(game.has(n) for n in names)


def raid_capital(game: Game, cfg: CapitalConfig, history: Path | None = None) -> int:
    """Raid with every raid attack left (the home village showing).
    Returns how many raids were made; raises NotAllowed when the game
    refuses them for this weekend. ``history``: the account's raid results
    (which army did what on which district), for picking the army."""
    global problem
    problem = ""
    results.clear()
    if not ready(game):
        return 0
    badge = _find_badge(game)
    if badge is None:
        if not _start_raid(game):
            log.info("Clan Capital: no raid attacks left")
            return 0
    else:
        log.info("Clan Capital: raid attacks left; opening the capital")
        game.tap(badge.x - 15, badge.y + 50)  # the airship under the badge
    done = 0
    try:
        if not _open_raid_map(game):
            log.warning("Clan Capital: the raid map didn't open")
            problem = MAP_NOT_OPEN
            return 0
        while done < MAX_RAIDS and _raid_once(game, cfg, history):
            done += 1
    finally:
        _go_home(game)
    return done


def _find_badge(game: Game):
    game.refresh()
    fold = game.find(T.CAPITAL_COLLAPSE) if game.has(T.CAPITAL_COLLAPSE) else None
    if fold is not None:  # the event buttons cover the airship
        game.tap_match(fold)
        game.wait(SETTLE)
    for _ in range(2):
        game.refresh()
        badge = game.find(T.CAPITAL_BADGE)
        if badge is not None and badge.y < game.size[1] - BAR_FROM_BOTTOM:  # clear of the bottom buttons
            return badge
        # Low on the screen the airship sits behind the buttons: drag the village up.
        game.swipe(700, 500, 700, 300, 600)
        game.wait(BADGE_DRAG_SETTLE)
    return None


def _start_raid(game: Game) -> bool:
    """Without a badge the clan's raid may not have begun yet: the capital
    then shows Start Raid, which begins it (for the whole clan). The badge
    doesn't always show while the raid is going, though (seen 2026-11-07
    with an attack left): the capital then shows Raid Map, whose window
    tells. True with the capital left open; otherwise back home."""
    if not (game.has(T.CAPITAL_AIRSHIP) and game.has(T.CAPITAL_START_RAID)):
        return False
    game.refresh()
    ship = game.find(T.CAPITAL_AIRSHIP, threshold=AIRSHIP_LIKENESS)
    if ship is None:
        log.info("Clan Capital: no raid badge, and no picture of the airship matches it (its look changes): "
                 "add one in Pictures, Capital airship")
        return False
    if ship.y > game.size[1] - SHIP_FROM_BOTTOM:  # behind the bottom buttons
        return False
    game.tap_match(ship)
    deadline = game.clock() + START_RAID_TIMEOUT
    while game.clock() < deadline:
        game.wait(SETTLE)
        game.refresh()
        if game.find(T.CAPITAL_START_RAID) is not None:
            log.info("Clan Capital: the clan's raid hasn't begun; starting it")
            game.click(T.CAPITAL_START_RAID)
            game.wait(START_RAID_WAIT)
            return True
        if any(game.has(n) and game.find(n) is not None for n in (T.CAPITAL_RAID_MAP, T.CAPITAL_NEXT_RAID)):
            log.info("Clan Capital: no badge, but the clan's raid is going; looking on its map")
            return True  # with no attacks left, Attack Now won't open there
    _go_home(game)
    return False


def _open_raid_map(game: Game) -> bool:
    deadline = game.clock() + RAID_MAP_TIMEOUT
    while game.clock() < deadline:
        game.refresh()
        if game.find(T.CAPITAL_LEAVE_RAID) is not None:
            return True
        for button in (T.CAPITAL_NEXT_RAID, T.CAPITAL_RAID_MAP):
            if game.has(button) and game.click(button):
                game.wait(RAID_MAP_WAIT)
                break
        else:
            game.wait(SETTLE)
    return False


def _go_home(game: Game) -> None:
    """Back to the home village from the raid map or the capital."""
    for _ in range(6):
        game.refresh()
        if game.has(T.CAPITAL_RETURN_HOME) and game.click(T.CAPITAL_RETURN_HOME):
            game.wait(RETURN_HOME_WAIT)
            return
        for button in (T.CAPITAL_RESULT_MAP, T.CAPITAL_LEAVE_RAID):
            if game.click(button):
                game.wait(LEAVE_WAIT)
                break
        else:
            if game.click(T.CLOSE):
                game.wait(CLOSE_WAIT)
            else:
                return


def stars(screen: np.ndarray, middle: tuple[int, int]) -> int | None:
    """Stars won in a district (0-3), or None when it shows no stars
    (locked). Won stars are white; the rest dark, see-through ones."""
    won = 0
    for i in (-1, 0, 1):
        x, y = middle[0] + i * STAR_GAP, middle[1]
        box = screen[y - STAR_HALF:y + STAR_HALF, x - STAR_HALF:x + STAR_HALF]
        if box.size == 0:
            return None
        hsv = cv2.cvtColor(box, cv2.COLOR_BGR2HSV)
        white = ((hsv[..., 1] < 40) & (hsv[..., 2] > 215)).mean()
        dark = (hsv[..., 2] < 75).mean()
        if white > 0.3:
            won += 1
        elif not 0.3 <= dark <= 0.95:  # an empty star still shows the map through it; all dark is a black screen
            return None
    return won


def percent(screen: np.ndarray, middle: tuple[int, int], font: Font) -> int | None:
    """A district's destruction so far (0-100), or None if it can't be read."""
    from farmbot import text
    from farmbot.geometry import Rect

    dx, dy, w, h = PERCENT_BOX
    masks = [m for m in text.segment(screen, Rect(middle[0] + dx, middle[1] + dy, w, h))
             if m.shape[1] >= 3 and 9 <= m.shape[0] <= 18]  # (no thin lines or background behind)
    if len(masks) < 2:
        return None
    digits = ""
    for mask in [part for m in masks[:-1] for part in _split_touching(m)]:  # the last is the % sign
        char, score = font.classify(mask)
        if not char.isdigit() or score < PERCENT_SURE:
            return None
        digits += char
    value = int(digits)
    return value if value <= 100 else None


def _split_touching(mask: np.ndarray) -> list[np.ndarray]:
    """Two digits that touch ("77" on the map, live 2026-11-14) come as one
    piece about twice a digit's width: cut at its thinnest column."""
    height, width = mask.shape
    if width < PERCENT_PAIR * height:
        return [mask]
    ink = (mask > 0).sum(axis=0)
    cut = width // 4 + int(np.argmin(ink[width // 4: width - width // 4]))
    parts = []
    for part in (mask[:, :cut], mask[:, cut + 1:]):
        cols = np.nonzero((part > 0).any(axis=0))[0]
        if len(cols):
            parts.append(part[:, cols[0]:cols[-1] + 1])
    return parts


def pick_district(screen: np.ndarray, font: Font | None = None) -> tuple[str, tuple[int, int]] | None:
    """The open district nearest to falling: the most destroyed (under
    three stars). Finishing one earns a bonus attack, so a half-destroyed
    district goes first. If any open district's % can't be read (or
    disagrees with its stars), all are judged by stars alone."""
    open_ = []
    for name, (middle, building) in DISTRICTS.items():
        won = stars(screen, middle)
        if won is None or won >= 3:
            continue
        done = percent(screen, middle, font) if font is not None else None
        open_.append((won, done if _agrees(done, won) else None, name, building))
    if not open_:
        return None
    read = all(done is not None for _, done, _, _ in open_)
    won, done, name, building = max(open_, key=lambda d: (d[1], d[0]) if read else d[0])
    return name, building


def _agrees(done: int | None, won: int) -> bool:
    """A reading the stars allow: under 50% for none, 50% or more for two
    (the district hall gives one star at any %), under 100% while open."""
    if done is None or done >= 100:
        return False
    return not (won == 0 and done >= 50) and not (won == 2 and done < 50)


def _font(game: Game):
    try:
        return game.vision.font(PERCENT_FONT)
    except (FileNotFoundError, ValueError, AttributeError):
        return None


def _raid_once(game: Game, cfg, history: Path | None = None) -> bool:
    game.refresh()
    font = _font(game)
    # "stars": the rule before 2026-11-14, by stars alone (map order breaks ties).
    by_percent = font if getattr(cfg, "district_order", "destroyed") == "destroyed" else None
    picked = pick_district(game.screen, by_percent)
    if picked is None:  # (scrolled down?)
        (x1, y1), (x2, y2) = MAP_TOP_DRAG
        game.swipe(x1, y1, x2, y2, MAP_DRAG_MS)
        game.wait(SETTLE)
        picked = pick_district(game.refresh(), by_percent)
    if picked is None:
        log.info("Clan Capital: no district to attack")
        return False
    name, building = picked
    middle = DISTRICTS[name][0]
    before = percent(game.screen, middle, font) if font is not None else None
    log.info("Clan Capital: attacking %s (%s destroyed)", name, "?" if before is None else f"{before}%")
    game.tap(*building)
    if not game.click_when_visible(T.CAPITAL_DISTRICT_ATTACK, timeout=DISTRICT_ATTACK_TIMEOUT):
        log.info("Clan Capital: %s has no Attack button", name)
        return False
    if not game.wait_for(T.CAPITAL_ATTACK_NOW, timeout=ATTACK_NOW_TIMEOUT):
        log.info("Clan Capital: the Attack Now window didn't open (no raid attacks left?)")
        return False
    game.wait(ATTACK_NOW_WAIT)
    plan = None
    if getattr(cfg, "pick_army", False):
        plan = capital_army.set_army(game, name, _cards(game), capital_army.load_history(history), T)
    game.refresh()
    go = game.find(T.CAPITAL_ATTACK_GO)
    if go is None or not _coloured(game.screen, go, hue=(35, 85)):
        log.warning("Clan Capital: the capital army isn't full, so the game won't attack with it; "
                    "fill it in the game (Edit army)")
        global problem
        problem = ARMY_NOT_FULL
        game.click(T.CLOSE)
        return False
    game.tap_match(go)
    if not _battle_starts(game):
        return False
    dropped = battle(game, cfg)
    # Out of heals the units may still fight on: the battle runs out its timer.
    left = BATTLE_LENGTH - (game.clock() - dropped)
    if not game.wait_for(T.CAPITAL_RESULT_MAP, timeout=max(left, 0) + RESULT_GRACE, interval=RESULT_POLL):
        log.warning("Clan Capital: no result after the raid; ending it")
        game.click(T.END_BATTLE)
        if game.has(T.SURRENDER_OK):
            game.click_when_visible(T.SURRENDER_OK, timeout=SURRENDER_TIMEOUT)
        if not game.wait_for(T.CAPITAL_RESULT_MAP, timeout=SURRENDER_RESULT_TIMEOUT, interval=RESULT_POLL):
            log.warning("Clan Capital: %s: no result screen even after ending the raid; its gain is unknown", name)
            results.append((name, before, None))
            return False
    game.click(T.CAPITAL_RESULT_MAP)
    after = _log_result(game, name, middle, font, before)
    results.append((name, before, after))
    if plan is not None and before is not None and after is not None:
        share = capital_army.share_of_left(before, after)
        if share is not None:
            capital_army.note_result(history, name, plan.name, share)
    return True


def _log_result(game: Game, name: str, middle: tuple[int, int], font, before: int | None) -> int | None:
    """Logs the district's % after a raid, back on the raid map (or why it
    can't), so every raid leaves a result line. Returns the % read."""
    if game.wait_for(T.CAPITAL_LEAVE_RAID, timeout=LEAVE_RAID_TIMEOUT) is None:
        log.warning("Clan Capital: %s: the raid map didn't come back after the raid; its gain is unknown", name)
        return None
    if font is None:
        log.info("Clan Capital: %s raided (no %% font to read its gain)", name)
        return None
    game.wait(SETTLE)  # (the map's numbers settle)
    after = percent(game.refresh(), middle, font)
    gained = "" if before is None or after is None else f" (+{after - before})"
    log.info("Clan Capital: %s now %s destroyed%s", name, "?" if after is None else f"{after}%", gained)
    return after


def _battle_starts(game: Game) -> bool:
    deadline = game.clock() + BATTLE_START_TIMEOUT
    while game.clock() < deadline:
        game.refresh()
        if game.find(T.END_BATTLE) is not None:
            return True
        if game.has(T.CAPITAL_NOT_MEMBER) and game.find(T.CAPITAL_NOT_MEMBER) is not None:
            raise NotAllowed("joined the clan after the Raid Weekend began")
        sure = game.find(T.CAPITAL_SURE_ATTACK) if game.has(T.CAPITAL_SURE_ATTACK) else None
        if sure is not None:  # Capital Gold storage (almost) full: the raid still earns medals
            # A tap as the box opens closed it without attacking (live 2026-12-19): let it settle.
            game.wait(SETTLE)
            game.refresh()
            sure = game.find(T.CAPITAL_SURE_ATTACK)
            if sure is not None:
                game.tap_match(sure)
        game.wait(SETTLE)
    log.warning("Clan Capital: the raid didn't start")
    return False


# --- the army ---------------------------------------------------------------

def _coloured(screen: np.ndarray, match, hue: tuple[int, int] | None = None, least: int = COLOURFUL) -> bool:
    """Whether a match is in colour (not greyed out), and of that hue."""
    x0, y0 = max(0, match.x - match.w // 2), max(0, match.y - match.h // 2)
    hsv = cv2.cvtColor(screen[y0:y0 + match.h, x0:x0 + match.w], cv2.COLOR_BGR2HSV)
    if hsv.size == 0 or hsv[..., 1].mean() < least:
        return False
    if hue is None:
        return True
    strong = hsv[..., 1] > least
    low, high = hsv[..., 0] >= hue[0], hsv[..., 0] <= hue[1]
    inside = (low | high) if hue[0] > hue[1] else (low & high)  # red wraps round: (170, 10)
    return (inside & strong).sum() > 0.3 * strong.sum()


def slot_x(slot: int) -> int:
    """Where a slot's card would be, evenly spaced (when the bar can't be read)."""
    return BAR_FIRST_X + slot * BAR_STEP


def card_xs(screen: np.ndarray) -> list[int]:
    """The middles of the lit cards in the troop bar, left to right (a
    greyed one doesn't light up: read them before the battle)."""
    hsv = cv2.cvtColor(screen[BAR_Y - 52:BAR_Y - 38], cv2.COLOR_BGR2HSV)
    lit = np.r_[0, (hsv[..., 2].mean(axis=0) > CARD_HEADER).astype(np.int8), 0]
    edges = np.flatnonzero(np.diff(lit))
    runs: list[list[int]] = []
    for start, end in zip(edges[::2], edges[1::2]):
        if runs and start - runs[-1][1] <= CARD_SPLIT:
            runs[-1][1] = int(end)
        else:
            runs.append([int(start), int(end)])
    return [(a + b) // 2 for a, b in runs if CARD_WIDTH[0] <= b - a <= CARD_WIDTH[1]]


def bar_card(screen: np.ndarray, x: int, cards: dict[str, np.ndarray]) -> str | None:
    """The card in the troop bar around x: one of ``cards`` (name to
    picture), "" for a card it has no picture of, None for an empty slot."""
    header = cv2.cvtColor(screen[BAR_Y - 52:BAR_Y - 38, x - 35:x + 35], cv2.COLOR_BGR2HSV)
    if header.size == 0 or header[..., 2].mean() < CARD_HEADER:  # the dark bar through an empty slot's outline
        return None
    crop = screen[BAR_Y - 65:BAR_Y + 65, max(x - 55, 0):x + 55]
    found = []  # (score, name, the colour gap where it matched)
    for name, image in cards.items():
        best = None
        for scale in BAR_CARD_SCALES:
            small = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
            if small.shape[0] > crop.shape[0] or small.shape[1] > crop.shape[1]:
                continue
            _, score, _, (lx, ly) = cv2.minMaxLoc(cv2.matchTemplate(crop, small, cv2.TM_CCOEFF_NORMED))
            if best is None or score > best[0]:
                patch = crop[ly:ly + small.shape[0], lx:lx + small.shape[1]]
                gap = float(np.abs(patch.reshape(-1, 3).mean(axis=0) - small.reshape(-1, 3).mean(axis=0)).mean())
                best = (float(score), name, gap)
        if best is not None and best[0] > BAR_CARD_LIKENESS and best[2] <= CARD_COLOUR_GAP:
            found.append(best)
    if not found:
        return ""
    top = max(found)[0]
    close = [f for f in found if f[0] >= top - CARD_RIVALS]
    return min(close, key=lambda f: f[2])[1]


def read_count(screen: np.ndarray, x: int, font: Font | None) -> int | None:
    """The "xN" over the (unpicked) card around x, or None if it can't
    be read for sure."""
    from farmbot import text
    from farmbot.geometry import Rect

    if font is None:
        return None
    dx, dy, w, h = COUNT_BOX
    masks = text.segment(screen, Rect(x + dx, BAR_Y + dy, w, h))
    if len(masks) < 2:
        return None
    digits = ""
    for mask in masks[1:]:  # the first is the "x"
        char, score = font.classify(mask)
        if not char.isdigit() or score < COUNT_SURE:
            return None
        digits += char
    value = int(digits)
    return value if 0 < value < ALL else None


def read_army(screen: np.ndarray, cards: dict[str, np.ndarray], font: Font | None = None) -> Army:
    """The player's army, from the troop bar: troops first, then spells,
    each with its count where it could be read (else ALL: the card is
    used until it greys out)."""
    army = Army(xs=card_xs(screen))
    for slot in range(BAR_SLOTS):
        if slot >= len(army.xs):
            army.xs.append(slot_x(slot) if not army.xs else army.xs[-1] + BAR_STEP)
        name = bar_card(screen, army.xs[slot], cards)
        if name is None:
            break
        unknown = not name
        if unknown:
            name = f"unit{slot}"
        spell = name in SPELLS or (unknown and bool(army.spells))  # the spells come after the troops
        (army.spells if spell else army.troops).append((name, read_count(screen, army.xs[slot], font) or ALL))
    del army.xs[len(army.troops) + len(army.spells):]
    return army


def _count_font(game: Game) -> Font | None:
    try:
        return game.vision.font(COUNT_FONT)
    except (FileNotFoundError, ValueError, AttributeError):
        return None


def _cards(game: Game) -> dict[str, np.ndarray]:
    if not game.has(T.CAPITAL_CARD_DIR):
        return {}
    return {name.rsplit("/", 1)[-1]: image for name, image in game.vision.library.get(T.CAPITAL_CARD_DIR)}


# --- the battle -------------------------------------------------------------

def deploy_area(screen: np.ndarray) -> tuple[np.ndarray, tuple[int, int] | None]:
    """The light green ground troops may be dropped on (a mask), and the
    middle of the enemy base (its darker grass and buildings). Before the
    battle starts the ground is lit up (it fades to nearly the base's grass
    after), sometimes only a narrow strip, flecked with flowers."""
    hsv = cv2.cvtColor(screen, cv2.COLOR_BGR2HSV)
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    zone = ((h >= 40) & (h <= 65) & (s >= 70) & (s <= 125) & (v >= 160) & (v <= 215)).astype(np.uint8)
    top, bottom = bar_area(screen.shape[0])
    zone[:top], zone[bottom:] = 0, 0
    zone = cv2.morphologyEx(zone, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))  # over the flowers
    zone = cv2.morphologyEx(zone, cv2.MORPH_OPEN, np.ones((9, 9), np.uint8))
    ys, xs = np.nonzero(_base_grass(hsv))
    middle = (int(xs.mean()), int(ys.mean())) if len(xs) > 500 else None
    return zone, middle


def _base_grass(hsv: np.ndarray) -> np.ndarray:
    """The enemy base's darker grass (a mask), the buildings left out."""
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    base = ((h >= 38) & (h <= 66) & (s >= 120) & (v >= 120) & (v <= 165)).astype(np.uint8)
    top, bottom = bar_area(hsv.shape[0])
    base[:top], base[bottom:] = 0, 0
    return cv2.morphologyEx(base, cv2.MORPH_OPEN, np.ones((7, 7), np.uint8))


def base_area(hsv: np.ndarray) -> np.ndarray:
    """All of the enemy base (a 0/1 mask): everything within its grass's
    outline, so its water and its walled, paved middle too."""
    points = cv2.findNonZero(cv2.morphologyEx(_base_grass(hsv), cv2.MORPH_OPEN, np.ones((15, 15), np.uint8)))
    area = np.zeros(hsv.shape[:2], np.uint8)
    if points is not None:
        cv2.fillConvexPoly(area, cv2.convexHull(points), 1)
    return area


def buildings(screen: np.ndarray) -> np.ndarray:
    """What stands in the base, as a 0/1 float mask: whatever there isn't
    grass or trees (green), water, a wall (pale stone), or rock and rubble
    (grey). Until 1.5.4 only red and gold roofs outside the walls counted:
    the houses on the outskirts, and none of the defences."""
    hsv = cv2.cvtColor(screen, cv2.COLOR_BGR2HSV)
    h, s, v = (hsv[..., i].astype(np.int16) for i in range(3))
    green = (h >= 30) & (h <= 90)
    water = (h >= 95) & (h <= 118) & (s >= 110)
    wall = (h >= 8) & (h <= 30) & (s >= 25) & (s <= 125) & (v >= 150)
    grey = s < 40
    found = (~(green | water | wall | grey) & (base_area(hsv) > 0)).astype(np.uint8)
    top, bottom = bar_area(hsv.shape[0])
    found[:top], found[bottom:] = 0, 0
    return cv2.morphologyEx(found, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8)).astype(np.float32)


_scenery: list[tuple[int, int]] = []  # what looked like bars before this battle's drop


def note_scenery(screen: np.ndarray) -> None:
    """Remembers what looks like a health bar before any troop is down:
    purple bits of the base (live 2026-12-19: 8 of them, never fewer
    than 1 all battle), so they're no fight."""
    _scenery[:] = []
    _scenery[:] = enemy_bars(screen)


def enemy_bars(screen: np.ndarray) -> list[tuple[int, int]]:
    """``(x, y)`` of the purple health bars over the base's buildings: each
    shows while its building is being hit, and a few seconds after. Not
    the scenery noted before the drop."""
    bars = _bars(screen)
    return [b for b in bars if all(math.dist(b, s) > SCENERY_NEAR for s in _scenery)]


def _bars(screen: np.ndarray) -> list[tuple[int, int]]:
    
    top, bottom = bar_area(screen.shape[0])
    hsv = cv2.cvtColor(screen[top:bottom], cv2.COLOR_BGR2HSV)
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    fill = ((h >= 138) & (h <= 162) & (s >= 150) & (v >= 170)).astype(np.uint8)
    _, _, stats, _ = cv2.connectedComponentsWithStats(fill, connectivity=8)
    return [(int(x + w // 2), int(y + top)) for x, y, w, hh, area in stats[1:]
            if 5 <= w <= 60 and hh <= 4 and area >= w * hh * 0.6]


def fight(bars: list[tuple[int, int]], last: tuple[float, float] | None) -> tuple[float, float] | None:
    """Where the troops are fighting, from the buildings' bars: the middle
    of the biggest group of them (near where the troops were ``last``, when
    that's known), a little under the bars (the buildings)."""
    if last is not None:
        bars = [b for b in bars if np.hypot(b[0] - last[0], b[1] - last[1]) <= FIGHT_NEAR]
    if not bars:
        return None
    groups = [[o for o in bars if np.hypot(o[0] - b[0], o[1] - b[1]) <= FIGHT_GROUP] for b in bars]
    group = max(groups, key=len)
    return float(np.mean([b[0] for b in group])), float(np.mean([b[1] for b in group])) + 25


def _disk(r: int) -> np.ndarray:
    disk = np.zeros((2 * r + 1, 2 * r + 1), np.float32)
    cv2.circle(disk, (r, r), r, 1, -1)
    return disk


def _distance(shape, point: tuple[float, float]) -> np.ndarray:
    ys, xs = np.mgrid[0:shape[0], 0:shape[1]]
    return np.hypot(xs - point[0], ys - point[1])


def lightning_spots(screen: np.ndarray, n: int, by: tuple[float, float] | None = None,
                    within: float | None = None) -> list[tuple[int, int]]:
    """Where n lightning spells hit the most buildings, counted within the
    splash's reach; each next spot away from the ones before. With ``by``
    (where the troops are), a spot nearer it counts a little more: of two
    packed places, the one they get to; with ``within`` too, only spots
    that near it."""
    disk = _disk(LIGHTNING_REACH)
    hit = cv2.filter2D(buildings(screen), -1, disk)
    reach_sum = disk.sum()
    worth = hit
    if by is not None:
        far = _distance(hit.shape, by)
        worth = hit * (1 - LIGHTNING_FAR * far / float(np.hypot(*hit.shape)))
        if within is not None:
            worth = np.where(far <= within, worth, 0).astype(worth.dtype)
            hit = np.where(far <= within, hit, 0).astype(hit.dtype)
    r = LIGHTNING_REACH
    spots = []
    for _ in range(n):
        _, _, _, (x, y) = cv2.minMaxLoc(worth)
        if hit[y, x] < reach_sum * 0.05:  # nothing much left to hit
            break
        spots.append((int(x), int(y)))
        cv2.circle(worth, (x, y), 2 * r, 0, -1)
        if worth is not hit:
            cv2.circle(hit, (x, y), 2 * r, 0, -1)
    return spots


def drop_points(screen: np.ndarray, n: int = DROP_TRIES) -> list[tuple[int, int]]:
    """Where to drop the troops in one clump, best first: on the light
    green ground a little way in from its edge, where the most of the base
    still stands within DROP_REACH (so they're at work at once), nearer its
    middle breaking near-ties; then other spots on it, each away from those
    before (in case a tap there drops nothing)."""
    zone, middle = deploy_area(screen)
    for margin in DROP_MARGINS:  # off the edge, so taps land inside: wide where the ground allows
        ys, xs = np.nonzero(cv2.erode(zone, np.ones((margin, margin), np.uint8)))
        if len(xs):
            break
    if middle is None:
        middle = (screen.shape[1] // 2, screen.shape[0] // 2)
    near = np.hypot(xs - middle[0], ys - middle[1]) / screen.shape[1]
    score = -near
    if len(xs):
        disk = _disk(DROP_REACH)
        standing = cv2.filter2D(buildings(screen), -1, disk / disk.sum())[ys, xs]
        if standing.max() > 0:
            score = standing / standing.max() - DROP_MIDDLE * near
    points: list[tuple[int, int]] = []
    for i in np.argsort(-score, kind="stable"):
        x, y = int(xs[i]), int(ys[i])
        if all(abs(x - px) + abs(y - py) >= DROP_APART for px, py in points):
            points.append((x, y))
            if len(points) >= n:
                break
    return points


def drop_point(screen: np.ndarray) -> tuple[int, int] | None:
    """The best of ``drop_points``, or None without any ground to drop on."""
    points = drop_points(screen, 1)
    return points[0] if points else None


def health_bars(screen: np.ndarray) -> list[tuple[int, int, float]]:
    """``(x, y, health)`` of the green health bars over our units. Under a
    fortress's smoke a bar is washed out to pale green, its dark frame
    barely darker than the smoke: found then as a thin line of strong green
    with a sharp drop in green just above and below it (the pale green rings
    around spells and defences fade softly, and are whiter)."""
    top, bottom = bar_area(screen.shape[0])
    # In 8 bits with OpenCV (a few times quicker than numpy in 16): its
    # subtraction stops at 0, which the "more than" tests below don't mind.
    a = screen[top:bottom]
    b, g, r = cv2.split(a)
    g_r = cv2.subtract(g, r)
    clean = (g > 165) & (b < 55) & (g_r > 60)
    above, below = np.zeros_like(clean), np.zeros_like(clean)
    for d in (1, 2):  # the frame, 1-2 px off after scaling
        above[d:] |= cv2.subtract(g[d:], g[:-d]) > BAR_EDGE
        below[:-d] |= cv2.subtract(g[:-d], g[d:]) > BAR_EDGE
    pale = (g > 130) & (g_r > 20) & above & below
    ys, xs = np.nonzero(pale)  # few pixels: the blue test only there
    pale[ys, xs] = b[ys, xs].astype(np.int32) * 100 < g[ys, xs].astype(np.int32) * PALE_BLUE
    fill = (clean | pale).view(np.uint8)
    empty = cv2.max(cv2.max(b, g), r) < BAR_LOST  # the lost part: dim and see-through, then the bar's dark end
    count, _, stats, _ = cv2.connectedComponentsWithStats(fill, connectivity=8)
    found = []
    for i in range(1, count):
        x, y, w, h, area = stats[i]
        if not (5 <= w <= 60 and h <= 3 and area >= w * h * 0.6):
            continue
        filled, end = w, x + w
        for row in range(y, y + h):  # the row showing most of the lost part
            lost = x + w
            while lost < min(a.shape[1], x + w + 2) and not empty[row, lost]:
                lost += 1  # the fill's blurred end
            stop = lost
            while stop < a.shape[1] and empty[row, stop] and stop - x < 64:
                stop += 1
            if stop > lost and stop > end:
                filled, end = lost - x, stop
        health = float(min(1.0, filled / max(end - x - BAR_BORDER, 1)))
        found.append((int(x + (end - x) // 2), int(y + top), health))
    return found


def battle(game: Game, cfg: CapitalConfig) -> float:
    """Drops the player's army and heals it. Returns when the troops were dropped."""
    game.wait(SETTLE)
    screen = game.refresh()
    army = read_army(screen, _cards(game), _count_font(game))
    note_scenery(screen)
    log.info("Clan Capital: army %s", ", ".join(name.replace("_", " ") + (f" x{n}" if army.known(name) else "")
                                                 for name, n in army.troops + army.spells) or "not recognised")
    found = drop_points(screen, CANDIDATES)
    points = found[:DROP_TRIES]
    if not points:
        log.warning("Clan Capital: found no ground to drop troops on; trying the usual places")
        points = list(GUESSES)
    _, middle = deploy_area(screen)
    tanks, rest, held = army.waves()
    one_clump = army.style in ONE_CLUMP
    spots = points[:1] if one_clump else spread_spots(found) or points[:1]
    second = second_side(found)
    reserve = army.reserve() if second else None
    log.info("Clan Capital: %s army; dropping the troops at %s%s", army.style, ", ".join(map(str, spots)),
             f"; {reserve[1]} {reserve[0].replace('_', ' ')} kept for {second}" if reserve else "")
    for name in tanks:
        _drop_spread(game, army.x(name), spots, army.count(name), name, points, have=_have(army, name))
    if tanks:
        game.wait(GOLEM_LEAD if army.style == "golem" else TANK_LEAD)
    for name in rest:
        kept = reserve[1] if reserve and reserve[0] == name else 0
        _drop_spread(game, army.x(name), spots, army.count(name) - kept, name, points, have=_have(army, name))
    dropped = game.clock()
    for name, _ in army.spells:
        if name == "heal" or name in TIMED or (name == "skeleton" and middle is None):
            continue
        if name == "skeleton":
            # On the packed buildings still standing nearest the troops (in later raids the middle is
            # often rubble), so the skeletons hit them as the troops arrive.
            screen = game.refresh()
            near = getattr(cfg, "spells_near_drop", True)
            spots = ((near and lightning_spots(screen, MAX_STRIKES, by=points[0], within=SKELETON_NEAR))
                     or lightning_spots(screen, MAX_STRIKES, by=points[0])) or [
                (middle[0] + random.randint(-40, 40), middle[1] + random.randint(-40, 40))
                for _ in range(MAX_STRIKES)]
        else:  # lightning, and spells it has no picture of: each next on the next most packed buildings
            screen = game.refresh()  # as the view is now
            near = getattr(cfg, "lightning_near_drop", False)
            spots = ((near and lightning_spots(screen, MAX_STRIKES, by=points[0], within=SKELETON_NEAR))
                     or lightning_spots(screen, MAX_STRIKES, by=points[0]))
        for spot in spots:  # one at a time while the card lasts
            if not slot_ready(game.refresh(), army.x(name)):
                break
            log.info("Clan Capital: %s at %s", name.replace("_", " "), spot)
            _drop(game, army.x(name), spot, 1)
    _timed(game, army, held, points[0], middle, dropped, reserve=reserve, second=second)
    heal_at = cfg.fortress_heal_at if army.style in ("fortress", "air") or army.main == "flying_fortress" else cfg.miner_heal_at
    _heal(game, army, heal_at, dropped, late=getattr(cfg, "late_heal", True),
          lead=getattr(cfg, "heal_lead", HEAL_LEAD))
    return dropped


def jump_spot(drop: tuple[int, int], middle: tuple[int, int] | None, nth: int = 0) -> tuple[int, int] | None:
    """Where a Jump Spell goes: on the way from the drop to the base's
    middle, where the troops meet the first wall; the nth after it further
    in, over the next."""
    if middle is None:
        return None
    way = min(JUMP_WAY + nth * JUMP_NEXT[1], 0.9)
    return (int(drop[0] + (middle[0] - drop[0]) * way), int(drop[1] + (middle[1] - drop[1]) * way))


def rage_spot(screen: np.ndarray, drop: tuple[int, int], middle: tuple[int, int] | None) -> tuple[int, int]:
    """Where a Rage Spell goes: on the fight nearest the troops (the
    buildings they're hitting), else a little way in from the drop."""
    at = fight(enemy_bars(screen), drop)
    if at is not None:
        return int(at[0]), int(at[1])
    if middle is None:
        return drop
    return (int(drop[0] + (middle[0] - drop[0]) * RAGE_WAY), int(drop[1] + (middle[1] - drop[1]) * RAGE_WAY))


def frost_spot(screen: np.ndarray, drop: tuple[int, int]) -> tuple[int, int] | None:
    """Where a Frost Spell goes: the packed buildings (the defences stand
    among them) nearest the fight, so they stop firing on the troops."""
    at = fight(enemy_bars(screen), drop)
    by = (int(at[0]), int(at[1])) if at is not None else drop
    spots = lightning_spots(screen, 1, by=by, within=SKELETON_NEAR) or lightning_spots(screen, 1, by=by)
    return spots[0] if spots else None


def plan_spells(army: Army) -> list[tuple[float, str]]:
    """The timed spells: (s after the drop, card), soonest first; each
    card's first cast (Frost again every FROST_GAP while it lasts)."""
    names = [n for n, _ in army.spells]
    plan = [(after, name) for name, after in (("jump", JUMP_AFTER), ("frost", FROST_AFTER),
                                              ("rage", RAGE_AFTER)) if name in names]
    return sorted(plan)


def spread_spots(points: list[tuple[int, int]], n: int = SPREAD_SPOTS,
                 reach: int = SPREAD_REACH) -> list[tuple[int, int]]:
    """Where a wave goes down: the best of ``points`` and up to n-1 more
    within ``reach`` of it, each SPREAD_GAP off the others, so one splash
    can't catch all of it."""
    if not points:
        return []
    spots = [points[0]]
    for p in points[1:]:
        if len(spots) < n and math.dist(p, spots[0]) <= reach and all(math.dist(p, s) >= SPREAD_GAP for s in spots):
            spots.append(p)
    return spots


def second_side(points: list[tuple[int, int]], apart: int = SIDE_APART) -> tuple[int, int] | None:
    """Where the reserve goes: the best of ``points`` well away from the
    first; on a narrow strip the farthest one. None with a single spot."""
    if len(points) < 2:
        return None
    spots = spread_spots(points)
    others = [p for p in points if p not in spots] or points[1:]
    away = {p: min(math.dist(p, s) for s in spots) for p in others}  # from the nearest spot the army's at
    return next((p for p in others if away[p] >= apart), max(others, key=away.get))


def shares(n: int, k: int) -> list[int]:
    """n units over k spots, as evenly as can be, the bigger shares first."""
    return [part for part in (n // k + (i < n % k) for i in range(k)) if part]


def _drop_spread(game: Game, card: int | None, spots: list[tuple[int, int]], n: int, name: str,
                 fallback: list[tuple[int, int]], have: int = 0) -> int:
    """Drops n of a card over ``spots``, a share at each; what a spot
    wouldn't take goes to the next, and what's left at the end anywhere in
    ``fallback``. With n unknown (ALL) a few go at each spot in turn
    until the card greys out. ``have``: the units the card shows (0 not
    read), so each share goes in quick taps."""
    if n >= ALL and spots:
        dropped = 0
        while card is not None and slot_ready(game.refresh(), card):
            took = sum(_drop(game, card, spot, SPREAD_BATCH) for spot in spots)
            dropped += took
            if not took:
                break
        if card is not None and slot_ready(game.refresh(), card):
            dropped += _drop_somewhere(game, card, fallback, n, name)
        return dropped
    dropped = owed = 0
    for spot, share in zip(spots, shares(n, len(spots)) if spots else []):
        if card is None or not slot_ready(game.refresh(), card):
            return dropped
        got = _drop(game, card, spot, share + owed, have=max(0, have - dropped) if have else 0)
        owed, dropped = share + owed - got, dropped + got
    if dropped < n and card is not None and slot_ready(game.refresh(), card):
        dropped += _drop_somewhere(game, card, fallback, n - dropped, name)
    return dropped


def _timed(game: Game, army: Army, held: list[str], drop: tuple[int, int],
           middle: tuple[int, int] | None, dropped: float, reserve: tuple[str, int] | None = None,
           second: tuple[int, int] | None = None) -> None:
    """Jump, Frost and Rage at their times, the troops held back, and the
    reserve once the attack stalls, each where the battle stands by then."""
    events = plan_spells(army) + [(HELD_BACK_AFTER, name) for name in held]
    if reserve and second:
        events.append((STALL_FROM, RESERVE))
    events.sort()
    busy = STALL_FROM  # when a building was last seen being hit
    frosts = min(army.count("frost") or MAX_STRIKES, MAX_STRIKES)
    jumps = 0  # cast so far
    while events:
        after, name = events.pop(0)
        if after >= BATTLE_LENGTH:
            return
        game.wait(max(0.0, dropped + after - game.clock()))
        screen = game.refresh()
        if game.find(T.CAPITAL_RESULT_MAP) is not None:
            return
        if name == RESERVE:
            if enemy_bars(screen):
                busy = after
            stalled = after - busy >= STALL_FOR
            if not stalled and after + STALL_POLL <= RESERVE_BY:
                events.append((after + STALL_POLL, RESERVE))
                events.sort()
                continue
            card, n = reserve
            log.info("Clan Capital: the %d %s kept back go in at %s (%s)", n, card.replace("_", " "), second,
                     "nothing hit for %.0f s" % (after - busy) if stalled else "on time")
            _drop_somewhere(game, army.x(card), [second, drop], n, card)
            continue
        x = army.x(name)
        if not slot_ready(screen, x):
            continue
        if name in held:
            at = fight(enemy_bars(screen), drop)
            spots = [(int(at[0]), int(at[1]))] if at is not None else []
            log.info("Clan Capital: %s, held back, now at %s", name.replace("_", " "), (spots or [drop])[0])
            _drop_somewhere(game, x, spots + [drop], army.count(name), name)
            continue
        spot = (jump_spot(drop, middle, jumps) if name == "jump" else
                frost_spot(screen, drop) if name == "frost" else rage_spot(screen, drop, middle))
        if spot is None:
            continue
        log.info("Clan Capital: %s at %s", name, spot)
        if not _drop(game, x, spot, 1):
            continue
        if name == "frost":
            frosts -= 1
            if frosts > 0:
                events.append((after + FROST_GAP, name))  # the next one, while the card lasts
                events.sort()
        elif name == "jump":
            jumps += 1
            if jumps < min(army.count("jump") or MAX_STRIKES, MAX_STRIKES):
                events.append((after + JUMP_NEXT[0], name))  # over the next wall, while the card lasts
            events.sort()


def slot_ready(screen: np.ndarray, x: int | None) -> bool:
    """Whether the bar's card around x still has units (it greys out at x0)."""
    if x is None:
        return False
    hsv = cv2.cvtColor(screen[BAR_Y - 40:BAR_Y + 40, x - 35:x + 35], cv2.COLOR_BGR2HSV)
    return hsv.size > 0 and hsv[..., 1].mean() > SLOT_LIT


def _corner(screen: np.ndarray, x: int) -> np.ndarray:
    """The card's top right, where its count ("x2") shows."""
    return screen[BAR_Y - 65:BAR_Y - 38, x:x + 45].astype(np.int16)


# What a card's count corner looked like at each count, learned on a drop made
# one tap at a time: the raids after it (the same army, the same card) drop
# all but the last unit in quick taps. Kept by the card's place in the bar.
_counts: dict[int, list[tuple[np.ndarray, int]]] = {}


def _units_left(card: int, corner: np.ndarray) -> int:
    """How many units the card has, when its corner is one seen before; else 0."""
    for image, left in _counts.get(card, []):
        if image.shape == corner.shape and float(np.abs(image - corner).mean()) < DEPLOYED / 2:
            return left
    return 0


def _have(army: Army, name: str) -> int:
    """The units a card showed at the start, when its count was read; else 0."""
    return army.count(name) if army.known(name) else 0


def _drop(game: Game, card: int | None, point: tuple[int, int], n: int, have: int = 0) -> int:
    """Drops up to n of a card's units at a point, stopping as soon as the
    card runs out (the game then picks the next card by itself, so a tap
    more would drop that), or when a tap dropped nothing (off the deploy
    ground: its count didn't change). Returns how many were dropped.

    One tap at a time (half a second each) the first time, which strings
    ten miners out over five seconds: they arrive one by one. Once the
    card's count is known, all but its last unit go in quick taps; with
    ``have`` (the units the card shows, read off it) all but the last of
    the n, the first time too (live 2026-12-19: 34 units took 33 s)."""
    if card is None or n <= 0 or not slot_ready(game.refresh(), card):
        return 0
    game.tap(card, BAR_Y)
    game.wait(CARD_TAP_WAIT)
    before = _corner(game.refresh(), card)  # selected (raised), as it stays
    seen = [(before, 0)]  # the corner, and how many had been dropped by then
    dropped = 0
    learn = True
    known = _units_left(card, before)
    shown = 0 if known else min(n, have)  # read off the card, not learned
    if n >= known >= 3 or shown >= 3:
        quick = shown - 1 if shown else known - 1
        game.tap_many([(point[0] + random.randint(-6, 6), point[1] + random.randint(-6, 6)) for _ in range(quick)],
                      pause=BURST_GAP)
        game.wait(BURST_WAIT)
        screen = game.refresh()
        now = _corner(screen, card)
        change = float(np.abs(now - before).mean())
        log.info("Clan Capital: card at x %d, %d quick taps at %s: its count changed by %.1f", card, quick, point,
                 change)
        learn = False  # only a drop made one at a time is counted from
        if not slot_ready(screen, card):  # fewer than last time after all
            _counts.pop(card, None)
            return quick
        if change < DEPLOYED:
            return 0  # not ground it may go on
        if not shown and _units_left(card, now) != 1:
            # Some taps were too quick for the game: the rest one at a time, and the next raid too.
            log.info("Clan Capital: the quick taps didn't all land; dropping the rest one at a time")
            _counts.pop(card, None)
        dropped, before = quick, now
    for _ in range(n - dropped):
        game.tap(point[0] + random.randint(-6, 6), point[1] + random.randint(-6, 6))
        game.wait(DROP_WAIT)
        screen = game.refresh()
        if not slot_ready(screen, card):
            if learn:
                total = dropped + 1
                _counts[card] = [(image, total - done) for image, done in seen]
            return dropped + 1
        now = _corner(screen, card)
        change = float(np.abs(now - before).mean())
        if not dropped:
            log.info("Clan Capital: card at x %d, dropped at %s: its count changed by %.1f", card, point, change)
        if change < DEPLOYED:
            break  # nothing left the card: not ground it may go on
        dropped += 1
        before = now
        seen.append((now, dropped))
    return dropped


def _drop_somewhere(game: Game, card: int | None, points: list[tuple[int, int]], n: int, name: str) -> int:
    """Drops a card's units at the first of ``points`` that takes them."""
    dropped = 0
    for point in points:
        if card is None or dropped >= n or not slot_ready(game.refresh(), card):
            break
        got = _drop(game, card, point, n - dropped)
        if not got:
            log.info("Clan Capital: %s can't go at %s; trying elsewhere", name.replace("_", " "), point)
        dropped += got
    if not dropped:
        log.warning("Clan Capital: couldn't drop %s anywhere", name.replace("_", " "))
    return dropped


def heal_spot(bars: list[tuple[int, int, float]], heal_at: float, groups: int = 1) -> tuple[int, int] | None:
    """Where a heal helps most now, or None while the units are healthy
    enough: the hurt units' middle (those near the most hurt one)."""
    hurt = [b for b in bars if b[2] < heal_at]
    if not hurt:
        return None
    if groups > 1:
        # Big units (fortresses) may be apart: the most hurt one, and any near it.
        worst = min(hurt, key=lambda b: b[2])
        hurt = [b for b in hurt if abs(b[0] - worst[0]) < 120 and abs(b[1] - worst[1]) < 90]
    elif sum(b[2] for b in bars) / len(bars) >= heal_at:
        return None
    return (int(np.mean([b[0] for b in hurt])), int(np.mean([b[1] for b in hurt])) + 20)  # the unit is under its bar


def heal_rule(army: Army) -> tuple[int, float, float]:
    """How the heals go: (groups, late_after, late_at). With more than one
    group a heal goes on the most hurt unit and those near it, not when the
    average falls; a heal still unused ``late_after`` s in goes on the
    first unit under ``late_at`` (hogs: any one seen)."""
    if army.style == "hogs":
        return 2, HOGS_HEAL_BY, 1.01
    return (2 if army.main == "flying_fortress" else 1), LATE_HEAL_AFTER, LATE_HEAL_AT


def _heal(game: Game, army: Army, heal_at: float, dropped: float, late: bool = True,
          lead: float = HEAL_LEAD) -> None:
    left = MAX_STRIKES if army.count("heal") else 0  # the card greys out sooner
    card = army.x("heal")
    seen = game.find(T.CAPITAL_BATTLE_HEAL) if game.has(T.CAPITAL_BATTLE_HEAL) else None
    if seen is not None:  # its card, found in the bar
        card = seen.x
    groups, late_after, late_at = heal_rule(army)
    if army.style == "miners" or (groups == 1 and army.main == ""):
        _heal_miners(game, card if left else None, heal_at, dropped)
        return
    # Fortresses: their bar shows mostly while they're hit, so one out of
    # sight is mostly unhurt (seen 2026-11-07): healed only on a low reading,
    # never on a guess.
    last_seen, last_heal = None, -HEAL_GAP
    while left and game.clock() - dropped < BATTLE_LENGTH:
        screen = game.refresh()
        if game.find(T.CAPITAL_RESULT_MAP) is not None:
            return
        now = game.clock()
        bars = health_bars(screen)
        spot = None
        if bars:
            where = (float(np.mean([b[0] for b in bars])), float(np.mean([b[1] for b in bars])), now)
            spot = heal_spot(bars, heal_at, groups)
            if spot is None and late and left == MAX_STRIKES and now - dropped >= late_after:
                spot = heal_spot(bars, late_at, groups)  # not used yet: better on a scratched one than never
            if spot is not None and last_seen is not None and now - last_seen[2] < 3:
                # Heading on: lead the heal by how far they moved lately.
                dt = max(now - last_seen[2], 0.2)
                spot = (int(spot[0] + (where[0] - last_seen[0]) / dt * lead),
                        int(spot[1] + (where[1] - last_seen[1]) / dt * lead))
            last_seen = where
        if spot is not None and now - last_heal >= HEAL_GAP:
            if not slot_ready(screen, card):
                return  # the heals are used up
            log.info("Clan Capital: heal at %s (health %s)", spot, ", ".join(f"{b[2]:.0%}" for b in bars))
            if not _drop(game, card, spot, 1):
                return  # no heals left after all
            left -= 1
            last_heal = game.clock()
        game.wait(HEAL_POLL)


# --- Super Miners ------------------------------------------------------------

def heal_ahead(screen: np.ndarray, where: tuple[float, float],
               heading: tuple[float, float] | None = None) -> tuple[int, int]:
    """Where a heal helps the miners at ``where`` most: over the buildings
    nearest them, ahead of them when they're heading somewhere (they dig
    under a building until it falls, so they stay in a heal there longest),
    yet close enough that they're in its circle now."""
    x0, y0 = where
    disk = _disk(HEAL_REACH)
    density = cv2.filter2D(buildings(screen), -1, disk / disk.sum())
    ys, xs = np.mgrid[0:density.shape[0], 0:density.shape[1]]
    dx, dy = xs - x0, ys - y0
    dist = np.hypot(dx, dy)
    score = density * (1 - 0.5 * dist / MINER_REACH)  # nearer is surer: they must get there
    score[dist > MINER_REACH] = 0
    top, bottom = bar_area(screen.shape[0])
    score[:top], score[bottom:] = 0, 0
    if heading is not None:
        n = float(np.hypot(*heading))
        if n > 0:
            score *= 1 + 0.6 * (dx * heading[0] + dy * heading[1]) / (n * np.maximum(dist, 1))
    if score.max() <= 0:
        return int(x0), int(y0)  # no buildings near: on them
    y, x = np.unravel_index(int(np.argmax(score)), score.shape)
    d = float(np.hypot(x - x0, y - y0))
    most = HEAL_REACH * 0.8  # the miners still inside the circle
    if d > most:
        x, y = x0 + (x - x0) * most / d, y0 + (y - y0) * most / d
    return int(x), int(y)


def _heading(track: list[tuple[float, float, float]]) -> tuple[float, float] | None:
    """Which way the miners moved over the last second or more, or None."""
    if not track:
        return None
    t, x, y = track[-1]
    older = [p for p in track if 1.0 <= t - p[0] < SEEN_LATELY]
    if not older:
        return None
    vx, vy = x - older[-1][1], y - older[-1][2]
    return (vx, vy) if np.hypot(vx, vy) > 5 else None


def _pan(game: Game, towards: tuple[float, float], screen: np.ndarray, cards: list[int]) -> None:
    """Drags the view so ``towards`` moves toward the screen's middle (at
    most PAN_MOST), slowly, inside the battlefield. Warns if a card's count
    changed meanwhile: a drag that cast the selected spell (not seen yet)."""
    top, bottom = bar_area(screen.shape[0])
    cx, cy = screen.shape[1] / 2, (top + bottom) / 2
    vx, vy = cx - towards[0], cy - towards[1]
    n = float(np.hypot(vx, vy))
    if n < 1:
        return
    k = min(1.0, PAN_MOST / n)
    vx, vy = vx * k, vy * k
    before = {x: _corner(screen, x) for x in cards if slot_ready(screen, x)}
    log.info("Clan Capital: dragging the view after the miners (last seen at %d, %d)", *towards)
    game.swipe(int(cx - vx / 2), int(cy - vy / 2), int(cx + vx / 2), int(cy + vy / 2), PAN_MS)
    game.wait(PAN_WAIT)
    after = game.refresh()
    for x, was in before.items():
        if not slot_ready(after, x) or float(np.abs(_corner(after, x) - was).mean()) >= DEPLOYED:
            log.warning("Clan Capital: the card at x %d changed while dragging the view: the drag may have cast it", x)


def _heal_miners(game: Game, card: int | None, heal_at: float, dropped: float) -> None:
    """Heals for Super Miners, and the view kept on them."""
    # (t, x, y): where they were seen (under their bars), or where buildings were being hit
    track: list[tuple[float, float, float]] = []
    readings: list[tuple[float, float]] = []  # (t, the lowest health read)
    last_heal: float | None = None
    used, failed, pans, last_pan = 0, 0, 0, -PAN_GAP
    while game.clock() - dropped < BATTLE_LENGTH:
        screen = game.refresh()
        if game.find(T.CAPITAL_RESULT_MAP) is not None:
            return
        if card is None or not slot_ready(screen, card):
            return
        now = game.clock()
        bars = health_bars(screen)
        if bars:
            track.append((now, float(np.mean([b[0] for b in bars])), float(np.mean([b[1] for b in bars])) + 20))
            readings.append((now, min(b[2] for b in bars)))
        elif track or now - dropped >= FIGHT_AFTER:
            # Underground: they're under the buildings being hit.
            at = fight(enemy_bars(screen), track[-1][1:] if track else None)
            if at is not None:
                track.append((now, *at))
        recent = [p for p in track if now - p[0] < SEEN_LATELY]
        where = (recent[-1][1], recent[-1][2]) if recent else None

        if where is not None:
            why = _heal_reason(now, dropped, last_heal, bool(bars), readings, heal_at)
            if why:
                spot = heal_ahead(screen, where, _heading(recent))
                log.info("Clan Capital: heal %d (%s) at %s, miners at %.0f, %.0f, health %s", used + 1, why, spot,
                         where[0], where[1], ", ".join(f"{b[2]:.0%}" for b in bars) or "not seen (by the buildings hit)")
                if _drop(game, card, spot, 1):
                    used += 1
                    last_heal = game.clock()
                else:
                    # Not given up: live 2026-11-14 one tap that dropped nothing left both heals unused for
                    # the last 2m50s while the miners died (a card that's used up stops the loop above).
                    failed += 1
                    if failed >= HEAL_TRIES:
                        card = None
                    else:
                        game.wait(SETTLE)
                continue

        if track and pans < MAX_PANS and now - last_pan >= PAN_GAP:
            t, x, y = track[-1]
            if _pan_due(screen, now, t, x, y):
                _pan(game, (x, y), screen, [card])
                pans, last_pan = pans + 1, game.clock()
                track.clear()  # the view moved (how far, the map's edges decide): old sightings are off
                continue
        game.wait(HEAL_POLL)


def _heal_reason(now: float, dropped: float, last_heal: float | None, seen: bool,
                 readings: list[tuple[float, float]], heal_at: float) -> str | None:
    """Why to heal now ("hurt", "on time"), or None. ``seen``: health bars on this screen."""
    since = now - (last_heal if last_heal is not None else dropped)
    due = FIRST_HEAL_BY if last_heal is None else HEAL_EVERY
    low = seen and readings[-1][1] < heal_at
    lately = [h for t, h in readings if now - t < FINE_FOR]
    fine = bool(lately) and min(lately) >= STILL_FINE
    why = None
    if low and (last_heal is None or since >= HEAL_EVERY):
        why = "hurt"
    elif since >= due and not (fine and since < due + FINE_WAIT):
        why = "on time"
    return why


def _pan_due(screen: np.ndarray, now: float, t: float, x: float, y: float) -> bool:
    """Whether to drag the view after the miners last placed at (x, y) at ``t``: near
    the edge and seen lately, or off the middle and lost a while."""
    top, bottom = bar_area(screen.shape[0])
    w = screen.shape[1]
    edge = x < PAN_EDGE or x > w - PAN_EDGE or y < top + PAN_EDGE or y > bottom - PAN_EDGE
    off = abs(x - w / 2) > w / 4 or abs(y - (top + bottom) / 2) > (bottom - top) / 4
    return (edge and now - t < SEEN_LATELY) or (off and now - t > PAN_LOST)
