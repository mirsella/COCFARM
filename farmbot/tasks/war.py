"""Clan war attacks, fought for stars.

From the home village the war button (crossed swords, on the left) opens the
war, if its red badge says there are attacks to make. Only on battle day does
anything happen: the enemy map is shown, a base's panel is opened (the one the game marks "Recommended
target") and the panel's arrows step through every base, one at a time, so
each base's place on the map and the stars taken from it so far are known
without reading any text. The base to attack is then picked
(``pick_target``), its Attack! tapped, the war army's own Attack! and the
"Confirm Attack" question answered, and the battle fought to its end
(``attack.attack(for_stars=True)``): a war battle counts by its stars and
percentage, not its loot. Its result leads back to the war map ("War Map",
one of the Return Home pictures).

The game doesn't show which enemy base is the account's own number, so
"mirror" starts from the game's recommended target (a base of about the
account's strength) and takes the nearest base to it that qualifies.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING

import cv2
import numpy as np

from farmbot import commander, hud, screens, starlog
from farmbot.config import Config
from farmbot.game import Game, Stopped, T
from farmbot.geometry import Rect
from farmbot.tasks import attack
from farmbot.text import TextStyle, segment

if TYPE_CHECKING:
    from farmbot.vision import Match

log = logging.getLogger(__name__)

BUTTON_AREA = Rect(0, 440, 220, 260)  # the left edge of the home village, where the war button sits
BADGE = (-57, -18, -22, 8)  # the red badge (attacks left), from the middle of the war button's swords
BADGE_RED = 0.25  # of it red at least (0.6 with the badge, next to none without)
CLOCK = (-45, 18, 84, 36)  # the time left under the swords ("1h 58m"), from their middle: x, y, w, h
CLOCK_FONT = "fonts/war_clock"  # its digits, "h" and "m" (the other fonts read its "h" as a 5), and those of "Ended"
# (The "m" stands little over half a digit's height. Tried in turn: characters that touch come apart when only
# their brightest part counts.)
CLOCK_STYLES = tuple(TextStyle(min_height_ratio=0.5, min_value=value) for value in (190, 210))
CLOCK_READ = 0.6  # a character's likeness to be taken as read
LONGEST_DAY = timedelta(hours=24)  # preparation or battle day: a clock over it was misread
BUTTON_LOOKS = 8  # looks for the war button before it's taken as not there
OPEN_WAIT = 12  # s for the war to open
BATTLE_WAIT = 45  # s from Attack! to the base on screen
STEP_WAIT = 1.0  # s for the panel to show the next base
MOST_BASES = 50  # a war has at most 50 a side
MOST_ATTACKS = 2
# Why this account can make no attack in the war on (``game.war_out``, for the bot): it isn't in it, both its attacks
# were made just now, or two bases' Attack! were grey (less sure: that's looked at once more).
SPECTATOR, ATTACKS_USED, ALL_GREY = "spectator", "used", "grey"
# What a look at the war leaves to come back for (``game.war_next``, for the bot; None: nothing): the war button showed
# no attacks (battle day is still to come, or they're all made: the button doesn't say which), or it's battle day and
# an attack is left that no base qualified for (in the war's last hours, any will do).
NONE_SHOWN, ATTACKS_LEFT = "none shown", "left"

# A base's panel (opened by a tap on the base), at the bottom of the war map. Its parts
# are given as on the PC's screen (1177x920), where the Scout button is SCOUT_W wide: on
# another screen (a phone's, wider and lower) they're placed from the screen's middle
# and bottom, the panel's size to the PC's that of the Scout button (see ``place``). (Not
# from where the Scout button is: on a base nobody attacked yet it sits further left.)
PC_SCREEN = (1177, 920)
SCOUT_W = 82
SCOUT_AREA = Rect(0, -400, 0, 0)  # the screen's bottom, where the panel's Scout button is looked for
PANEL = Rect(315, 600, 560, 310)
TITLE = Rect(330, 640, 520, 34)  # "18. name"
PREVIOUS, NEXT = (265, 770), (910, 770)  # its arrows: one base up, one base down
STARS = ((360, 792), (408, 792), (456, 792))  # "Clan best attack": the three stars' middles
STAR_HALF = 7
EARNED, UNEARNED = 150, 50  # a star's brightness: earned above, not earned below; between: no stars shown
ORANGE = (160, 60)  # Attack! is orange (its white letters included): red at least, and red over blue by at least
GREYED = 0.9  # a grey Attack!'s likeness to its picture, both in grey (0.98 on a real one, 0.57 at most without one)
GREY_SATURATION = 30  # of its colours at most (0 on a real one, 131 on an orange one)
LABEL_TO_BASE = 70  # px from "Recommended target" up to the base it's under
# Tried for any base when nothing is recommended: the map above the panel, the middle first
# (a tap on the bare map does nothing).
BASE_TAPS = tuple(sorted(((x, y) for y in range(270, 600, 75) for x in range(300, 920, 85)),
                         key=lambda p: abs(p[0] - 590) + abs(p[1] - 420)))

# Timings, in seconds (more above).
BUTTON_POLL = 0.4  # between looks for the war button
OPEN_POLL = 1.0  # between looks while the war opens
MAP_SETTLE = 1.0  # the war map scrolls to its place
LEAVE_WAIT = 3  # after the war's Return Home
MAP_SWITCH_WAIT = 2.0  # after switching to the enemy's map
PANEL_WAIT = 1.2  # after tapping a base, for its panel


@dataclass(frozen=True)
class Base:
    """An enemy base on the war map."""

    number: int  # its place on the map: 1 at the top
    stars: int  # the most stars any attack has taken from it so far (0-3)


def pick_target(bases: list[Base], mine: int, target: str = "mirror", max_stars: int = 0,
                attacked: frozenset[int] | set[int] = frozenset()) -> Base | None:
    """The base to attack next, or None if none qualifies.

    Only bases with at most ``max_stars`` stars so far qualify (0: ones not
    starred yet), and never one in ``attacked`` (those this account already
    attacked in this war: the game allows each only once). ``target``:
    "mirror" takes the base numbered ``mine``, then the nearest to it, the
    one below before the one above (a little easier); "bottom" takes the
    lowest on the map; "gain" takes the base with the most stars likely
    still to win (``star_gain``; ``max_stars`` doesn't apply), the nearest
    to ``mine`` among equals; "last" does too, but settles for one where
    none is likely (any base with fewer than 3 stars)."""
    if target in ("gain", "last"):
        open_ = [b for b in bases if b.number not in attacked and b.stars < 3
                 and (target == "last" or star_gain(b, mine) > 0)]
        if not open_:
            return None
        return min(open_, key=lambda b: (-star_gain(b, mine), abs(b.number - mine), -b.number))
    open_ = [b for b in bases if b.stars <= max_stars and b.number not in attacked]
    if not open_:
        return None
    if target == "bottom":
        return max(open_, key=lambda b: b.number)
    return min(open_, key=lambda b: (abs(b.number - mine), -b.number))


GAIN_REACH = 3  # bases from the recommended target before one counts as well above or below it


def likely_stars(number: int, mine: int) -> int:
    """The stars an attack is likely to take from base ``number``, judged by
    its place on the map against ``mine`` (the recommended target, about the
    account's strength): 1 well above it, 2 near it, 3 well below it."""
    if number <= mine - GAIN_REACH:
        return 1
    return 3 if number >= mine + GAIN_REACH else 2


def star_gain(base: Base, mine: int) -> int:
    """The new stars an attack on ``base`` is likely to add to the war."""
    return likely_stars(base.number, mine) - base.stars


class WarError(RuntimeError):
    pass


# -- the war screen ----------------------------------------------------------
def on_war_screen(game: Game) -> bool:
    """The war map: its Return Home (the Clan Capital has the same one) and
    the button that switches between the two sides' maps."""
    if not (game.has(T.WAR_RETURN_HOME) and game.find(T.WAR_RETURN_HOME)):
        return False
    return game.find(T.WAR_TO_ENEMY) is not None or game.find(T.WAR_TO_HOME) is not None


def war_button(game: Game) -> Match | None:
    """The war button on the home village (on screen), or None: no clan,
    or no war."""
    # The swords clash now and then while attacks are left: a look can fall on that.
    for look in range(BUTTON_LOOKS):
        match = game.find(T.WAR_BUTTON, region=hud.from_left(game, game.region(BUTTON_AREA)))
        if match is not None:
            return match
        if look < BUTTON_LOOKS - 1:
            game.wait(BUTTON_POLL, exact=True)
            game.refresh()
    return None


def time_left(game: Game, button: Match) -> timedelta | None:
    """What the war button's clock says is left of the war's day (preparation
    or battle day: the button doesn't say which): nothing once it says the
    war has "Ended", None if it can't be read."""
    dx, dy, w, h = CLOCK
    font = game.vision.font(CLOCK_FONT)
    said = ""
    for style in CLOCK_STYLES:
        read = [font.classify(mask) for mask in segment(game.screen, Rect(button.x + dx, button.y + dy, w, h), style)]
        said = "".join(char if score >= CLOCK_READ else "?" for char, score in read)
        if re.fullmatch("E.{4}", said):  # (its small "e" isn't taught: E.png and e.png are one file on Windows)
            return timedelta()
        # In the last hour only the minutes count, whatever follows them.
        found = re.fullmatch(r"(\d{1,2})h(?:(\d{1,2})m)?", said) or re.fullmatch(r"()(\d{1,2})m[^hm]{0,3}", said)
        if found is None:
            continue
        hours, minutes = (int(part or 0) for part in found.groups())
        left = timedelta(hours=hours, minutes=minutes)
        if minutes < 60 and left <= LONGEST_DAY:
            return left
    log.debug("The war button's clock can't be read (%r)", said)
    return None


def attacks_waiting(game: Game, button: Match) -> bool:
    """The red badge at the war button's corner: attacks this account can
    still make (it shows only on battle day, and goes with the last one)."""
    x0, y0, x1, y1 = (button.x + BADGE[0], button.y + BADGE[1], button.x + BADGE[2], button.y + BADGE[3])
    patch = game.screen[max(y0, 0):y1, max(x0, 0):x1].astype(int)
    if not patch.size:
        return False
    red = (patch[..., 2] > 170) & (patch[..., 1] < 110) & (patch[..., 0] < 130)
    return float(red.mean()) >= BADGE_RED


def attacks_to_make(game: Game) -> bool:
    """From the home village: whether the war button shows attacks this
    account can still make (nothing is opened)."""
    game.refresh()
    button = war_button(game)
    return button is not None and attacks_waiting(game, button)


def open_war(game: Game, any_day: bool = False) -> bool | None:
    """The war, from the home village. False if there's no war button (no
    clan, or no war) or it didn't open; None if the button shows no attacks
    to make (the war isn't opened), unless ``any_day``."""
    game.refresh()
    if on_war_screen(game):
        return True
    # On a phone COCFARM's own floating button sits, at first, where the war
    # button is: it's taken off for the look and the tap (the screenshot
    # would show it, not the swords, and the tap would land on it).
    uncover = getattr(game.device, "uncover", None)
    if uncover is not None:
        uncover(True)
        game.refresh()
    try:
        button = war_button(game)
        if button is None:
            return False
        if not any_day and not attacks_waiting(game, button):
            return None
        game.tap_match(button)
        game.screen = None
        deadline = game.clock() + OPEN_WAIT
        while game.clock() < deadline:
            game.wait(OPEN_POLL, exact=True)
            game.refresh()
            if on_war_screen(game):
                game.wait(MAP_SETTLE, exact=True)
                game.refresh()
                return True
        log.info("War: the war button didn't open the war")
        return False
    finally:
        if uncover is not None:
            uncover(False)


def leave(game: Game) -> None:
    """Back to the home village from the war."""
    game.refresh()
    if on_war_screen(game):
        game.click(T.WAR_RETURN_HOME)
        game.wait(LEAVE_WAIT)
    screens.settle(game)


def battle_day(game: Game) -> bool:
    """Whether the war is on its battle day."""
    return game.find(T.WAR_BATTLE_DAY) is not None


def begun(game: Game) -> bool | None:
    """From the home village and back to it: whether the war is on its battle
    day, whatever its button shows. None if it didn't open."""
    opened = open_war(game, any_day=True)
    day = battle_day(game) if opened else None
    leave(game)
    return day


def spectating(game: Game) -> bool:
    """Whether the war map says this account isn't in the war ("War Spectator")."""
    return game.find(T.WAR_SPECTATOR) is not None


def show_enemy_map(game: Game) -> None:
    """The enemy's side of the map. The side button names the side it
    leads to: "Enemy" on the home map, "Home" on the enemy's (told apart by
    which of the two it looks more like)."""
    if game.best_score(T.WAR_TO_ENEMY) > game.best_score(T.WAR_TO_HOME) and game.click(T.WAR_TO_ENEMY):
        game.wait(MAP_SWITCH_WAIT, exact=True)
        game.refresh()


# -- a base's panel ----------------------------------------------------------
def scout_button(game: Game):
    """The open panel's Scout button, or None: no panel."""
    return game.find(T.WAR_SCOUT, region=game.region(SCOUT_AREA))


def panel_open(game: Game) -> bool:
    return scout_button(game) is not None


def _size(scout) -> float:
    """The panel's size, to the PC's."""
    return scout.w / SCOUT_W


def place(size: tuple[int, int], scout, point: tuple[int, int]) -> tuple[int, int]:
    """``point`` of the panel as on the PC's screen, on a screen ``size``
    (width, height) whose panel's Scout button is ``scout``."""
    k = _size(scout)
    return (round(size[0] / 2 + (point[0] - PC_SCREEN[0] / 2) * k),
            round(size[1] + (point[1] - PC_SCREEN[1]) * k))


def _placed(size: tuple[int, int], scout, rect: Rect) -> Rect:
    x, y = place(size, scout, (rect.x, rect.y))
    k = _size(scout)
    return Rect(x, y, round(rect.w * k), round(rect.h * k))


def open_panel(game: Game) -> str:
    """An enemy base's panel: "recommended" if it's the base the game marks
    "Recommended target", "any" if it's whichever base a tap on the map
    landed on (no base is marked on the part of the map showing), "" if
    none opened."""
    if panel_open(game):
        return "any"
    label = game.find(T.WAR_RECOMMENDED)
    w, h = game.size
    spots = ([(label.x, label.y - LABEL_TO_BASE)] if label else []) + [
        (round(x * w / PC_SCREEN[0]), round(y * h / PC_SCREEN[1])) for x, y in BASE_TAPS]
    for i, (x, y) in enumerate(spots):
        game.tap(x, y)
        game.wait(PANEL_WAIT, exact=True)
        game.refresh()
        if panel_open(game):
            return "recommended" if label and i == 0 else "any"
        if not on_war_screen(game):
            raise WarError("a tap on the war map led somewhere else")
    return ""


def _title(game: Game, scout) -> np.ndarray:
    r = _placed(game.size, scout, TITLE)
    return game.refresh()[r.y:r.y + r.h, r.x:r.x + r.w].astype(np.int16)


def step(game: Game, to: tuple[int, int]) -> bool:
    """One base up or down with a panel arrow (``to``: PREVIOUS or NEXT).
    False at the end of the map (the panel still shows the same base)."""
    scout = scout_button(game) if game.screen is not None else None
    if scout is None:
        game.refresh()
        scout = scout_button(game)
    if scout is None:
        raise WarError("the base's panel closed while stepping through the bases")
    before = _title(game, scout)
    for tap in (True, False, True):
        if tap:
            game.tap(*place(game.size, scout, to))
        game.wait(STEP_WAIT, exact=True)
        after = _title(game, scout)
        if not panel_open(game):
            raise WarError("the base's panel closed while stepping through the bases")
        change = np.abs(after - before)
        if float(change.mean()) > 4.0 or int((change.max(axis=2) > 80).sum()) >= 12:  # (or just its number)
            return True
    return False


def stars(screen: np.ndarray, scout=None) -> int:
    """The stars taken from the base whose panel shows (its "Clan best
    attack"), 0 if nobody attacked it yet. ``scout``: the panel's Scout
    button (none: the panel as on the PC's screen)."""
    got = 0
    half = STAR_HALF if scout is None else max(2, round(STAR_HALF * _size(scout)))
    for x, y in STARS:
        if scout is not None:
            x, y = place((screen.shape[1], screen.shape[0]), scout, (x, y))
        patch = screen[y - half:y + half, x - half:x + half]
        value = float(patch.max(axis=2).mean())
        if UNEARNED <= value <= EARNED:  # neither kind of star: the war win bonus shows there instead
            return 0
        got += value > EARNED
    return got


def survey(game: Game) -> tuple[list[Base], int]:
    """Every enemy base with its stars, and the number of the base whose
    panel was open (the recommended target). Ends with the last base's
    panel open."""
    start = 1
    while step(game, PREVIOUS):
        start += 1
        if start > MOST_BASES:
            raise WarError("the bases never came to an end")
    bases = [Base(1, stars(game.screen, scout_button(game)))]
    while len(bases) < MOST_BASES and step(game, NEXT):
        bases.append(Base(len(bases) + 1, stars(game.screen, scout_button(game))))
    return bases, start


def attack_button(game: Game) -> Match | None:
    """The panel's orange Attack!, or None: greyed (no attacks left, or this
    account already attacked the base) or not there."""
    scout = scout_button(game)
    match = game.find(T.WAR_ATTACK, region=_placed(game.size, scout, PANEL)) if scout else None
    if match is None:
        return None
    patch = game.screen[match.y - 14:match.y + 14, match.x - 50:match.x + 50]
    blue, red = float(patch[..., 0].mean()), float(patch[..., 2].mean())
    return match if red >= ORANGE[0] and red - blue >= ORANGE[1] else None


def greyed_out(game: Game) -> bool:
    """Whether the panel's Attack! is seen, and grey (``attack_button`` finds none either where there's none)."""
    r = PANEL
    panel = game.screen[r.y:r.y + r.h, r.x:r.x + r.w]
    grey = cv2.cvtColor(panel, cv2.COLOR_BGR2GRAY)
    for _, picture in game.vision.library.get(T.WAR_ATTACK):
        h, w = picture.shape[:2]
        likeness = cv2.matchTemplate(grey, cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY), cv2.TM_CCOEFF_NORMED)
        _, best, _, (x, y) = cv2.minMaxLoc(likeness)
        if best >= GREYED:
            return float(cv2.cvtColor(panel[y:y + h, x:x + w], cv2.COLOR_BGR2HSV)[..., 1].mean()) <= GREY_SATURATION
    return False


def go_to(game: Game, at: int, number: int) -> None:
    """Step from base ``at`` to base ``number``."""
    for _ in range(abs(number - at)):
        if not step(game, NEXT if number > at else PREVIOUS):
            raise WarError(f"couldn't step to base {number}")


# -- the attacks -------------------------------------------------------------
def to_battle(game: Game) -> bool:
    """From the tap on a base's Attack! to the base on screen (the war
    army's window, then "Confirm Attack"): ``attack.into_battle``, shared
    with ranked battles. True once the battle's End Battle shows."""
    return attack.into_battle(game, BATTLE_WAIT, "War")


LATE = timedelta(hours=3)  # of the war left to play: any base an attack can add a star to will do


def attacks(game: Game, cfg: Config, dry_run: bool = False) -> int:
    """Every war attack there is to make, from the home village and back to
    it. Returns how many were made. ``dry_run``: everything but the tap on
    Attack! (to look at what would be attacked)."""
    try:
        done = _attacks(game, cfg, dry_run)
    except Stopped:
        raise  # (stopped, or you're playing yourself: going home would tap End Battle in a battle still on)
    except Exception:
        leave(game)
        raise
    leave(game)
    return done


def _late(game: Game) -> bool:
    """Whether the war is in its last hours, by the war button's clock on the
    home village (False if it can't be read). Those the farm sleeps through
    (``game.plays_for``, set by the bot) don't count."""
    game.refresh()
    button = war_button(game)
    left = None if button is None else time_left(game, button)
    game.war_left = left  # (for the bot, if this look fails)
    if left is None:
        return False
    plays_for = getattr(game, "plays_for", None)
    return (plays_for(left) if plays_for else left) <= LATE


def _attacks(game: Game, cfg: Config, dry_run: bool) -> int:
    war = cfg.war
    done, attacked = 0, set()
    first = None  # the recommended target at the start: the game moves it on after an attack
    game.war_next = game.war_left = None
    while done < MOST_ATTACKS:
        late = _late(game)
        opened = open_war(game)
        if not opened:
            log.info("War: %s", "the war screen didn't open again" if done and opened is not None
                     else "no more attacks to make" if done else "no attacks to make now (the war "
                     "button shows none)" if opened is None else "no war (no war button on the home village)")
            game.war_next = NONE_SHOWN if opened is None and not done else None
            break
        if not battle_day(game):
            log.info("War: it isn't battle day")
            game.war_next = NONE_SHOWN
            break
        if spectating(game):
            log.info("War: this account isn't in the war (War Spectator)")
            game.war_out = SPECTATOR
            break
        game.war_next = ATTACKS_LEFT
        show_enemy_map(game)
        opened = open_panel(game)
        if not opened:
            raise WarError("no enemy base's panel opened on the war map")
        if _all_grey(game):  # (before every base is walked through)
            game.war_out = ALL_GREY
            break
        bases, at = survey(game)
        first = first or (at if opened == "recommended" else None)
        target = war.target if first or war.target == "bottom" else "bottom"
        log.info("War: %d bases, stars so far: %s; %s", len(bases),
                 " ".join(f"{b.number}:{b.stars}" for b in bases),
                 f"the recommended target is {first}" if first else "no recommended target was on screen"
                 + ("" if war.target == "bottom" else ": taking the lowest base that qualifies instead"))
        fought = tried = False
        at = len(bases)  # the base whose panel shows
        changes = 0  # bases found with other stars than on the way up
        while not fought:
            pick = pick_target(bases, first or len(bases), target, war.max_stars, attacked)
            if pick is None and late:
                # An attack not made is worth nothing: better on a base with stars taken already, or a hard one.
                pick = pick_target(bases, first or len(bases), "last", attacked=attacked)
                if pick is not None:
                    _log_none_left(target, war.max_stars)
                    log.info("War: under %d hours left to play in it: taking one where stars can still be won",
                             LATE // timedelta(hours=1))
            if pick is None:
                _log_none_left(target, war.max_stars)
                return done
            go_to(game, at, pick.number)
            at = pick.number
            now = stars(game.screen)
            if now != pick.stars and changes < len(bases):  # (stars read differently every time: not for ever)
                changes += 1
                log.info("War: base %d has %d star%s now, not %d: picking again", pick.number, now,
                         "" if now == 1 else "s", pick.stars)
                bases[pick.number - 1] = Base(pick.number, now)
                continue
            button = attack_button(game)
            if button is None:
                if not tried:  # the first grey one this time: most likely no attacks are left at all
                    tried = True
                    grey = greyed_out(game)
                    if _no_attacks_left(game, bases, pick):
                        if grey and greyed_out(game):
                            game.war_out = ALL_GREY
                        return done
                log.info("War: base %d can't be attacked (already attacked by this account)", pick.number)
                attacked.add(pick.number)
                continue
            log.info("War attack %d: base %d (%d star%s so far), for stars", done + 1, pick.number,
                     pick.stars, "" if pick.stars == 1 else "s")
            if dry_run:
                return done
            game.tap_match(button)
            game.screen = None
            attacked.add(pick.number)
            commander.warm(cfg, commander.WAR)
            if not to_battle(game):
                raise WarError(f"Attack! on base {pick.number} led to no battle")
            with screens.battling(game):
                attack.attack_for_keeps(game, cfg, war_map=True)
            starlog.record(game, cfg, "war", note=f"base {pick.number}")
            done += 1
            fought = True
            # Home between attacks: the war button there says whether another is left.
            leave(game)
    if done >= MOST_ATTACKS:
        game.war_out = ATTACKS_USED
    return done


def _all_grey(game: Game) -> bool:
    """Whether Attack! is grey on the base whose panel shows and on the one beside it: no attacks to make (one alone
    may be the base this account attacked already). If not, the view is back on the first."""
    def grey() -> bool:  # (one with all its stars taken doesn't say)
        return greyed_out(game) and stars(game.screen) < 3

    if not grey():
        return False
    for there, back in ((NEXT, PREVIOUS), (PREVIOUS, NEXT)):
        if step(game, there):
            if grey():
                log.info("War: no attacks left in this war")
                return True
            if not step(game, back):
                raise WarError("couldn't step back to the base shown first")
            return False
    return False


def _log_none_left(target: str, max_stars: int) -> None:
    """Says why no base is left to attack."""
    if target == "gain":
        log.info("War: no base left where an attack is likely to add a star")
    else:
        log.info("War: no base left with %d star%s or fewer to attack", max_stars,
                 "" if max_stars == 1 else "s")


def _no_attacks_left(game: Game, bases: list, pick) -> bool:
    """After ``pick``'s Attack! showed grey: whether another base's is grey too (no attacks left
    in this war). If not, the view is back on ``pick``."""
    other = next((b for b in bases if b.number != pick.number and b.stars < 3), None)
    if other is not None:
        go_to(game, pick.number, other.number)
        if attack_button(game) is None:
            log.info("War: no attacks left in this war")
            return True
        go_to(game, other.number, pick.number)
    return False
