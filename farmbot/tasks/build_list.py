"""The Build button's list: Buildings & Heroes, Army Upgrades (the
laboratory), Hero Equipment and Hero Pets, one tab each along its bottom.
The builder base's has two tabs (Buildings & Heroes, and the Star
Laboratory's Army Upgrades), its own resource pictures and a plainer upgrade
window: see BUILDER.

Each row shows what an upgrade costs, a number with the resource's icon at
the right. The filter menu (the slider button left of the title) narrows a
tab to one resource and one type and sorts it by cost, so the rows left are
exactly the candidates for an upgrade. Tapping a row opens its upgrade window
(walls instead select a wall in the village: see village.py). A building not
built yet ("New" under its name) is instead put down on the map, at a free
spot the game picks, with a green tick (to build it there) and a red cross
over it; the list closes. A row that can't be upgraded yet opens "Upgrade
Locked" (the Town Hall, until the buildings it lists are built).
"""

from __future__ import annotations

from farmbot import hud

import logging
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Iterable

import cv2
import numpy as np

from farmbot.buildlistparts.windows import POPUP_CENTRE
from farmbot.buildlistparts.reading import _tab_strip, tab_scale
from farmbot.diag import FILE_ONLY
from farmbot.game import Game, T
from farmbot.geometry import Rect
from farmbot.text import pieces
from farmbot.vision import Match
# (What farmbot/buildlistparts holds, and what's imported here only for it, stays
# farmbot.tasks.build_list.<name>: tests, the bot and other tasks reach it there)
from farmbot.buildlistparts.counters import (_read_free, BUILDERS, BUILDERS_ALONE, free_builders, free_lab, GOBLINS,
                                             goblins, LAB, SEPARATOR_SCORE, TAB_COUNTER, tab_free)
from farmbot.buildlistparts.layout import (BUILDER, BuildList, COST_ICONS, COST_THRESHOLD, HOME, HUD_SHIFT,
                                           HUD_SHIFT_PX, ICON_COLUMN, leaving_town_hall, LIST_BOTTOM_FROM_BOTTOM,
                                           LIST_PAGE, LIST_PANEL_W, LIST_STEP, LIST_SWIPE_FROM_BOTTOM, LIST_SWIPE_TO_Y,
                                           LIST_SWIPE_X, LIST_TOP, PRICE_LEFT, PRICE_WIDTH, RESOURCE_FILTER, Row,
                                           ROW_TAP_ABOVE, ROW_TAP_FROM_RIGHT, SLOW_SWIPE_MS, TAB_FROM_BOTTOM, TABS,
                                           WALL_ROW_BAND)
from farmbot.buildlistparts.looks import (LOOK_ALIKE, LOOK_SHIFT, LOOK_SIZE, LOOK_X, LOOK_Y, passed_over, row_look,
                                          same_look, skip_key)
from farmbot.buildlistparts.reading import (_grey, _left_out, _lit, _median_hsv, busy, BUSY_SATURATION, BUSY_STRIP,
                                            BUSY_VALUE, END_BAND, END_BAND_X, END_BRIGHTEST, END_SATURATION,
                                            GREY_SATURATION, list_ends_here, LIST_STILL, list_still, LIT_SATURATION,
                                            LIT_VALUE, price_affordable, PRICE_PIXELS, priced, RED_PRICE, TAB_LIGHTER,
                                            tab_open, TAB_STRIP, TABS_ALIKE, WHITE_PRICE)
from farmbot.buildlistparts.windows import (_green, asks_for_gems, CONFIRM_PICTURE_H, CONFIRM_SIZES, GEM_ABOVE_BUTTON,
                                            GEM_BELOW_BUTTON, GEM_LIKENESS, GEM_SCALES, green_confirm, GREEN_HUE,
                                            GREEN_SATURATION, GREEN_VALUE, pay_button, PAY_GREEN, PAY_HEIGHT, PAY_ICON,
                                            PAY_ICON_PIXELS, pay_price, PAY_SIZE, PLACE_GAP, PLACE_GREEN, PLACE_ROW,
                                            PLACE_THRESHOLD, placing, POPUP_AREA, shows_gems)

log = logging.getLogger(__name__)

MAX_SORTED_SCROLLS = 30  # the whole list, top to bottom
# Sorted Cost Max, a page whose cheapest row costs this many times the
# budget is followed by one swiped past unread (two swipes in a row); a
# swipe too far, onto a page that starts with a row it covers, is undone
# a page at a time, so the dearest row it covers is never passed.
FAR_PRICE = 3

# The filter menu's buttons, in groups: one of each group can be on.
TYPE_BUTTONS = (T.FILTER_ARMY, T.FILTER_DEFENSE, T.FILTER_HERO, T.FILTER_RESOURCE, T.FILTER_NEW,
                T.FILTER_PERMANENT, T.FILTER_TROOPS, T.FILTER_SPELLS, T.FILTER_SIEGE)
SORT_BUTTONS = (T.SORT_COST_MAX, T.SORT_COST_MIN)
FREE_TAP_ABOVE = 1.0  # a "FREE" row (a new wall) is tapped this many "FREE" heights above the word
PLACE_TIMEOUT = 3

# What tapping a row did (upgrade_row): the first two started something.
UPGRADED, PLACED, LOCKED, FAILED = "upgraded", "placed", "locked", ""

# Timings, in seconds.
FILTER_MENU_WAIT = 1.0  # for the filter menu to open or close, when no sort picture shows it
TAB_WAIT = 1.2  # after tapping one of the list's tabs
LIST_SETTLE_WAIT = 0.8  # before the list is looked at for coming to rest
LIST_SETTLE_POLL = 0.3  # between looks while it comes to rest
PAGE_SWIPE_WAIT = 0.3  # between two page swipes when a page is skipped unread
WINDOW_CLOSE_WAIT = 0.8  # after closing a window with its X
CONFIRM_POLL = 0.5  # between looks for a building's window (or its tick and cross)
UPGRADE_WAIT = 1.5  # after confirming an upgrade
CROSS_WAIT = 1.0  # after taking a new building away again
TICK_WAIT = 1.5  # after building a new building where the game put it
ROW_TAP_WAIT = 1.0  # after tapping a FREE row


def started(outcome: str) -> bool:
    """Whether ``outcome`` means the upgrade or building got going."""
    return outcome in (UPGRADED, PLACED)


CONFIRM_TIMEOUT = 3
BB_CONFIRM_TIMEOUT = 5


# The filter menu is waited on by what shows, not for set times (it opens
# in ~0.25 s, a button lights in ~0.25-0.6 s, it closes in ~0.25-0.5 s and
# the list is still ~0.4-0.7 s later); these are only the most it's given.
MENU_OPENS = 3.0
BUTTON_LIGHTS = 1.5
MENU_CLOSES = 2.0
LIST_SETTLES = 1.5
POLL = 0.15
EMPTY_FOR = 3600.0  # s a filter found empty (its button grey) is taken as still empty


def _until(game: Game, done, timeout: float) -> bool:
    """Look (a fresh screenshot each time) until ``done()``, at most ``timeout`` s."""
    deadline = game.clock() + timeout
    while True:
        game.refresh()
        if done():
            return True
        if game.clock() >= deadline:
            return False
        game.wait(POLL, exact=True)


def _still(game: Game, area: Rect, timeout: float) -> None:
    """Until ``area`` stops moving (two looks alike), at most ``timeout`` s."""
    def part(screen):
        return screen[area.y:area.y + area.h, area.x:area.x + area.w].astype(np.int16)
    before = part(game._current())
    deadline = game.clock() + timeout
    while game.clock() < deadline:
        game.wait(POLL, exact=True)
        game.refresh()
        now = part(game.screen)
        if float(np.abs(now - before).mean()) < LIST_STILL:
            return
        before = now


def _settled(game: Game, timeout: float) -> None:
    """Until the list stops moving (two looks alike), at most ``timeout`` s."""
    before = game._current().copy()
    deadline = game.clock() + timeout
    while game.clock() < deadline:
        game.wait(POLL, exact=True)
        game.refresh()
        if list_still(before, game.screen):
            return
        before = game.screen.copy()


def forget_filters(game: Game) -> None:
    """Start a round of the list: what each tab's filter was set to isn't
    known (the game may have changed it since), nor which tab is open."""
    game.list_filters = {}
    game.list_tab = None


def _tab_key(game: Game, lst: BuildList):
    tab = getattr(game, "list_tab", None)
    return None if tab is None or tab[0] != lst.builder_base else tab


def set_filter(game: Game, resource: str | None = None, kind: str | None = None, sort: str | None = None,
               lst: BuildList = HOME) -> bool:
    """Set the open tab's filter, remembering (within a round, see
    ``forget_filters``) what each tab's is, so the same one isn't set twice,
    and (for an hour) a filter that's empty, so it isn't opened for again."""
    tab = _tab_key(game, lst)
    wanted = (resource, kind, sort)
    filters = getattr(game, "list_filters", None)
    empty = getattr(game, "empty_filters", None)
    if empty is None:
        empty = game.empty_filters = {}
    now = game.clock()
    for key in [k for k, until in empty.items() if until <= now]:
        del empty[key]
    if tab is not None and (tab, resource, kind) in empty:
        log.debug("Filter %s: empty a moment ago, not opened", wanted)
        return False
    if tab is not None and filters is not None and filters.get(tab) == wanted:
        return True  # already so
    ok, grey = _set_filter(game, resource, kind, sort, lst)
    # Each trip to the filter menu (a few seconds each), for a round's sequence in the log file.
    log.info("Build list filter: %s, %s, %s%s", resource or "any resource", kind or "any type", sort or "unsorted",
             "" if ok else " (grey)" if grey else " (not set)", extra=FILE_ONLY)
    if filters is not None and tab is not None:
        filters[tab] = wanted if ok else None  # (part set: not known)
    if grey and tab is not None:
        empty[(tab, resource, kind)] = now + EMPTY_FOR
    return ok


def _set_filter(game: Game, resource: str | None, kind: str | None, sort: str | None,
                lst: BuildList) -> tuple[bool, bool]:
    """Set the open tab's filter menu to exactly this: ``resource`` a
    T.FILTER_GOLD/ELIXIR/DARK, ``kind`` a type button (T.FILTER_HERO, ...),
    ``sort`` T.SORT_COST_MAX or T.SORT_COST_MIN; ``None`` turns that group
    off. Every other button is turned off. False if the tab has no filter,
    or a wanted button isn't on it or can't be picked (grey: nothing of
    that type to upgrade; also says whether one was grey)."""
    if not game.has(T.LIST_FILTER):
        return False, False
    game.refresh()
    button = game.find(T.LIST_FILTER)
    if button is None:
        return False, False
    # The menu opens below the button, left of the list (and below the
    # resource bar, whose icons look like the menu's).
    top = button.y + button.h
    menu = Rect(0, top, button.x + button.w, game.size[1] - top)
    sorts = [n for n in SORT_BUTTONS if game.has(n)]

    def shown() -> bool:
        return any(game.find(n, region=menu) for n in sorts)

    game.tap_match(button)
    if not sorts or not _until(game, shown, MENU_OPENS):
        game.wait(FILTER_MENU_WAIT)  # (no sort pictures to see it by: as long as it takes)
    else:
        _still(game, menu, MENU_OPENS)  # it slides open: its buttons found where they stop
    ok, grey = True, False
    for group, wanted in ((tuple(lst.resource_filter.values()), resource), (TYPE_BUTTONS, kind),
                          (SORT_BUTTONS, sort)):
        game.refresh()
        for name in group:
            m = game.has(name) and name != wanted and game.find(name, region=menu)
            if m and _lit(game.screen, m):
                game.tap_match(m)  # a second tap turns it off
                _until(game, lambda: not _lit(game.screen, m), BUTTON_LIGHTS)
        if wanted is None:
            continue
        m = game.has(wanted) and game.find(wanted, region=menu)
        if not m or _grey(game.screen, m):
            ok = False
            grey = grey or bool(m)
            continue
        if not _lit(game.screen, m):
            game.tap_match(m)
            lit = m
            _until(game, lambda: _lit(game.screen, lit), BUTTON_LIGHTS)
            m = game.find(wanted, region=menu)
            ok &= bool(m) and _lit(game.screen, m)
    game.tap_match(button)  # closes the menu
    if not sorts or not _until(game, lambda: not shown(), MENU_CLOSES):
        game.wait(FILTER_MENU_WAIT)
    _settled(game, LIST_SETTLES)  # the rows re-sort
    return ok, grey


def open_tab(game: Game, tab: str, lst: BuildList = HOME) -> None:
    """Open ``tab``, unless it's open already. A tap on a tab is sometimes
    missed, so it's tapped once more if the tab still isn't lit (or, when
    the tabs can't be told apart, if the list's title didn't change)."""
    game.list_tab = None  # (known again once it's open)
    game.refresh()
    if tab_open(game, tab, lst):
        game.list_tab = (lst.builder_base, tab)
        if mobile := getattr(game, "mobile", None):
            mobile.observe_tab(game, tab, lst)
        return
    w, h = game.size
    title = (slice(20, 50), slice(w - 377, w - 77))
    for _ in range(2):
        before = game._current()[title].astype(np.int16)
        right, scale = _tab_strip(game, lst)
        game.tap(right - round(scale * lst.tabs[tab]), h - lst.tab_from_bottom)
        game.wait(TAB_WAIT)
        game.refresh()
        lit = tab_open(game, tab, lst)
        if lit or (lit is None and float(np.abs(game.screen[title].astype(np.int16) - before).mean()) > 5):
            game.list_tab = (lst.builder_base, tab)
            if mobile := getattr(game, "mobile", None):
                mobile.observe_tab(game, tab, lst)
            return


def rows(game: Game, kinds: tuple[str, ...] = ("gold", "elixir", "dark"), lst: BuildList = HOME) -> list[Row]:
    """The priced rows on show, top to bottom (the rows ``lst`` leaves out
    and rows whose price can't be read are left out; so are upgrades under
    way, which show a timer and no price, and new walls, "FREE"). A price
    that can't be paid is drawn red, which isn't read: those rows are left
    out too (see ``priced``)."""
    return [r for _, r in priced(game, kinds, lst) if r is not None]


TOWN_HALL_SCROLLS = 3  # pages of a Cost Max list looked through for the Town Hall (it's among the dearest)


class ListClosed(Exception):
    """The list went away under a swipe (taken for a tap on a row, which
    opens that building): swiping on would drag the village about."""


def _swiping(fn):
    """``fn``, a look down the list, gives ``None`` if the list closes under it."""
    import functools

    @functools.wraps(fn)
    def run(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ListClosed:
            log.warning("Upgrades: the list closed under a swipe; not swiping on (the village would be dragged)")
            return None
    return run


@_swiping
def town_hall_row(game: Game, kinds: tuple[str, ...] = ("gold",),
                  lst: BuildList = HOME) -> tuple[Row | None, bool]:
    """In a tab sorted Cost Max, the Town Hall's priced row (its upgrade),
    looking down the first few pages, and whether its name was seen. A row
    seen with no price read is one it can't pay for yet (the game draws
    that price red, which the digits reader can't read); not seen at all:
    upgrading already, or the top level."""
    if not game.has(T.TOWN_HALL_ROW):
        return None, False
    w, h = game.size
    x, y = w - LIST_SWIPE_X, h - LIST_SWIPE_FROM_BOTTOM
    everything = replace(lst, left_out=tuple(n for n in lst.left_out if n != T.TOWN_HALL_ROW))
    game.refresh()
    seen = False
    for _ in range(TOWN_HALL_SCROLLS):
        names = [m.y for m in game.find_all(T.TOWN_HALL_ROW)]
        seen = seen or bool(names)
        found = [r for r in rows(game, kinds, everything)
                 if any(WALL_ROW_BAND[0] <= n - r.y <= WALL_ROW_BAND[1] for n in names)]
        if found:
            return found[0], True
        if names:
            return None, True  # there, but its price isn't readable: red
        if list_ends_here(game):
            return None, seen  # all of it on show: nothing to scroll to
        before = game.screen
        game.swipe(x, y, x, y - LIST_PAGE, duration_ms=SLOW_SWIPE_MS)
        settle_list(game)
        if list_still(before, game.screen):
            return None, seen
    return None, seen


def settle_list(game: Game, looks: int = 4) -> None:
    """After a swipe of the list: wait until it stops gliding (a slow
    swipe still coasts a little), the screen refreshed. Rows read while it
    moves are tapped where they no longer are (a wall, say, slid into the
    upgrade's place). Raises ListClosed if the list isn't there any more."""
    game.wait(LIST_SETTLE_WAIT)
    before = game.refresh().copy()
    for _ in range(looks):
        game.wait(LIST_SETTLE_POLL, exact=True)
        if list_still(before, game.refresh()):
            break
        before = game.screen.copy()
    if getattr(game, "vision", None) is not None and not list_shown(game):
        raise ListClosed()


@_swiping
def first_affordable(game: Game, budget: dict[str, int], lst: BuildList = HOME,
                     skip: set[tuple] | None = None, only: frozenset[str] | None = None,
                     pages: list[int] | None = None) -> Row | None:
    """In a tab sorted Cost Max, scroll down to the first row that
    ``budget`` (resource -> amount) covers: the dearest upgrade it can pay
    for, passing over the rows in ``skip`` (see ``passed_over``): ones
    already tried that wouldn't upgrade. With ``only``, just rows whose
    name is read as one of those buildings (see row_names.py; none if
    the names can't be read). ``None`` if the list ends without one.
    ``pages`` (a list) gets the swipes it took added to it."""
    w, h = game.size
    x, y = w - LIST_SWIPE_X, h - LIST_SWIPE_FROM_BOTTOM
    game.refresh()
    for _ in range(MAX_SORTED_SCROLLS):
        on_show = rows(game, tuple(budget), lst)
        found = [r for r in on_show if r.price <= budget[r.kind] and not passed_over(r, skip)]
        if found and only:
            from farmbot.tasks import row_names

            named = row_names.names(game, found, lst)
            if named is None:
                return None  # can't tell which is which: nothing's known to be picked
            found = [r for r in found if named[r] in only]
        if found:
            return found[0]
        if list_ends_here(game):
            return None  # all of it on show: nothing to scroll to
        before = game.screen
        (kind, amount), = budget.items() if len(budget) == 1 else ((None, 0),)
        far = bool(kind and on_show and min(r.price for r in on_show) >= FAR_PRICE * max(amount, 1))
        game.swipe(x, y, x, y - LIST_PAGE, duration_ms=SLOW_SWIPE_MS)
        if pages is not None:
            pages.append(2 if far else 1)
        if far:
            log.debug("Upgrades: the page costs %s+ (budget %s): swiping a page past unread",
                      f"{min(r.price for r in on_show):,}", f"{amount:,}")
            game.wait(PAGE_SWIPE_WAIT)
            game.swipe(x, y, x, y - LIST_PAGE, duration_ms=SLOW_SWIPE_MS)
        settle_list(game)  # (looked at for rows on the next turn)
        if list_still(before, game.screen):
            return None  # the list's end
        if far:
            _back_to_dearer(game, kind, amount, lst, x, y)
    return None


@_swiping
def dearest_affordable(game: Game, kind: str, amount: int, lst: BuildList = HOME,
                       skip: set[tuple] | None = None, pages: list[int] | None = None) -> Row | None:
    """In a tab sorted Cost Min: the dearest row ``amount`` of ``kind``
    covers, passing over the rows in ``skip``, read from the cheap end down
    to the first row it doesn't cover (dearer, or drawn red: more than
    there is). The row ``first_affordable`` finds sorted Cost Max, reached
    from the other end: fewer pages when little of the list can be paid
    for. Brought on screen; ``None`` if there's none. ``pages`` (a list)
    gets the swipes it took added to it."""
    w, h = game.size
    x, y = w - LIST_SWIPE_X, h - LIST_SWIPE_FROM_BOTTOM
    game.refresh()

    def too_dear(m, row) -> bool:
        if row is not None:
            return row.price > amount
        return price_affordable(game.screen, m) is False  # red; a white one not read is just passed

    # Left further down (after an upgrade there's less to spend): back up
    # while even the top row is too dear.
    for _ in range(MAX_SORTED_SCROLLS):
        on_show = priced(game, (kind,), lst)
        if not on_show or not too_dear(*on_show[0]):
            break
        before = game.screen
        game.swipe(x, y - LIST_PAGE, x, y, duration_ms=SLOW_SWIPE_MS)
        settle_list(game)
        if list_still(before, game.screen):
            return None  # the top: even the cheapest is too dear
    best = None
    for _ in range(MAX_SORTED_SCROLLS):
        boundary = False
        for m, row in priced(game, (kind,), lst):
            if too_dear(m, row):
                boundary = True
                break
            if row is not None and not passed_over(row, skip):
                best = row  # cheapest first: the last one before the boundary is the dearest
        if boundary or list_ends_here(game):
            break
        before = game.screen
        game.swipe(x, y, x, y - LIST_PAGE, duration_ms=SLOW_SWIPE_MS)
        if pages is not None:
            pages.append(1)
        settle_list(game)
        if list_still(before, game.screen):
            break
    if best is None:
        return _dearest_above(game, kind, lst, skip, x, y, too_dear)
    # It may be on the page before (the boundary at the top of this one).
    for back in range(2):
        for r in rows(game, (kind,), lst):
            if r.price == best.price and same_look(r.look, best.look):
                return _clear_of_top(game, r, kind, lst, x, y)
        if back:
            break
        game.swipe(x, y - LIST_PAGE, x, y, duration_ms=SLOW_SWIPE_MS)
        settle_list(game)
    return None


def _dearest_above(game: Game, kind: str, lst: BuildList, skip: set[tuple] | None, x: int, y: int,
                   too_dear) -> Row | None:
    """For :func:`dearest_affordable`: everything from here down to the boundary was passed over,
    but the list may have been left part way down (by the row tried before): the cheaper rows
    above, dearest (lowest) first, up to the top."""
    for _ in range(MAX_SORTED_SCROLLS):
        before = game.screen
        game.swipe(x, y - LIST_PAGE, x, y, duration_ms=SLOW_SWIPE_MS)
        settle_list(game)
        if list_still(before, game.screen):
            return None  # the top: nothing above
        for m, row in reversed(priced(game, (kind,), lst)):
            if row is not None and not too_dear(m, row) and not passed_over(row, skip):
                log.debug("Upgrades: the rows below passed over; the dearest above is %s", f"{row.price:,}")
                return _clear_of_top(game, row, kind, lst, x, y)
    return None


# A row's price this near the list's top: the row is half under the list's
# title, where a tap misses it (40,000 at y 82 did; at y 92, didn't).
ROW_CLEAR = 30


def _clear_of_top(game: Game, row: Row, kind: str, lst: BuildList, x: int, y: int) -> Row:
    """``row``, brought down from under the list's title if it's there:
    the list moved half a page down and the row found again (by its price;
    a half-hidden row's name doesn't look like its whole one, so the look
    only picks between rows of that price)."""
    if row.y >= LIST_TOP + ROW_CLEAR:
        return row
    game.swipe(x, y - LIST_PAGE // 2, x, y, duration_ms=SLOW_SWIPE_MS)
    settle_list(game)
    same = [r for r in rows(game, (kind,), lst) if r.price == row.price]
    if not same:
        return row
    log.debug("Upgrades: the row (%s) was under the list's title: brought down to y %d",
              f"{row.price:,}", same[0].y)
    return next((r for r in same if same_look(r.look, row.look)), same[0])


def _back_to_dearer(game: Game, kind: str, amount: int, lst: BuildList, x: int, y: int) -> None:
    """After a page swiped past unread: back up a page at a time while the
    first row on show is one ``amount`` covers (dearer ones it covers may
    have been passed)."""
    for _ in range(3):
        on_show = priced(game, (kind,), lst)
        if not on_show:
            return  # nothing to tell by: left as is
        m, row = on_show[0]
        if (row.price > amount) if row is not None else price_affordable(game.screen, m) is not True:
            return  # dearer on top (a red price can't be paid either): the rows it covers are below
        log.debug("Upgrades: swiped too far (a row %s covers on top); backing up a page", f"{amount:,}")
        before = game.screen
        game.swipe(x, y - LIST_PAGE, x, y, duration_ms=SLOW_SWIPE_MS)
        settle_list(game)
        if list_still(before, game.screen):
            return  # the top


@_swiping
def picked_rows(game: Game, budget: dict[str, int], lst: BuildList, picks: tuple[str, ...],
                skip: set[tuple] | None = None,
                which: str = "buildings") -> list[tuple[int, Row, str]] | None:
    """In a tab sorted Cost Max, look the list through, top to bottom, for
    the rows ``budget`` covers whose name is one of ``picks`` (see
    row_names.py): (place in ``picks``, row, name) for each, dearest first.
    It stops at the first of the top pick: nothing else would go before it.
    None if the names can't be read. The list is left scrolled down."""
    from farmbot.tasks import row_names

    rank = {name: i for i, name in enumerate(picks)}
    w, h = game.size
    x, y = w - LIST_SWIPE_X, h - LIST_SWIPE_FROM_BOTTOM
    out: list[tuple[int, Row, str]] = []
    had: set[tuple[str, int, str]] = set()  # (a row on two pages is the same row)
    game.refresh()
    for _ in range(MAX_SORTED_SCROLLS):
        found = [r for r in rows(game, tuple(budget), lst)
                 if r.price <= budget[r.kind] and not passed_over(r, skip)]
        if found:
            named = row_names.names(game, found, lst, which)
            if named is None:
                return None
            for r in found:
                name = named[r]
                if name in rank and (r.kind, r.price, name) not in had:
                    had.add((r.kind, r.price, name))
                    out.append((rank[name], r, name))
                    if rank[name] == 0:
                        return out
        if list_ends_here(game):
            break
        before = game.screen
        game.swipe(x, y, x, y - LIST_PAGE, duration_ms=SLOW_SWIPE_MS)
        settle_list(game)
        if list_still(before, game.screen):
            break
    return out


def find_row(game: Game, kind: str, price: int, name: str, lst: BuildList = HOME,
             which: str = "buildings") -> Row | None:
    """Bring back into view the row of ``name`` priced ``price`` in
    ``kind``, wherever the list is scrolled to: up to the top, then down.
    None if it isn't there (any more)."""
    from farmbot.tasks import row_names

    w, h = game.size
    x, y = w - LIST_SWIPE_X, h - LIST_SWIPE_FROM_BOTTOM
    game.refresh()
    for up in (True, False):
        for _ in range(MAX_SORTED_SCROLLS):
            here = [r for r in rows(game, (kind,), lst) if r.price == price]
            named = row_names.names(game, here, lst, which) if here else {}
            if named is None:
                return None
            for r in here:
                if named[r] == name:
                    return r
            if not up and list_ends_here(game):
                break
            before = game.screen
            if up:
                game.swipe(x, y - LIST_PAGE, x, y, duration_ms=SLOW_SWIPE_MS)
            else:
                game.swipe(x, y, x, y - LIST_PAGE, duration_ms=SLOW_SWIPE_MS)
            settle_list(game)
            if list_still(before, game.screen):
                break
    return None


def upgradable_names(game: Game, lst: BuildList = HOME, which: str = "buildings") -> set[str] | None:
    """Every name in the open tab's list, top to bottom, whatever it costs:
    what can still be upgraded (or built) there. Filtered by nothing; only
    a list read through to its end with every row's name read counts, else
    None (so one misread never makes a building look maxed)."""
    from farmbot.tasks import row_names

    if not set_filter(game, None, None, T.SORT_COST_MAX, lst):
        return None
    to_top(game)
    try:
        return _names_to_the_end(game, lst, which)
    finally:
        to_top(game)  # (as the upgrades after it expect: a list from its top)


@_swiping
def to_top(game: Game) -> None:
    """Scroll the open list up to its top, wherever it was."""
    w, h = game.size
    x, y = w - LIST_SWIPE_X, h - LIST_SWIPE_FROM_BOTTOM
    game.refresh()
    for _ in range(MAX_SORTED_SCROLLS):
        before = game.screen
        game.swipe(x, y - LIST_PAGE, x, y, duration_ms=SLOW_SWIPE_MS)
        settle_list(game)
        if list_still(before, game.screen):
            return


LIST_SCREENS = Path("screens/upgrade_list")  # lists with a row whose name couldn't be read, to learn it from


@_swiping
def _names_to_the_end(game: Game, lst: BuildList, which: str) -> set[str] | None:
    from farmbot.tasks import row_names

    w, h = game.size
    x, y = w - LIST_SWIPE_X, h - LIST_SWIPE_FROM_BOTTOM
    seen: set[str] = set()
    for _ in range(MAX_SORTED_SCROLLS):
        # Every name on the page (a row whose price isn't made out still has its name); and
        # every price with a name above it, else a name's been missed.
        lines = row_names.read(game, lst, which)
        if lines is None:
            return None
        found = rows(game, lst.resources, lst)
        named = row_names.match(found, lines)
        # (A row at the list's top edge may have its name cut off: read on the page before.)
        unread = [r for r in found if named[r] is None and r.y + WALL_ROW_BAND[0] >= LIST_TOP]
        if unread:  # a "New" building's name is green, which reads worse: again with it made white
            green = row_names.read(game, lst, which, green=True) or []
            named = row_names.match(unread, green)
            seen |= {n for n in named.values() if n}
            unread = [r for r in unread if named[r] is None]
        if unread:
            from farmbot.tasks.village import _keep_screen

            log.info("Upgrades: %d row(s) of the list without a name read (at height %s; the screen is kept in "
                     "%s): not sure what's left to upgrade", len(unread), ", ".join(str(r.y) for r in unread),
                     LIST_SCREENS)
            _keep_screen(LIST_SCREENS, game.screen)
            return None
        seen |= {n for _, n in lines if n}
        if list_ends_here(game):
            return seen
        before = game.screen
        game.swipe(x, y, x, y - LIST_PAGE, duration_ms=SLOW_SWIPE_MS)
        settle_list(game)
        if list_still(before, game.screen):
            return seen
    return None


def top_row_affordable(game: Game, kinds: tuple[str, ...], lst: BuildList = HOME) -> bool | None:
    """In a tab sorted Cost Min: whether its top priced row, the cheapest
    upgrade, can be paid for. The game draws a price it can't pay red
    (which the digits reader can't read) and one it can white. ``None``
    if there's no such row on show or its colour can't be told."""
    game.refresh()
    w, h = game.size
    column = Rect(w - hud.inset(game, False) - ICON_COLUMN, LIST_TOP, ICON_COLUMN, h - LIST_BOTTOM_FROM_BOTTOM - LIST_TOP)
    walls = _left_out(game, lst)
    icons = [m for kind in kinds if game.has(lst.cost_icons[kind])
             for m in game.find_all(lst.cost_icons[kind], threshold=COST_THRESHOLD, region=column)
             if not any(WALL_ROW_BAND[0] <= y - m.y <= WALL_ROW_BAND[1] for y in walls)]
    if not icons:
        return None
    return price_affordable(game.screen, min(icons, key=lambda i: i.y))




LIST_X_CORNER = 120  # px: the list's own X is this near the screen's right edge, a window's X isn't


def over_list(m, list_close_y: int, width: int) -> bool:
    """Whether the X ``m`` is a window's over the list, not the list's own:
    lower than it (a 920-high screen), or (a phone's shorter one, where an
    upgrade window's X is nearly as high) away from the right edge."""
    return m.y > list_close_y + 40 or m.x < width - LIST_X_CORNER


def close_windows(game: Game, list_close_y: int) -> None:
    """Close windows open over the list (an upgrade window left open, a
    popup offering to do it for gems) with their X, never their buttons.
    The list's own X, at ``list_close_y``, stays."""
    for _ in range(3):
        game.refresh()
        xs = [m for m in game.find_all(T.CLOSE) if over_list(m, list_close_y, game.size[0])]
        if not xs:
            return
        game.tap_match(max(xs, key=lambda m: m.score))
        game.wait(WINDOW_CLOSE_WAIT)


def _same_price(game: Game, confirm: Match, row: Row) -> bool:
    """A phone's resource Confirm repeats the price below the word.
    Require the same currency and amount as the affordable row."""
    x, y, h = confirm.x, confirm.y, confirm.h
    region = Rect(x - 5 * h, y + h // 2, 10 * h, 3 * h)
    icons = game.find_any_size(COST_ICONS[row.kind], (1.4, 1.55, 1.7, 1.85), 0.75, region=region, learn=False)
    if len(icons) != 1 or icons[0].x <= x:
        return False
    icon = icons[0]
    price = Rect(region.x, icon.y - h, icon.x - icon.w // 2 - region.x, 2 * h)
    return row.price > 0 and game.read_number(price, T.LOOT_FONT) == row.price


def upgrade_row(game: Game, row: Row, lst: BuildList = HOME) -> str:
    """Tap ``row`` and press its upgrade window's green Confirm (in the
    builder base: its price button), once; or, for a building not built
    yet, build it where the game puts it. UPGRADED or PLACED if that was
    pressed (the caller checks the resource went down; after PLACED the
    list has closed), LOCKED if the game says it can't be upgraded yet,
    FAILED otherwise. Nothing is left open over the list, or being put down."""
    touch = getattr(getattr(game, "device", None), "player_touch", None)
    phone_home = not lst.builder_base and hud.on_phone(game)
    mobile = getattr(game, "mobile", None)
    strict = phone_home or lst.builder_base and mobile is not None
    game.refresh()
    list_close = game.find(T.CLOSE)
    list_y = list_close.y if list_close else 0
    w, _ = game.size
    confirm = None
    locked = False
    for _ in range(2):  # a tap just after the filter menu closes can be missed: once more if nothing opened
        if touch is not None and touch != game.device.player_touch:
            log.info("Upgrades: player input before selecting a row; skipping it")
            return FAILED
        if strict and not any(r.price == row.price and abs(row.y - r.y) <= 3
                              and any(row.look) and any(r.look) and same_look(row.look, r.look)
                              for r in rows(game, (row.kind,), lst)):
            log.warning("Upgrades: the verified row moved or disappeared; skipping it")
            return FAILED
        game.tap(w - ROW_TAP_FROM_RIGHT, row.y - round(ROW_TAP_ABOVE * row.h))
        # The camera pans to the building before its window opens: across
        # the builder base's map (two bases) that can take a while.
        deadline = game.clock() + (BB_CONFIRM_TIMEOUT if lst.builder_base else CONFIRM_TIMEOUT)
        while confirm is None and game.clock() < deadline:
            game.wait(CONFIRM_POLL)
            game.refresh()
            pair = placing(game)
            if pair:
                if strict or not lst.allow_placement:
                    log.warning("Upgrades: unexpected new building; cancelling placement")
                    game.tap_match(pair[1])
                    game.wait(CROSS_WAIT)
                    return FAILED
                return PLACED if place(game) else FAILED
            if game.has(T.UPGRADE_LOCKED) and game.find(T.UPGRADE_LOCKED):
                locked = True
                break
            if lst.builder_base:
                confirm = pay_button(game, row.kind)
            else:
                m = green_confirm(game)
                confirm = (m.x, m.y) if m else None
        opened = any(over_list(m, list_y, w) for m in game.find_all(T.CLOSE))
        if opened and confirm is None and not locked and not lst.builder_base:
            # A window opened with no Confirm seen: it may be drawn at another size.
            m = green_confirm(game, any_size=True)
            confirm = (m.x, m.y) if m else None
        if locked or confirm is not None or opened:
            break  # a window opened (to pay, or saying why not)
    if confirm is not None and asks_for_gems(game, confirm[1]):
        # Some events make upgrades and research cost gems too: never paid.
        log.warning("Upgrades: that upgrade asks for gems; leaving it alone")
        confirm = None
    if confirm is not None and strict and not (
            _same_price(game, m, row) if phone_home else pay_price(game, row.kind) == row.price):
        log.warning("Upgrades: couldn't confirm the row's resource and price; leaving it alone")
        confirm = None
    if confirm is not None and phone_home and mobile:
        from farmbot.mobile import jobs

        mobile.window_time = jobs.window_duration(game.screen, m)
    if confirm is not None and touch is not None and touch != game.device.player_touch:
        log.warning("Upgrades: player input since selecting this row; leaving it alone")
        confirm = None
    if confirm is not None and strict and mobile:
        if not mobile.can_pay(game.list_tab[1], lst.builder_base):
            log.warning("Upgrades: payment no longer authorised; closing the window")
            confirm = None
    if confirm is not None:
        if strict:
            game.tap_once(*confirm)
        else:
            game.tap(*confirm)
        game.wait(UPGRADE_WAIT)
    elif locked:
        log.info("Upgrades: that upgrade is locked until other buildings are built; on to the next")
    else:
        log.info("Upgrades: no upgrade window for that row (busy?)")
        if lst.builder_base and game.screen is not None:
            hsv = cv2.cvtColor(game.screen, cv2.COLOR_BGR2HSV)
            count, _, stats, _ = cv2.connectedComponentsWithStats(cv2.inRange(hsv, *PAY_GREEN))
            wide = sorted((tuple(int(v) for v in s) for s in stats[1:] if s[2] >= PAY_SIZE[0] // 2),
                          key=lambda s: -s[4])[:2]
            log.debug("Upgrades: the row's %s, %s at y %d; green areas %s", row.kind, f"{row.price:,}", row.y, wide)
    # Pets keep their window open (with a gem "Finish Now" where Confirm
    # was); a busy laboratory offers its Goblin Researcher for gems.
    close_windows(game, list_y)
    return UPGRADED if confirm is not None else LOCKED if locked else FAILED


def place(game: Game) -> bool:
    """Build the building being put down where the game put it (its tick),
    if it may go there; otherwise take it away again (its cross). True if
    it was built (the tick and cross went)."""
    deadline = game.clock() + PLACE_TIMEOUT
    pair = placing(game)
    while pair is None and game.clock() < deadline:
        game.wait(CONFIRM_POLL)
        game.refresh()
        pair = placing(game)
    if pair is None:
        return False
    tick, cross = pair
    if not _green(game.screen, tick):
        log.info("Upgrades: no room for that new building; leaving it for now")
        game.tap_match(cross)
        game.wait(CROSS_WAIT)
        return False
    game.tap_match(tick)
    game.wait(TICK_WAIT)
    game.refresh()
    window = game.find_all(T.CLOSE)
    if not window and placing(game) is None:
        return True
    # A window over it (every builder busy, say: it offers to pay gems) is
    # closed with its X, and the building taken away.
    log.info("Upgrades: the new building wasn't built%s; taking it away again",
             " (the game asked for something first)" if window else "")
    for _ in range(2):
        if not window:
            break
        game.tap_match(max(window, key=lambda m: m.score))
        game.wait(WINDOW_CLOSE_WAIT)
        game.refresh()
        window = game.find_all(T.CLOSE)
    again = placing(game)
    if again:
        game.tap_match(again[1])
        game.wait(CROSS_WAIT)
    return False


def list_shown(game: Game) -> bool:
    """Whether the list is open: its own X, top right (a window's X sits lower)."""
    return any(m.y < LIST_TOP for m in game.find_all(T.CLOSE))


def free_rows(game: Game, lst: BuildList = HOME) -> list[Match]:
    """The rows on show that cost nothing ("FREE": new walls, and some new
    buildings), top to bottom."""
    if not game.has(T.FREE_ROW):
        return []
    w, h = game.size
    column = Rect(w - LIST_PANEL_W, LIST_TOP, LIST_PANEL_W, h - LIST_BOTTOM_FROM_BOTTOM - LIST_TOP)
    return sorted(game.find_all(T.FREE_ROW, region=column), key=lambda m: m.y)


def place_free(game: Game, m: Match) -> bool:
    """Tap the "FREE" row whose word is ``m`` and build it where the game
    puts it. True if it was built (the list has closed either way, if it
    was put down)."""
    w, _ = game.size
    game.tap(w - ROW_TAP_FROM_RIGHT, m.y - round(FREE_TAP_ABOVE * m.h))
    game.wait(ROW_TAP_WAIT)
    game.refresh()
    return place(game)
