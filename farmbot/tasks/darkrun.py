"""A dark elixir run: a farming attack for the dark elixir. Before the army
goes in, Lightning Spells take the Dark Elixir Drills one by one; the army
then goes for the storage (or stays, with attack.dark_leave).

How many Lightnings a drill needs depends on its level and the spell's, and
neither can be read. So they go one at a time, and the base's dark elixir on
screen tells what the last one brought: about as much as the one before, the
same drill gets another; clearly less (it destroyed the drill), next to
nothing or nothing (the drill is empty, or it isn't one), the next drill's
turn. That's with attack.dark_lightning at 0; else that many go on each drill
in one go, without a look at what they bring."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from farmbot import armybar, darkelixir, roles
from farmbot.armybar import Card
from farmbot.config import Config, ZoneConfig
from farmbot.device import DeviceError, GameNotInstalled
from farmbot.game import Game, GameNotInFront, Stopped, T
from farmbot.geometry import Point, Rect, scaled
from farmbot.tasks import attack

log = logging.getLogger(__name__)

MOST_ON_ONE = 4  # Lightnings on one drill, going one at a time
LAST_SHARE = 0.9  # a Lightning that brings under this share of the one before it was the drill's last (live, 22 Dec:
# equal ones within 1% of each other, the one that destroyed the drill 67-75%)
LEAST_GAIN = 200  # dark elixir, as shown: a Lightning that brings less is the drill's last (3 went for 150 in all)
MOST_GAIN = 0.25  # of the dark elixir left: a Lightning that seems to bring more is read once more (live, 22 Dec: 13%
# at most, a loot boost changing nothing, as both numbers have it; a number with a digit cut off loses half or more)
STRIKE_WAIT = 2.5  # s for the bolts to land and the loot to count down
TAP_OFF = 4  # px a spell's tap can land off its spot (attack.cast_one's jitter)
ROW_RIGHT = 605  # px from the left of End Battle's picture to the right end of Boost Heroes, the last in its row
NEXT_LEFT = 90  # px from the left of Next's picture to the button's own left end (both measured on two screens)
BUTTON_BOXES = [box for box in ZoneConfig().exclude if box[1] < 0 < box[2]]  # the settings' boxes for the buttons


# What ends the attack, whatever it was doing: Stop, the game crashed or closed, the emulator not answering.
ENDS_IT = (Stopped, GameNotInFront, DeviceError, GameNotInstalled)


@dataclass(frozen=True)
class Zapped:
    """What :func:`zap` did."""
    cast: int = 0  # Lightnings
    card: Card | None = None  # the card they came from
    page: int = 0  # ...and the screenful of the bar it was seen on
    left: bool = False  # any Lightning still on it: the game keeps it selected (empty, it selects another card)
    whole: bool = field(default=False, compare=False)  # nothing broke on the way


@contextmanager
def _or_goes_on(doing: str) -> Iterator[None]:
    """Any other failure in it is logged, and the attack goes on: the army is
    still to go in."""
    try:
        yield
    except ENDS_IT:
        raise
    except Exception:  # noqa: BLE001 - the Lightning is never worth the battle
        log.exception("Before the army: %s failed; the attack goes on", doing)


def look(game: Game) -> tuple[list[Point], Point | None]:
    """Where the base's Dark Elixir Drills are, the surest first, and its
    storage (None: not found). A finder that fails finds nothing: the
    battle goes on without it."""
    try:
        found = darkelixir.find(game.vision, game.refresh())
    except Stopped:
        raise
    except Exception:
        log.exception("Dark elixir run: looking for the drills and the storage failed")
        return [], None
    drills = [f.at for f in found if f.kind == darkelixir.DRILL]
    return drills, next((f.at for f in found if f.kind == darkelixir.STORAGE), None)


def _buttons(game: Game) -> list[Rect] | None:
    """Where a tap could press a battle button, going by the screen last
    taken: End Battle and the boosts in one (boosts have no picture of their
    own, so their place counts whether they show or not), and Next. None
    unless End Battle and Next are both found: their size isn't sure then.
    (The first spell takes the boosts and Next away and makes End Battle
    Surrender, in its place: nothing comes up between them.)"""
    if not (game.has(T.END_BATTLE) and game.has(T.NEXT)):
        return None
    end, following = game.find(T.END_BATTLE), game.find(T.NEXT)
    if end is None or following is None:
        return None
    w, h = game.size
    clear = round(scaled(attack.BUTTON_ROW_MARGIN, w))
    right = end.x - end.w // 2 + ROW_RIGHT + clear
    left = following.x - following.w // 2 - NEXT_LEFT - clear
    if right >= left:
        return None  # (not where they belong: one of them is something else)
    return [Rect(0, end.y - end.h // 2 - clear, right, h),
            Rect(left, following.y - following.h // 2 - clear, w - left, h)]


def aimable(at: Point, game: Game, cfg: Config) -> bool:
    """Whether a spell on ``at`` lands on the map, going by the screen last
    taken: not on the loot, the battle buttons (Next and End Battle work
    until something is dropped, the boosts too), the speed button or the
    troop bar, wherever round ``at`` the tap lands. With the buttons not all
    found, nothing in their row or below is."""
    w, h = game.size
    buttons = _buttons(game)
    row = attack.button_row_top(game) if buttons is None else None
    # (the settings' boxes are only roughly where the buttons are)
    boxes = [Rect.from_list(values).resolve(w, h) for values in cfg.zone.exclude
             if buttons is None or values not in BUTTON_BOXES] + (buttons or [])
    for x in (at[0] - TAP_OFF, at[0], at[0] + TAP_OFF):
        for y in (at[1] - TAP_OFF, at[1], at[1] + TAP_OFF):
            if (any(box.contains((x, y)) for box in boxes) or (row is not None and y >= row)
                    or attack.in_corner((x, y), w, h)):
                return False
    return attack.clear_of_bar([at], game, cfg) == [at]


def is_lightning(card: Card, names: dict[Card, str]) -> bool:
    """Whether ``card`` is the Lightning Spell's (``names``: the cards' units)."""
    return roles.spell_role(card, names) == roles.ZAP


def names_of(game: Game, spells: list[Card]) -> dict[Card, str] | None:
    """Which spell each card on the screen last taken is, for a battle that
    doesn't look at the cards' pictures itself. None: that failed."""
    names = None
    with _or_goes_on("telling the spells apart"):
        names = roles.identify(game.screen, spells, roles.pictures(game.vision.library))
    return names


def _lightning_card(game: Game, cfg: Config) -> Card | None:
    """The Lightning Spell's card, scrolling the bar on to it if need be (a
    big army's spells are past the screen's edge). The bar is left there:
    the card is only good where it was seen."""
    known = roles.pictures(game.vision.library)

    def on_show() -> Card | None:
        spells = [c for c in attack._bar_cards(game, cfg) if c.kind == "spell"]
        names = roles.identify(game.screen, spells, known)
        return next((c for c in spells if is_lightning(c, names)), None)

    card = on_show()
    if card is not None or attack.bar_fits(game, cfg):
        return card
    for _ in range(1, attack.BAR_PAGES):
        if not attack.scroll_bar(game, cfg):
            break
        card = on_show()
        if card is not None:
            break
    return card


def _dark_left(game: Game, cfg: Config) -> int | None:
    """The base's dark elixir on a new screen, or None if it isn't read.
    0 is not read too: ``read_loot`` gives it for a number it can't make
    out, and a base picked for its dark elixir still has the storage's."""
    game.refresh()
    loot = attack.loot_left(game, cfg)
    return (loot.dark or None) if loot is not None else None


def _dark_after(game: Game, cfg: Config, left: int | None) -> int | None:
    """:func:`_dark_left` after a Lightning, with ``left`` before it. Much
    less than that may be a number cut off (4000 read as 300): kept, every
    right one after it would look like a misread. So it's read once more,
    and the higher of the two counts (None: the second one isn't read)."""
    now = _dark_left(game, cfg)
    if now is None or left is None or left - now <= left * MOST_GAIN:
        return now
    again = _dark_left(game, cfg)
    return None if again is None else max(now, again)


def zap(game: Game, cfg: Config, drills: list[Point]) -> Zapped:
    """Lightning on the ``drills`` in turn, each for as long as it brings
    about as much dark elixir as the one before (``MOST_ON_ONE`` at most).
    The troop bar is back at its start after. Something unexpected going
    wrong (not ``ENDS_IT``) ends the Lightnings, not the attack."""
    if not drills:
        log.info("Dark elixir run: no drill found, so no Lightning")
        return Zapped()
    return lightnings(game, cfg, lambda cast: _zap(game, cfg, drills, cast), "the Lightning on the drills")


def lightnings(game: Game, cfg: Config, work: Callable[[list[tuple[Card, int]]], None], doing: str) -> Zapped:
    """``work`` casts Lightnings, putting each in the list it's given as it's
    sent; then the troop bar is put back at its start. Something unexpected
    going wrong in it (not ``ENDS_IT``) ends the Lightnings, not the attack."""
    cast: list[tuple[Card, int]] = []
    whole = False
    with _or_goes_on(doing):
        work(cast)
        whole = True
    done = Zapped(whole=whole)
    if cast:
        card, page = cast[-1]
        left = True  # (not known: as if there were)
        with _or_goes_on("looking at the Lightning's card"):
            if not whole:
                game.refresh()  # (the screen may be from before the last one)
            # (by the card itself: a count misread would say so too soon or too late)
            left = not armybar.is_spent(game.screen, card, cfg.bar)
        done = Zapped(len(cast), card, page, left, whole)
    with _or_goes_on("putting the troop bar back"):
        if getattr(game, "bar_page", 0):
            attack.rewind_bar(game, cfg)
        if not whole:
            attack.rewind_bar(game, cfg)  # (a swipe on may not have been counted: back until it stops)
    return done


def shares(count: int, drills: int, each: int) -> list[int]:
    """How many of ``count`` Lightnings go on each of the ``drills``:
    ``each`` while they last, the surest drill first."""
    return [max(0, min(each, count - each * i)) for i in range(drills)]


def _zap_fast(game: Game, cfg: Config, drills: list[Point], card: Card, count: int | None, left: int | None,
              cast: list[tuple[Card, int]], spent: Callable[[], bool]) -> None:
    """Each drill's Lightnings in one go, the bolts waited for once, at the
    end. With the card's ``count`` not read they go in rounds, one a drill,
    the card looked at before each."""
    each = cfg.attack.dark_lightning
    if count is None:
        turns = [(at, 1) for _ in range(each) for at in drills]
    else:
        turns = [(at, taps) for at, taps in zip(drills, shares(count, len(drills), each)) if taps]
    on: dict[Point, int] = {}
    for at, taps in turns:
        if spent():
            break
        cast.extend([(card, getattr(game, "bar_page", 0))] * taps)
        attack.cast_burst(game, card, at, taps, cfg)
        on[at] = on.get(at, 0) + taps
        game.refresh()  # (the card as it is now, for spent())
    if not on:
        log.info("Dark elixir run: no Lightning left for the drills")
        return
    attack._wait(game, cfg, STRIKE_WAIT, attack.SETTLE)
    now = _dark_after(game, cfg, left)
    got = "dark elixir not read" if left is None or now is None or now > left else f"{left - now} dark elixir"
    log.info("Dark elixir run: %d Lightning(s) on %d drill(s), %s (%s)", sum(on.values()), len(on), got,
             ", ".join(f"{taps} at {at}" for at, taps in on.items()))


def _zap(game: Game, cfg: Config, drills: list[Point], cast: list[tuple[Card, int]]) -> None:
    """:func:`zap`'s work. Each Lightning goes in ``cast`` as it's sent: its
    card, and the screenful of the bar that's on."""
    game.refresh()  # (the buttons as they are now)
    clear = [at for at in drills if aimable(at, game, cfg)]
    if len(clear) < len(drills):
        log.info("Dark elixir run: %d drill(s) left alone, under a button or at the screen's edge",
                 len(drills) - len(clear))
    if not clear:
        return
    card = _lightning_card(game, cfg)
    if card is None:
        log.info("Dark elixir run: no Lightning Spell found in the army: a normal attack")
        return
    # The card's box and count are kept from here on: once selected it isn't found by its frame.
    count = attack.read_count(game, card, cfg)
    left = _dark_left(game, cfg)  # (as shown, with any loot boost in it, like the search's number)

    def spent() -> bool:
        # (a tap on the map with the card empty could drop whatever the game selects next; a
        # count misread too high would allow it, so the card is looked at too)
        return (count is not None and len(cast) >= count) or armybar.is_spent(game.screen, card, cfg.bar)

    if cfg.attack.dark_lightning:
        _zap_fast(game, cfg, clear, card, count, left, cast, spent)
        return
    for at in clear:
        here, before, last, why = 0, left, None, None  # (last: what the one before brought)
        while here < MOST_ON_ONE and not spent():
            cast.append((card, getattr(game, "bar_page", 0)))
            attack.cast_one(game, card, at, cfg)
            here += 1
            attack._wait(game, cfg, STRIKE_WAIT, attack.SETTLE)
            now = _dark_after(game, cfg, left)
            if left is None:
                left, why = now, "not read"  # (nothing to compare with yet: no telling what this one did)
                break
            if now is None or now > left:
                why = "not read"  # (more than before is a misread: the last good reading stays)
                break
            gave, left = left - now, now
            if not gave:
                why = "empty"
            elif gave < LEAST_GAIN:
                why = "little in it"
            elif last is not None and gave < last * LAST_SHARE:
                why = "destroyed or used up"
            if why:
                break
            last = gave
        if not here:
            log.info("Dark elixir run: no Lightning left for the drill at %s", at)
            break
        got = before - left if before is not None and left is not None else 0
        if why == "not read":  # (a reading that failed says nothing about the drill)
            said = f"{got} dark elixir, then not read" if got else "dark elixir not read"
        else:
            said = f"{got} dark elixir: " + (why or ("the most one drill gets" if here == MOST_ON_ONE
                                                     else "no Lightning left"))
        log.info("Dark elixir run: %d Lightning(s) on the drill at %s, %s", here, at, said)
