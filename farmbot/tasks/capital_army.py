"""The capital army for each district (Raid Weekend): which troops and
spells the clan has unlocked (read off the army editor), the army that
suits the district best among the ones those allow, and setting it in the
editor before the attack.

Each district's armies are tried in the order below, the best first; an
army this account already raided the district with is judged by the
damage it did there instead (kept in ``<account>.raids.json``)."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

log = logging.getLogger(__name__)

FILL = 0  # as many as fit: the editor greys a card once it no longer fits

# Housing space of each troop, and space of each spell (the editor's numbers).
HOUSING = {
    "super_barbarian": 5, "super_giant": 10, "minion_horde": 10, "rocket_balloons": 15, "flying_fortress": 100,
    "power_pekka": 40, "super_dragon": 40, "sneaky_archers": 10, "battle_ram": 5, "super_wizard": 10,
    "skeleton_barrels": 15, "raid_cart": 30, "hog_raiders": 15, "mountain_golem": 160, "inferno_dragon": 15,
    "super_miner": 15,
}
SPELL_SPACE = {"heal": 3, "lightning": 1, "rage": 3, "jump": 1, "frost": 3, "skeleton": 2}


@dataclass(frozen=True)
class Plan:
    """An army: troops and spells, each (card, how many), FILL for "the
    rest of the room". ``core``: the troop it's built round (the first if
    not named): a plan whose core is locked isn't used; other locked units
    are left out."""

    name: str
    troops: tuple[tuple[str, int], ...]
    spells: tuple[tuple[str, int], ...]
    core: str = ""


PLANS = {
    # Super Miners dig under the walls: strong on any district.
    "miners": Plan("miners", (("super_miner", FILL),), (("heal", 1), ("lightning", FILL))),
    # Hog Raiders go for the defences, a Graveyard and Heal keep them going.
    "hogs": Plan("hogs", (("hog_raiders", FILL),), (("skeleton", 1), ("heal", FILL))),
    # A Golem soaks up the damage, Super Wizards behind it clear the buildings.
    # (no Jump: the Golem walks round walls, and the wizards follow it; live
    # 2026-12-20 both Jumps landed where nobody crossed)
    "golem": Plan("golem", (("mountain_golem", 1), ("super_wizard", FILL)), (("frost", 1), ("lightning", FILL))),
    # Super Dragons over the walls, Minions to clean up.
    "dragons": Plan("dragons", (("super_dragon", 4), ("minion_horde", FILL)), (("rage", 1), ("lightning", FILL))),
    # The first troops a clan has: rams and giants ahead of a swarm.
    "ground": Plan("ground", (("super_giant", 2), ("battle_ram", 6), ("sneaky_archers", 6), ("super_barbarian", FILL)),
                   (("rage", 1), ("jump", FILL)), core="super_barbarian"),
}

# The armies to try on each district, the likeliest first. Districts packed
# with defences against the ground suit air and diggers; open ones with
# many air defences suit ground pushes.
DISTRICT_PLANS = {
    "Capital Peak": ("miners", "hogs", "golem", "ground"),
    "Barbarian Camp": ("golem", "miners", "ground", "hogs"),
    "Wizard Valley": ("golem", "dragons", "miners", "hogs", "ground"),  # (its middle is ringed by water: air crosses it)
    "Balloon Lagoon": ("miners", "hogs", "golem", "ground"),
    "Builder's Workshop": ("hogs", "miners", "golem", "ground"),
    "Dragon Cliffs": ("hogs", "golem", "miners", "ground"),
    "Golem Quarry": ("dragons", "golem", "miners", "ground"),
    "Skeleton Park": ("hogs", "miners", "golem", "ground"),
    "Goblin Mines": ("miners", "hogs", "golem", "ground"),
}
# An army not tried yet on a district counts as this much damage, less a
# step for each army ahead of it in the list: one that did worse there is
# passed over for the next.
UNTRIED = 60
UNTRIED_STEP = 10


def usable(plan: Plan, unlocked: set[str]) -> Plan | None:
    """The plan with locked units left out, or None if its core troop is locked."""
    if not plan.troops or (plan.core or plan.troops[0][0]) not in unlocked:
        return None
    troops = tuple(t for t in plan.troops if t[0] in unlocked)
    spells = tuple(s for s in plan.spells if s[0] in unlocked)
    return Plan(plan.name, troops, spells, plan.core)


def choose(district: str, unlocked: set[str], history: dict | None = None) -> Plan | None:
    """The army for a district: of the ones the unlocked units allow, the
    one that did best there (by the account's history), an army
    not tried yet counting by its place in the district's list."""
    order = DISTRICT_PLANS.get(district, tuple(PLANS))
    done = (history or {}).get(district, {})
    best, best_score = None, None
    for rank, name in enumerate(order):
        plan = usable(PLANS[name], unlocked)
        if plan is None:
            continue
        gains = done.get(name)
        score = sum(gains) / len(gains) if gains else UNTRIED - UNTRIED_STEP * rank
        if best_score is None or score > best_score:
            best, best_score = plan, score
    return best


# --- the account's raid history ---------------------------------------------

RESULTS = "share_of_left"  # the file's part that's read: up to 1.15 it kept the points gained, which don't compare


def load_history(path: Path | None) -> dict:
    """The account's results: district -> army -> its last raids there."""
    if path is None:
        return {}
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        results = data.get(RESULTS) if isinstance(data, dict) else None
        return results if isinstance(results, dict) else {}
    except (OSError, ValueError):
        return {}


def share_of_left(before: int, after: int) -> int | None:
    """How much of what still stood a raid destroyed, in %: finishing a
    district from 85% is all there was to do (100), not 15. None with
    nothing left to destroy."""
    if before >= 100:
        return None
    return round(100 * max(after - before, 0) / (100 - before))


def note_result(path: Path | None, district: str, plan: str, gained: int) -> None:
    """Keeps how well an army did on a district (:func:`share_of_left`; its
    last 5 raids there)."""
    if path is None:
        return
    history = load_history(path)
    gains = history.setdefault(district, {}).setdefault(plan, [])
    gains.append(int(gained))
    del gains[:-5]
    try:
        Path(path).write_text(json.dumps({RESULTS: history}, indent=1), encoding="utf-8")
    except OSError as e:
        log.warning("Clan Capital: couldn't keep the raid result (%s)", e)


# --- reading the editor -----------------------------------------------------

GRID = (490, 830)  # the editor's card grid, top to bottom
CARD_SURE = 0.9  # a card picture's likeness in the grid (its own card ~1.0, others under 0.8)
# Mean saturation of a card in colour: 40-130 (Frost, the palest, ~40);
# a locked one, or one that no longer fits, is fully grey (0).
UNLOCKED_COLOUR = 15


def find_cards(screen: np.ndarray, cards: dict[str, np.ndarray]) -> dict[str, tuple[int, int]]:
    """Where each card is in the editor's grid (its picture's middle)."""
    top, bottom = GRID
    grid = cv2.cvtColor(screen[top:bottom], cv2.COLOR_BGR2GRAY)
    found = {}
    for name, image in cards.items():
        picture = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
        if picture.shape[0] > grid.shape[0] or picture.shape[1] > grid.shape[1]:
            continue
        scores = cv2.matchTemplate(grid, picture, cv2.TM_CCOEFF_NORMED)
        _, best, _, at = cv2.minMaxLoc(scores)
        if best >= CARD_SURE:
            found[name] = (at[0] + picture.shape[1] // 2, top + at[1] + picture.shape[0] // 2)
    return found


def in_colour(screen: np.ndarray, at: tuple[int, int], half: int = 30) -> bool:
    """Whether the card at a place is in colour (unlocked, and still fits)."""
    x, y = at
    box = screen[max(0, y - half):y + half, max(0, x - half):x + half]
    if box.size == 0:
        return False
    return float(cv2.cvtColor(box, cv2.COLOR_BGR2HSV)[..., 1].mean()) >= UNLOCKED_COLOUR


# --- setting it in the editor -----------------------------------------------

PAGE_SWIPE = ((1030, 690), (205, 690))  # right to left: the editor's second page (the rest of the troops, the spells)
SWIPE_MS = 1200
SETTLE = 1.0  # s after a tap that changes the window, or a swipe
TAP_GAP = 0.25  # s between taps on a card
FILL_BATCH = 4  # taps on a "fill" card before looking whether it greyed
FILL_MOST = 60  # taps at most on one card
WINDOW_TIMEOUT = 5.0


def _page(game, forward: bool) -> None:
    (x1, y1), (x2, y2) = PAGE_SWIPE
    if forward:
        game.swipe(x1, y1, x2, y2, SWIPE_MS)
    else:
        game.swipe(x2, y2, x1, y1, SWIPE_MS)
    game.wait(SETTLE)


def read_unlocked(game, cards: dict[str, np.ndarray]) -> set[str]:
    """The units in colour on both of the editor's pages: with the army
    emptied, every unit the clan has unlocked (and that fits). Ends on the
    first page."""
    unlocked = set()
    for forward in (True, False):
        screen = game.refresh()
        unlocked |= {n for n, at in find_cards(screen, cards).items() if in_colour(screen, at)}
        _page(game, forward)
    return unlocked


def _locate(game, name: str, cards: dict[str, np.ndarray], forward: list[bool]) -> tuple[int, int] | None:
    """Where a card is, turning to the other page when it's not on this one."""
    for _ in range(2):
        at = find_cards(game.refresh(), {name: cards[name]}).get(name)
        if at is not None:
            return at
        _page(game, forward[0])
        forward[0] = not forward[0]
    return None


def _add(game, at: tuple[int, int], count: int) -> int:
    """Taps a card ``count`` times, or (FILL) until it greys; returns the taps."""
    if count:
        for _ in range(count):
            game.tap(*at)
            game.wait(TAP_GAP)
        return count
    taps = 0
    while taps < FILL_MOST and in_colour(game.refresh(), at):
        for _ in range(FILL_BATCH):
            game.tap(*at)
            game.wait(TAP_GAP)
        taps += FILL_BATCH
        game.wait(SETTLE / 2)
    return taps


def fill(game, plan: Plan, cards: dict[str, np.ndarray]) -> bool:
    """Puts the plan's units in the (emptied) editor, the troops first.
    False if a card couldn't be found."""
    forward = [True]  # (the editor shows its first page)
    for name, count in plan.troops + plan.spells:
        at = _locate(game, name, cards, forward)
        if at is None:
            log.warning("Clan Capital: %s not found in the army editor", name.replace("_", " "))
            return False
        _add(game, at, count)
    return True


def set_army(game, district: str, cards: dict[str, np.ndarray], history: dict | None, T) -> Plan | None:
    """In the Attack Now window: opens Edit army, empties it, reads what's
    unlocked, puts in the army that suits the district, and saves it.
    Returns the plan, or None (the army left as it was) if anything
    didn't go as expected."""
    if not game.click_when_visible(T.CAPITAL_EDIT_ARMY, timeout=WINDOW_TIMEOUT):
        log.info("Clan Capital: no Edit army button; attacking with the army as it is")
        return None
    if not game.wait_for(T.CAPITAL_ARMY_EDITOR, timeout=WINDOW_TIMEOUT):
        log.warning("Clan Capital: the army editor didn't open; attacking with the army as it is")
        return None
    plan = None
    try:
        if not game.click(T.CAPITAL_ARMY_TRASH):
            return None
        game.wait(SETTLE)
        unlocked = read_unlocked(game, cards)
        plan = choose(district, unlocked, history)
        if plan is None:
            log.warning("Clan Capital: none of the armies fits the units unlocked (%s)", ", ".join(sorted(unlocked)))
            return None
        log.info("Clan Capital: %s: the %s army (%s)", district, plan.name,
                 ", ".join(n.replace("_", " ") + (f" x{c}" if c else "") for n, c in plan.troops + plan.spells))
        if not fill(game, plan, cards):
            plan = None
            return None
        if not game.click(T.CAPITAL_ARMY_SAVE):
            plan = None
            return None
        game.wait(SETTLE)
        return plan
    finally:
        if plan is None and game.has(T.CAPITAL_ARMY_EDITOR):
            game.click(T.CAPITAL_ARMY_CANCEL)  # the army as it was
            game.wait(SETTLE)
