"""Clan Castle requests and troop donations.

These screens differ between game versions, so every step goes through a
template you crop from your own screenshots (see templates/README.md).
Missing templates switch the feature off with a log message instead of
guessing where to tap.
"""

from __future__ import annotations

import logging

import cv2
import numpy as np

from farmbot import hud
from farmbot.config import ClanConfig
from farmbot.game import Game, T
from farmbot.vision import Rect

log = logging.getLogger(__name__)

# Timings, in seconds (more beside what they're for, below).
CHAT_TIMEOUT = 4  # for the chat to open
CHAT_SLIDE = 0.8  # the chat panel slides in or out
TIMER_POLL = 0.6  # between looks at the request's new timer
ARMY_CARDS_SETTLE = 0.4  # the army window's cards settle
REMOVE_TIMEOUT = 3  # for Remove Troops' question
OKAY_TIMEOUT = 2  # for an Okay
REMOVED_WAIT = 0.8  # after removing troops
SEND_TIMEOUT = 4  # for the request's Send
WINDOW_CLOSE_TIMEOUT = 3  # for a window to close (and what's behind it to show)
SHORT_CLOSE_TIMEOUT = 2  # for the army window's battle menu to show
CLOSE_POLL = 0.3  # between looks while a window closes
DONATE_CLOSE_POLL = 0.15  # between looks while the donate window closes
DONATE_TIMEOUT = 3  # for the donate window to open
DONATE_POLL = 0.2  # between looks for it


def _missing(game: Game, names: tuple[str, ...]) -> list[str]:
    return [n for n in names if not game.has(n)]


def in_clan(game: Game, close: bool = True) -> bool | None:
    """Open the chat and look: the "Join A Clan" panel means not in a clan.
    ``None`` if the chat couldn't be opened. The chat is closed again unless
    ``close`` is False (the next clan step then uses it as it is)."""
    if _missing(game, (T.OPEN_CHAT, T.CLOSE_CHAT, T.NO_CLAN)):
        return None
    if not _open_chat(game):
        return None
    member = game.find(T.NO_CLAN) is None
    if close or not member:
        _close_chat(game)
    return member


# Where the Request button sits in the open chat, and its cooldown text
# ("10m") under the castle once a request is out (bot coordinates).
REQUEST_AREA = [380, 850, 120, 60]  # [x, y, w, h]
COOLDOWN_TEXT = [428, 880, 52, 26]
# On a phone the chat is drawn at the game's UI scale and in from a camera
# hole, so its Request button isn't at the PC's place: it's looked for in
# the chat's bottom-left corner (the button's middle: 612,729 in a
# 1675x773 frame with a 144-px inset), and its timer placed from where the
# button was last seen, by the button's height (on a PC: middle 450,879,
# 42 high; the timer 22 left of it, 1 down, 52x26).
PHONE_REQUEST_BAND = 0.16  # of the height, up from the bottom
PHONE_REQUEST_WIDTH = 0.36  # of the width, right of the inset
REQUEST_HIGH = 42
TIMER_FROM_BUTTON = (-22, 1, 52, 26)  # x, y, w, h from the button's middle, by REQUEST_HIGH
TIMER_FONT = "fonts/timer"  # the timer's digits, learned from the game (fonts/loot misreads 3 as 5)
WAIT_OUT = 75  # s: a cooldown this short is waited out in the chat, then the request sent
WAIT_LOOK = 5.0  # s between looks at the button while waiting it out


def _open_chat(game: Game) -> bool:
    game.refresh()
    if game.find(T.CLOSE_CHAT):
        return True  # already open
    if not game.click(T.OPEN_CHAT) or not game.wait_for(T.CLOSE_CHAT, timeout=CHAT_TIMEOUT):
        return False
    game.wait(CHAT_SLIDE)
    game.refresh()
    return True


def close_chat(game: Game) -> None:
    """Close the clan chat if it's open (after steps run with close=False)."""
    _close_chat(game)


def _close_chat(game: Game) -> None:
    game.refresh()
    if game.click(T.CLOSE_CHAT):
        game.wait(CHAT_SLIDE)


def read_timer(game: Game) -> tuple[int, str] | None:
    """The timer on the Request button: its number and unit ("10m" is
    (10, "m"), "45s" is (45, "s")); ``None`` if there's none or it can't
    be read. The unit is told by its shape: lower case, so shorter than the
    digits; an "m" is wider than tall, an "s" isn't."""
    from farmbot import text

    try:
        font = game.vision.font(TIMER_FONT)
    except (FileNotFoundError, ValueError):
        font = game.vision.font(T.LOOT_FONT)
    area = _timer_area(game)
    if not area.w:
        return None
    found = text.pieces(game._current(), area)
    if not found:
        return None
    masks = [mask for _, mask in found]
    if len(masks) < 2:
        return None
    *numbers, letter = masks  # the unit ends it
    h, w = letter.shape[:2]
    if h >= max(m.shape[0] for m in numbers):
        return None  # no unit after the number: not the timer
    digits = ""
    for mask in numbers:
        char, score = font.classify(mask)
        if score < 0.45 or not char.isdigit():
            return None
        digits += char
    if not int(digits):
        return None
    return int(digits), "m" if w > h else "s"


def request_cooldown(game: Game) -> float | None:
    """Seconds until the Request button is free again at most, read from
    the timer on it ("10m": 9 to 10 minutes; "45s"); ``None`` if it can't
    be read."""
    timer = read_timer(game)
    if timer is None:
        return None
    value, unit = timer
    return float(value) * 60 if unit == "m" else float(value)


def soonest(wait: float) -> float:
    """The least a cooldown read as ``wait`` s can be: the game rounds
    minutes up ("10m" right after a request, "1m" with a few seconds left)."""
    return max(wait - 60, 0.0) if wait >= 60 and wait % 60 == 0 else wait


def request_troops(game: Game, cfg: ClanConfig, close: bool = True) -> tuple[bool, float | None]:
    """Clan chat → Request (next to Challenge) → Send. Returns whether a
    request went out, and how many seconds until the next one can (from the
    button's cooldown timer; ``None`` if unknown). A Request button with a
    gem price is on cooldown and is never pressed. (With the Clan Castle
    emptied first, the request goes from the army window instead:
    ``request_from_army``.) A request that couldn't be tried (the chat or
    the request window didn't open) gives 0 s: due again the next round."""
    missing = _missing(game, (T.OPEN_CHAT, T.CLOSE_CHAT, T.REQUEST, T.REQUEST_SEND))
    if missing:
        log.warning("Cannot request troops; missing pictures: %s", ", ".join(missing))
        return False, None
    if not _open_chat(game):
        log.info("Couldn't open the clan chat")
        return False, 0.0
    if game.has(T.NO_CLAN) and game.find(T.NO_CLAN):
        log.info("Not in a clan: can't request troops")
        _close_chat(game)
        return False, None
    sent = _send_request(game)
    wait = None if sent else request_cooldown(game)
    if not sent and wait is not None and wait <= WAIT_OUT:
        # About to be free: wait for it here rather than a whole round more.
        log.info("The request is free in %d s at most: waiting for it", wait)
        deadline = game.clock() + wait + WAIT_LOOK
        while not sent and game.clock() < deadline:
            game.wait(WAIT_LOOK, exact=True)
            game.refresh()
            sent = _send_request(game)
        wait = None if sent else request_cooldown(game)
    if sent:
        # The new timer, once it reads the same twice (as it shows, the
        # "request sent" banner can make the first look wrong).
        last = None
        for _ in range(6):
            game.wait(TIMER_POLL, exact=True)
            game.refresh()
            wait = request_cooldown(game)
            if wait is not None and wait == last:
                break
            last = wait
        log.info("The next request in %s", f"{wait / 60:.0f} min at most" if wait else "an unknown time")
    elif _request_free(game):
        log.info("The request didn't go out, though its button is free: trying again next round")
        wait = 0.0
    else:
        log.info("Request is on cooldown%s", f" for {wait / 60:.0f} more min" if wait else "")
    if close:
        _close_chat(game)
    return sent, wait


def _request_area(game: Game) -> Rect:
    """Where the free Request button is looked for: REQUEST_AREA on a PC,
    the chat's bottom-left corner on a phone."""
    if not hud.on_phone(game):
        return game.region(REQUEST_AREA)
    w, h = game.size
    band = round(h * PHONE_REQUEST_BAND)
    return Rect(0, h - band, hud.inset(game) + round(w * PHONE_REQUEST_WIDTH), band)


def _find_request(game: Game):
    """The free Request button, remembered where it was (its timer shows
    there once it's on cooldown)."""
    match = game.find(T.REQUEST, region=_request_area(game))
    if match is not None:
        game.__dict__["_request_at"] = match
    return match


def _timer_area(game: Game) -> Rect:
    """The Request button's cooldown timer: COOLDOWN_TEXT on a PC; on a
    phone, from where the button was last seen (an empty area until then)."""
    if not hud.on_phone(game):
        return game.region(COOLDOWN_TEXT)
    seen = game.__dict__.get("_request_at")
    if seen is None:
        return Rect(0, 0, 0, 0)
    k = seen.h / REQUEST_HIGH
    x, y, w, h = TIMER_FROM_BUTTON
    return Rect(round(seen.x + x * k), round(seen.y + y * k), round(w * k), round(h * k))


def _request_free(game: Game) -> bool:
    game.refresh()
    return _find_request(game) is not None


# Emptying the Clan Castle: Battle → Edit Army → the bin on the castle's row
# → "Remove troops?" Okay. The bin is taken only on the castle's own row
# (another row's bin would remove the army or its spells). The same window
# has a request button of its own, by Add: emptying and requesting are one
# trip there, with no clan chat.
CASTLE_EMPTY_PICTURES = (T.BATTLE, T.EDIT_ARMY, T.CASTLE_ROW, T.CASTLE_TRASH, T.REMOVE_TROOPS, T.OKAY, T.CLOSE)
ROW_SLACK = 15  # px: the bin's middle this close to the castle row's, vertically
ARMY_WAIT = 5.0  # s for the army window to open
MENU_WAIT = 4.0  # s for the battle menu's Edit Army to show


def _open_army(game: Game) -> Rect | None:
    """Battle → Edit Army, from the village: the band of the army window's
    Clan Castle row once it shows (``None`` if it doesn't, everything closed
    again)."""
    from farmbot import screens

    # Edit Army shows as the menu opens, before its cards have slid in: tapped at once.
    game.refresh()
    if not (game.find(T.EDIT_ARMY) or game.click(T.BATTLE)) or not game.click_when_visible(T.EDIT_ARMY, MENU_WAIT):
        log.info("Clan Castle: the battle menu's Edit Army didn't show")
        screens.settle(game)
        return None
    row = game.wait_for(T.CASTLE_ROW, timeout=ARMY_WAIT)
    if row is None:
        log.info("Clan Castle: the army window didn't open")
        _close_army(game)
        return None
    game.wait(ARMY_CARDS_SETTLE)
    game.refresh()
    row = game.find(T.CASTLE_ROW) or row
    return Rect(row.x, row.y - ROW_SLACK - row.h, game.size[0] - row.x, 2 * (ROW_SLACK + row.h))


def _bins(game: Game, band: Rect) -> list:
    middle = band.y + band.h // 2
    return [m for m in game.find_all(T.CASTLE_TRASH, region=band) if abs(m.y - middle) <= ROW_SLACK]


REQUEST_OPEN = "open"  # _remove: a request of ours is open, so the game won't empty the castle
CHAT_PANEL = [0, 60, 500, 780]  # [x, y, w, h]: the chat's messages


def _remove(game: Game, band: Rect) -> bool | str | None:
    """In the open army window: the castle row's bin, then "Remove troops?"
    Okay. True once removed, False if it held nothing, :data:`REQUEST_OPEN`
    while a request of ours is open (the row shows what it asks for, faded,
    and the bin is greyed: the game won't empty it then), ``None`` if it
    couldn't be done."""
    bins = _bins(game, band)
    if not bins:
        if game.has(T.CASTLE_EMPTY) and game.find(T.CASTLE_EMPTY) is None:
            log.info("Clan Castle: a request of ours is open (the game won't empty the castle then)")
            return REQUEST_OPEN
        log.info("Clan Castle: already empty")
        return False
    game.tap_match(max(bins, key=lambda m: m.x))
    if game.wait_for(T.REMOVE_TROOPS, timeout=REMOVE_TIMEOUT) is None:
        log.info("Clan Castle: the bin didn't ask to remove the troops")
        return None
    if not game.click_when_visible(T.OKAY, timeout=OKAY_TIMEOUT):
        log.info("Clan Castle: no Okay under \"Remove troops?\"")
        return None
    game.wait(REMOVED_WAIT)
    game.refresh()
    gone = game.find(T.REMOVE_TROOPS) is None and not _bins(game, band)
    log.info("Emptied the Clan Castle" if gone else "Clan Castle: its troops still show after Okay")
    return gone or None


def empty_castle(game: Game) -> bool | None:
    """Remove what the Clan Castle holds (troops, spells, siege machine),
    from the army window, and close it again. True once removed, False if
    it held nothing (its bin isn't there), ``None`` if it couldn't be done."""
    missing = _missing(game, CASTLE_EMPTY_PICTURES)
    if missing:
        log.warning("Cannot empty the Clan Castle; missing pictures: %s", ", ".join(missing))
        return None
    band = _open_army(game)
    if band is None:
        return None
    try:
        removed = _remove(game, band)
        return None if removed == REQUEST_OPEN else removed
    finally:
        _close_army(game)


def request_from_army(game: Game, cfg: ClanConfig) -> bool | None:
    """Request from the army window (Battle, Edit Army), the Clan Castle
    emptied first with ``cfg.empty_castle``: one trip, no clan chat. Only
    while its request button is free (on cooldown it shows a gem price
    and isn't the button's picture): nothing is removed then, the troops
    would be lost with no request after. True once a request went out,
    False while it's on cooldown (its timer isn't read: too small there),
    ``None`` if it couldn't be done."""
    missing = _missing(game, (*CASTLE_EMPTY_PICTURES, T.CASTLE_REQUEST, T.REQUEST_SEND))
    if missing:
        log.warning("Cannot request troops from the army window; missing pictures: %s", ", ".join(missing))
        return None
    _close_chat(game)  # (left open by the clan check)
    band = _open_army(game)
    if band is None:
        return None
    try:
        if game.find(T.CASTLE_REQUEST) is None:
            log.info("Request is on cooldown (the army window's request button isn't free)")
            return False
        if cfg.empty_castle:
            if _remove(game, band) == REQUEST_OPEN:
                band = _drop_open_request(game)
                if band is None:
                    return None
            game.refresh()
        if not game.click(T.CASTLE_REQUEST):
            log.info("The army window's request button went")
            return None
        if not game.click_when_visible(T.REQUEST_SEND, timeout=SEND_TIMEOUT):
            log.info("The request window didn't show its Send button")
            return None
        log.info("Requested Clan Castle troops (from the army window)")
        game.wait_for(T.CASTLE_ROW, timeout=WINDOW_CLOSE_TIMEOUT, interval=CLOSE_POLL)  # (the request window closing)
        return True
    finally:
        _close_army(game)


def _drop_open_request(game: Game) -> Rect | None:
    """Our request still open (the castle can't be emptied then): out of
    the army window, its bubble's bin in the chat (a new request replaces
    it anyway: the request button is free), and back to empty the castle.
    The army window's castle row band, or ``None`` if it didn't open again."""
    _close_army(game)
    if game.has(T.REQUEST_TRASH) and _open_chat(game):
        if game.click(T.REQUEST_TRASH, region=game.region(CHAT_PANEL)):
            log.info("Deleted our open request, so the Clan Castle can be emptied")
        else:
            log.info("Clan Castle: our open request's bubble isn't in sight in the chat: it's left as it is")
        _close_chat(game)
    band = _open_army(game)
    if band is not None and game.find(T.CASTLE_REQUEST) is not None:
        _remove(game, band)
    return band


def _close_army(game: Game) -> None:
    """The army window's X, then the battle menu under it (a tap beside it,
    ``screens.close_battle_menu``; never Android's Back): each as soon as it
    shows, not after a set wait. Anything else left open goes to
    ``screens.settle``."""
    from farmbot import screens

    game.refresh()
    if game.find(T.REMOVE_TROOPS) is None and game.find(T.CASTLE_ROW) is not None and game.click(T.CLOSE):
        game.wait_for(T.FIND_MATCH, timeout=SHORT_CLOSE_TIMEOUT, interval=CLOSE_POLL)
    if game.find(T.FIND_MATCH) is not None and screens.close_battle_menu(game):
        if game.wait_for(T.BATTLE, timeout=WINDOW_CLOSE_TIMEOUT, interval=CLOSE_POLL) is not None:
            return
    screens.settle(game)


def _send_request(game: Game) -> bool:
    """Request (when free: on cooldown it shows a gem price and isn't the
    button's picture) → Send."""
    match = _find_request(game)
    if match is None:
        return False
    game.tap_match(match)
    game.screen = None
    if game.click_when_visible(T.REQUEST_SEND, timeout=SEND_TIMEOUT):
        log.info("Requested Clan Castle troops")
        return True
    log.info("The request window didn't show its Send button")
    game.refresh()
    game.click(T.CLOSE)
    return False


# Requests further up the chat: dragged down a page at a time (slowing to a
# stop, so nothing's flung past), then flicked back to the newest message.
CHAT_MESSAGES = [20, 70, 470, 760]  # [x, y, w, h]: the messages alone, without the chat's edge
CHAT_PAGES = 3  # pages looked up at most, each visit
CHAT_DRAG = (250, 260, 700)  # x, then y from and to: overlaps the page before by about two requests
CHAT_DRAG_MS = 900
CHAT_FLICK_MS = 200
CHAT_REST = 0.25  # s before the first look at a chat let go of...
CHAT_POLL = 0.1  # ...then looks this far apart until it's at rest
CHAT_LOOKS = 8  # looks at most
CHAT_MOVED = 0.02  # share of the chat's pixels changed (by SAME_GREY) by a drag that moved it (4 px already change 0.08)
CHAT_BLANK = 2.0  # spread of the chat's pixels while it hasn't loaded (0.04; with messages over 30)
CHAT_LOAD_LOOKS = 10  # looks, CHAT_LOAD_POLL s apart, for its messages to show
CHAT_LOAD_POLL = 0.3
CHAT_CLOSE_SPOT = (250, 150)  # a tap here, on the chat, closes the donate window
MAX_OPENS = 12  # donate windows opened in one visit at most
# A request's bubble, from its Donate button: who asks, what for, and its
# room ("35/45"...). It tells requests apart wherever the chat has moved
# them (a request filling up, or a new message, moves the others).
BUBBLE = (-370, -150, 330, 166)  # x, y, w, h from the button's centre
BUBBLE_TOP = -130  # from the button's centre up to the units it names
SAME_BUBBLE = 0.0005  # share of a bubble's pixels changed (by SAME_GREY) below which it's the same request (another name alone changes more)
SAME_GREY = 40
SAME_PLACE = 12  # px: a Donate button this close to where it was is the same one (a message moves it further)


def bubble(screen: np.ndarray, point: tuple[int, int]) -> np.ndarray:
    """The chat bubble beside the button at ``point``, in grey."""
    x, y, w, h = BUBBLE
    x0, y0 = max(0, point[0] + x), max(0, point[1] + y)
    return cv2.cvtColor(screen[y0:point[1] + y + h, x0:point[0] + x + w], cv2.COLOR_BGR2GRAY)


def same_bubble(a: np.ndarray, b: np.ndarray) -> bool:
    """Whether two bubbles are the same request (next to no pixel changed)."""
    if a.shape != b.shape or not a.size:
        return False
    return float((np.abs(a.astype(np.int16) - b.astype(np.int16)) >= SAME_GREY).mean()) < SAME_BUBBLE


def _close_window(game: Game) -> None:
    """Close the donate window (a tap on the chat), looking until it's gone."""
    game.tap(*CHAT_CLOSE_SPOT)
    for _ in range(8):
        game.wait(DONATE_CLOSE_POLL, exact=True)
        game.refresh()
        if game.find(T.DONATE_WINDOW) is None:
            return


def _messages(game: Game, screen: np.ndarray) -> np.ndarray:
    """The chat's messages on ``screen``."""
    r = game.region(CHAT_MESSAGES)
    return screen[r.y:r.y + r.h, r.x:r.x + r.w]


def _wait_loaded(game: Game) -> None:
    """The chat can open blank and fill a moment later: wait for a message."""
    for _ in range(CHAT_LOAD_LOOKS):
        if float(_messages(game, game._current()).std()) >= CHAT_BLANK:
            return
        game.wait(CHAT_LOAD_POLL, exact=True)
        game.refresh()


def _changed(a: np.ndarray, b: np.ndarray) -> bool:
    return float((np.abs(a.astype(np.int16) - b.astype(np.int16)).max(axis=2) >= SAME_GREY).mean()) >= CHAT_MOVED


def _scroll_chat(game: Game, up: bool) -> bool:
    """Move the open chat a page up (older messages), or flick it towards
    its newest. False if it didn't move: it was at that end."""
    from farmbot.tasks.donate import slow_drag

    before = _messages(game, game._current()).copy()
    x, y1, y2 = CHAT_DRAG
    if not up:
        game.swipe(x, y2, x, y1, CHAT_FLICK_MS)
    elif not slow_drag(game, x, y1, x, y2, CHAT_DRAG_MS):
        game.swipe(x, y1, x, y2, CHAT_DRAG_MS)
    game.wait(CHAT_REST, exact=True)
    last = _messages(game, game.refresh())
    for _ in range(CHAT_LOOKS):
        game.wait(CHAT_POLL, exact=True)
        now = _messages(game, game.refresh())
        still, last = not _changed(last, now), now
        if still:
            break
    return _changed(before, last)


def _chat_to_newest(game: Game) -> None:
    for _ in range(CHAT_PAGES + 1):
        if not _scroll_chat(game, up=False):
            return


def _chat_shown(game: Game) -> bool:
    """The chat is open, or opened again: a tap meant for a donate window
    that closed just then (others filled its request) lands on the village
    and can shut it, with requests still waiting."""
    game.refresh()
    if game.find(T.CLOSE_CHAT):
        return True
    if game.find(T.DONATE_WINDOW):
        _close_window(game)  # (it was hidden by a message of the game's, and taken for closed)
        if game.find(T.CLOSE_CHAT):
            return True
    log.info("The clan chat closed while donating: opening it again")
    game.deselect()  # (a building that tap selected)
    if not _open_chat(game):
        return False
    _wait_loaded(game)
    return True


def donate(game: Game, cfg: ClanConfig, close: bool = True, further: bool = True) -> int:
    """Fill every open request in clan chat: the ones on show, then those up
    to CHAT_PAGES further up, then the ones that came in meanwhile. The main
    units first, then the biggest that fit (see farmbot/tasks/donate.py).
    ``further``: off, only the ones on show. Returns units given."""
    from farmbot.tasks.donate import donate_open_window

    missing = _missing(game, (T.OPEN_CHAT, T.CLOSE_CHAT, T.DONATE, T.DONATE_WINDOW))
    if missing:
        log.warning("Cannot donate; missing pictures: %s", ", ".join(missing))
        return 0
    lists = {"same": [cfg.donate_army], "level": []}.get(cfg.donate_by, [cfg.donate_main, cfg.donate_siege,
                                                                       cfg.donate_spells])
    presets = cfg.donate_by != "same" and any(cfg.donate_presets.values())
    if not any(lists) and not cfg.donate_fill and not presets:
        return 0
    if not _open_chat(game):
        return 0
    _wait_loaded(game)
    donated = done = pages = opened = 0
    top = back = False  # at the oldest message; at the newest again, after looking further up
    handled: list[np.ndarray] = []  # the bubbles of requests done with, as they look now
    while opened < MAX_OPENS:
        if not _chat_shown(game):
            break
        chat = game.screen  # the requests' bubbles, before a window covers them
        requests = [m for m in sorted(game.find_all(T.DONATE), key=lambda m: m.y)
                    if not any(same_bubble(bubble(chat, m.point), b) for b in handled)]
        more = further and not (top or back or pages >= CHAT_PAGES)
        if more:
            # One cut by the chat's top edge waits for the next page: the
            # units it names are read off its bubble.
            requests = [m for m in requests if m.y + BUBBLE_TOP >= CHAT_MESSAGES[1]]
        if not requests:
            if back:
                break
            if more:
                top = not _scroll_chat(game, up=True)
                pages += not top
                continue
            if not pages:
                break  # (all of the chat is on show)
            _chat_to_newest(game)
            back = True
            continue
        opened += 1
        request = requests[0]
        handled.append(bubble(chat, request.point))
        game.tap_match(request)
        game.screen = None
        if not game.wait_for(T.DONATE_WINDOW, timeout=DONATE_TIMEOUT, interval=DONATE_POLL):
            continue
        given = donate_open_window(game, cfg, chat, request.point)
        donated += given
        done += given > 0
        if game.find(T.DONATE_WINDOW):
            _close_window(game)
        # As it looks now (fuller), if it's still where it was (the chat
        # didn't move): not opened again unless it changes. (One that moved
        # is opened again, gives nothing more, and is known by then.)
        after = game.refresh()
        still = [m for m in game.find_all(T.DONATE) if abs(m.y - request.y) <= SAME_PLACE]
        if still:
            handled.append(bubble(after, still[0].point))
    if pages and not back and _chat_shown(game):
        _chat_to_newest(game)
    if close:
        _close_chat(game)
    if donated:
        log.info("Donated %d unit(s) to %d request(s)", donated, done)
    return donated
