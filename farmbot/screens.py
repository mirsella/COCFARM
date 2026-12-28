"""Which screen the game is showing, and getting back to a village from
whatever it is.

Each round starts by asking where the game is instead of assuming, so a
chest room, a reward picker, a results screen or the builder base at
startup are dealt with in one place.
"""

from __future__ import annotations

import enum
import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager

import cv2
import numpy as np

from farmbot import hud, wordbuttons
from farmbot.game import Game, T
from farmbot.geometry import Rect

log = logging.getLogger(__name__)


class Screen(enum.Enum):
    HOME = "home village"
    BUILDER = "builder base"
    BATTLE = "battle"  # scouting or fighting (home or builder)
    RESULTS = "battle results"
    CHEST = "event chest room"
    REWARD = "reward picker"
    POPUP = "popup"
    CAPITAL = "clan capital"  # the capital or its raid map (left open, or the game reopened there)
    WAR = "clan war"  # the war map (left open, or where a war battle's result leads)
    LOGIN = "login screen"  # no account logged in: the bot can't play
    MAINTENANCE = "maintenance break"  # Supercell's: nothing can be played until it's over
    UNKNOWN = "unknown screen"  # loading, an animation, or something new


VILLAGES = (Screen.HOME, Screen.BUILDER)

# Buttons that only show on a window over the village (tried in this order
# when clearing them). Continue sits under a chest's reward. The Daily
# Reward is claimed before Close: closed, it opens again on the next load.
POPUP_BUTTONS = (T.TRY_AGAIN, T.RELOAD, T.BB_OKAY, T.CONTINUE, T.STAR_BONUS_CLAIM, T.DAILY_REWARD_CLAIM, T.OKAY,
                 T.CLOSE, T.REMOVE_ADS, T.SWITCH_CLOSE)  # (the Switch ID list, left open by a round that failed)


# The Clan Capital's ways home: its Return Home, the raid map's airship Map,
# and Map under a raid's result.
CAPITAL_EXITS = (T.CAPITAL_RETURN_HOME, T.CAPITAL_LEAVE_RAID, T.CAPITAL_RESULT_MAP)

# What covers a village, looked for first: anything over the village wins.
COVERS = (T.MAINTENANCE, T.RATE_TITLE, T.RELOAD, T.TRY_AGAIN, T.PICK_REWARD, T.EVENT_CHEST, T.CHEST_SKIP,
          T.CHEST_TAP, T.RETURN_HOME, T.BB_RETURN_HOME, T.END_BATTLE, T.BB_BATTLE_STARTS, T.BB_BATTLE_ENDS)


# Where on the screen the screen check looks for a picture: (top, bottom) as shares of
# the screen's height, across its whole width. A miss is most of a screen check's time
# (each ruled out at a dozen sizes), and a band is that much less to look through.
# Each band is what every saved screenshot showed (1 Dec 2026: tests/fixtures, every
# phone size; the Windows bot's 360 saved screens) with room to spare. Pictures never
# seen on a saved screenshot (Remove Ads, Google Play's dialog) are looked for everywhere.
BANDS: dict[str, tuple[float, float]] = {
    T.MAINTENANCE: (0.0, 0.45),  # seen at 0.00-0.04
    T.PICK_REWARD: (0.0, 0.45),  # 0.16-0.20
    T.RETURN_HOME: (0.55, 1.0),  # 0.82-0.86
    T.END_BATTLE: (0.45, 1.0),  # 0.67-0.82
    T.STAR_BONUS_CLAIM: (0.45, 1.0),  # 0.74-0.77
    T.CLOSE: (0.0, 0.6),  # a window's X, top right of it: 0.02-0.33
    T.BATTLE: (0.45, 1.0),  # 0.65-0.97
    T.LOGIN: (0.55, 1.0),  # 0.91-0.95
    T.CAPITAL_RETURN_HOME: (0.55, 1.0),  # 0.92-0.97
    T.CAPITAL_LEAVE_RAID: (0.55, 1.0),  # 0.83-0.97
    T.WAR_RETURN_HOME: (0.55, 1.0),  # 0.92-0.97
    T.WAR_TO_ENEMY: (0.2, 0.75),  # 0.45-0.48
    T.WAR_TO_HOME: (0.2, 0.75),  # 0.45-0.48
    # A window's own buttons sit along its bottom, and windows are centred: below the
    # screen's middle (seen at 0.59-0.88; few screenshots, so the band is wide).
    T.OKAY: (0.4, 1.0),
    T.CONTINUE: (0.4, 1.0),  # (a chest's reward too: 0.74-0.81)
    T.TRY_AGAIN: (0.4, 1.0),
    T.RELOAD: (0.4, 1.0),
    T.BB_OKAY: (0.4, 1.0),
}


def _band(game: Game, name: str) -> Rect | None:
    """Where the screen check looks for ``name`` (None: everywhere). Everywhere
    too while the UI scale isn't known: the screen's height changes once it is."""
    band = BANDS.get(name)
    if band is None or not game.ui_scale:
        return None
    w, h = game.size
    top, bottom = int(h * band[0]), int(round(h * band[1]))
    return Rect(0, top, w, bottom - top)


def _looks(game: Game, names) -> list[tuple[str, Rect | None]]:
    return [(name, _band(game, name)) for name in names]


def _seen(game: Game, name: str) -> bool:
    return game.has(name) and game.find(name, region=_band(game, name)) is not None


# A screen check slower than this is counted, and said in the log at most once a minute
# (slow phones: how long the bot really waits between steps, for bug reports).
SLOW_CHECK = 3.0
SLOW_LOG_EVERY = 60.0
_slow = {"logged": 0.0, "count": 0, "total": 0.0, "worst": 0.0}


def _timed(took: float) -> None:
    if took < SLOW_CHECK:
        return
    _slow["count"] += 1
    _slow["total"] += took
    _slow["worst"] = max(_slow["worst"], took)
    now = time.monotonic()
    if now - _slow["logged"] >= SLOW_LOG_EVERY:
        log.info("Slow screen checks: %d over %.0f s since the last note, %.1f s on average, %.1f s at worst",
                 _slow["count"], SLOW_CHECK, _slow["total"] / _slow["count"], _slow["worst"])
        _slow.update(logged=now, count=0, total=0.0, worst=0.0)


def identify(game: Game, refresh: bool = True) -> Screen:
    """Name the screen on show. The order matters: the reward picker
    covers a battle, popups cover a village, and the home village's
    Battle button also matches the builder base's."""
    start = time.monotonic()
    screen = _identify(game, refresh)
    _timed(time.monotonic() - start)
    try:
        game.last_seen = screen  # (said in a failed round's log line)
        if screen in VILLAGES:
            game.village_seen = True  # (since the game was connected to: gui.restart_wait asks)
    except AttributeError:  # (a stand-in game that takes no new attributes)
        pass
    return screen


# The expected screen first: a screen that has hardly changed since the last one fully
# checked as a village is that village again, without ruling out every window (seconds
# on a slow phone). Compared on a 64 x 32 grey thumbnail: a window, a loading screen or a
# battle changes 27% of its cells or more on every saved screenshot; the same village
# resting changes well under SAME_VILLAGE. Always against that fully checked screen (a
# window sliding in a little at a time can't creep past), and a full check again after
# SAME_VILLAGE_HITS of these or SAME_VILLAGE_AGE seconds.
SAME_VILLAGE = 0.03  # share of the thumbnail's cells (0: never)
SAME_VILLAGE_CHANGE = 24  # grey levels a cell must change by to count
SAME_VILLAGE_HITS = 5
SAME_VILLAGE_AGE = 60.0
THUMB = (64, 32)


def _thumb(screen) -> np.ndarray:
    small = cv2.resize(screen, THUMB, interpolation=cv2.INTER_AREA)
    return (cv2.cvtColor(small, cv2.COLOR_BGR2GRAY) if small.ndim == 3 else small).astype(np.int16)


def changed_share(a: np.ndarray, b: np.ndarray) -> float:
    return float((np.abs(a - b) > SAME_VILLAGE_CHANGE).mean())


def _same_village(game: Game, screen, thumb: np.ndarray) -> Screen | None:
    ref = getattr(game, "_village_ref", None)
    if not ref or SAME_VILLAGE <= 0:
        return None
    if (ref["shape"] != screen.shape or ref["ui"] != game.ui_scale or ref["hits"] >= SAME_VILLAGE_HITS
            or time.monotonic() - ref["when"] > SAME_VILLAGE_AGE):
        return None
    if changed_share(thumb, ref["thumb"]) >= SAME_VILLAGE:
        return None
    ref["hits"] += 1
    return ref["screen"]


def _keep_village(game: Game, screen, thumb: np.ndarray | None, named: Screen) -> None:
    ref = None
    if thumb is not None and named in VILLAGES:
        ref = {"screen": named, "thumb": thumb, "shape": screen.shape, "ui": game.ui_scale, "hits": 0,
               "when": time.monotonic()}
    try:
        game._village_ref = ref
    except AttributeError:  # (a stand-in game that takes no new attributes)
        pass


def _identify(game: Game, refresh: bool) -> Screen:
    if refresh:
        game.refresh()
    screen = game.screen if game.screen is not None else game.refresh()
    thumb = _thumb(screen) if game.ui_scale and isinstance(screen, np.ndarray) else None
    if thumb is not None and (same := _same_village(game, screen, thumb)):
        return same
    named = _full_check(game)
    if game.ui_scale and thumb is None and isinstance(game.screen, np.ndarray):
        thumb = _thumb(game.screen)  # (the UI scale only just measured)
    _keep_village(game, game.screen, thumb, named)
    return named


def _full_check(game: Game) -> Screen:
    from farmbot.tasks import builder, village  # tasks import this module's callers

    measured = bool(game.ui_scale)
    # Every picture of a step looked for at once (the same answers, sooner), each where
    # its own look will be. (The builder battle's banners are looked for in their own strip.)
    game.prefetch(_looks(game, (T.MAINTENANCE, T.RATE_TITLE, T.PICK_REWARD, T.RETURN_HOME, T.BB_RETURN_HOME,
                                T.END_BATTLE)) + village.chest_looks(game))
    if _seen(game, T.MAINTENANCE):  # over everything
        return Screen.MAINTENANCE
    if _seen(game, T.RATE_TITLE):  # Google Play's, over the game
        return Screen.POPUP
    if any(_seen(game, name) for name in village.DISCONNECTS):  # over a chest room too: its Reload first
        return Screen.POPUP
    if village.another_device(game):  # (its "Reload" too short for the picture: read)
        return Screen.POPUP
    if _seen(game, T.PICK_REWARD):
        return Screen.REWARD
    if village.in_chest_room(game):  # (its window picture, or its Skip: the same in every room)
        return Screen.CHEST
    if _seen(game, T.RETURN_HOME) or _seen(game, T.BB_RETURN_HOME):
        return Screen.RESULTS
    if _seen(game, T.END_BATTLE) or builder.banner(game, T.BB_BATTLE_STARTS) or builder.banner(game, T.BB_BATTLE_ENDS):
        return Screen.BATTLE
    game.prefetch(_looks(game, (*POPUP_BUTTONS, T.BATTLE))
                  + [(T.BB_BATTLE, hud.from_left(game, game.region(builder.BATTLE_AREA)))])
    if any(_seen(game, name) for name in POPUP_BUTTONS):
        return Screen.POPUP
    if builder.in_builder_base(game, refresh=False):
        return Screen.BUILDER
    if _seen(game, T.BATTLE):
        if not measured and game.ui_scale:
            # The Battle button just gave the UI scale (the first look after a start): the
            # builder base's own button was looked for at the wrong size. Look again.
            return _full_check(game)
        return Screen.HOME
    # The rare screens, only looked for once no village showed (each look a slow phone's second).
    game.prefetch(_looks(game, (T.LOGIN, *CAPITAL_EXITS, T.WAR_RETURN_HOME, T.WAR_TO_ENEMY, T.WAR_TO_HOME)))
    if _seen(game, T.LOGIN):
        return Screen.LOGIN
    if _seen(game, T.WAR_RETURN_HOME) and (_seen(game, T.WAR_TO_ENEMY) or _seen(game, T.WAR_TO_HOME)):
        return Screen.WAR  # (before the capital: its Return Home looks the same)
    if any(_seen(game, name) for name in CAPITAL_EXITS):
        return Screen.CAPITAL
    return Screen.UNKNOWN


@contextmanager
def battling(game: Game) -> Iterator[None]:
    """While a battle is fought: a phone somebody touched meanwhile goes on with it if it still shows."""

    def shows(picture: np.ndarray) -> bool:
        kept = game.raw, game.screen, game._has
        game.raw, game._has = picture, {}
        game._rescale()
        try:
            # (Not its result: the troops still to go in would be tapped onto Return Home, then the village.)
            return _full_check(game) in (Screen.BATTLE, Screen.REWARD)
        finally:  # (the step that was waiting has its own picture back)
            game.raw, game.screen, game._has = kept

    device = getattr(game, "device", None)  # (a stand-in game may have none)
    if device is None:
        yield
        return
    device.battle_shows = shows
    try:
        yield
    finally:
        device.battle_shows = None


class StuckError(RuntimeError):
    """The game stayed on a screen the bot can't get past."""


class NotLoggedIn(RuntimeError):
    """The game is on its login screen: no account, so nothing to play.
    Restarting the game won't help, so the bot stops."""

    def __init__(self) -> None:
        super().__init__("Clash of Clans isn't logged in (it shows \"Log in with Supercell ID\")")


class MaintenanceBreak(RuntimeError):
    """The game is on its maintenance break: nothing can be played until
    Supercell ends it, so the bot stops."""

    def __init__(self) -> None:
        super().__init__("Clash of Clans is on a maintenance break")


MENU_STRIP = (0.127, 0.143)  # of the height: the battle menu's plain wood, between its tabs and its cards
MENU_WOOD = 40  # a pixel column this far (any channel) from the wood's colour isn't the menu any more
MENU_BESIDE = (0.035, 0.087)  # of the height: the spot tapped, this far right of the menu's edge and from the top (over the event's card)
MENU_CLOSE_TRIES = 2  # taps at most
MENU_CLOSE_WAIT = 2.0  # s for the menu to go after a tap


def _beside_menu(game: Game) -> tuple[int, int] | None:
    """A spot on the dimmed village right of the open battle menu, or None:
    no menu shows (no Find a Match), or its edge isn't found."""
    found = game.find(T.FIND_MATCH)
    if found is None or game.screen is None:
        return None
    h, w = game.screen.shape[:2]
    strip = np.median(game.screen[int(MENU_STRIP[0] * h):int(MENU_STRIP[1] * h)], axis=0)
    off = np.abs(strip[found.x:] - strip[found.x]).max(axis=1) > MENU_WOOD
    right, down = (int(share * h) for share in MENU_BESIDE)
    edge = found.x + int(np.argmax(off))
    if not off.any() or edge + 2 * right >= w:
        return None
    return edge + right, down


def close_battle_menu(game: Game) -> bool:
    """The battle menu closed by a tap beside it, on the dimmed village:
    it has no X, and Android's Back is never pressed (with the menu gone
    already, it asks to leave the game). Tapped only while the menu is
    seen open. True once it's gone."""
    for _ in range(MENU_CLOSE_TRIES):
        game.refresh()
        if game.find(T.FIND_MATCH) is None:
            return True
        spot = _beside_menu(game)
        if spot is None:
            log.info("The battle menu's edge isn't found: not tapping beside it")
            return False
        game.tap(*spot)
        game.screen = None
        waited = 0.0
        while waited < MENU_CLOSE_WAIT:
            game.wait(0.3)
            waited += 0.3
            game.refresh()
            if game.find(T.FIND_MATCH) is None:
                return True
    log.info("The battle menu still shows after %d taps beside it", MENU_CLOSE_TRIES)
    return False


SETTLE_STEPS = 10
UNKNOWN_WAIT = 3.0  # seconds: loading screens and animations pass by themselves
UNKNOWN_BEFORE_WORDS = 2  # unknown looks in a row before its words are read (see wordbuttons)


def settle(game: Game, steps: int | None = None) -> Screen:
    """Deal with whatever is on screen until a village shows: pick the
    reward, open the chest, leave the results or the battle, close popups,
    wait out loading. Returns the village; raises StuckError if it never
    gets there (the caller saves the screen and, after a few, restarts)."""
    from farmbot.tasks import village

    seen = []
    for _ in range(steps or SETTLE_STEPS):
        screen = identify(game)
        if screen in VILLAGES:
            if seen:
                log.info("Back in the %s (after: %s)", screen.value, ", ".join(s.value for s in seen))
            return screen
        if screen is Screen.LOGIN:
            raise NotLoggedIn()
        if screen is Screen.MAINTENANCE:
            raise MaintenanceBreak()
        seen.append(screen)
        if screen is Screen.REWARD:
            village.pick_reward(game)
        elif screen is Screen.CHEST:
            if not village.open_event_chests(game):
                game.wait(UNKNOWN_WAIT)
        elif screen is Screen.RESULTS:
            if not (game.click(T.RETURN_HOME) or game.click(T.BB_RETURN_HOME)):
                game.wait(1)
            game.wait(3)
        elif screen is Screen.BATTLE:
            if not village.leave_battle(game):
                game.wait(UNKNOWN_WAIT)  # a builder battle without End Battle: let it play out
        elif screen is Screen.POPUP:
            village.clear_popups(game, rounds=1)
        elif screen is Screen.CAPITAL:
            from farmbot.tasks import capital

            log.info("In the Clan Capital: going home")
            capital._go_home(game)
        elif screen is Screen.WAR:
            log.info("On the war map: going home")
            game.click(T.WAR_RETURN_HOME)
            game.wait(3)
        elif _seen(game, T.CLOSE_CHAT):
            # The clan chat, left open over the village (a step stopped part-way, or a person).
            log.info("Closing the clan chat")
            game.click(T.CLOSE_CHAT)
            game.screen = None
            game.wait(1)
        elif _seen(game, T.FIND_MATCH):
            # The battle menu, left open by a round that failed.
            log.info("Closing the battle menu")
            if not close_battle_menu(game):
                game.wait(UNKNOWN_WAIT)
        elif seen[-UNKNOWN_BEFORE_WORDS:] == [Screen.UNKNOWN] * UNKNOWN_BEFORE_WORDS and wordbuttons.tap_safe_word(game):
            # Still unknown after a wait (not a loading screen): something new from an update,
            # got past by its button's words ("Skip", "Continue", "Close", ...).
            game.wait(1.5)
        else:
            game.wait(UNKNOWN_WAIT)
    hint = ""
    if all(s is Screen.UNKNOWN for s in seen):  # nothing recognised at all: maybe not the game's English
        from farmbot import language

        hint = language.stuck_hint(game.device)
    raise StuckError(f"couldn't get back to a village (saw: {', '.join(s.value for s in seen[-4:])}){hint}")
