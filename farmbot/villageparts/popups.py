"""Windows over the village: the chest room, a lost connection, ads, a battle left, any window closed."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from farmbot.game import Game, T
from farmbot.geometry import Rect
from farmbot.tasks.build_list import shows_gems
from farmbot.villageparts.timings import (AD_CLOSE_SETTLE, ANY_POLL, CLOSE_SETTLE, OBSTRUCTED_SETTLE,
                                          RATE_DIALOG_SETTLE, RELOAD_AFTER, RELOAD_WAIT, RETURN_HOME_SETTLE,
                                          RETURN_HOME_TIMEOUT, SURRENDER_OK_TIMEOUT)

if TYPE_CHECKING:
    from farmbot.vision import Match

log = logging.getLogger("farmbot.tasks.village")  # (its lines keep the name they had in village.py)

# Buttons that dismiss interruptions, in the order they are tried (the Daily
# Reward's Claim before Close: closed, the window comes back on every load).
POPUP_BUTTONS = (T.TRY_AGAIN, T.RELOAD, T.RETURN_HOME, T.BB_RETURN_HOME, T.BB_OKAY, T.CONTINUE, T.STAR_BONUS_CLAIM,
                 T.DAILY_REWARD_CLAIM, T.OKAY, T.CLOSE, T.SWITCH_CLOSE)  # (the last: the Switch ID list left open)
SKIP_AREA = (0.75, 0.70)  # the chest room's Skip is right of and below these shares of the screen
TAP_AREA = (0.3, 0.05, 0.4, 0.45)  # where "Tap!" over a chest may be: left, top, width, height (shares)


def chest_room(game: Game, refresh: bool = False) -> tuple[Match, bool] | None:
    """The chest room's window picture (the chest is under it), its Skip
    button or the "Tap!" over its chest, whichever shows: ``(match,
    is_window)``, or ``None``. Skip and "Tap!" are the same in every room,
    whatever the event's scenery."""
    if refresh:
        game.refresh()
    for name, area in chest_looks(game):
        if game.has(name):
            found = game.find(name) if area is None else game.find(name, region=area)
            if found is not None:
                return found, name == T.EVENT_CHEST
    return None


def chest_looks(game: Game) -> list[tuple[str, Rect | None]]:
    """The chest room's pictures and where each is looked for (the screen
    check looks for them all at once, in the same places)."""
    w, h = game.size
    return [(T.EVENT_CHEST, None),
            (T.CHEST_SKIP, Rect(int(w * SKIP_AREA[0]), int(h * SKIP_AREA[1]),
                                w - int(w * SKIP_AREA[0]), h - int(h * SKIP_AREA[1]))),
            (T.CHEST_TAP, Rect(int(w * TAP_AREA[0]), int(h * TAP_AREA[1]), int(w * TAP_AREA[2]), int(h * TAP_AREA[3])))]


DISCONNECTS = (T.RELOAD, T.TRY_AGAIN)  # the windows that cover a game that lost its connection
# "Connection lost: Another device is connecting to this Village." (the idle one says
# "disconnected due to inactivity"): told apart by its words, as both have Reload.
OTHER_DEVICE_WORDS = ("another device", "device is connecting", "other device")
DIALOG_AREA = (0.2, 0.3, 0.8, 0.7)  # share of the screen (left, top, right, bottom) the window's text is in
# Its "Reload" against the picture's "Reload Game": 0.62 (18 Dec, 3 screens), other screens
# 0.52 at most (60): worth reading its words above this.
OTHER_DEVICE_LIKE = 0.55


def other_device_reload(game: Game) -> tuple[int, int] | None:
    """Where to tap the Reload of the "Another device is connecting" window,
    if it shows (not the idle one's, nor any other screen's). Its button
    says just "Reload" and the picture "Reload Game": close enough for
    a loose find(), not for click(), so the window was taken for the
    village under it (18 Dec, live): the word is read and tapped instead."""
    from farmbot import wordbuttons

    if game.screen is None or not game.has(T.RELOAD) or not game.find(T.RELOAD, OTHER_DEVICE_LIKE):
        return None
    h, w = game.screen.shape[:2]
    left, top, right, bottom = DIALOG_AREA
    x0, y0 = int(w * left), int(h * top)
    try:
        lines = wordbuttons.read(game.screen[y0:int(h * bottom), x0:int(w * right)])
    except Exception as exc:  # noqa: BLE001 - (no OCR on this Windows: as before)
        log.debug("Couldn't read the disconnect window: %s", exc)
        return None
    text = " ".join(t for _, t in lines).lower()
    if not any(word in text for word in OTHER_DEVICE_WORDS):
        return None
    button = next((r for r, t in lines if r is not None and t.strip().lower().startswith("reload")), None)
    if button is None:  # (the button's word unread: under the text, where it always is)
        return w // 2, int(h * bottom) - h // 12
    return x0 + button.x + button.w // 2, y0 + button.y + button.h // 2


def another_device(game: Game) -> bool:
    """The disconnect window says another device is connecting to the
    village (not that the game was idle too long). False if its words
    can't be read."""
    return other_device_reload(game) is not None


def disconnected(game: Game) -> bool:
    """A "Reload Game" or "Try Again" window on the current screen: the game
    was idle too long, or lost its connection. Nothing under it takes taps
    (a chest room under it would be tapped for minutes)."""
    return any(game.has(name) and game.find(name) for name in DISCONNECTS)


def attack_despite_obstructed_layout(game: Game) -> bool:
    """"Defensive Layout obstructed" (now and then, after asking for a
    battle: obstacles block the defensive layout): press its Attack. True if
    it was showing."""
    if not game.has(T.LAYOUT_OBSTRUCTED) or not game.find(T.LAYOUT_OBSTRUCTED):
        return False
    log.info("Defensive layout obstructed; attacking anyway")
    if not game.click(T.OBSTRUCTED_ATTACK):
        log.warning("The obstructed-layout window's Attack button wasn't found")
        return False
    game.wait(OBSTRUCTED_SETTLE)
    return True


def _confirm_is_free(game: Game) -> bool:
    """A "Confirm" window (e.g. "The Event has ended") may be pressed only
    when it costs nothing: no gem anywhere in it. Gem spends never go
    through the bot."""
    button = game.find(T.CONFIRM)
    if button is None:
        return False
    if not game.has(T.GEM):
        return False  # can't check for gems, so don't risk it
    [(_, gem)] = game.vision.library.get(T.GEM)[:1]
    if shows_gems(game.screen, 120, button.y + button.h, gem):
        log.warning("A Confirm window shows gems; leaving it alone")
        return False
    return True


def close_rate_dialog(game: Game) -> bool:
    """Google Play's "Rate Clash of Clans" dialog covers the game, whose
    buttons don't answer while it's open: NEVER closes it for good."""
    if not (game.has(T.RATE_TITLE) and game.has(T.RATE_NEVER) and game.find(T.RATE_TITLE)):
        return False
    if not game.click(T.RATE_NEVER):
        return False
    log.info("Closed Google Play's \"Rate Clash of Clans\" dialog (Never)")
    game.wait(RATE_DIALOG_SETTLE)
    return True


AD_CLOSE_RIGHT = 0.74  # an ad's X: this many "Remove Ads" badge widths right of the badge's middle


def close_ad(game: Game) -> bool:
    """An ad in the game ("Remove Ads" at its top right): close it with the
    small X beside that badge. Its Okay and its picture both open the
    advertised game in the Play Store. True if one was closed."""
    if not game.has(T.REMOVE_ADS):
        return False
    badge = game.find(T.REMOVE_ADS)
    if badge is None:
        return False
    log.info("Closing an ad with its X (never its Okay, which opens the ad)")
    game.tap(badge.x + round(AD_CLOSE_RIGHT * badge.w), badge.y)
    game.wait(AD_CLOSE_SETTLE)
    return True


def wait_for_reload(game: Game) -> None:
    """After Reload or Try Again the game loads again for a few seconds:
    looked for until the village or a popup shows, so the next round of
    :func:`clear_popups` sees what the reload brings up ("Welcome Back
    Chief!") instead of stopping on the loading screen (2 Dec: a search
    then failed, "battle button not visible")."""
    deadline = game.clock() + RELOAD_WAIT
    while game.clock() < deadline:
        game.refresh()
        if game.find(T.BATTLE) or game.find(T.BB_BATTLE) or any(game.has(b) and game.find(b) for b in POPUP_BUTTONS):
            game.wait(RELOAD_AFTER, exact=True)
            return
        game.wait(ANY_POLL, exact=True)
    log.warning("The game didn't come back within %ds of Reload or Try Again", RELOAD_WAIT)


def _await_reload(game: Game) -> None:
    """After Reload or Try Again the game loads again for a few seconds:
    looked for until the village or a popup shows, so the next round of
    :func:`clear_popups` sees what the reload brings up ("Welcome Back
    Chief!") instead of stopping on the loading screen (2 Dec: a search
    then failed, "battle button not visible")."""
    deadline = game.clock() + RELOAD_WAIT
    while game.clock() < deadline:
        game.refresh()
        if game.find(T.BATTLE) or any(game.has(b) and game.find(b) for b in POPUP_BUTTONS):
            game.wait(RELOAD_AFTER, exact=True)
            return
        game.wait(ANY_POLL, exact=True)


def leave_battle(game: Game) -> bool:
    """If a scouting or battle screen is still showing (say, after an error
    mid-search), end it and go home rather than failing until a restart."""
    game.refresh()
    if not game.find(T.END_BATTLE):
        return False
    log.warning("Still on a battle screen; ending it")
    game.click(T.END_BATTLE)
    # Scouting goes straight home; a started battle asks first, then shows results.
    if game.has(T.SURRENDER_OK):
        game.click_when_visible(T.SURRENDER_OK, timeout=SURRENDER_OK_TIMEOUT)
    if game.has(T.RETURN_HOME):
        game.click_when_visible(T.RETURN_HOME, timeout=RETURN_HOME_TIMEOUT)
    game.wait(RETURN_HOME_SETTLE)
    return True


def close_all_windows(game: Game) -> None:
    """Close whatever is still open: the confirm window, then Buildings & Heroes."""
    for _ in range(2):
        game.refresh()
        if not game.click(T.CLOSE):
            break
        game.wait(CLOSE_SETTLE)


def deselect(game: Game) -> None:
    """Leave nothing selected, even a building being upgraded (no Upgrade
    button shows under it): see ``Game.deselect``."""
    game.deselect(always=True)
