"""Home-village chores: popups, resource collection, training."""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Callable

import cv2
import numpy as np

from farmbot.villageparts.collecting import in_hud
from farmbot.villageparts.collecting import HUD_AREAS
from farmbot.villageparts.popups import wait_for_reload
from farmbot.game import looked_late
from farmbot import bubbles, hud, imagefile, redact
from farmbot.config import WallsConfig
from farmbot.game import Game, Stopped, T, view_scale, view_shift
from farmbot.geometry import Rect
from farmbot.tasks.build_list import (LIST_BOTTOM_FROM_BOTTOM, LIST_PAGE, LIST_STEP, LIST_SWIPE_FROM_BOTTOM,
                                      LIST_SWIPE_X, LIST_TOP, MAX_SORTED_SCROLLS, SLOW_SWIPE_MS,
                                      asks_for_gems, free_builders, green_confirm, list_still, open_tab, set_filter,
                                      shows_gems)
from farmbot.tasks.search import Loot
from farmbot.text import TextStyle
# (What farmbot/villageparts holds, and what's imported here only for it, stays farmbot.tasks.village.<name>:
# tests, the bot and other tasks reach it there)
from farmbot.villageparts.collecting import (_castle_spots, _white_letters, CART_BELOW_LABEL, castle_labels,
                                             cart_threshold, CASTLE_LOOKS, CASTLE_TAPS, collect_loot_cart,
                                             collect_resources,
                                             COLLECTOR_PICTURES, COLLECTOR_THRESHOLD, LABEL_LIKENESS, LABEL_TAPS,
                                             MAX_SPOTS, near_side_buttons, SIDE_BUTTONS)
from farmbot.villageparts.obstacles import (_hazy, _in_village, _lowest, _obstacle_bright_title, _obstacle_payment,
                                            _obstacle_price, _obstacle_title_line, _obstacle_view_offset, _ocr_title_ok,
                                            _passes, _same_title_bounds, _title_alone, GEM_BOX_HAZE_CONFIDENCE,
                                            GEM_BOX_MAP_CONFIDENCE, HUD_MARGIN, MAP_KINDS, MUSHROOM_PRICE_STYLE,
                                            OBSTACLE_ACTION, OBSTACLE_CONFIDENCE, OBSTACLE_CURRENCY,
                                            OBSTACLE_HAZE_CONFIDENCE, OBSTACLE_HUD, OBSTACLE_MAP,
                                            OBSTACLE_MAP_CONFIDENCE, obstacle_pictures, OBSTACLE_PRICES,
                                            OBSTACLE_REMOVE, OBSTACLE_TITLE, OBSTACLE_VIEW, OBSTACLE_VILLAGE,
                                            obstacles_on_map, SAME_SPOT, TITLE_SURE, TITLE_WORD_GAP)
from farmbot.villageparts.popups import (_await_reload, _confirm_is_free, AD_CLOSE_RIGHT, another_device,
                                         attack_despite_obstructed_layout, chest_looks, chest_room, close_ad, close_all_windows,
                                         close_rate_dialog, deselect, DIALOG_AREA, disconnected, DISCONNECTS,
                                         leave_battle, OTHER_DEVICE_LIKE, other_device_reload, OTHER_DEVICE_WORDS,
                                         POPUP_BUTTONS, SKIP_AREA, TAP_AREA)
from farmbot.villageparts.rewards import (_frame_light, _reward_gone, recommended_card, REWARD_CARDS, reward_cards,
                                          reward_choice, REWARD_FRAME_LIGHT, REWARD_FRAME_RUN, REWARD_FRAME_SHARE,
                                          reward_frames, REWARD_FRAMES_SEARCH, REWARD_FRAMES_TOP, REWARD_RIGHTMOST,
                                          REWARD_THUMB, REWARD_THUMB_SHARE)
from farmbot.villageparts.timings import (AD_CLOSE_SETTLE, ADD_WALL_SETTLE, ADD_WALL_TAP_GAP, ADD_WALL_TIMEOUT,
                                          ANY_POLL, CART_COLLECT_TIMEOUT, CART_SETTLE, CASTLE_LOOK_GAP,
                                          CHEST_CONTINUE_WAIT, CHEST_POLL, CHEST_SKIP_CONTINUE, CHEST_SKIP_SETTLE,
                                          CLOSE_SETTLE, COLLECT_SETTLE, CONFIRM_POLL, COUNTERS_SETTLE, GRAVESTONE_FADE,
                                          OBSTRUCTED_SETTLE, POPUP_SETTLE, RATE_DIALOG_SETTLE, RELOAD_AFTER,
                                          RELOAD_WAIT, RETURN_HOME_SETTLE, RETURN_HOME_TIMEOUT, REWARD_LOOK,
                                          REWARD_PICK_SETTLE, REWARD_POLL, REWARD_TAPS, STAR_CHEST_POLL,
                                          SURRENDER_OK_TIMEOUT, TREASURY_CONFIRM_TIMEOUT, TREASURY_OPEN,
                                          TREASURY_SETTLE, TREASURY_TIMEOUT, UPGRADE_MORE_TIMEOUT, WALL_BUTTON_TIMEOUT,
                                          WALL_BUTTONS_FADE, WALL_LIST_OPEN, WALL_LIST_SETTLE, WALL_VIEW_POLL,
                                          WALL_WINDOW_SETTLE)
from farmbot.villageparts.walls import (_icon_offset, _price_rect, _reading_order, _red_digits, _wait_for_any,
                                        _walls_in_view, cost_kind, ELIXIR_HUE, find_wall_entry, first_wall, GOLD_HUE,
                                        MAX_STEPS, MAX_WALLS, payable, PRICE_H, price_is_red, PRICE_RECHECK, PRICE_W,
                                        PRICE_X, PRICE_Y, RED_PRICE_SHARE, ROW_BELOW, ROW_PITCH, select_more,
                                        select_wall, UPGRADE_TEXT_HEIGHT, wall_budget, WALL_ICON_OFFSET, wall_price,
                                        walls_done)

if TYPE_CHECKING:
    from farmbot.vision import Match, TemplateLibrary

log = logging.getLogger(__name__)

# The chest sits this far below the chest room's window picture (the top
# half of the window: a chest's glow covers the rest), in the picture's own heights. It opens after about four taps; tapping on once the
# reward shows skips past its Continue button, so taps stop as soon as it appears.
CHEST_BELOW_WINDOW = 3.0
CHEST_MAX_TAPS = 6
CHEST_MAX_REWARDS = 8
CHEST_BURST = 3  # quick taps first: nothing opens with fewer (a card pack takes 3, a chest 4)
CHEST_BURST_GAP = 0.1  # s between them
CHEST_TAP_GAP = 0.45  # s between taps on a chest (it shakes for about this long)
CHEST_AFTER = 3.0  # s after a Continue for the next reward, chest or the village


CHEST_MIDDLE = (0.5, 0.49)  # where a chest sits in a room without the window, in the screen's width and height


class OtherDevice(RuntimeError):
    """Someone opened this account on another device (bot.other_device:
    left to them, not taken back)."""

    def __init__(self) -> None:
        super().__init__("another device is playing this account")


def in_chest_room(game: Game, refresh: bool = False) -> bool:
    """Whether a chest room shows (:func:`chest_room`)."""
    return chest_room(game, refresh) is not None


def open_event_chests(game: Game, limit: int = 3) -> int:
    """During events a chest can follow the battle result (or show when the
    game opens): tap it until the reward shows, then press Continue. If no
    reward shows, Skip. Returns how many were opened."""
    if not game.has(T.CONTINUE) or not any(game.has(n) for n in (T.EVENT_CHEST, T.CHEST_SKIP, T.CHEST_TAP)):
        return 0
    if disconnected(game):  # (its Reload Game first: see clear_popups)
        return 0
    opened = 0
    for _ in range(limit):
        found = None
        deadline = game.clock() + 4
        while found is None:
            found = chest_room(game, refresh=True)
            if found is None:
                # The village back: a chest comes before it, never after it.
                if game.clock() >= deadline or game.find(T.BATTLE):
                    break
                game.wait(CHEST_POLL)
        if found is None:
            break
        room, is_window = found
        log.info("Opening an event chest")
        if is_window:
            x, y = room.x, round(room.y + CHEST_BELOW_WINDOW * room.h)
        else:
            x, y = round(game.size[0] * CHEST_MIDDLE[0]), round(game.size[1] * CHEST_MIDDLE[1])
        # (A computer's taps come so fast that the chest would still be shaking.)
        burst = CHEST_BURST if hud.on_phone(game) else 1
        for tap in range(1, CHEST_MAX_TAPS + 1):
            game.tap(x, y, jitter=5)
            if tap < burst:
                game.wait(CHEST_BURST_GAP, exact=True)
                continue
            game.wait(CHEST_TAP_GAP, exact=True)  # (a look between taps: one more once it's open skips its reward)
            game.refresh()
            if game.find(T.CONTINUE):
                break
        if not game.find(T.CONTINUE) and not game.wait_for(T.CONTINUE, timeout=CHEST_CONTINUE_WAIT):
            skip = chest_room(game, refresh=True)
            if skip is not None and skip[0].name.startswith(T.CHEST_SKIP):
                log.info("The chest didn't open with taps: pressing Skip")
                game.tap(skip[0].x, skip[0].y)
                game.wait(CHEST_SKIP_SETTLE)
        if not game.click_when_visible(T.CONTINUE, timeout=CHEST_SKIP_CONTINUE):
            log.info("No Continue button after the chest")
        opened += 1
        # A chest can hold several rewards, each with its own Continue; done
        # once the village shows; another chest is opened next.
        if not _after_chest(game):
            break
    return opened


def _after_chest(game: Game) -> bool:
    """After a chest's Continue: press each further reward's Continue until
    the village shows. True if another chest is waiting to be opened."""
    for _ in range(CHEST_MAX_REWARDS):
        deadline = game.clock() + CHEST_AFTER
        while True:
            game.wait(REWARD_POLL, exact=True)
            game.refresh()
            if game.find(T.BATTLE):
                return False
            if game.click(T.CONTINUE):
                break
            if chest_room(game) is not None:
                return True
            if game.clock() >= deadline:
                return False
    return False


REWARD_AFTERGLOW = 2.5  # s after a popup closed its banner may flicker back: not a new one
REWARD_SLOT_NEAR = 100  # px from a slot's centre a card is that slot's
REWARD_SETTLE_LOOKS = 2  # more looks while the cards still slide in (fewer found than before)
REWARD_SETTLE_GAP = 0.6  # s between them


REWARD_SCREENS = Path("screens/rewards")  # the last few reward screens, to check the pick
WALL_SCREENS = Path("screens/walls")  # the last few walls that showed no Upgrade button
SCREENS_KEPT = 10


def _keep_screen(folder: Path, screen: np.ndarray | None) -> None:
    """Keep ``screen`` in ``folder`` (the last SCREENS_KEPT of them), for a look later."""
    if screen is None:
        return
    try:
        folder.mkdir(parents=True, exist_ok=True)
        old = sorted(folder.glob("*.png"))
        for path in old[:max(0, len(old) - SCREENS_KEPT + 1)]:
            path.unlink()
        imagefile.write(str(folder / f"{datetime.now():%Y%m%d-%H%M%S}.png"), screen)
    except OSError:
        log.debug("Couldn't keep a screen in %s", folder, exc_info=True)


def _keep_reward_screen(screen: np.ndarray) -> None:
    _keep_screen(REWARD_SCREENS, screen)


def _settled_cards(game: Game, banner: Rect) -> tuple[list[tuple[int, int]], Rect | None]:
    """The popup's cards once they've all slid in: looked at again while a look
    finds more than the one before (one or two found mid-slide). The banner None:
    the popup was gone on a look again (it had closed: nothing to tap)."""
    cards = reward_cards(game.screen, banner.x, banner.y)
    for _ in range(REWARD_SETTLE_LOOKS):
        if len(cards) >= 3:
            break
        game.wait(REWARD_SETTLE_GAP)
        game.refresh()
        again = game.find(T.PICK_REWARD)
        if again is None:
            return [], None
        more = reward_cards(game.screen, again.x, again.y)
        if len(more) <= len(cards):
            break
        cards, banner = more, again
    return cards, banner


def pick_reward(game: Game) -> bool:
    """On a "Pick a Reward!" screen, take the card set for this popup (left,
    middle or right). True if it did; ``game.reward_picked`` is then set, for
    the battle to place a troop it brought."""
    if not game.has(T.PICK_REWARD):
        return False
    closed = getattr(game, "reward_closed_at", None)
    if closed is not None and game.clock() - closed < REWARD_AFTERGLOW:
        return False  # (the last one's banner flickering back as it closes: no new popup, 12 Dec, live)
    banner = game.find(T.PICK_REWARD)
    if banner is None:
        return False
    cards, banner = _settled_cards(game, banner)
    if banner is None:
        # Gone on the look again: a closing popup's banner seen a last time. The fallback tap (the right
        # card's place) would land on the base and drop troops there (live, 12 Dec: 5 s after one closed).
        log.info("Reward popup: gone on a second look; nothing tapped")
        return False
    if 0 < len(cards) < 3:
        log.info("Reward popup: %d card(s) can be taken (the others greyed out: \"Full!\")", len(cards))
    choice = reward_choice(game)
    if choice == "recommended":
        marked = recommended_card(game.screen, cards, banner.y) if cards else None
        if marked is None:
            log.info("Reward popup: no card shows the game's thumbs-up; the right one")
        choice, index = ("recommended", marked) if marked is not None else ("right", -1)
    elif cards:
        # Its own slot (left, middle or right of the banner), not its place among the cards found: a card
        # greyed out "Full!" isn't found, and "middle" of the two left must still be the middle one.
        aim = banner.x + {"left": -1, "middle": 0, "right": 1}[choice] * REWARD_RIGHTMOST[0]
        index = min(range(len(cards)), key=lambda i: (abs(cards[i][0] - aim), -cards[i][0]))
        if abs(cards[index][0] - aim) > REWARD_SLOT_NEAR:
            log.info("Reward popup: the %s card is greyed out (\"Full!\"); the nearest other one instead", choice)
    else:
        index = -1
    if cards:
        x, y = cards[index]
    else:  # (the frames not found: the right one, where it always is)
        choice, (x, y) = "right", (banner.x + REWARD_RIGHTMOST[0], banner.y + REWARD_RIGHTMOST[1])
    number = getattr(game, "rewards_seen", 0) + 1
    log.info("Reward popup %d: picking the %s card (of %s) at x=%d", number, choice, len(cards) or "?", x)
    _keep_reward_screen(game.screen)
    for _ in range(REWARD_TAPS):
        game.tap(x, y, jitter=10)
        if _reward_gone(game):
            # Counted only once it's gone: a tap the game missed leaves this popup's
            # choice for the next look, not the next popup's.
            game.rewards_seen, game.reward_picked = number, True
            game.reward_closed_at = game.clock()
            return True
        log.info("Reward popup %d: still showing after the tap; tapping the %s card again", number, choice)
    return True


def clear_popups(game: Game, rounds: int = 5) -> int:
    """Press any known dismiss/reconnect button until none is visible."""
    pressed = 0
    for _ in range(rounds):
        game.refresh()
        if close_ad(game):  # before Okay, which is on ads too
            pressed += 1
            continue
        if pick_reward(game):
            pressed += 1
            continue
        if close_rate_dialog(game):
            pressed += 1
            continue
        if in_chest_room(game) and not disconnected(game):
            pressed += open_event_chests(game)
            continue
        from farmbot.tasks.search import refresh_for_new_content

        if refresh_for_new_content(game):
            pressed += 1
            continue
        reload_at = other_device_reload(game)
        if reload_at is not None and getattr(game, "leave_to_other_device", False):
            raise OtherDevice()  # (its Reload would log them out: the bot decides when)
        if reload_at is not None:
            game.tap(*reload_at)
            game.screen = None
            hit = T.RELOAD
        else:
            hit = next((b for b in POPUP_BUTTONS if game.has(b) and game.click(b)), None)
        if hit is None and game.has(T.CONFIRM) and _confirm_is_free(game):
            hit = T.CONFIRM if game.click(T.CONFIRM) else None
        if hit is None:
            break
        log.info("Dismissed popup via %s", hit)
        pressed += 1
        game.wait(POPUP_SETTLE)
        if hit == T.STAR_BONUS_CLAIM:
            _await_star_chest(game)
        if hit in (T.RELOAD, T.TRY_AGAIN):
            wait_for_reload(game)
    return pressed


STAR_CHEST_WAIT = 9.0  # s after the Star Bonus's Claim for its chest ("Tap!") to show (it took 5-9 s on a phone)


def _await_star_chest(game: Game) -> None:
    """The Star Bonus chest comes a moment after its window's Claim (the
    village can show in between): looked for a few seconds, so the next
    round of :func:`clear_popups` opens it instead of stopping, the chest
    left over the Battle button."""
    deadline = game.clock() + STAR_CHEST_WAIT
    while not in_chest_room(game, refresh=True) and game.clock() < deadline:
        game.wait(STAR_CHEST_POLL, exact=True)


def upgrade_walls(game: Game, cfg: WallsConfig, read_resources: Callable[..., Loot | None],
                  keep: dict[str, int], full: set[str] | None = None, known: dict | None = None,
                  last: bool = False, handed: dict | None = None) -> int:
    """Spend spare gold or elixir on walls, all in one go: Build → scroll to
    the cheapest "Wall x N" (the game selects one of those walls) → Upgrade More until as many are
    selected as the spare covers at the row's price → Upgrade → Confirm
    (or Okay); then again in the other resource, if it has some to spare
    too (most to spare first), in the list still open. ``keep``: how
    much of each resource stays (not known: none of it goes). ``full``: the
    full storages, for ``only_when_full``. ``known``: kept between calls,
    it learns the wall's price, so the list isn't opened while the spare
    can't pay for one wall. ``last``: a battle comes next, which zooms out
    and centres its own view, so the walls are left as they are (selected,
    zoomed in on). ``handed``: the upgrades just before left Buildings &
    Heroes open (see upgrade.upgrade), with the resources left and the free
    builders: the walls go on in it, rather than closing it and opening it
    again. Returns how many walls were upgraded."""
    list_open = bool(handed)
    needed = (T.BUILD, T.WALL_SUGGESTION, T.UPGRADE, T.UPGRADE_CONFIRM, T.CLOSE)

    def skip() -> int:
        if list_open:
            close_all_windows(game)
        return 0

    if not cfg.enabled or not all(game.has(n) for n in needed):
        return skip()
    # A wall needs a free builder: with the counter above Build at "0/7",
    # or "1/7" under a goblin (the Goblin Builder, for gems), opening the list
    # would only end in an upgrade that doesn't go through. (The upgrades
    # read it before opening the list, and kept one builder for the walls.)
    if (handed["builders"] if list_open else free_builders(game)) == 0:
        log.info("Walls: no free builder")
        return skip()
    known = {} if known is None else known
    if list_open:
        loot = handed["loot"]
    else:
        # Selecting a wall zooms in on it, and over busy buildings the resource
        # numbers can't be read: zoomed out when they don't read (a pinch
        # finger on a building left selected would move it). Back from a
        # battle they read as the village is: it's left be.
        game.deselect()
        loot = read_resources()
        if not loot:
            game.zoom_out()
            loot = read_resources()
    budget = wall_budget(cfg.use, loot, keep) if loot else []
    if cfg.only_when_full:
        budget = [k for k in budget if k in (full or set())]
    if not budget:
        unknown = [k for k in ("gold", "elixir") if cfg.use in (k, "both") and k not in keep]
        log.info("Walls: %s", f"how much {' and '.join(unknown)} the storages hold isn't known yet" if unknown
                 else "nothing to spare above what's kept" + (" (or not full)" if cfg.only_when_full else ""))
        return skip()
    pays = known.get("pays")
    if pays and not set(budget) <= pays:
        # Low walls take gold only: elixir comes at a higher wall level.
        # Looked at again every PRICE_RECHECK rounds.
        if known.get("pays_skips", 0) >= PRICE_RECHECK:
            known["pays_skips"] = 0
        else:
            known["pays_skips"] = known.get("pays_skips", 0) + 1
            left = [k for k in budget if k in pays]
            log.info("Walls: they take only %s so far, not %s", " or ".join(sorted(pays)),
                     " or ".join(k for k in budget if k not in pays))
            if not left:
                return skip()
            budget = left
    if not payable(loot, budget, keep, known):
        return skip()
    in_list = False
    if list_open:
        # The upgrades left another tab or filter on: the walls' tab, sorted
        # Cost Min (the cheapest wall first). Without the filter's pictures,
        # the list is opened afresh, unfiltered.
        open_tab(game, "buildings")
        in_list = set_filter(game, sort=T.SORT_COST_MIN)
        if not in_list:
            close_all_windows(game)
    start, upgraded = loot, {}
    try:
        for i, kind in enumerate(budget):
            if i and not payable(loot, [kind], keep, known):
                continue
            count, price, loot, in_list = _upgrade_walls(game, cfg, loot, [kind], keep, known, in_list)
            if count:
                upgraded[kind] = (count, price)
    finally:
        # Selecting a wall moved the camera to it and zoomed in, and the
        # walls just upgraded stay selected: close the list and, unless a
        # battle is next, drop them and zoom out.
        close_all_windows(game)
        if not last:
            game.deselect()
            game.zoom_out()
    if not upgraded:
        return 0
    game.wait(COUNTERS_SETTLE)
    return walls_done(start, read_resources(), upgraded)


def _upgrade_walls(game: Game, cfg: WallsConfig, loot: Loot, budget: list[str], keep: dict[str, int],
                   known: dict, in_list: bool = False) -> tuple[int, int | None, Loot, bool]:
    """One resource's walls. ``in_list``: Buildings & Heroes is still open
    from the last pass (its filter set). Returns how many walls were
    selected and paid for, at what price, the resources left after (as
    paid: the numbers beside the open list can't be read reliably), and
    whether the list is still open."""
    if not in_list:
        close_all_windows(game)
        game.refresh()
        if not game.click(T.BUILD) or not game.wait_for(T.CLOSE, timeout=WALL_LIST_OPEN):
            log.info("Walls: the Build list didn't open")
            return 0, None, loot, False
        game.wait(WALL_LIST_SETTLE)
    # Sorted Cost Min, the first wall down the list is the cheapest; without
    # the filter's pictures, it's the last of the walls where the game lists
    # them by itself. A list still open is still sorted.
    if in_list and game.has(T.SORT_COST_MIN):
        entry = first_wall(game)
    elif set_filter(game, sort=T.SORT_COST_MIN):
        entry = first_wall(game)
    else:
        entry = find_wall_entry(game)
    if entry is None:
        log.info("No wall to upgrade in the list")
        return 0, None, loot, in_list
    price = wall_price(game, entry)
    red = not price and price_is_red(game, entry)
    if price:
        known["price"] = price
        short = {k: getattr(loot, k) - keep[k] for k in budget}
        if all(v < price for v in short.values()):
            # Not enough for one: don't select it (the list would close).
            log.info("Walls: %s spare, a wall costs %s",
                     " and ".join(f"{v:,} {k}" for k, v in short.items()), f"{price:,}")
            return 0, None, loot, True
    if not select_wall(game, entry):
        log.info("Walls: no Upgrade button under the wall (%.2f alike)", game.likeness(T.UPGRADE))
        _keep_screen(WALL_SCREENS, game.screen)
        return 0, None, loot, False
    game.wait(WALL_BUTTONS_FADE)
    game.refresh()
    buttons ={cost_kind(game.screen, m.x, m.y, _icon_offset(m)): m for m in game.find_all(T.UPGRADE)}
    takes = {k for k in buttons if k in ("gold", "elixir")}
    if takes:
        known["pays"] = takes  # what this wall's buttons cost
    kind = next((k for k in budget if k in buttons), None)
    if kind is None:
        log.info("Walls: no upgrade payable with %s (buttons cost %s)", budget, list(buttons))
        return 0, None, loot, False
    spare = getattr(loot, kind) - keep[kind]
    if not price:
        # Unread: the price last seen. Never tap Upgrade without knowing it's
        # paid for (short of loot, the game offers to make it up in gems).
        price = known.get("price")
        if not price:
            log.info("Walls: %s", "not enough to pay for one (its price shows red)" if red
                     else "couldn't read the price; trying again next round")
            return 0, None, loot, False
        log.info("Walls: couldn't read the price; it was %s", f"{price:,}")
    count = min(MAX_WALLS, spare // price)
    if count < 1:
        log.info("Walls: %s %s spare, a wall costs %s", f"{spare:,}", kind, f"{price:,}")
        return 0, None, loot, False
    if count > 1 and not (game.has(T.UPGRADE_MORE) and game.has(T.ADD_WALL)):
        count = 1
    if count > 1:
        count = select_more(game, count)
    game.refresh()
    buttons = {cost_kind(game.screen, m.x, m.y, _icon_offset(m)): m for m in game.find_all(T.UPGRADE)}
    if kind not in buttons:
        log.info("Walls: the %s Upgrade button went away", kind)
        return 0, None, loot, False
    game.tap_match(buttons[kind])
    confirmed = _confirm_walls(game)
    if confirmed is None:
        return 0, None, loot, False  # it asked for gems (logged): left unpaid
    if not confirmed:
        log.info("Walls: the upgrade window didn't open (Confirm %.2f, Okay %.2f alike)",
                 game.likeness(T.UPGRADE_CONFIRM), game.likeness(T.OKAY))
        return 0, None, loot, False
    game.wait(WALL_WINDOW_SETTLE)
    # Buildings & Heroes stays open, for the other resource's walls.
    left = getattr(loot, kind) - count * price if price else getattr(loot, kind)
    return count, price, replace(loot, **{kind: left}), True


def _confirm_walls(game: Game, timeout: float = 4) -> bool | None:
    """Accept the window Upgrade opens: for one wall, its green Confirm
    (never the grey one that spends a Hammer); after Upgrade More, an
    "Upgrade Walls" question with Okay. Whichever shows is pressed, so it
    doesn't matter how many walls ended up selected. ``None``: it asked
    for gems, and was left alone."""
    okay = game.has(T.OKAY)
    deadline = game.clock() + timeout
    while True:
        started = game.clock()
        game.refresh()
        confirm = green_confirm(game) if game.has(T.UPGRADE_CONFIRM) else None
        if confirm is None and okay:
            confirm = game.find(T.OKAY)
        if confirm is not None:
            if asks_for_gems(game, confirm.y):
                log.warning("Walls: the upgrade asks for gems; leaving it alone")
                _keep_screen(WALL_SCREENS, game.screen)
                return None
            game.tap_match(confirm)
            return True
        if game.clock() >= deadline and looked_late(started, deadline, timeout):
            return False
        game.wait(CONFIRM_POLL)


# The village's left and right corners sit under the buttons (the Free!
# gems button on the right, the shield and Battle ones on the left): once
# the centred view has nothing left, the map is dragged this far each way
# in turn to look behind them, then put back.
OBSTACLE_LOOKS = ((-230, 0), (230, 0))
OBSTACLE_PUT_BACK = 4  # drags at most to put the map back after a look (two did, each way, on Max)
OBSTACLE_TRIES = 3  # obstacles selected in turn when one can't be paid for (its price red: too dear)
# Obstacles go one after another in a round: removing one needs no free
# builder (none busy: no gems asked) and no wait. A cap all the same.
OBSTACLE_ROUND_MAX = 60
OBSTACLE_GONE = 1.0  # after a verified removal: the obstacle fades off the map


def remove_home_obstacle(game: Game, kind: str, read_bank: Callable[[], Loot | None],
                         keep: int, checkpoint: Callable[[], None], shift: tuple[int, int] = (0, 0)) -> bool:
    """Select a matching Home obstacle and verify one exact resource debit.
    ``shift``: how far the map has been dragged from the centred view."""
    from farmbot import screens

    checkpoint()
    if screens.identify(game) is not screens.Screen.HOME or game.size != OBSTACLE_VIEW:
        return False
    gem_box = kind == "gem_box"
    label = "Gem Box" if gem_box else kind.capitalize()
    currency = "gold" if kind == "stone" else "elixir"
    candidates = obstacles_on_map(game, kind, shift)
    if not candidates or (gem_box and len(candidates) != 1):
        return False
    # The map chooses where to look. The selected panel decides whether it is
    # payable: one that isn't (a big Tree's price too dear) leaves the next.
    # One that can't be paid for is tapped again, which drops it (no Build
    # list): left selected, its panel would hide the village's southern
    # obstacles, and the next tap on it would drop it instead of selecting.
    reference = game.screen.copy()
    for target in sorted(candidates, key=lambda match: (-match.score, match.y, match.x))[:OBSTACLE_TRIES]:
        game.tap_match(target)
        game.wait(0.5)
        checkpoint()
        before = read_bank()
        if screens.identify(game, refresh=False) is not screens.Screen.HOME:
            raise screens.StuckError(f"Could not verify Home after selecting {label}")
        quote = None if before is None else _obstacle_payment(game, f"obstacles/title/{kind}", label, currency)
        if before is None or _obstacle_view_offset(reference, game.screen) is None:
            # The bank unread, or the view moved: the other spots are stale. The one
            # just tapped stays selected otherwise, its panel over the southern
            # obstacles the next kind looks for (and tapping it again could miss).
            deselect(game)
            return False
        if quote is not None and getattr(before, currency) - quote[1] >= keep:
            break
        game.tap_match(target)
        game.wait(0.5)
    else:
        return False
    action, price = quote
    balance = getattr(before, currency)
    remaining = balance - price

    # Stop this run on uncertainty. The normal ADB tap can retry during reconnect.
    expected = replace(before, **{currency: remaining})
    unresolved = f"{label} removal debit could not be verified; stopping this run."
    try:
        game.tap_once(action.x, action.y)
        log.info("%s Remove dispatched for %d %s", label, price, currency)
        deadline = game.clock() + 12
        last = None
        while game.clock() < deadline:
            game.wait(0.7, exact=True)
            actual = read_bank()
            if screens.identify(game, refresh=False) is not screens.Screen.HOME:
                break
            if actual == expected and actual == last:
                log.info("%s removal debit verified: %d %s (balance %d to %d)",
                         label, price, currency, balance, remaining)
                return True
            last = actual
    except Stopped:
        log.warning(unresolved)
        raise
    except Exception as exc:
        log.warning(unresolved)
        raise Stopped(unresolved) from exc
    log.warning(unresolved)
    raise Stopped(unresolved)


def clear_gravestones(game: Game) -> bool:
    """Tap a gravestone (left by an attacker's troops) if one shows: one
    tap clears them all. True if one was tapped."""
    if not game.has(T.GRAVESTONE):
        return False
    game.refresh()
    stone = game.find(T.GRAVESTONE, threshold=COLLECTOR_THRESHOLD)
    if stone is None:
        return False
    game.tap_match(stone)
    game.wait(GRAVESTONE_FADE)
    game.refresh()
    left = len(game.find_all(T.GRAVESTONE, threshold=COLLECTOR_THRESHOLD))
    if left:
        log.info("Tapped a gravestone; %d still show", left)
    else:
        log.info("Cleared the gravestones")
    deselect(game)  # a building next to it may have been tapped instead
    return True






def _village_showing(game: Game) -> bool:
    """Whether the village is still on show, its Battle button in place (a
    building picked by the last tap leaves it there): a window a tap opened
    is closed once, and if the button still doesn't show, False: the next tap
    could land in a shop."""
    game.refresh()
    if game.find(T.BATTLE) is not None:
        return True
    close_all_windows(game)
    game.refresh()
    return game.find(T.BATTLE) is not None


def _treasury_high(screen: np.ndarray, title: Match, collect: Match, room: set[str]) -> bool:
    """Look along the uninterrupted green strip under each bar's white text.
    The three bars scale with the distance from the title to Collect."""
    scale = (collect.y - title.y) / 439
    if scale <= 0 or abs(title.x - collect.x) > 40 * scale:
        return False
    x = title.x - round(34 * scale)
    width = round(400 * scale)
    if x < 0 or x + width > screen.shape[1] or width < 100:
        return False
    for kind, dy in (("gold", 85), ("elixir", 153), ("dark", 221)):
        if kind not in room:
            continue
        y = title.y + round(dy * scale)
        strip = screen[y - 2:y + 3, x:x + width]
        green = cv2.inRange(cv2.cvtColor(strip, cv2.COLOR_BGR2HSV), (36, 140, 110), (65, 255, 255))
        if (green > 0).mean() >= 0.8:
            log.info("Treasury: %s bar at least 80%% full and storage has room", kind)
            return True
    return False


def collect_treasury(game: Game, near_full: set[str] | None = None) -> bool:
    """Empty the Clan Castle's treasury (Clan War and Star Bonus loot):
    find the castle by its "Full!"/"Request" label (or the user's picture
    of its badge), tap it (another spot if something by it is picked), then
    Treasury and Collect. The window is closed and nothing left selected,
    however it ends. With ``near_full``, only collect if a resource in
    that set has reached 80%. True if the transfer was confirmed."""
    spots = _castle_spots(game)
    if not spots:
        log.info("Treasury: the Clan Castle wasn't found (no \"Full!\" or \"Request\" over it, no badge picture match)")
        return False
    try:
        opened = False
        for x, y, unit, taps in spots:
            for dx, dy in taps:
                if not _village_showing(game):
                    log.info("Treasury: a tap by a label opened something other than the castle; stopped looking")
                    return False
                game.tap(round(x + dx * unit), round(y + dy * unit))
                if game.click_when_visible(T.TREASURY, timeout=TREASURY_TIMEOUT):
                    opened = True
                    break
            if opened:
                break
        if not opened:
            log.info("Treasury: taps by the Clan Castle picked something else each time")
            return False
        if not game.wait_for(T.TREASURY_TITLE, timeout=TREASURY_OPEN):
            log.info("Treasury: its window didn't open")
            return False
        game.refresh()
        collect = game.find(T.TREASURY_COLLECT)
        if not collect:
            log.info("Treasury: no Collect button (nothing in it?)")
            return False
        if near_full is not None:
            title = game.find(T.TREASURY_TITLE)
            if not title or not _treasury_high(game.screen, title, collect, near_full):
                log.info("Treasury: no confirmed near-full resource with room; leaving it protected")
                return False
        game.tap_match(collect)
        # "Collect Resources? Are you sure you want to transfer all
        # resources from the Treasury to your storages?" Cancel / Okay.
        if not game.wait_for(T.TREASURY_CONFIRM, timeout=TREASURY_CONFIRM_TIMEOUT):
            log.info("Treasury: Collect was tapped but its \"Collect Resources?\" question didn't show; not collected")
            return False
        game.refresh()
        if not game.click(T.TREASURY_OKAY):
            log.info("Treasury: no Okay under \"Collect Resources?\"; not collected")
            return False
        game.wait(TREASURY_SETTLE)
        game.refresh()
        if game.find(T.TREASURY_CONFIRM):
            log.info("Treasury: Okay was tapped but the question stayed; not collected")
            return False
        log.info("Collected the Clan Castle treasury")
        return True
    finally:
        close_all_windows(game)
        deselect(game)
