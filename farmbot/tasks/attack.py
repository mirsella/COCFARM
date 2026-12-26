"""Deploy every troop in the bar around the base and see the battle through."""

from __future__ import annotations

import itertools
import logging
import math
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Iterator, Sequence

import cv2
import numpy as np

from farmbot.attackparts.ending import battle_hud
from farmbot import hud
from farmbot.vision import Match
from farmbot import (
    armybar,
    buildings,
    commander,
    deployzone,
    diag,
    human,
    lootspots,
    plan,
    redline as rl,
    result,
    roles,
    text,
)
from farmbot.armybar import Card

# (What farmbot/attackparts holds, and what's imported here only for it, stays farmbot.tasks.attack.<name>: tests,
# the commander and other tasks reach it there)
from farmbot.attackparts import zapspot
from farmbot.attackparts.bar import (
    _bar_before,
    _bar_cards,
    _bar_on,
    _bar_strip,
    _card_came_in,
    _cards_like,
    _keep_look,
    _out_already,
    _placed_on_show,
    _raw_bar,
    _shifted,
    BAR_DIMMED,
    bar_fits,
    BAR_GAP,
    BAR_LOOKS,
    BAR_LOOKS_AGE,
    BAR_ROOM,
    BAR_ROWS_ABOVE,
    BAR_SAME,
    bar_scrolled,
    came_in,
    CARD_MOVED,
    keep_hero_art,
    nothing_to_send,
    NOTHING_LEFT,
    PLACED_HEALTH,
    read_count,
    SAME_PLACE,
    scroll_bar,
)
from farmbot.attackparts.ending import (
    _gone,
    _not_more,
    _steady_result,
    _still_on,
    battle_over,
    DAMAGE_FONT,
    damage_font,
    DARK_NO_LOOT,
    dark_only,
    DarkReadings,
    end_reason,
    END_SETTINGS,
    GONE_LOOKS,
    league_settings,
    LEAGUE_TAPS,
    look_at_result,
    loot_left,
    read_result,
    RESULT_READS,
    StarStay,
    STILL_ON_LOOKS,
    storages_filled,
    taken_share,
)
from farmbot.attackparts.heroes import (
    abilities_to_fire,
    ability_again,
    ABILITY_USES,
    Again,
    AGAIN_GAP,
    army_kind,
    hero_likeness,
    hero_pictures,
    kind_told,
    warden_card,
    warden_pick,
    WARDEN_PICK_LIKENESS,
    WARDEN_PICK_UP,
    WARDEN_PICKS,
    watch_ability,
)
from farmbot.attackparts.opening import (
    BaseRead,
    BATTLE_REFOCUS_SETTLE,
    CONFIRM,
    into_battle,
    is_dark_run,
    LootFront,
    mend_slid_pinch,
)
from farmbot.attackparts.pace import (
    _beat,
    _burst,
    _rhythm,
    _speed_green,
    _wait,
    slow_down,
    SPEED_GREEN,
    SPEED_SETTLE,
    speed_up,
)
from farmbot.attackparts.points import (
    _landed,
    base_center,
    batches_for,
    BUTTON_ROW_MARGIN,
    button_row_top,
    cycle_points,
    DeployPoints,
    fixed_lines,
    funnel_ends,
    FUNNEL_REACH,
    HEART_REACH,
    in_corner,
    LINE_POINTS,
    MAX_BATCHES,
    on_open_ground,
    PLAIN_SIDE_MAX,
    POINT_MAX_BLOCKED,
    RIGHT_CORNER,
    SHADED_SIDE_MAX,
    SIDE_MAX_BLOCKED,
    SIDE_REFUSALS,
    SKIP_POINT,
    step_out,
    TAPS_PER_UNIT,
    TEXTURE_SIDE_MAX,
    tight_front,
    TIGHT_REACH,
    troop_side_points,
    warden_points,
)
from farmbot.attackparts.spells import (
    _ring,
    _side_points,
    BAR_CLEAR,
    clear_of_bar,
    CORNERS,
    GOLDEN_ANGLE,
    HEAL_DEEPEST,
    HEAL_GAP,
    heal_plan,
    HEAL_STEP,
    LaterSpell,
    nearest_air_defense,
    path_spots,
    QUAKE_CLEAR,
    QUAKE_DEEPEST,
    QUAKE_DEPTHS,
    quake_front,
    quake_spots,
    QUAKE_STEP,
    rage_after,
    RAGE_DEEPEST,
    RAGE_DEPTH,
    RAGE_FIRST,
    RAGE_GAP,
    rage_plan,
    RAGE_STEP,
    RIM_ISO,
    rim_points,
    RIM_REACH,
    RING_GAP,
    ring_sides,
    role_spot,
    SIDE_ROW,
    SIDE_STAGGER,
    spell_aim,
    spell_points,
    spell_spot,
    SPOT_MOVE,
    SPOT_REACH,
    SPOT_TRIES,
    SPREAD_JITTER,
    waits_already,
)
from farmbot.config import HEROES, QUAKE_SPELLS, Config
from farmbot.game import VIEW_STILL, Game, Stopped, T, view_change
from farmbot.geometry import STANDARD_WIDTH, Point, Rect, middle, points_along, scaled
from farmbot.tasks.search import Loot, loot_value, read_loot
from farmbot.tasks.village import open_event_chests, pick_reward

if TYPE_CHECKING:
    import random

    from farmbot.config import AttackConfig
    from farmbot.text import Font
    from farmbot.townhall import Village
    from farmbot.vision import Match

log = logging.getLogger(__name__)


def deploy_edges(
    game: Game, cfg: Config, war_map: bool = False
) -> tuple[dict[str, list[Point]], Point | None]:
    """Points to drop troops on, per attacked side, and the base centre.

    Tries the red line, then the ring around the building area (by its
    grass or its cluster of buildings, then, on busy scenery, the busy blob
    round the middle: :func:`deployzone.detect_busy`), and fills
    any side still empty from the fixed ``deploy_lines``. ``war_map``: a
    clan war base, whose ground ends at the line (rock and lava beyond
    it): the line isn't judged by the ground around it there. Where each
    side's points came from ("red line", "building ring" or "fixed line")
    is kept in ``game.deploy_origins``.
    """
    screen = game.refresh()
    sides = cfg.attack.sides
    found: dict[str, list[Point]] = {}
    sources: dict[str, str] = {}
    center: Point | None = None
    outline: list[
        Point
    ] = []  # the whole base's edge, as first found (see :func:`loot_front`)
    detectors = (
        (
            "red line",
            cfg.redline.enabled,
            lambda: rl.detect(screen, cfg.redline),
            cfg.redline.min_side_points,
        ),
        (
            "building ring",
            cfg.zone.enabled,
            lambda: deployzone.detect(screen, cfg.zone),
            1,
        ),
        # busy scenery round the map: the ring round the base's clutter, cut loose from it
        (
            "building ring",
            cfg.zone.enabled,
            lambda: deployzone.detect_busy(screen, cfg.zone),
            1,
        ),
    )

    def take(name, result, minimum, on):
        nonlocal center
        if result is None:
            return
        blocked = (
            deployzone.open_ground(on, cfg.zone)
            if name == "red line" and not war_map
            else None
        )
        if not outline:
            outline.extend(
                p for pts in result.sides.values() for p in pts
            )  # every side's, in use or not
        for side in sides:
            points = result.sides.get(side, [])
            if name == "red line" and not war_map:
                points = on_open_ground(on, points, cfg, blocked, result.rims)
            if side not in found and len(points) >= minimum:
                found[side] = points
                sources[side] = name
                center = (
                    center or result.center
                )  # (not from a line none of whose sides were used)

    for name, enabled, detect, minimum in detectors:
        if not enabled or all(s in found for s in sides):
            continue
        take(name, detect(), minimum, screen)
        if name == "red line" and not all(s in found for s in sides):
            # the line pulses: a side too faint on one frame shows on the next
            again = game.refresh()
            take(name, rl.detect(again, cfg.redline), minimum, again)
    lines = fixed_lines(screen.shape[1], cfg)
    for side in sides:
        if side not in found:
            found[side] = lines[side]
            sources[side] = "fixed line"
    floor = button_row_top(game)
    if floor is not None:
        for s, pts in found.items():
            kept = [p for p in pts if p[1] < floor]
            if not kept:
                # The fixed line, above them too. It's for one screen's shape: on a wider, shorter one
                # (a phone) all of it can run under the buttons; its points there move up, clear of them.
                kept = [p for p in lines[s] if p[1] < floor] or [
                    (x, min(y, floor - 1)) for x, y in lines[s]
                ]
                sources[s] = "fixed line"
            found[s] = kept
    w, h = screen.shape[1], screen.shape[0]
    for s, pts in found.items():
        # The speed button and the Overall Damage on the right: a troop tap there toggles 4x.
        kept = [p for p in pts if not in_corner(p, w, h)]
        found[s] = kept or pts
    log.info(
        "Deploy points: %s",
        ", ".join(f"{s} {len(found[s])} ({sources[s]})" for s in sides),
    )
    game.deploy_origins = dict(sources)
    game.deploy_outline = outline
    return found, center


SETTLE = 1.0  # shortest: a wait the game needs (a card's count, a hero landing)


DAMAGE_JUMP = 30  # league: an Overall Damage reading this many points above the last one is a misread
LEAGUE_LOOK = 0.5  # s between looks at the Overall Damage while waiting for it
LEAGUE_READS = 2  # readings in a row at the damage wanted before leaving (one misread doesn't end it)


def spells_to_cast(game: Game, spells: list[Card], cfg: Config) -> list[Card]:
    """The spell cards to use: all of them, only the Bat Spells, or the
    Bat Spells and Earthquakes (see :func:`quake_cards` for which those are).
    Never the Invisibility Spells: spread round the base they hide nothing
    (a hero walk casts its own on the walker)."""
    if not spells:
        return spells
    hidden = _cards_like(game, spells, T.INVISIBILITY_SPELL_CARD) or []
    if hidden:
        log.info(
            "Leaving %d Invisibility Spell card(s) out: they only help on a hero walk",
            len(hidden),
        )
        spells = [c for c in spells if c not in hidden]
    if cfg.attack.spells in ("all", "auto") or not spells:
        return spells
    bats = _cards_like(game, spells, T.BAT_SPELL_CARD)
    if bats is None:
        log.warning(
            "No Bat Spell picture (%s.png): casting no Bat Spells", T.BAT_SPELL_CARD
        )
        bats = []
    quakes = quake_cards(game, spells) if cfg.attack.spells == "earthquake" else []
    if cfg.attack.spells == "earthquake" and not game.vision.library.has(
        T.EARTHQUAKE_SPELL_CARD
    ):
        log.warning(
            "No Earthquake Spell picture (%s.png): casting no Earthquakes",
            T.EARTHQUAKE_SPELL_CARD,
        )
    totems = totem_cards(
        game, spells
    )  # (always: they tank for the troops, whichever spells are cast)
    revives = revive_cards(
        game, spells
    )  # (always: for the heroes, whichever spells are cast)
    chosen = [
        c for c in spells if c in bats or c in quakes or c in totems or c in revives
    ]
    if len(chosen) < len(spells):
        log.info(
            "Casting %d Bat Spell card(s)%s%s; leaving %d other spell card(s)",
            len([c for c in chosen if c in bats]),
            f" and {len(quakes)} Earthquake card(s)" if quakes else "",
            f" and {len(totems)} Totem card(s)" if totems else "",
            len(spells) - len(chosen),
        )
    return chosen


REVIVE_CARD = f"{roles.UNIT_DIR}/{roles.REVIVE_NAME}"  # the Revive Spell card's picture


def revive_cards(game: Game, spells: list[Card]) -> list[Card]:
    """The Revive Spell cards among ``spells`` (none without their picture)."""
    return (_cards_like(game, spells, REVIVE_CARD) or []) if spells else []


def totem_cards(game: Game, spells: list[Card]) -> list[Card]:
    """The Totem Spell cards among ``spells`` (none without their picture)."""
    return (_cards_like(game, spells, T.TOTEM_SPELL_CARD) or []) if spells else []


def quake_cards(game: Game, spells: list[Card]) -> list[Card]:
    """The Earthquake Spell cards among ``spells`` (none without their picture)."""
    return (_cards_like(game, spells, T.EARTHQUAKE_SPELL_CARD) or []) if spells else []


QUAKE_SPOTS = 5  # Earthquake spots at most: a card whose count isn't read stops there


def cast_quakes(
    game: Game, card: Card, spots: Iterator[Point], count: int | None, cfg: Config
) -> None:
    """The Earthquakes on ``card``, ``quakes_per_spot`` on a spot, then the
    next ones on the next spot, until the card's spent. No spot gets more
    than ``quakes_per_spot``: that many break its wall and more are wasted
    there, so what's left over goes on the next spot, further in (5 by 4: 4,
    then 1 on the next wall; 11 by 4: 4, 4 and 3)."""
    per = cfg.attack.quakes_per_spot
    left = count
    groups = QUAKE_SPOTS if count is None else max(1, -(-count // per))
    for group in range(groups):
        spot = next(spots)
        taps = (
            per if left is None else (left if group == groups - 1 else min(per, left))
        )
        game.tap(*card.center)
        _wait(game, cfg, 0.1, SETTLE)
        game.tap_many(
            [spot] * taps,
            jitter=3,
            pause=max(SPELL_GAP, QUAKE_GAP) if _rhythm(cfg) else QUAKE_GAP,
        )
        _wait(game, cfg, 0.3, SETTLE)
        if left is None:
            log.info("Earthquakes: %d on %s", taps, spot)
        else:
            left -= taps
            went = taps - _top_up_quakes(game, card, spot, left, taps, cfg)
            log.info("Earthquakes: %d of %d on %s", went, taps, spot)
        # (a known count was just checked on a screen taken after the taps)
        if (left is not None and left <= 0) or armybar.is_spent(
            game.screen if left is not None else game.refresh(), card, cfg.bar
        ):
            return


QUAKE_GAP = (
    0.12  # s between Earthquakes on one spot at the least: taps on one spot closer than
)
# that, the game took some as one (issue 28: 2 or 3 of 4 went down)
QUAKE_TOP_UPS = 2  # times the Earthquakes a spot missed are tapped again


def _settled_count(game: Game, card: Card, cfg: Config) -> int | None:
    """The card's count once it reads the same twice running (the number
    can lag the last spell by a moment), or ``None`` if it won't settle or
    can't be read."""
    first = read_count(game, card, cfg)
    for _ in range(3):
        game.wait(0.25, exact=True)
        game.refresh()
        now = read_count(game, card, cfg)
        if now == first:
            return now
        first = now
    return None


def _top_up_quakes(
    game: Game, card: Card, spot: Point, left: int, taps: int, cfg: Config
) -> int:
    """After ``taps`` Earthquakes on ``spot``: the card should hold ``left``.
    Any it still holds beyond that didn't go down, so they're tapped there
    again, slower, a few times at most; never more than the spot was meant
    to get (the rest are the next spot's). Returns how many still didn't go."""
    missing = 0
    for attempt in range(QUAKE_TOP_UPS + 1):
        if armybar.is_spent(game.refresh(), card, cfg.bar):
            return 0  # all gone (no count to read on a spent card)
        now = read_count(game, card, cfg)
        if (
            now is not None and now > left
        ):  # (a count still catching up reads high, never low)
            now = _settled_count(game, card, cfg)
        if now is None or now <= left:
            return (
                0 if now is not None else missing
            )  # all went down, or there's no telling
        missing = min(now - left, taps)
        if attempt == QUAKE_TOP_UPS:
            break
        log.info(
            "Earthquakes: %d of %d didn't go down on %s; again", missing, taps, spot
        )
        game.tap(*card.center)
        _wait(game, cfg, 0.15, SETTLE)
        game.tap_many([spot] * missing, jitter=3, pause=QUAKE_GAP * 2)
        _wait(game, cfg, 0.3, SETTLE)
    log.warning("Earthquakes: %d of %d still didn't go down on %s", missing, taps, spot)
    return missing


FUNNEL_TROOPS = (
    2  # funnel "troops": this many units of the first troop card at each end
)
FUNNEL_WAIT = 6.0  # s for the funnel to clear the outside before the main army goes in
HERO_LEAD_REACH = 0.7  # push_lead "heroes": the heroes this many FRONT_REACHes either way of the troops' drop,
# close enough to clear what stands right in front of it (FUNNEL_REACH's ends left that to the troops, who
# then went round the base after it)
# s for the leading heroes to clear the front before the Earthquakes and the troops. (24 Dec, 45 battles each: 70%
# damage at 3 s, 61% at 10 s: the heroes, alone that long, were half dead before the army came.)
HERO_LEAD_WAIT = 3.0


WARDEN_BUTTON = (
    0.72,
    0.87,
)  # the green walk/fly button on his card (before he's out): across, down, in card shares


def set_warden_mode(
    game: Game, cfg: Config, cards: list[Card], singles: list[Card]
) -> None:
    """Before anyone goes down: the Grand Warden walks or flies as
    ``warden_mode`` says ("auto": as the army does: 30 Nov, he walked behind
    an air army). The green button on his card opens a picker of the two;
    the one wanted is picked (picking it again changes nothing, so his mode
    needn't be read first). Not found there, the picker is shut again."""
    how = cfg.attack.warden_mode
    if how == "off" or not singles:
        return
    want = how
    if how == "auto":
        want = army_kind(
            game,
            cards,
            {c: read_count(game, c, cfg) for c in cards if c.kind == "troop"},
        )
    if want is None:
        return
    warden = warden_card(game, singles)
    if warden is None or not game.vision.library.has(WARDEN_PICKS[want]):
        return
    w, h = warden.right - warden.left, warden.bottom - warden.top
    button = (
        warden.left + round(WARDEN_BUTTON[0] * w),
        warden.top + round(WARDEN_BUTTON[1] * h),
    )
    game.tap(*button)
    _wait(game, cfg, 0.6, SETTLE)
    at = warden_pick(game, game.refresh(), warden, want)
    if at is None:
        log.warning(
            "Grand Warden: the walk/fly picker didn't show him %s: left as he is",
            "flying" if want == "air" else "walking",
        )
        game.tap(*button)  # (shut it again, if it opened)
        _wait(game, cfg, 0.4, SETTLE)
        return
    game.tap(*at)
    _wait(game, cfg, 0.4, SETTLE)
    log.info(
        "Grand Warden: set to %s, %s",
        "fly" if want == "air" else "walk",
        f"as the {want} army" if how == "auto" else "as the settings say",
        extra=diag.links(("Grand Warden", "attack.warden_mode")),
    )


def open_funnel(
    game: Game,
    cfg: Config,
    ends: tuple[Point, Point],
    troops: list[Card],
    singles: list[Card],
    counts: dict[Card, int | None],
    fallback: Iterator[Point],
    how: str | None = None,
    wait: float = FUNNEL_WAIT,
) -> list[Card] | None:
    """Before the main army: a few units at each end of the way in, to clear
    the buildings outside it, so the army behind them walks straight in
    rather than round the base. "troops": FUNNEL_TROOPS of the first troop
    card at each end (taken off its count); "heroes": every hero but the
    Grand Warden (he stays with the main army), shared between the ends.
    Then ``wait`` s for them to get at it. Returns the heroes that went
    (None: there was no hero to send). A hero the game refuses at an end is
    tried again further and further out from it."""
    how = how or cfg.attack.funnel
    went: list[Card] = []
    began = None  # when the troops went
    if how == "heroes":
        warden = warden_card(game, singles)
        heroes = [c for c in singles if c.kind == "single" and c is not warden]
        if not heroes:
            return None
        log.info(
            "Funnel: %d hero(es) at the ends of the way in, %s and %s%s",
            len(heroes),
            ends[0],
            ends[1],
            "; the Grand Warden stays with the army" if warden else "",
        )
        # (The front's own points were no better than its ends: 24 Dec, every hero refused in 6 of 350.)
        home = (
            fallback
            if isinstance(fallback, DeployPoints) and cfg.attack.hero_step_out > 0
            else None
        )
        went = place_singles(
            game,
            heroes,
            itertools.cycle(ends),
            cfg,
            None if home else fallback,
            home=home,
        )
    elif how == "troops" and troops:
        card = troops[0]
        log.info(
            "Funnel: %d troop(s) at each end of the way in, %s and %s",
            FUNNEL_TROOPS,
            ends[0],
            ends[1],
        )
        deploy_taps(
            game,
            card,
            iter([ends[0]] * FUNNEL_TROOPS + [ends[1]] * FUNNEL_TROOPS),
            2 * FUNNEL_TROOPS,
            cfg,
        )
        began = game.clock()
        had = counts.get(card)
        left = _left_after(game, card, had, 2 * FUNNEL_TROOPS, cfg)
        if had and left == had:
            # (24 Dec: both ends inside the red line, in 6 of 35 funnels: 9 s waited for no one)
            log.info("Funnel: the game took no troop at either end; going on")
            return []
        if had:
            counts[card] = max(had - 2 * FUNNEL_TROOPS, 0) if left is None else left
        went = [card]
    if went:
        _wait(
            game,
            cfg,
            wait if began is None else max(0.0, wait - (game.clock() - began)),
            SETTLE,
        )
    return [c for c in went if c.kind == "single"]


def _left_after(
    game: Game, card: Card, had: int | None, taps: int, cfg: Config
) -> int | None:
    """What ``card``, which held ``had``, still holds after ``taps`` taps:
    more than they should have left only once read twice the same (its count
    can lag the taps). None when it can't be told."""
    if not had:
        return None
    _wait(game, cfg, 0.3, SETTLE)
    game.refresh()
    left = read_count(game, card, cfg)
    if left is not None and left > had - taps:
        left = _settled_count(game, card, cfg)
    return None if left is None else min(left, had)


def quakes_ready(game: Game, cfg: Config, fits: bool | None = None) -> bool:
    """Earthquakes to cast first, on the troops' way in: chosen, on show on
    the bar's first screenful (a bar that scrolls shows its spells last), and
    enough to open a wall (``quakes_per_spot``; a count not read is taken as
    enough). ``fits``: whether the whole bar is on show, if that's known."""
    acfg = cfg.attack
    game.quake_screen = (
        0  # (screens the bar is swiped on to reach them: 0, on show at the start)
    )
    if acfg.spells not in QUAKE_SPELLS or acfg.quake_aim != "path":
        return False
    quakes = quake_cards(game, [c for c in _bar_cards(game, cfg) if c.kind == "spell"])
    counts = [read_count(game, c, cfg) for c in quakes]
    if not quakes:
        # A big army: the bar scrolls, and its spells are on its last screen.
        game.quake_screen, counts = far_quakes(game, cfg, fits)
        if not game.quake_screen:
            log.info("Earthquakes: none brought: the troops go in as usual")
            return False
        log.info(
            "Earthquakes: on screen %d of the bar: cast from there first, then the bar goes back to "
            "its start",
            game.quake_screen + 1,
        )
    if None not in counts and sum(counts) < acfg.quakes_per_spot:
        log.info(
            "Earthquakes: only %d, too few to open a wall: the troops go in as usual",
            sum(counts),
        )
        game.quake_screen = 0
        return False
    return True


def far_quakes(
    game: Game, cfg: Config, fits: bool | None = None
) -> tuple[int, list[int | None]]:
    """The Earthquakes past the screen's edge on a bar that scrolls: how many
    swipes on they are (0 if they aren't anywhere) and their counts. The bar
    is swiped back to its start after. ``fits``: as :func:`quakes_ready`'s."""
    if bar_fits(game, cfg) if fits is None else fits:
        return 0, []
    found: tuple[int, list[int | None]] = (0, [])
    for swipes in range(1, BAR_PAGES):
        if not scroll_bar(game, cfg):
            if swipes == 1:
                return found  # (it doesn't scroll: nothing past the edge)
            break
        quakes = quake_cards(
            game, [c for c in _bar_cards(game, cfg) if c.kind == "spell"]
        )
        if quakes:
            found = (swipes, [read_count(game, c, cfg) for c in quakes])
            break
    rewind_bar(game, cfg)
    return found


def cast_far_quakes(game: Game, cfg: Config, spots: Iterator[Point]) -> bool:
    """The Earthquakes on a later screen of the bar (:func:`far_quakes`),
    cast before anyone goes down; then the bar goes back to its start, where
    the troops are. True if any were cast."""
    for _ in range(game.quake_screen):
        if not scroll_bar(game, cfg):
            break
    quakes = quake_cards(game, [c for c in _bar_cards(game, cfg) if c.kind == "spell"])
    for card in quakes:
        cast_quakes(game, card, spots, read_count(game, card, cfg), cfg)
    rewind_bar(game, cfg)
    return bool(quakes)


SPELL_BURST = 11  # taps in one go when a spell card's count can't be read
SPELL_GAP = 0.06  # human-like: about this long between one spell and the next (else as quick as it goes)


def cast_burst(game: Game, card: Card, spot: Point, taps: int, cfg: Config) -> None:
    """``taps`` spells from ``card`` on ``spot``, one right after another."""
    game.tap(*card.center)
    _wait(game, cfg, 0.1, SETTLE)
    if _rhythm(cfg):  # spells one after another, not all in one instant
        pause = _burst(game, cfg, taps, SPELL_GAP)
        game.note("battle_rhythm", SPELL_GAP * (taps - 1), SPELL_GAP * (taps - 1))
    else:
        pause = 0.0
        game.note(
            "battle_rhythm",
            SPELL_GAP * (taps - 1) + human.pauses_extra(taps, SPELL_GAP),
        )
    game.tap_many([spot] * taps, jitter=4, pause=pause)
    _wait(game, cfg, 0.3, SETTLE)


def cast_together(
    game: Game, card: Card, spot: Point, count: int | None, cfg: Config
) -> None:
    """Every spell on ``card`` at once, on one spot: one burst of as many
    taps as the card holds, then more only if some are left."""
    cast_burst(game, card, spot, count or SPELL_BURST, cfg)
    if not armybar.is_spent(game.refresh(), card, cfg.bar):
        deploy_card(game, card, itertools.repeat(spot), cfg)


def _spell_burst(game: Game, card: Card, spot: Point, taps: int, cfg: Config) -> None:
    """``taps`` spells from ``card`` on one spot."""
    game.tap(*card.center)
    _wait(game, cfg, 0.1, SETTLE)
    if _rhythm(cfg):  # spells one after another, not all in one instant
        pause = _burst(game, cfg, taps, SPELL_GAP)
        game.note("battle_rhythm", SPELL_GAP * (taps - 1), SPELL_GAP * (taps - 1))
    else:
        pause = 0.0
        game.note(
            "battle_rhythm",
            SPELL_GAP * (taps - 1) + human.pauses_extra(taps, SPELL_GAP),
        )
    game.tap_many([spot] * taps, jitter=4, pause=pause)
    _wait(game, cfg, 0.3, SETTLE)


AIR_DEFENSES_EXPECTED = 3  # a base worth attacking has four: with fewer found, its picture is kept to cut more from


FEW_AIR_DEFENSES_SCREENS = Path("screens/air_defenses")


ZAP_VOLLEY = 3


ZAP_MOST = (
    6  # Lightnings on one Air Defense at most (further on, the rest go on the next)
)


ZAP_LAND = (
    1.8  # s from the last tap until the bolts have struck and their flash is gone
)
ZAP_STANDS = 0.72  # likeness to its look before the first Lightning (standing: 0.79 and up, rubble: 0.63 at most)


def zap_air_defenses(
    game: Game,
    cfg: Config,
    card: Card,
    count: int | None,
    air: list[Point],
    front: Point,
) -> int:
    """An air army's Lightning: on one Air Defense after the other, the
    ones nearest ``front`` (where the troops go in) first, each until it's
    down. Returns the spells left on the card (0: it's spent, or as good as)."""
    left = count or SPELL_BURST
    down = 0
    before, size = game.screen, game.vision.building_size or 1.0
    for spot in sorted(air, key=lambda a: math.dist(a, front)):
        on_it, stands = 0, True
        while stands and left > 0 and on_it < ZAP_MOST:
            taps = min(ZAP_VOLLEY if not on_it else 1, left)
            _spell_burst(game, card, buildings.ground_of(spot, size), taps, cfg)
            on_it += taps
            _wait(game, cfg, ZAP_LAND, SETTLE)
            if armybar.is_spent(game.refresh(), card, cfg.bar):
                left = 0
            else:
                read = read_count(game, card, cfg)
                left = read if read is not None and read < left else left - taps
            likeness = buildings.likeness_to(before, game.screen, spot, size)
            stands = likeness >= ZAP_STANDS
            log.debug(
                "Air Defense at %s after %d Lightning(s): likeness %.2f, %d left",
                spot,
                on_it,
                likeness,
                left,
            )
        down += not stands
        log.info(
            "Lightning: %d on the Air Defense at %s: %s",
            on_it,
            spot,
            "still up" if stands else "down",
        )
        if left <= 0:
            break
    log.info(
        "Lightning: %d of the %d Air Defenses found are down, %d spell(s) left",
        down,
        len(air),
        left,
    )
    return max(left, 0)


AIR_DEFENSES_MOST = 4  # no base has more
# Where the rest are when fewer show: how far the map is pulled (a share of the screen's height, down the
# screen), and which part of the screen shows something new then (from, to). On a wide phone a base's
# bottom corner lies behind the troop bar and the buttons above it (Boost: a tap there would press one
# before the battle begins), and its top one past the screen's edge.
OUT_OF_VIEW = (("the troop bar", -0.3, (0.25, 1.0)), ("the top edge", 0.2, (0.0, 0.4)))

SAME_BUILDING = 40  # px: a place this near one already known, the map's move taken off, is the same building


def zap_out_of_view(
    game: Game,
    cfg: Config,
    card: Card,
    left: int,
    air: list[Point],
    front: Point,
    troop: Card,
) -> int:
    """The Lightnings ``left`` after the Air Defenses in view (``air``), on those out of it: the map is
    pulled over to show them, and put back. ``troop``: a card that casts nothing when a finger drags the
    map. Returns the spells left."""
    w, h = game.size
    known = list(air)
    for behind, pull, (top, bottom) in OUT_OF_VIEW:
        if left < ZAP_VOLLEY or len(known) >= AIR_DEFENSES_MOST:
            break
        game.tap(*troop.center)
        with game.dragged_view(0, round(pull * h)) as moved:
            if moved is None:
                log.info(
                    "Lightning: can't tell how far the map moved to show what's behind %s",
                    behind,
                )
                continue
            dx, dy = moved
            seen = _air_defenses_on(
                game, cfg, Rect(0, round(top * h), w, round((bottom - top) * h))
            )
            new = [
                (x, y)
                for x, y in seen
                if all(math.dist((x - dx, y - dy), a) > SAME_BUILDING for a in known)
            ]
            log.info("Lightning: %d more Air Defense(s) behind %s", len(new), behind)
            if new:
                left = zap_air_defenses(
                    game, cfg, card, left, new, (front[0] + dx, front[1] + dy)
                )
                known += [(x - dx, y - dy) for x, y in new]
                game.tap(*troop.center)
    return left


RIM_FINGERS = 2  # league spells: this many go down together, as with two fingers
RIM_PACE = (0.06, 0.14)  # s between one pair and the next, at random
RIM_GAP = 0.04  # s between the two fingers of a pair


def cast_round_rim(
    game: Game,
    card: Card,
    edges: dict[str, list[Point]],
    center: Point | None,
    count: int | None,
    cfg: Config,
    reach: float = RIM_REACH,
    sides: list[str] | None = None,
) -> None:
    """Every spell on ``card`` (the Totems of a league bonus battle) evenly
    round the base's outer part, two at a time as with two fingers, a
    short pause between pairs: quick, not a burst in one blink. ``reach``:
    how far out (0: the middle, 1: the deploy line); ``sides``: along those
    sides only (see :func:`rim_points`)."""
    taps = count or SPELL_BURST
    width = game.screen.shape[1] if game.screen is not None else None
    spots = clear_of_bar(
        rim_points(edges, center, taps, game.rng, reach, width, sides), game, cfg
    )
    game.tap(*card.center)
    _wait(game, cfg, 0.1, SETTLE)
    for i in range(0, len(spots), RIM_FINGERS):
        game.tap_many(spots[i : i + RIM_FINGERS], jitter=4, pause=RIM_GAP)
        if i + RIM_FINGERS < len(spots):
            game.wait(game.rng.uniform(*RIM_PACE), exact=True)
    _wait(game, cfg, 0.3, SETTLE)
    if not armybar.is_spent(game.refresh(), card, cfg.bar):
        deploy_card(
            game,
            card,
            itertools.cycle(
                clear_of_bar(
                    rim_points(
                        edges, center, max(taps, 4), game.rng, reach, width, sides
                    ),
                    game,
                    cfg,
                )
            ),
            cfg,
        )


RAGE_BEFORE = 0.35  # the very first goes this far in just before the troops do: they run through it


def cast_one(game: Game, card: Card, spot: Point, cfg: Config) -> None:
    """One spell from ``card`` on ``spot`` (the card keeps the rest)."""
    game.tap(*card.center)
    _wait(game, cfg, 0.1, SETTLE)
    game.tap(*spot, jitter=4)
    _wait(game, cfg, 0.2, SETTLE)


def cast_at(
    game: Game,
    card: Card,
    spot: Point | None,
    edges: dict[str, list[Point]],
    center: Point | None,
    count: int | None,
    cfg: Config,
) -> None:
    """Every spell on ``card`` on ``spot``, or (None) round the base's outer part."""
    if spot is None:
        cast_round_rim(game, card, edges, center, count, cfg)
    else:
        cast_together(game, card, spot, count, cfg)


def cast_due(game: Game, cfg: Config) -> None:
    """Cast the later spells whose time has come (a Heal: or a hero on the
    field is hurt). Looked at while the battle plays on."""
    later = getattr(game, "later_spells", None)
    if not isinstance(later, list) or not later:
        return
    now = game.clock()
    raged = False
    for spell in list(later):
        if spell.one and raged:
            continue  # (one Rage a look: two due at once, late, would land on top of each other)
        if spell.role == roles.REVIVE:
            revive(game, cfg, spell)
            continue
        hurt = None
        # (a Heal one at a time: a hurt hero brings the next one sooner, but not before the last one has run out)
        spaced = (
            spell.one
            and now - getattr(game, "one_cast_at", {}).get(spell.role, -HEAL_GAP)
            < HEAL_GAP
        )
        if (
            spell.role in roles.HURT
            and spell.heroes
            and game.screen is not None
            and not spaced
        ):
            hurt = next(
                (
                    h
                    for h in (armybar.hero_health(game.screen, c) for c in spell.heroes)
                    if h is not None and h <= roles.HEAL_HURT
                ),
                None,
            )
        if (
            spell.role in roles.FROZEN
            and now - getattr(game, "frozen_at", -roles.FROZEN_GAP) < roles.FROZEN_GAP
        ):
            continue  # (the last Freeze or Ice Block still holds: this one freezes the next stretch after it)
        if now >= spell.due or hurt is not None:
            if spell.name:
                busy = getattr(
                    game, "abilities_waiting", False
                )  # (their cards mustn't move meanwhile)
                card = refind_card(game, cfg, spell, scroll=not busy)
                if card is None and busy:
                    continue  # not on show: looked for again once the abilities are out
                if card is None:
                    later.remove(spell)
                    log.info(
                        "%s Spell: its card wasn't found on the bar any more",
                        spell.role.capitalize(),
                    )
                    continue
                for (
                    other
                ) in later:  # (the card's other spells, one at a time: where it is now)
                    if other.card is spell.card or other is spell:
                        other.card, other.page = (
                            card,
                            getattr(game, "bar_page", other.page),
                        )
            later.remove(spell)
            if spell.role in roles.FROZEN:
                game.frozen_at = now
            if spell.one and spell.spot is not None:
                if spell.role == roles.PUSH:
                    log.info(
                        "Rage ahead of the troops: one on %s",
                        spell.spot,
                        extra=diag.links(
                            ("Rage ahead of the troops", "attack.rage_ahead")
                        ),
                    )
                else:
                    log.info(
                        "%s Spell, one on %s, following the troops%s",
                        spell.role.capitalize(),
                        spell.spot,
                        f" (a hero is hurt: {hurt:.0%})"
                        if hurt is not None and now < spell.due
                        else "",
                    )
                cast_one(game, spell.card, spell.spot, cfg)
                raged = True
                if not isinstance(getattr(game, "one_cast_at", None), dict):
                    game.one_cast_at = {}
                game.one_cast_at[spell.role] = now
                rest = [
                    s
                    for s in later
                    if s.one and s.role == spell.role and s.role in roles.HURT
                ]
                for k, other in enumerate(sorted(rest, key=lambda s: s.due), start=1):
                    other.due = max(
                        other.due, now + k * HEAL_GAP
                    )  # (one brought sooner: the rest keep their gaps)
                continue
            log.info(
                "%s Spell %s%s",
                spell.role.capitalize(),
                f"now a hero is hurt ({hurt:.0%})"
                if hurt is not None and now < spell.due
                else "on its time",
                f", on {spell.spot}"
                if spell.spot is not None
                else ", round the base with the troops",
            )
            cast_at(
                game,
                spell.card,
                spell.spot,
                spell.edges,
                spell.center,
                spell.count,
                cfg,
            )


HERO_LIKE = 0.75  # a card is a hero when its picture (in grey: a fallen card is too) matches this well...
HERO_MARGIN = 0.2  # ...and better by this than any other hero's (seen 12 Dec: 0.95-0.99 against 0.43 at most)
HERO_TITLES = {
    "king": "Barbarian King",
    "queen": "Archer Queen",
    "warden": "Grand Warden",
    "champion": "Royal Champion",
    "prince": "Minion Prince",
    "duke": "Dragon Duke",
}
REVIVE_TRIES = 3  # taps of a Revive that bring no one back before it's given up on
REVIVE_SETTLE = (
    1.2  # s at most for a revived hero's card to light again (it flashes green first)
)
REVIVE_SELECT = 0.5  # s at most for the Revive's card to show selected
REVIVE_LOOK = 0.15  # s between looks for either
REVIVE_AGAIN = 3.0  # s before a Revive the game wouldn't select is tried again


def name_heroes(
    screen: np.ndarray, cards: list[Card], pictures: dict[str, list[np.ndarray]]
) -> dict[str, Card]:
    """Which hero's card each of ``cards`` is, by its picture. Any card but a
    spell: a placed Dragon Duke's card is taken for a troop's (12 Dec)."""
    best: dict[str, tuple[float, Card]] = {}
    for card in cards:
        if card.kind == "spell":
            continue
        scores = sorted(
            (
                (hero_likeness(screen, card, pics), hero)
                for hero, pics in pictures.items()
            ),
            reverse=True,
        )
        if not scores:
            continue
        top, hero = scores[0]
        if (
            top >= HERO_LIKE
            and top - (scores[1][0] if len(scores) > 1 else 0.0) >= HERO_MARGIN
            and top > best.get(hero, (0.0, card))[0]
        ):
            best[hero] = (top, card)
    return {hero: card for hero, (_, card) in best.items()}


def note_heroes(game: Game, cards: list[Card]) -> None:
    """While the Clan Games are played, which heroes the battle has (a
    challenge may ask for one). Looked at before they go out and after: a
    card's art changes then, and the pictures are of one or the other."""
    if getattr(game, "note_wanted", False) and cards and game.screen is not None:
        game.heroes_out |= set(name_heroes(game.screen, cards, hero_pictures(game)))


def _seen(
    game: Game, cfg: Config, what: Callable[[np.ndarray], bool], seconds: float
) -> bool:
    """Look until ``what`` shows on the screen, ``seconds`` at most."""
    for _ in range(max(1, round(seconds / REVIVE_LOOK))):
        _wait(game, cfg, REVIVE_LOOK, SETTLE)
        if what(game.refresh()):
            return True
    return False


def revive(game: Game, cfg: Config, spell: LaterSpell) -> None:
    """:func:`_revive_one` until no hero is down, or the Revives are spent."""
    for _ in HEROES:
        if not _revive_one(game, cfg, spell) or spell not in game.later_spells:
            return


def _air_defenses_on(
    game: Game, cfg: Config, region: Rect | None = None
) -> list[Point]:
    """The Air Defenses on the screen, but for those under the game's own
    buttons (a tap there would press the button)."""
    h, w = game.screen.shape[:2]
    covered = [Rect.from_list(r).resolve(w, h) for r in cfg.zone.exclude]
    found = buildings.air_defenses(game.vision, game.screen, region)
    size = game.vision.building_size or 1.0
    taps = [(place, buildings.ground_of(place, size)) for place in found]
    return [
        p
        for p, (x, y) in taps
        if not any(r.x <= x < r.x + r.w and r.y <= y < r.y + r.h for r in covered)
    ]


def air_defenses(game: Game, cfg: Config, troops: list[Card]) -> list[Point] | None:
    """For Lightning, the Air Defenses on show. None unless most of the
    ``troops`` cards are air troops."""
    kind = army_kind(game, troops)
    if kind != "air":
        log.info(
            "Lightning: not aimed at the Air Defenses (the army is %s)",
            kind or "not known to be an air army",
        )
        return None
    found = _air_defenses_on(game, cfg)
    if len(found) < AIR_DEFENSES_EXPECTED:
        from farmbot.tasks.village import _keep_screen

        log.info(
            "Lightning: %d Air Defense(s) found on this base (its picture is kept in %s)",
            len(found),
            FEW_AIR_DEFENSES_SCREENS,
        )
        _keep_screen(FEW_AIR_DEFENSES_SCREENS, game.screen)
    return found


def _revive_one(game: Game, cfg: Config, spell: LaterSpell) -> bool:
    """A Revive Spell: once a hero it's for (``revive_heroes``; none picked:
    any) has fallen, its card, then the fallen hero's card on the bar. One
    spell each fall, while the card holds any. Tested live 12 Dec (Max): the
    King's grey card flashed green, then lit with his health bar.

    A fallen hero's card is grey and no longer found as a card, so where each
    hero's card is gets read while they're lit, a screenful of the bar at a
    time, and kept. After a revive the spell may stay selected: it isn't
    tapped again then, and the fallen's cards are lit (``hero_down``). True
    if one was brought back."""
    screen = game.screen
    if screen is None or game.clock() < spell.not_before:
        return False
    page = getattr(game, "bar_page", 0)
    known = getattr(game, "hero_cards", None)
    if not isinstance(known, dict):
        game.hero_cards = known = {}
    pictures = None
    if not known.get(page):
        pictures = hero_pictures(game)
        known[page] = name_heroes(screen, armybar.find_cards(screen, cfg.bar), pictures)
        unknown = [
            HERO_TITLES[h] for h in cfg.attack.revive_heroes if h not in pictures
        ]
        if unknown and not getattr(game, "revive_warned", False):
            game.revive_warned = True
            log.warning(
                "Revive Spells: no card picture of the %s (%s/<hero>.png): they can't be told on the bar",
                ", ".join(unknown),
                roles.HERO_DIR,
                extra=diag.links(("Revive Spells bring back", "attack.revive_heroes")),
            )
        if known[page]:
            log.info(
                "Heroes on the bar: %s",
                ", ".join(
                    f"{HERO_TITLES[h]} at x={c.left}" for h, c in known[page].items()
                ),
            )
    wanted = cfg.attack.revive_heroes or HEROES
    selected = spell.page == page and armybar.is_selected(screen, spell.card)
    fallen = next(
        (
            h
            for h in wanted
            if h in known[page]
            and armybar.hero_down(screen, known[page][h], cfg.bar, lit=selected)
        ),
        None,
    )
    if fallen is None:
        return False
    hero = known[page][fallen]
    pictures = pictures or hero_pictures(game)
    if hero_likeness(screen, hero, pictures.get(fallen, [])) < HERO_LIKE:
        known.pop(
            page
        )  # (the bar moved under it: a reward's card came in) read again next look
        return False
    card = (
        refind_card(game, cfg, spell, scroll=False)
        if spell.name and not selected
        else spell.card
    )
    if card is None:
        return False  # (on another screenful: the hero's card would scroll away; looked for again next time)
    if card is not spell.card:
        spell.card, spell.page = card, page
    if not selected:
        game.tap(*card.center)
        selected = _seen(
            game, cfg, lambda now: armybar.is_selected(now, card), REVIVE_SELECT
        )
    if not selected:
        # 12 Dec, Max: the Duke and the Warden, alive, their cards grey from their abilities and their bars
        # nearly empty, were read as fallen; the game didn't select the Revive (no one down), and a tap on
        # the Duke's card only said "You have used the ability already!". Not tapped: looked at again soon.
        log.debug(
            "Revive Spell: the game didn't select it; the %s isn't down after all",
            HERO_TITLES[fallen],
        )
        spell.not_before = game.clock() + REVIVE_AGAIN
        return False
    log.info(
        "Revive Spell: the %s has fallen; bringing them back by their card",
        HERO_TITLES[fallen],
        extra=diag.links(("Revive Spells bring back", "attack.revive_heroes")),
    )
    game.tap(*hero.center)
    back = _seen(
        game,
        cfg,
        lambda now: (
            not armybar.hero_down(now, hero, cfg.bar, armybar.is_selected(now, card))
        ),
        REVIVE_SETTLE,
    )
    if not back:
        spell.tries += 1
        log.warning(
            "Revive Spell: the %s is still down after it (%d of %d tries)",
            HERO_TITLES[fallen],
            spell.tries,
            REVIVE_TRIES,
        )
    else:
        spell.tries = 0
        if spell.count is not None:
            spell.count -= 1
    if (
        spell.tries >= REVIVE_TRIES
        or spell.count == 0
        or armybar.is_spent(game.screen, card, cfg.bar)
    ):
        game.later_spells.remove(spell)
    return back


def refind_card(
    game: Game, cfg: Config, spell: LaterSpell, scroll: bool = True
) -> Card | None:
    """The card of a later spell on a bar that scrolls, found again by its
    picture: on show now, or (``scroll``) a screenful back or on. After a
    scroll, the heroes the later spells watch are found again too."""
    known = getattr(game, "unit_pictures", None) or {}
    if (
        spell.name == roles.REVIVE_NAME
        and spell.name not in known
        and game.vision.library.has(REVIVE_CARD)
    ):
        known = {
            **known,
            spell.name: [p for _, p in game.vision.library.get(REVIVE_CARD)],
        }

    def look() -> Card | None:
        screen = game.refresh()
        cards = [c for c in armybar.find_cards(screen, cfg.bar) if c.kind == "spell"]
        if spell.page == getattr(game, "bar_page", -1) and not any(
            min(c.right, spell.card.right) - max(c.left, spell.card.left) > 0
            for c in cards
        ):
            # Where it was, the bar not moved since: a card that's still selected after one of its spells
            # (a white frame, raised) isn't found by its frame (7 Dec: Max's second Heal never went).
            cards.append(spell.card)
        found = roles.identify(screen, cards, known)
        return next((c for c in cards if found.get(c) == spell.name), None)

    card = look()
    if card is not None or not scroll:
        return card
    moved = False
    # Toward the screenful it was seen on first (the bar may have gone back a screenful for the heroes'
    # abilities since); with nothing to go by, back first, from where the deploying ended.
    on = spell.page > getattr(game, "bar_page", 0)
    for forward in (on, not on):
        for _ in range(BAR_PAGES):
            if not scroll_bar(game, cfg, forward=forward):
                break
            moved = True
            card = look()
            if card is not None:
                break
        if card is not None:
            break
    if moved:
        heroes = abilities_to_fire(_placed_on_show(game, cfg))
        for other in getattr(game, "later_spells", []):
            other.heroes = list(heroes)
    return card


Rescue = Callable[[], "tuple[Iterator[Point], Iterator[Point] | None] | None"]


def deploy_card(
    game: Game,
    card: Card,
    points: Iterator[Point],
    cfg: Config,
    fallback: Iterator[Point] | None = None,
    count: int | None = None,
    rescue: Rescue | None = None,
    keep: int = 0,
) -> bool | None:
    """Select ``card`` and deploy until it greys out. True if it emptied,
    False if it was still deploying when its batches ran out, ``None`` if
    the game wouldn't take any more of it. If the game refuses ``points``,
    the ``fallback`` points are tried. ``count``: its units, when read (big
    cards get more batches). ``rescue``: asked once, the first time a
    batch goes nowhere: new points and fallback points to carry on with
    (the view turned out zoomed in, and was zoomed out), or None. ``keep``:
    that many units stay on the card for a later wave (True once only they
    are left); a card whose count can't be read goes out whole.

    A batch is never more taps than the card has units left (its count is
    read again after each one), so the last units don't come with spare
    taps that would drop whatever the game selects once the card is empty."""
    acfg = cfg.attack
    if card.kind in (
        "single",
        "siege",
        "castle",
    ):  # one deployment, including standalone Castle troops
        return place_single(game, card, points, cfg, fallback)
    stalled = 0
    progressed = False  # any of it went out
    before = game.refresh()
    left = count or read_count(game, card, cfg)
    # "Hold to deploy": a big card goes down in a mix of held fingers and bursts of taps.
    round_sides = isinstance(points, DeployPoints) and points.all_round
    holding = (
        card.kind == "troop"
        and isinstance(points, DeployPoints)
        and not round_sides
        and game.uses("hold_deploy")
    )
    if keep:
        round_sides = holding = (
            False  # (a held finger or a round of every side could send the ones kept)
        )
        keep = keep if left else 0
    batches = batches_for(left, cfg)
    for _ in range(batches):
        if keep and left and left <= keep:
            return True
        game.tap(*card.center)
        _wait(game, cfg, 0.15, SETTLE)
        if (
            holding
            and left
            and left >= human.HOLD_FROM
            and game.hold_misses < HOLD_MISSES
            and game.rng.random() < human.HOLD_SHARE
        ):
            now = hold_out(game, card, points, cfg, left)
            if now is None:
                return True  # all of it went
            if now < left:
                left, progressed, stalled = now, True, 0
                before = game.refresh()
                continue
            holding = (
                False  # nothing went: taps from here (they show which side is refused)
            )
        size = human.batch(game.rng, acfg.taps_per_batch, _rhythm(cfg))
        if round_sides and left:
            size = max(
                size, left
            )  # league bonus farming: the whole card in one go, round every side
        taps = min(size, left - keep) if left else size
        went_round = round_sides
        if round_sides:
            side, batch = (
                None,
                points.round(taps),
            )  # every side in turn, a tap each: round the whole base
        elif isinstance(points, DeployPoints):
            side, batch = points.take(taps)
        else:
            side, batch = None, [next(points) for _ in range(taps)]
        game.tap_many(batch, jitter=3, pause=_burst(game, cfg, taps, acfg.tap_delay))
        _wait(game, cfg, 0.3, SETTLE)
        after = game.refresh()
        if took_reward(game, cfg):
            after = (
                game.refresh()
            )  # (the pick leaves no screen held: place_reward_troops clears it)
        if armybar.is_spent(after, card, cfg.bar):
            game.bursts_landed = True
            _landed(points, side, went_round)
            return True
        # The count on the card changes as units go out; if it stays the
        # same, the game refused that side's points: the side is dropped,
        # and once there's none left to drop, twice in a row means the game
        # is rejecting our points.
        now = read_count(game, card, cfg)
        went = armybar.card_changed(before, after, card) or (
            now and left and now < left
        )
        if not went and side is not None:
            points.back(side, taps)
        if not went and rescue is not None:
            fresh, rescue = rescue(), None
            if fresh is not None:
                points, fallback = fresh
                stalled = 0
                before = game.refresh()
                continue
        if round_sides and taps and left and now and (left - now) < taps * ROUND_LANDED:
            # Some sides' points are in the red area (a base that fills the map): a side at a
            # time from here, so the refused ones show up and are dropped.
            round_sides = False
        if went:
            stalled, progressed = 0, True
            game.bursts_landed = True  # (taps get through: a later stall is refused points, not lost taps)
            _landed(points, side, went_round)
            if side is not None:
                points.went(side, batch, (left - now) if now and left else len(batch))
            # Unread, it's at most the taps fewer (some may have been refused).
            left = now or (max(left - taps, 1) if left else None)
        elif side is not None and (
            points.redraw(side, after, cfg)
            or points.further(acfg.hero_step_out, _map_check(game, cfg))
            or points.refused(side)
        ):
            continue  # before stays: nothing changed
        else:
            stalled += 1
        if stalled and battle_over(game, cfg):
            log.info("The battle is over: card at x=%d keeps its units", card.left)
            return None
        if stalled >= 2:
            # Heroes go down with single taps, troops and spells with fast
            # bursts; on emulators where the bursts don't get through,
            # nothing but the card selection happens. Retry with plain taps
            # (not once bursts have landed: 30 Nov, a base whose sides were all
            # refused switched them off, and every later deploy went 3x slower).
            if not getattr(game, "bursts_landed", False) and game.stop_fast_taps():
                stalled = 0
                if isinstance(points, DeployPoints):
                    points.restore()  # the sides dropped lost their bursts, not their points
                continue
            if fallback is not None and points is not fallback:
                log.info(
                    "Card at x=%d is not deploying; trying the fixed deploy lines",
                    card.left,
                )
                points, stalled = fallback, 0
                continue
            log.warning("Card at x=%d is not deploying; moving on", card.left)
            return None
        before = after
    if not progressed:
        log.warning("Card at x=%d is not deploying; moving on", card.left)
        return None
    log.warning("Card at x=%d still has units after %d batches", card.left, batches)
    return False


ROUND_LANDED = 0.8  # a round-every-side burst with fewer of its taps landing: a side at a time after it
HOLD_MISSES = (
    3  # holds in a session that dropped nothing before it goes back to taps for good
)


def hold_out(
    game: Game, card: Card, points: DeployPoints, cfg: Config, left: int
) -> int | None:
    """ "Hold to deploy": stream some of a big card's units (it is selected)
    with one held finger: mostly sliding along a stretch of a side, now
    and then on one spot (always, where the device can't slide it), and
    read the card's count after. Returns the units left (never fewer
    than its last few, which are tapped: a hold a moment too long would
    drop the next card), ``left`` itself if nothing went, or None if the
    card emptied. How fast a held finger streams units is measured from
    each hold and kept (until then a quick stream is assumed, so the
    holds come out short); after HOLD_MISSES holds that dropped nothing,
    there are no more this session."""
    for _ in range(1):
        units = human.hold_units(game.rng, left)
        if not units:
            return left
        ms = human.hold_length(units, game.hold_rate)
        side, path = points.line(units)
        if game.rng.random() < human.HOLD_STILL:
            path = path[:1]
        began = time.monotonic()
        if not game.slide(path, ms):
            path = path[:1]
            if not game.hold(path[0][0], path[0][1], ms):
                game.hold_misses = HOLD_MISSES  # this device can't hold
                return left
        took = time.monotonic() - began
        _wait(game, cfg, 0.3, SETTLE)
        after = game.refresh()
        if took_reward(game, cfg):
            after = (
                game.refresh()
            )  # (the pick leaves no screen held: place_reward_troops clears it)
        if armybar.is_spent(after, card, cfg.bar):
            # More went than the hold was for (the device held longer than asked, or the card reads as empty).
            log.info(
                "Card at x=%d: held %d ms for %d of its %d (the hold took %.1f s); the card emptied",
                card.left,
                ms,
                units,
                left,
                took,
            )
            return None
        now = read_count(game, card, cfg)
        if not now:
            # Not read (the number still settling, seen live after a slide): one more look.
            _wait(game, cfg, 0.3, SETTLE)
            game.refresh()
            now = read_count(game, card, cfg)
        if not now or now >= left:
            # Refused there, or not read: the taps take it from here (and show which side is refused).
            game.hold_misses += 1
            log.info(
                "Card at x=%d: a held finger dropped nothing (%d ms, %s; the count read %s after %d); "
                "tapping instead",
                card.left,
                ms,
                f"slid {path[0]} to {path[-1]}" if len(path) > 1 else f"on {path[0]}",
                now,
                left,
            )
            return left
        game.hold_rate = human.hold_rate(left - now, ms, game.hold_rate)
        game.hold_misses = 0
        log.debug(
            "Card at x=%d: held %d ms for %d (took %.1f s, %s), %d went (stream: %s a second)",
            card.left,
            ms,
            units,
            took,
            f"slid {path[0]} to {path[-1]}" if len(path) > 1 else f"on {path[0]}",
            left - now,
            f"{game.hold_rate:.1f}" if game.hold_rate else "not measured",
        )
        points.landed(side)
        points.went(side, path, left - now)
        points.dropped[side] = (
            points.dropped.get(side, 0) + (left - now) - 1
        )  # (take counted one)
        left = now
    return left


SINGLE_TRIES = 4  # deploy points tried per hero before giving up on it


def place_single(
    game: Game,
    card: Card,
    points: Iterator[Point],
    cfg: Config,
    fallback: Iterator[Point] | None = None,
) -> bool:
    """Put a hero or siege machine down, checking that it went out.

    Once a unit is on the field its card shows the unit's green health bar
    (or greys out). If neither happens the point was refused (say, too close
    to the base), so the next point is tried. True if it was placed.
    """
    before = game.refresh()
    for attempt in range(SINGLE_TRIES):
        # Half the tries on the detected points, half on the fixed lines.
        source = (
            fallback
            if fallback is not None and attempt >= SINGLE_TRIES // 2
            else points
        )
        game.tap(*card.center)
        _wait(game, cfg, 0.15, SETTLE)
        game.tap(*next(source), jitter=3)
        _wait(game, cfg, 0.6, SETTLE)
        after = game.refresh()
        if took_reward(game, cfg):
            after = (
                game.refresh()
            )  # (the pick leaves no screen held: place_reward_troops clears it)
        if armybar.unit_on_field(before, after, card) or armybar.is_spent(
            after, card, cfg.bar
        ):
            return True
        if battle_over(game, cfg):
            log.info(
                "The battle is over: hero/siege/Clan Castle card at x=%d stays",
                card.left,
            )
            return False
    log.warning(
        "Hero/siege/Clan Castle card at x=%d was not placed after %d tries",
        card.left,
        SINGLE_TRIES,
    )
    return False


HERO_BEAT = (
    0.6  # human-like: about this long between the last troops and the first hero
)
HERO_GAP = 0.35  # ...and between one hero and the next (else 0.08 s)
QUICK_HERO_GAP = (
    0.09  # league bonus farming: s between the taps of the heroes' one burst
)


def place_singles(
    game: Game,
    cards: list[Card],
    points: Iterator[Point],
    cfg: Config,
    fallback: Iterator[Point] | None = None,
    own: dict[Card, Iterator[Point]] | None = None,
    tapped: dict[int, float] | None = None,
    quick: bool = False,
    home: DeployPoints | None = None,
    spots: dict[int, Point] | None = None,
) -> list[Card]:
    """Put every hero and siege machine down in one quick pass (card, point,
    next card...), then check them all on one screenshot; any the game
    refused get another point. ``own``: points for some cards alone (the
    Warden's, where most troops went). ``tapped``: filled with when each
    card (by id) last went onto the field. ``home``: the army's deploy
    points, when ``points`` are only a few spots on them. ``spots``: filled
    with where each card (by id) was last tapped down. Returns the cards
    that went out.

    A refused card is tried further out from the base each time, on the
    fixed lines at last. One refused so CARD_ROUNDS times over, where others
    went down, stays on the bar."""
    own = own or {}
    page = getattr(game, "bar_page", 0)
    if not isinstance(getattr(game, "card_rounds", None), dict):
        game.card_rounds = {}  # rounds each card was refused in, by the bar's page and its x
    rounds = game.card_rounds
    cards = [c for c in cards if rounds.get((page, c.left), 0) < CARD_ROUNDS]
    if not cards:
        return []
    before = game.refresh()
    placed: list[Card] = []
    on = _rhythm(cfg)
    waiting = human.order(game.rng, cards, on)  # human-like: not always left to right
    # The Warden first, straight after the troops he's to guard (they're already walking in).
    waiting = [c for c in waiting if c in own] + [c for c in waiting if c not in own]
    if waiting and not quick:
        _beat(
            game, cfg, HERO_BEAT
        )  # a moment after the troops, as a person looks where to put them
    step = cfg.attack.hero_step_out
    home = home or (points if isinstance(points, DeployPoints) else None)
    stepped = home.stepped if home is not None and step > 0 else None
    aimed: dict[int, Point] = {}
    outs: list[float] = []  # how far out from the front those that went had to step

    def spot(card: Card, late: bool) -> Point:
        at = next_spot(card, late)
        if spots is not None:
            spots[id(card)] = at
        return at

    def next_spot(card: Card, late: bool) -> Point:
        # (a card with a spot further out to try has that first, the fixed lines last)
        if late and (
            stepped is None or card.left not in stepped or attempt == SINGLE_TRIES - 1
        ):
            aimed.pop(card.left, None)
            return next(fallback)
        p = stepped.get(card.left) if stepped is not None else None
        aimed[card.left] = p or next(own.get(card, points))
        return aimed[card.left]

    for attempt in range(SINGLE_TRIES):
        if not waiting:
            break
        late = fallback is not None and attempt >= SINGLE_TRIES // 2
        if quick:
            # League bonus farming: every hero in one go, card then spot, card then spot.
            taps = [p for card in waiting for p in (card.center, spot(card, late))]
            game.tap_many(taps, jitter=3, pause=QUICK_HERO_GAP)
            now = game.clock()
            for card in waiting:
                if tapped is not None:
                    tapped[id(card)] = now
        for card in [] if quick else waiting:
            game.tap(*card.center)
            _wait(game, cfg, 0.08, SETTLE)
            game.tap(*spot(card, late), jitter=3)
            if tapped is not None:
                tapped[id(card)] = game.clock()
            _beat(game, cfg, HERO_GAP, plain=0.08)
        _wait(game, cfg, 0.5, SETTLE)
        after = game.refresh()
        if took_reward(game, cfg):
            after = game.refresh()
        out = [
            c
            for c in waiting
            if armybar.unit_on_field(before, after, c)
            or armybar.is_spent(after, c, cfg.bar)
        ]
        placed += out
        waiting = [c for c in waiting if c not in out]
        if stepped is not None:
            outs += [home.steps.get(c.left, 0.0) for c in out if c.left in aimed]
        if waiting and battle_over(game, cfg):
            log.info(
                "The battle is over: %d hero/siege/Clan Castle card(s) stay",
                len(waiting),
            )
            return placed
        if stepped is not None:
            # Refused: inside the red line. Out from the base along the same line, not off round the sides,
            # each step longer than the last.
            on_map = (
                _map_check(game, cfg) if any(c.left in aimed for c in waiting) else None
            )
            for card in waiting:
                if card.left not in aimed:
                    continue
                further = step * (attempt + 1)
                at = step_out(aimed.pop(card.left), home.center, further)
                if on_map(at):
                    stepped[card.left] = at
                    home.steps[card.left] = home.steps.get(card.left, 0.0) + further
                else:  # (off the map, or on a button or the bar: another point instead)
                    stepped.pop(card.left, None)
                    home.steps.pop(card.left, None)
    if outs and min(outs) > 0:
        home.move_out(min(outs), _map_check(game, cfg))
    for card in waiting:
        if fallback is not None and (placed or home is not None and home.seen_land):
            rounds[page, card.left] = rounds.get((page, card.left), 0) + 1
        log.warning(
            "Hero/siege/Clan Castle card at x=%d was not placed after %d tries%s",
            card.left,
            SINGLE_TRIES,
            "; it stays on the bar"
            if rounds.get((page, card.left), 0) >= CARD_ROUNDS
            else "",
        )
    return placed


CARD_ROUNDS = 2  # (24 Dec: a card refused in one round of tries went in the next, 3 times in 3 battles; one refused
# in two never did, in 10, and cost 9 s a round while the spells waited)


def _map_check(game: Game, cfg: Config) -> Callable[[Point], bool]:
    """Whether a point is on the map: not off the screen, on the troop bar or on a battle button."""
    if game.screen is None:
        return lambda p: True
    height, width = game.screen.shape[:2]
    buttons = button_row_top(game)
    return lambda p: (
        clear_of_bar([p], game, cfg) == [p]
        and not in_corner(p, width, height)
        and (buttons is None or p[1] < buttons)
    )


def deploy_taps(
    game: Game, card: Card, points: Iterator[Point], taps: int, cfg: Config
) -> None:
    """Selects ``card`` and taps it out ``taps`` times along ``points``, in
    one burst."""
    game.tap(*card.center)
    _wait(game, cfg, 0.15, SETTLE)
    # (round the sides, a point each)
    batch = (
        points.round(taps)
        if isinstance(points, DeployPoints)
        else [next(points) for _ in range(taps)]
    )
    game.tap_many(batch, jitter=3, pause=_burst(game, cfg, taps, cfg.attack.tap_delay))


STAR_BATTLE = 240.0  # s a battle fought for stars may take: its 3 min, the 30 s before it, and a margin


def finish_battle(
    game: Game,
    cfg: Config,
    target: Loot | None = None,
    room: dict[str, int] | None = None,
    for_stars: bool = False,
    league: bool = False,
    dark: bool = False,
    leave: bool = False,
    war_map: bool = False,
) -> float | None:
    """Wait for the battle to end. End it early once the available loot has
    stopped dropping, or once ``end_at_loot_share`` of the ``target`` loot
    (what scouting reported) is taken, or once what's taken fills the
    ``room`` left in the storages, or once the Overall Damage reaches
    ``end_at_damage`` or ``end_at_stars`` stars are earned, or at the time
    limit; then go home.
    Returns the share of ``target`` taken, if it could be read.
    ``for_stars``: none of that: the battle is left to end by itself (all
    destroyed, the troops gone, or the game's own clock), however the
    loot stands. ``league``: league bonus farming: it ends as soon as the
    Overall Damage reaches ``league_bonus_damage`` too, looked at often
    (the battle plays at 4x). ``dark``: a dark elixir run: the share taken
    and the room left are the dark elixir's alone, and once the army has
    brought its first, so is the loot that must keep coming in (until then
    any does: a storage in the middle of the base takes a while to reach),
    with ``DARK_NO_LOOT`` s between two lots of it at least. ``leave``: it's
    ended at once (a dark elixir run that ends after the drills)."""
    acfg = cfg.attack
    if for_stars:
        acfg = replace(
            acfg,
            end_when_no_loot=False,
            end_at_loot_share=0.0,
            end_when_full=False,
            battle_timeout=max(acfg.battle_timeout, STAR_BATTLE),
        )
        target = room = None
    started = last_change = game.clock()
    if for_stars and game.star_plan:
        game.star_plan.setdefault("times", {})["battle"] = started
    goal = target  # what the share taken and the room left are counted from
    if dark:
        # (With a loot boost on, both the target and the numbers in battle are as shown, boosted.)
        goal = (
            dark_only(target) if target and target.dark else None
        )  # (0: not read while scouting)
        room = {"dark": room["dark"]} if room and "dark" in room else None
    seen = DarkReadings()  # (a dark elixir run's)
    last_loot = None
    can_return = game.has(T.RETURN_HOME) and game.has(T.SURRENDER_OK)
    # Human-like: how long without loot before leaving, and the share of
    # loot that's enough, vary a little each battle.
    spread = cfg.human.uses("end_spread")
    no_loot = human.end_wait(game.rng, acfg.no_loot_seconds, spread)
    enough_share = human.end_share(game.rng, acfg.end_at_loot_share, spread)
    room = room if goal and acfg.end_when_full else None
    filled_once = False  # full on two readings in a row: one misread doesn't end it
    end_damage = 0 if for_stars else round(acfg.end_at_damage * 100)
    end_stars = 0 if for_stars else acfg.end_at_stars
    by_damage = (league or end_damage) and not for_stars
    font = damage_font(game) if by_damage else None
    if by_damage and font is None:
        log.warning(
            "%s: the Overall Damage can't be read (no %s font); the battle ends by the loot rules "
            "instead",
            "League bonus farming" if league else "End at this damage",
            DAMAGE_FONT,
            extra=diag.links(
                ("League bonus farming", "attack.league_bonus"),
                ("End at this damage", "attack.end_at_damage"),
            ),
        )
    watch = font is not None or bool(
        end_stars
    )  # the damage or the stars looked at often
    wanted = round(acfg.league_bonus_damage * 100) if league else 0
    at_damage = 0  # readings in a row at the damage wanted (league)
    at_end_damage = at_stars = 0  # readings in a row at end_at_damage, at end_at_stars
    stars = None
    damage = None
    best_damage = (
        -1
    )  # (league: the highest Overall Damage read, and when it last went up)
    loot_read_at = None  # when the loot was last read (league: not on every look)
    star = (
        StarStay(damage_font(game))
        if acfg.stay_for_star and not (for_stars or league or dark)
        else None
    )
    reconnected = False
    while True:
        # Nothing is tapped while the battle plays out, so the check made before
        # taps is made here: a game that crashed or closed shows no loot, and
        # the battle would otherwise be watched to its time limit.
        game.check_in_front()
        game.refresh()
        if connection_lost(game):
            return None
        if took_reward(game, cfg):
            place_reward_troops(game, cfg)
            if game.clock() - started < acfg.battle_timeout:
                continue  # (past the time limit: on to the checks that end the battle, popup or not)
        if can_return and game.find(T.RETURN_HOME):
            break
        if (
            lost_connection(game)
            and game.clock() - started < acfg.battle_timeout
            and reconnect(game, look=False)
        ):
            reconnected, last_change = (
                True,
                game.clock(),
            )  # (no loot came in meanwhile: not a stalled battle)
            continue
        if reconnected and game.find(T.BATTLE) and game.find(T.BUILD):
            break  # (it reloaded into the village: the result wait knows it)
        cast_due(game, cfg)
        ability_again(game, cfg)
        if not leave and speed_up(game, cfg):
            game.refresh()
        now = game.clock()
        if font is not None:
            damage = result.overall_damage(game.screen, font, *battle_hud(game))
            at_damage = (
                at_damage + 1
                if wanted and damage is not None and damage >= wanted
                else 0
            )
            at_end_damage = (
                at_end_damage + 1
                if end_damage and damage is not None and damage >= end_damage
                else 0
            )
            if (
                league
                and damage is not None
                and damage > best_damage
                and (best_damage < 0 or damage - best_damage <= DAMAGE_JUMP)
            ):
                # Still rising (defences give damage but no loot): the battle isn't stalled.
                best_damage, last_change = damage, now
        if end_stars:
            lit = result.battle_stars(game.screen, *battle_hud(game))
            stars = None if lit is None else result.stars_earned(lit)
            at_stars = at_stars + 1 if stars is not None and stars >= end_stars else 0
        looks_at_loot = (
            acfg.end_when_no_loot or ((goal or dark) and acfg.end_at_loot_share) or room
        )
        if watch and loot_read_at is not None and now - loot_read_at < 2:
            looks_at_loot = (
                False  # (league: the damage is looked at often, the loot as before)
            )
        loot = loot_left(game, cfg) if looks_at_loot else None
        if looks_at_loot:
            loot_read_at = now
        # Loot only goes down in a battle: a higher reading is a misread.
        if dark:
            seen.look(loot)
            last_loot, last_change = seen.loot, now if seen.moved else last_change
        elif (
            loot is not None
            and loot != last_loot
            and (last_loot is None or _not_more(loot, last_loot))
        ):
            last_loot, last_change = loot, now
        used = getattr(game, "reward_used_at", None)
        if used is not None and used > last_change:
            last_change = used  # (a reward's troops or spell just went in: they get their own time to take loot)
        wait = max(no_loot, DARK_NO_LOOT) if dark and seen.came else no_loot
        stalled = (
            acfg.end_when_no_loot
            and last_loot is not None
            and now - last_change >= wait
        )
        stalled = stalled and not getattr(
            game, "reward_pending", None
        )  # (a reward's card still on its way)
        counted = last_loot
        if dark:
            counted = dark_only(last_loot) if seen.read else None
        share = taken_share(goal, counted, cfg) if goal and counted else 0.0
        if seen.gone:
            share = 1.0  # (all of it, scouted or not)
        enough = bool(acfg.end_at_loot_share) and share >= enough_share
        full = False
        if dark:
            full = (
                bool(room)
                and counted is not None
                and storages_filled(goal, counted, room)
            )  # (confirmed already)
        elif looks_at_loot:  # (league: two readings in a row, not two looks at one)
            filled_now = (
                bool(room)
                and loot is not None
                and storages_filled(target, last_loot, room)
            )
            full, filled_once = filled_once and filled_now, filled_now
        if star is not None:
            star.look(game.screen, now)
            if (stalled or enough) and star.stay(now):
                stalled = enough = False
        bonus = at_damage >= LEAGUE_READS
        at_end = at_end_damage >= LEAGUE_READS or at_stars >= LEAGUE_READS
        if (
            leave
            or bonus
            or at_end
            or stalled
            or enough
            or full
            or now - started >= acfg.battle_timeout
        ):
            why, links = end_reason(
                acfg,
                leave=leave,
                bonus=bonus,
                at_end_damage=at_end_damage >= LEAGUE_READS,
                at_stars=at_end,
                full=full,
                enough=enough,
                stalled=stalled,
                damage=damage,
                stars=stars,
                share=share,
                no_loot=wait,
                league_damage=league and font is not None,
                elapsed=now - started,
                dark=dark and (seen.came or enough or full),
            )  # (else any loot would have kept it going)
            log.info("Ending battle: %s", why, extra=diag.links(*links))
            if (
                stalled and wait == no_loot
            ):  # (else the habit added nothing: it's the least a dark run waits)
                game.note(
                    "end_spread",
                    human.end_wait_extra(acfg.no_loot_seconds),
                    no_loot - acfg.no_loot_seconds,
                )
            if not can_return:
                # Without the Return Home / Okay pictures, closing the game is
                # the way out: the attack ends with what it has already won,
                # and the next round starts the game again at home.
                log.info(
                    "Closing the game to leave the battle (add the Return Home and Okay pictures to skip this)"
                )
                game.device.stop_app(cfg.device.package)
                game.wait(3)
                return
            game.click(T.END_BATTLE)
            _beat(game, cfg, 0.5)  # a moment to read the question
            game.click_when_visible(T.SURRENDER_OK, timeout=5)
            break
        if watch:
            game.wait(LEAGUE_LOOK, exact=True)  # (at 4x, 70% can come in a few seconds)
        else:
            # (a longer look doesn't make the battle longer; a hero down is waited for with a closer one)
            waiting = any(
                s.role == roles.REVIVE
                for s in getattr(game, "later_spells", None) or []
            )
            _wait(game, cfg, 1 if waiting else 2, note=False)
    game.later_spells = []  # (the battle is over: any not cast yet stay in the bar)
    game.recharging = []  # (and no ability comes back)
    if for_stars and game.star_plan:
        game.star_plan.setdefault("times", {})["end"] = game.clock()
    taken = taken_share(target, last_loot, cfg) if target and last_loot else None
    if seen.gone or (goal and seen.read):
        # The share returned is still all the loot's: it's shown beside all the base offered.
        log.info(
            "Took %d%% of the base's dark elixir",
            100 if seen.gone else taken_share(goal, dark_only(last_loot), cfg) * 100,
        )
    elif dark and goal:
        taken = None  # (its dark elixir never read: no telling)
    elif taken is not None:
        log.info("Took %d%% of the base's loot", taken * 100)
    game.wait(1.0)
    found = game.find(T.RETURN_HOME) or _wait_for_result(game, RESULT_TIMEOUT)
    if found == HOME:
        # (the game went home by itself, the result screen never shown: a reconnect reloads it in the village)
        log.warning(
            "Back in the village without a result screen (the game reloaded, a reconnect?); "
            "the battle counts as over"
        )
        return taken
    if not found:
        if connection_lost(game):
            return None
        _keep_result_screen(game)
        _keep_result_wait(game)
        raise ResultNotFound(
            f"result screen not detected: return-home button never appeared {RESULT_TIMEOUT}s "
            f"after the battle "
            f"({game.scores(T.RETURN_HOME, T.END_BATTLE, T.SURRENDER_OK)}; UI scale "
            f"{game.ui_scale or 1.0:.2f})"
        )
    read_result(game, war=war_map)
    look_at_result(game)
    if not return_home(game):
        # Tapped, and still showing: the next round's popup check tries again.
        log.warning(
            "Return Home was tapped %d times and still shows (%s)",
            RETURN_TRIES,
            game.scores(T.RETURN_HOME),
        )
        _keep_result_screen(game)
    if getattr(game, "note_wanted", False):
        # A Clan Games challenge going: the note saying it's completed shows only a few seconds.
        from farmbot.tasks import clan_games

        game.games_note = clan_games.catch_note(game)
    open_event_chests(game)
    return taken


def connection_lost(game: Game) -> bool:
    """The game lost the server mid-battle ("Connection lost": Try Again, or
    another device logged in: Reload Game). The battle is over either way:
    the button is tapped, the game loads the village again, and the round
    ends with what it had won (the next round's screen check takes it from
    there). True if so."""
    for name in (T.TRY_AGAIN, T.RELOAD):
        if game.has(name) and game.find(name):
            log.warning(
                "The game lost its connection in the battle (%s showing): tapped it; the battle is over",
                name.rsplit("/", 1)[-1],
            )
            game.click(name)
            game.wait(3)
            return True
    return False


KEPT_TRIES = 2  # goes at sending the army in a battle that can't be fought again


def attack_for_keeps(game: Game, cfg: Config, **how) -> float | None:
    """A war or ranked battle: :func:`attack` (``how``: its other settings),
    for stars. There are only a
    few of these, so an error part-way doesn't give the battle up (whatever
    tidies up after an error ends the battle on screen, and that surrenders
    it): what's left of the army is sent, and if that fails too, the units
    out fight on until the battle ends by itself. A "Connection lost" over
    it gets its Try Again, and isn't one of the goes. What's left follows
    the units out already in from their side."""
    game.castle_awaited = False  # (this is what the Clan Castle's troops were kept for)
    game.star_plan = {}  # (the last battle's: its side says nothing about this one)
    deadline = game.clock() + STAR_BATTLE
    failed = lost = 0
    while True:
        try:
            if failed < KEPT_TRIES:
                return attack(game, cfg, for_stars=True, **how)
            game.later_spells, game.recharging, game.during_wait = (
                [],
                [],
                None,
            )  # (one of these may be what fails)
            return finish_battle(game, cfg, for_stars=True)
        except (Stopped, ResultNotFound):
            raise
        except Exception as e:  # noqa: BLE001 (raised again once the battle is over)
            back = lost < TRY_AGAIN_TAPS and reconnect(game)
            lost, failed = lost + back, failed + (not back)
            if game.clock() >= deadline or not _still_on(game):
                raise
            went_in = (getattr(game, "star_plan", None) or {}).get("push")
            if went_in:
                how["again"] = went_in
            if back:
                log.warning(
                    "The battle is still on after the lost connection: going on with it"
                )
                continue
            log.warning(
                "A step of the battle failed (%s: %s): %s",
                type(e).__name__,
                e,
                "sending what's left of the army"
                if failed < KEPT_TRIES
                else "letting it play out",
            )


class ResultNotFound(RuntimeError):
    """After a battle, no way home was found on its result screen."""


RESULT_TIMEOUT = (
    25  # s for the result screen after a battle (slow emulators, delayed results)
)
RESULT_SCREENS = Path(
    "screens/results"
)  # the last few result screens the bot couldn't leave


HOME = "home"  # _wait_for_result: the village came instead of a result screen
RESULT_WAIT_FRAMES = (
    8  # the last looks of a result wait kept when it fails (one a second)
)


def _keep_result_wait(game: Game) -> None:
    """The last looks of a result wait that found no way home, in RESULT_SCREENS
    (what came instead: a reconnect, a popup...)."""
    from datetime import datetime

    from farmbot import imagefile

    frames = getattr(game, "result_frames", None) or []
    try:
        RESULT_SCREENS.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        for i, frame in enumerate(frames):
            imagefile.write(str(RESULT_SCREENS / f"{stamp}-wait{i:02d}.png"), frame)
    except OSError:
        log.debug("Couldn't keep the result wait's looks", exc_info=True)


def _keep_result_screen(game: Game) -> None:
    from farmbot.tasks.village import _keep_screen

    _keep_screen(RESULT_SCREENS, game.screen)
    log.warning("No way home on the result screen; kept it in %s", RESULT_SCREENS)


RECONNECT_WAIT = (
    20.0  # s more for the result screen after a "Connection lost" Try Again
)
END_AGAIN_TRIES = 2  # times a battle still on after a reconnect is ended again
TRY_AGAIN_TAPS = 3  # taps on a "Connection lost" Try Again that stays (each gives RECONNECT_WAIT more)


def lost_connection(game: Game) -> bool:
    """Whether "Connection lost" and its Try Again cover the screen last looked at."""
    return bool(
        game.has(T.TRY_AGAIN) and game.find(T.TRY_AGAIN)
    )  # (an optional picture)


def reconnect(game: Game, look: bool = True) -> bool:
    """A "Connection lost" over a battle that's on: its Try Again tapped, a
    few times if it stays. False if there's none. (Everything on the battle
    still shows behind it, dimmed, End Battle too, but no tap gets there.)
    ``look``: take a new screen first."""
    try:
        if look:
            game.refresh()
        if not lost_connection(game):
            return False
        for _ in range(TRY_AGAIN_TAPS):
            log.info("Connection lost in the battle: tapping Try Again")
            game.click(T.TRY_AGAIN)
            game.wait(2.0, exact=True)
            game.refresh()
            if not lost_connection(game):
                break
        return True
    except Stopped:
        raise
    except Exception as e:  # noqa: BLE001 (looked at again)
        log.debug("Couldn't look for a lost connection: %s", e)
        return False


def _wait_for_result(game: Game, timeout: float) -> bool | str:
    """Until Return Home shows, taking any reward offered over the results
    on the way (a "Pick a Reward!" after a star bonus, say). True if it did.
    A "Connection lost" over the battle's end gets its Try Again; if the
    battle is still on once the game is back (the End Battle never got
    through), it's ended again."""
    game.bar_shift, game.bar_top = (
        (),
        None,
    )  # (the battle's over: a reward's bar shift ends with it)
    game.during_wait = None  # (a popup over the results: taken below)
    deadline = game.clock() + timeout
    reconnected, ended_again, try_again = False, 0, 0
    game.result_frames = frames = []
    while True:
        game.check_in_front()  # a closed game is that, not a missing result screen
        game.refresh()
        if getattr(game, "screen", None) is not None:
            frames[:] = [*frames[-(RESULT_WAIT_FRAMES - 1) :], game.screen]
        if game.find(T.RETURN_HOME):  # (its pictures include "Claim Reward")
            return True
        if game.find(T.BATTLE) and game.find(
            T.BUILD
        ):  # (the home village's Battle and Build buttons)
            return HOME
        if pick_reward(game) and game.clock() < deadline:
            continue  # (True while its taps miss too: a popup that stays mustn't outlast the wait)
        if (
            try_again < TRY_AGAIN_TAPS
            and game.has(T.TRY_AGAIN)  # (an optional picture)
            and game.find(T.TRY_AGAIN)
        ):
            # A button that stays (the network down) gets a few taps, not one
            # for ever: each tap gives the result screen more time.
            log.info("Connection lost as the battle ended: tapping Try Again")
            game.click(T.TRY_AGAIN)
            reconnected, try_again = True, try_again + 1
            deadline = max(deadline, game.clock() + RECONNECT_WAIT)
            game.wait(2.0, exact=True)
            continue
        if (
            reconnected
            and ended_again < END_AGAIN_TRIES
            and game.has(T.END_BATTLE)
            and game.find(T.END_BATTLE)
        ):
            log.info("The battle is still on after the reconnect: ending it again")
            ended_again += 1
            game.click(T.END_BATTLE)
            game.click_when_visible(T.SURRENDER_OK, timeout=5)
            deadline = max(deadline, game.clock() + RECONNECT_WAIT)
            continue
        if game.clock() >= deadline:
            return False
        game.wait(1.0, exact=True)


RETURN_TRIES = 3


def return_home(game: Game) -> bool:
    """Press Return Home (or Claim Reward) on the result screen until it's
    gone. True once it is."""
    for _ in range(RETURN_TRIES):
        game.refresh()
        if pick_reward(game):  # the 100% reward can show over the results
            continue
        if not game.click(T.RETURN_HOME):
            return True  # gone already
        if _gone(game):
            return True
    return False


BAR_PAGES = 6  # screenfuls of the bar at most


def rewind_bar(game: Game, cfg: Config) -> None:
    """Scrolls the troop bar back to its start: as many swipes back as went
    on (a swipe back goes further than one on), with no last one to see
    that it stopped; not known, until it stops."""
    known = getattr(game, "bar_page", 0)
    for _ in range(known or BAR_PAGES):
        if not scroll_bar(game, cfg, forward=False):
            break
    try:
        game.bar_page = 0
    except AttributeError:
        pass


BASE_SCREENS = Path(
    "screens/bases"
)  # the last few war and ranked bases: to cut building pictures from
LOOT_SCREENS = Path(
    "screens/loot_bases"
)  # the last few bases troops went toward the loot on: the same


def heroes_on_show(game: Game, cfg: Config, out: int) -> list[Card]:
    """The bar at its end, ``out`` heroes and siege machines on the field:
    it's scrolled back, to its start if need be, to the screen that shows
    the most of them, and stays there. Their cards as they show there."""
    best = _placed_on_show(game, cfg)
    at = back = 0  # screens back from the end: the best one's, and where the bar is
    while (
        len(best) < out
        and back < BAR_PAGES - 1
        and (not back or getattr(game, "bar_page", 1) > 0)
    ):
        if not scroll_bar(game, cfg, forward=False):
            break
        back += 1
        here = _placed_on_show(game, cfg)
        if len(here) > len(best):
            best, at = here, back
    if back == at:
        return best
    for _ in range(back - at):
        if not scroll_bar(game, cfg):
            break
    return _placed_on_show(
        game, cfg
    )  # (a swipe back goes further than one on: where they are now)


def read_army_and_base(game: Game, cfg: Config) -> BaseRead:
    """The army's kind (by its housing space, else its cards) and lure troop (by their pictures) and where the
    Clan Castle and Air Defenses stand (by their building pictures). Only
    what the user taught pictures of is ever found; the rest stays unknown."""
    from farmbot.tasks.village import _keep_screen

    library = game.vision.library
    screen = game.refresh()
    _keep_screen(BASE_SCREENS, screen)

    def pictures(name: str) -> list[np.ndarray]:
        return [p for _, p in library.get(name)] if library.has(name) else []

    cards = _bar_cards(game, cfg)
    units = [c for c in cards if c.kind != "spell"]
    kind = kind_told(
        game,
        screen,
        cards,
        {c: read_count(game, c, cfg) for c in units if c.kind == "troop"},
    ) or plan.army_kind(
        screen, units, pictures(T.AIR_CARDS), pictures(T.GROUND_CARDS), armybar.card_is
    )
    lures = pictures(T.LURE_CARDS)
    lure = next(
        (
            c
            for c in cards
            if c.kind == "troop" and any(armybar.card_is(screen, c, p) for p in lures)
        ),
        None,
    )
    castle = (
        next(iter(buildings.find(game.vision, screen, T.CLAN_CASTLE)), None)
        if lure
        else None
    )
    if lure is not None and castle is None:
        log.info(
            "Lure troop brought, but the Clan Castle wasn't found: no lure this battle"
        )
    air = _air_defenses_on(game, cfg) if kind == "air" else []
    if kind:
        log.info("The army is a%s %s army", "n" if kind == "air" else "", kind)
    return BaseRead(kind, lure if castle else None, castle, air)


def loot_front(
    game: Game,
    cfg: Config,
    edges: dict[str, list[Point]],
    target: Loot | None = None,
    layout: bool = False,
    toward: Point | None = None,
) -> LootFront | None:
    """For troops going toward the loot: each big heap of loot on the base
    (storages spread round it make several), the side nearest it and the
    stretch of that side's points nearest it, troops split between those
    sides. The other usable sides get their stretch nearest the loot too,
    for when the game refuses the ones picked. None (spread as usual) when
    no loot, or no side on the base itself, was found. Looked for on the
    screen the deploy points were measured on, inside them (see
    ``farmbot/lootspots.py``); ``target``, the base's loot as scouted,
    weighs gold against elixir. ``layout`` ("By the base" placement): how
    the loot sits on the base also decides how troops go in (see
    :func:`lootspots.by_layout`). ``toward`` (a dark elixir run's storage):
    the one place to go for, so no loot is looked for."""
    from farmbot.tasks.village import _keep_screen

    origins = game.deploy_origins or {}
    usable = [
        s for s in cfg.attack.sides if origins.get(s) in plan.TRUSTED and edges.get(s)
    ]
    if not usable:
        log.info(
            "Toward the loot: the base's edge wasn't found; troops spread as usual"
        )
        return None
    if toward is not None:
        width, side = game.size[0], plan.nearest_side(edges, usable, toward)
        log.info(
            "Toward the Dark Elixir Storage at %s: troops go in from the %s side, on the points nearest it",
            toward,
            side,
        )
        return LootFront(
            [side],
            {s: lootspots.front(edges[s], toward, width) for s in usable},
            [toward],
        )
    screen = game.screen if game.screen is not None else game.refresh()
    _keep_screen(LOOT_SCREENS, screen)  # (to cut loot building pictures from)
    outline = game.deploy_outline or [
        p for s in usable for p in edges[s]
    ]  # (the whole base)
    taught = buildings.find(game.vision, screen, T.LOOT_BUILDINGS)
    spots = lootspots.find(screen, outline, cfg.zone.exclude, taught)
    width = screen.shape[1]
    found = [at for at, _ in lootspots.heaps(spots, width, target)]
    if not found:
        log.info(
            "Toward the loot: no storage or collector was seen plainly; troops spread as usual"
        )
        return None
    how = lootspots.by_layout(found, edges, usable) if layout else None
    if how is not None and how.spread:
        every = [s for s in cfg.attack.sides if edges.get(s)]
        log.info("By the base: %s; troops spread round every side", how.why)
        return LootFront(every, {}, found, spread=True)
    # A stream of points per heap, so each heap gets an even share of the
    # troops: named for its side ("nw"), or "nw-2" for a second heap nearest
    # the same side (the side's name is what the red line moves onto).
    stretches: dict[str, list[Point]] = {}
    sides, names = [], []
    for at in found:
        side = plan.nearest_side(edges, usable, at)
        name = (
            side
            if side not in stretches
            else f"{side}-{sum(s.split('-')[0] == side for s in sides) + 1}"
        )
        stretches[name] = lootspots.front(edges[side], at, width)
        sides.append(name)
        names.append(side)
    if (
        how is not None and how.second and how.second not in stretches
    ):  # (in on the core from two sides)
        stretches[how.second] = lootspots.front(edges[how.second], found[0], width)
        sides.append(how.second)
        names.append(how.second)
    if how is not None:
        log.info("By the base: %s; troops go in toward the loot", how.why)
    for s in usable:  # spares: toward the heap nearest them
        if s not in stretches:
            at = min(found, key=lambda h: min(math.dist(h, p) for p in edges[s]))
            stretches[s] = lootspots.front(edges[s], at, width)
    log.info(
        "Toward the loot: %d heap(s) of loot seen, at %s (%d elixir patch(es), %d taught building(s)); "
        "troops go in from the %s side%s, on the points nearest each",
        len(found),
        ", ".join(map(str, found)),
        sum(s.kind == "elixir" for s in spots),
        sum(s.kind == "taught" for s in spots),
        ", ".join(names),
        "" if len(found) == 1 else "s",
    )
    return LootFront(sides, stretches, found)


def lure_out(game: Game, cfg: Config, card: Card, at: Point) -> None:
    """One lure troop by the Clan Castle, then a wait for its troops to come out to it."""
    log.info(
        "Lure: one troop at %s to pull out the Clan Castle's troops; about %.0f s for them",
        at,
        cfg.attack.star_lure_wait,
    )
    deploy_taps(game, card, iter([at]), 1, cfg)
    _wait(game, cfg, cfg.attack.star_lure_wait, SETTLE)


def _keep_screen(game: Game, cfg: Config, name: str) -> None:
    """Keep what the bot saw, next to the error screens (one file, the last time)."""
    if not cfg.bot.error_screens or game.screen is None:
        return
    from farmbot import imagefile, instances

    path = instances.resolve(cfg, cfg.bot.error_screens) / name
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        imagefile.write(str(path), game.screen)
        log.info("Saved the screen to %s", path)
    except OSError as exc:
        log.warning("Could not save %s: %s", path, exc)


def attack(
    game: Game,
    cfg: Config,
    target: Loot | None = None,
    room: dict[str, int] | None = None,
    for_stars: bool = False,
    war_map: bool = False,
    village: Village | None = None,
    push: bool = True,
    again: list[str] | None = None,
) -> float | None:
    """Attack the base on screen; ``target`` is its loot as scouted, and
    ``room`` what the storages still hold (the battle ends once that's taken).
    Returns the share of it taken, when the loot could be read.
    ``for_stars``: a ranked or war battle, fought for stars and percentage:
    it is never ended early over loot (see :func:`finish_battle`).
    ``push``: with ``for_stars``, the army goes in from one side (or corner),
    as ``star_focus`` says; off (a farming battle fought for the Star Bonus or
    the Clan Games), it goes where farming sends it, and only the army
    itself (Earthquakes, a hero walk) makes it one side.
    ``war_map``: the base is on the clan war map (see :func:`deploy_edges`).
    ``again``: the side(s) this battle's army was going in from when a step
    failed: what's left goes in there too.
    ``village``: the account's village export already kept, if any (a hero
    walk goes by its Rocket Spear's level).

    The bar goes troops, siege machines, heroes, spells. When it holds more
    than fits on the screen, it's deployed a screenful at a time, in that
    order, scrolling on until its end."""
    league = cfg.attack.league_bonus and not for_stars
    if league:
        cfg = league_settings(cfg)
        log.info(
            "League bonus farming: the whole army down at once, leaving at %d%% damage",
            cfg.attack.league_bonus_damage * 100,
            extra=diag.links(("League bonus farming", "attack.league_bonus")),
        )
    acfg = cfg.attack
    dark = is_dark_run(acfg, for_stars, war_map)
    game.reward_picks = (acfg.reward_first, acfg.reward_second, acfg.reward_final)
    game.rewards_seen, game.reward_picked, game.reward_points = 0, False, None
    game.reward_cards = []
    game.during_wait = None
    game.reward_closed_at = game.reward_used_at = game.reward_pending = None
    game.bar_looks = game.bar_known = ()
    game.bar_shift, game.bar_top = (), None
    game.star_plan = {"times": {"start": game.clock()}} if for_stars else {}
    started, last_result = game.clock(), getattr(game, "last_result", None)
    mode = commander.mode_of(for_stars, push, war_map)
    commander.new_battle(game, village)
    game.later_spells = []
    game.hero_cards = {}  # (each screenful of the bar: where each hero's card is, read while they're lit)
    game.heroes_out = (
        set()
    )  # (which heroes went out, told while the Clan Games are played)
    game.recharging = []  # (heroes whose ability may come back: ability_again)
    game.frozen_at = -roles.FROZEN_GAP  # (a new battle: nothing frozen yet)
    game.bar_page = 0  # (the bar at its start)
    game.card_rounds = {}  # (no card refused yet: place_singles)
    game.hero_art = []  # (the heroes out from the bar's earlier screenfuls: keep_hero_art)
    by_role = (
        acfg.unit_roles and not league
    )  # (league: the whole army at once, biggest card first)
    # Spells told apart: by role, or with "Spells to cast" on auto (the troops then keep the bar's order).
    spells_by_role = (by_role or acfg.spells == "auto") and not league
    known = roles.pictures(game.vision.library) if spells_by_role else {}
    game.unit_pictures = (
        known  # (a later spell's card, found again on a bar that scrolls)
    )
    if spells_by_role and not known:
        log.warning(
            "Tanks first, then damage: no card pictures in templates/%s; the bar plays as it is",
            roles.UNIT_DIR,
            extra=diag.links(("Tanks first, then damage", "attack.unit_roles")),
        )
    game.look_around()  # "Look around before deploying": before the view is measured
    # The game centres a battle's view by itself, at the village's zoom: a
    # zoom-out is all it needs.
    game.zoom_out()
    mend_slid_pinch(game)
    game.deploy_origins = {}  # (filled by deploy_edges)
    game.deploy_outline = []
    edges, center = deploy_edges(game, cfg, war_map)
    if center is None and (cfg.redline.enabled or cfg.zone.enabled):
        # Neither found the base: most likely still zoomed in (a pinch the
        # game missed, from a village left zoomed in on an upgrade).
        log.info("Deploy points: the base wasn't found; zooming out again")
        # Pinched for real: the view may only look like the last zoom-out's.
        game.zoom_out(force=True)
        edges, center = deploy_edges(game, cfg, war_map)
        if (
            center is None
            and getattr(game.device, "refocus_app", None) is not None
            and game.package
        ):
            # Still not found: the pinches changed nothing, so the game most
            # likely isn't taking them (its taps go unanswered then too).
            game.pinch_pans = True
            if mend_slid_pinch(game):
                edges, center = deploy_edges(game, cfg, war_map)
        if center is None:
            log.warning(
                "Deploy points: the base still wasn't found after zooming out (the view may be zoomed "
                "in); dropping troops on the fixed lines"
            )
            _keep_screen(game, cfg, "no_base.png")
    # The commander (off unless ai.commander says so) plans the battle: from here on, by a copy of the settings.
    # (Not a dark elixir run: that has its own plan.)
    head = (
        None
        if league or dark
        else commander.begin(game, cfg, mode, edges, center, started)
    )
    if head is not None:
        cfg = head.cfg
        acfg = cfg.attack
        by_role = acfg.unit_roles
        spells_by_role = by_role or acfg.spells == "auto"
        known = roles.pictures(game.vision.library) if spells_by_role else {}
        game.unit_pictures = known
    drills: list[Point] = []
    storage: Point | None = (
        None  # the Dark Elixir Storage, for a dark elixir run's army to go at
    )
    if dark:
        from farmbot.tasks import darkrun

        drills, storage = darkrun.look(game)
    sides = acfg.sides
    # Fought for stars: the whole army in from one side (or corner), the rest kept as spares,
    # facing what the bot knows of the base (the Clan Castle to lure, an air army's Air Defenses).
    pushed = for_stars and push
    if head is not None and head.read is not None:
        read = head.read  # (read for the plan)
    else:
        read = (
            read_army_and_base(game, cfg)
            if pushed and acfg.star_focus != "spread"
            else BaseRead()
        )
    focus = (
        plan.focus_sides(
            edges,
            game.deploy_origins,
            acfg.sides,
            acfg.star_focus,
            game.rng,
            read.toward,
        )
        if pushed
        else None
    )
    if pushed and head is not None and edges.get(head.plan.side):
        focus = [head.plan.side]
    if pushed and again and any(edges.get(s) for s in again):
        focus = [s for s in again if edges.get(s)]
        if head is not None:
            head.plan = replace(head.plan, side=focus[0])
    toward_loot = dark or not pushed and acfg.placement in ("loot", "layout")
    by_base = acfg.placement == "layout"
    troop_edges = edges  # where troops and heroes go: toward the loot, each side's stretch nearest it
    loot_pick = (
        loot_front(game, cfg, edges, target, by_base, toward=storage)
        if toward_loot
        else None
    )
    if for_stars:
        kept = (
            sorted(BASE_SCREENS.glob("*.png"))
            if pushed and acfg.star_focus != "spread"
            else []
        )  # (read_army_and_base's)
        game.star_plan.update(
            push=list(focus or []),
            kind=read.kind,
            air_defenses=list(read.air_defenses),
            castle=read.castle,
            lure=read.lure is not None,
            center=center,
            outline=list(game.deploy_outline or []),
            origins=dict(game.deploy_origins or {}),
            base_screen=kept[-1].name if kept else "",
        )
    if focus:
        sides = focus
        log.info(
            "Fought for stars: the army goes in from the %s side%s",
            " and ".join(sides),
            "" if len(sides) == 1 else "s",
        )
    elif loot_pick:
        sides = loot_pick.sides
        troop_edges = {**edges, **loot_pick.stretches}
    elif acfg.pair_sides and (
        pair := plan.opposite_pair(edges, game.deploy_origins or {}, acfg.sides)
    ):
        sides = pair
        log.info("Opposite sides: the army goes in from the %s and %s sides", *pair)
    elif game.uses("few_sides"):
        # (Only sides that have points: one with none would leave nowhere to go.)
        sides = (
            human.fewer_sides(game.rng, [s for s in acfg.sides if edges.get(s)])
            or acfg.sides
        )
        if len(sides) < len(acfg.sides):
            log.info(
                "This battle goes in from the %s side%s",
                " and ".join(sides),
                "" if len(sides) == 1 else "s",
            )
    zapped, fits = None, None
    keep_lightning = dark  # what's left of it stays in the bar for the next battle
    picks = (
        acfg.lightning_target != zapspot.AUTO
        and acfg.spells in ("auto", "all")
        and not (dark or league)
    )

    def pick_lightning(known: list | None = None) -> Point | None:
        """The spot for the Lightnings, when the player picked what they go for."""
        near = [p for s in sides for p in troop_edges.get(s, [])]
        return (
            zapspot.aim(
                game,
                cfg,
                edges,
                center,
                plan.middle(near) if near else None,
                read.kind == "air",
                known,
            )
            if picks
            else None
        )

    lightning_at = pick_lightning(
        [(t.name, t.at) for t in head.targets] if head is not None else None
    )
    # (a commander's orders are its own; what the player picked goes before the Air Defenses)
    may_zap = (
        acfg.spells in ("auto", "all")
        and not dark
        and head is None
        and not lightning_at
    )
    zap_targets = read.air_defenses if may_zap else []
    if may_zap and acfg.zap_air_defenses and not for_stars:
        zap_targets = buildings.find(
            game.vision, game.refresh(), T.AIR_DEFENSE, buildings.AIR_DEFENSE_LIKENESS
        )
        keep_lightning = True
    if zap_targets:
        from farmbot.tasks import airzap

        fits = bar_fits(game, cfg)  # (before the first, as below)
        struck = airzap.zap(
            game,
            cfg,
            zap_targets,
            [p for s in sides for p in troop_edges.get(s, [])],
            for_stars,
        )
        zapped = struck.zapped
        # (any Lightning left goes on one that still stands, or where it went before)
        read.air_defenses = [a for a in read.air_defenses if a not in struck.gone]
        game.refresh()
    if dark:
        # Before anything else goes in: the first Lightnings show what a drill gives, with nothing else
        # taking dark elixir meanwhile. Whether the whole bar is on show is seen before them: the card
        # stays selected after (raised, in a white frame) and may not be found then, and with it the
        # last on show, a bar that goes on past the screen's edge would look as if it ended there.
        fits = bar_fits(game, cfg)
        zapped = darkrun.zap(game, cfg, drills)
        game.refresh()
        if acfg.dark_leave and zapped.whole and zapped.cast:
            taken = finish_battle(game, cfg, target, room, dark=True, leave=True)
            commander.finish(game, cfg, mode, head, last_result, taken)
            return taken
    quakes_first = quakes_ready(
        game, cfg, fits
    )  # Earthquakes open the way, and the troops go in through it
    if quakes_first:
        sides, troop_edges = quake_front(
            edges,
            troop_edges,
            center,
            sides,
            focus,
            game.deploy_origins,
            game.rng,
            game.size[0],
        )
        log.info(
            "Earthquakes first, on the walls in from the %s side; the army goes in behind them",
            " and ".join(sides),
        )
    from farmbot.tasks import walk as hero_walk

    walking = hero_walk.ready(
        game, cfg
    )  # a Queen or Champion walk opens the battle: the army follows her in
    if (
        walking and walking != acfg.hero_walk
    ):  # (the other one, in her place: the fox set isn't hers)
        cfg = replace(cfg, attack=replace(acfg, hero_walk=walking, walk_fox="off"))
        acfg = cfg.attack
    if walking and not quakes_first:
        sides, troop_edges = quake_front(
            edges,
            troop_edges,
            center,
            sides,
            focus,
            game.deploy_origins,
            game.rng,
            game.size[0],
        )
    if walking:
        log.info(
            "%s walk from the %s side; the army follows her in",
            hero_walk.NAMES[acfg.hero_walk],
            sides[0],
        )
    heroes_lead = (
        quakes_first and acfg.push_lead == "heroes" and not walking
    )  # (a walker goes alone, not with them)

    def way_in() -> tuple[Point, Point] | None:
        """Where the funnel opens the way in."""
        nonlocal troop_edges
        middle_in = plan.push_spot(troop_edges, center, sides, 0.0)
        found = (
            funnel_ends(
                edges,
                sides,
                middle_in,
                game.size[0],
                HERO_LEAD_REACH if heroes_lead else FUNNEL_REACH,
            )
            if quakes_first and (acfg.funnel != "off" or heroes_lead)
            else None
        )
        if heroes_lead:  # the troops all go through the middle of the opening
            troop_edges = {
                **troop_edges,
                **{
                    s: tight_front(troop_edges[s], middle_in, game.size[0])
                    for s in sides
                    if troop_edges.get(s)
                },
            }
        return found

    ends = way_in() if quakes_first else None
    spare = [
        s for s in acfg.sides if s not in sides
    ]  # brought in if the ones picked are refused
    edge_points = cycle_points(troop_edges, sides, game.rng, _rhythm(cfg), spare)
    game.reward_points = edge_points  # (where a troop a reward popup brings goes)
    game.during_wait = _reward_watch(
        game, cfg
    )  # (from here on, a popup is taken as it shows)
    fixed_points = cycle_points(
        fixed_lines(game.size[0], cfg), sides, game.rng, _rhythm(cfg), spare
    )
    edge_points.war_map = fixed_points.war_map = war_map
    edge_points.all_round = league

    def way() -> list[str] | None:
        """The side(s) the spells follow the army in from; None: they go over the base."""
        return focus or (
            sides if acfg.spells_follow and (quakes_first or walking) else None
        )

    def aim() -> Point:
        """The spells' one spot: following the push when there is one; a new one each battle."""
        game.spell_spot = spell_aim(
            edges, center, way(), acfg, game.rng, getattr(game, "spell_spot", None)
        )
        return game.spell_spot

    over_base = spell_points(edges, center, acfg.spell_reach, game.rng)
    spot = aim()
    quake_at = (
        path_spots(troop_edges, center, sides, game.size[0])
        if quakes_first  # (Earthquakes: on the way in,
        else quake_spots(spot, edges, center, game.rng)
    )  # or the spells' spot, then others)
    if acfg.spell_placement == "together":
        log.info(
            "Drop spells on %s (%s)",
            spot,
            "following the push" if way() else acfg.spell_spot,
            extra=diag.links(("Drop spells", "attack.spell_placement")),
        )
    spells_held = (
        0.0  # s the spells waited for the push (once, not again on each screenful)
    )

    rescued = False
    front_left = False  # the front was given up for another (once)

    def lay_points() -> None:
        """The deploy points and the spells' spots again, for the sides and edges as they are now."""
        nonlocal edge_points, fixed_points, over_base, spot, quake_at
        edge_points = cycle_points(troop_edges, sides, game.rng, _rhythm(cfg), spare)
        fixed_points = cycle_points(
            fixed_lines(game.size[0], cfg), sides, game.rng, _rhythm(cfg), spare
        )
        edge_points.war_map = fixed_points.war_map = war_map
        edge_points.all_round = league
        over_base = spell_points(edges, center, acfg.spell_reach, game.rng)
        spot = aim()
        quake_at = (
            path_spots(troop_edges, center, sides, game.size[0])
            if quakes_first
            else quake_spots(spot, edges, center, game.rng)
        )

    def other_front() -> bool:
        """The heroes who go first were all refused, however far out: before
        the Earthquakes, the Rage and the army follow them there, the push is
        moved to the next best side (or its points found again, when the view
        was still zoomed in). True if it was: they're tried again there."""
        nonlocal sides, spare, focus, troop_edges, ends, front_left, lightning_at
        if (
            front_left
            or not (focus or quakes_first)
            or edge_points.seen_land
            or fixed_points.seen_land
            or battle_over(game, cfg)
        ):
            return False
        front_left = True
        if rescue() is None:
            left = [s for s in acfg.sides if s not in sides]
            pick = plan.focus_sides(
                edges, game.deploy_origins or {}, left, "side", game.rng, read.toward
            )
            if pick is None:
                return False
            log.info(
                "The %s side refused every hero: the army goes in from the %s side instead",
                " and ".join(sides),
                pick[0],
            )
            sides, spare = pick, [s for s in left if s not in pick]
            focus = pick if focus else focus
            if quakes_first:
                sides, troop_edges = quake_front(
                    edges,
                    troop_edges,
                    center,
                    sides,
                    focus,
                    game.deploy_origins,
                    game.rng,
                    game.size[0],
                )
            lightning_at = pick_lightning(
                [(t.name, t.at) for t in head.targets] if head is not None else None
            )
        ends = way_in() if quakes_first else None
        lay_points()  # (after way_in: with the heroes leading, the troops go through its middle)
        game.reward_points = edge_points
        if head is not None:
            head.plan = replace(head.plan, side=sides[0])
        if for_stars:
            game.star_plan["push"] = list(focus or [])
        return True

    def rescue():
        """A troop's first taps went nowhere: if nothing has landed yet in
        this battle, pinch out for real. A view that moves was zoomed in
        (the points were measured on it, and sat inside the base): the
        deploy points are found again on the zoomed-out one."""
        nonlocal \
            edges, \
            center, \
            rescued, \
            troop_edges, \
            sides, \
            spare, \
            storage, \
            lightning_at
        if rescued or edge_points.seen_land or fixed_points.seen_land:
            return None
        rescued = True
        was = game.refresh()
        if (
            not game.zoom_out(force=True)
            or view_change(was, game.refresh()) < VIEW_STILL
        ):
            return None  # all the way out already: the game refuses those points for another reason
        log.warning(
            "No troop was going out and the view was still zoomed in: zoomed out, finding the deploy "
            "points again"
        )
        edges, center = deploy_edges(game, cfg, war_map)
        troop_edges = edges
        if dark:
            _, storage = darkrun.look(
                game
            )  # (the storage only: the drills had their Lightning)
        if toward_loot:
            # (looked for again on the zoomed-out view)
            pick = loot_front(game, cfg, edges, target, by_base, toward=storage)
            if pick:
                sides, troop_edges = pick.sides, {**edges, **pick.stretches}
            else:
                sides = list(acfg.sides)
            spare = [s for s in acfg.sides if s not in sides]
        if quakes_first or walking:
            sides, troop_edges = quake_front(
                edges,
                troop_edges,
                center,
                sides,
                focus,
                game.deploy_origins,
                game.rng,
                game.size[0],
            )
            spare = [s for s in acfg.sides if s not in sides]
        lay_points()
        lightning_at = pick_lightning()
        return edge_points, fixed_points

    if head is not None and (
        quakes_first or walking or (focus and read.lure is not None)
    ):
        head.began = game.clock()  # (whatever goes in first starts the battle's clock)
    if focus and read.lure is not None:
        side = plan.nearest_side(edges, [s for s in focus if edges.get(s)], read.castle)
        lure_out(game, cfg, read.lure, plan.nearest_point(edges, side, read.castle))
    # The heroes and siege open the way for a ground army, and behind the Earthquakes they clear the
    # outside of the way in before the troops go down (so the troops go on inside, not round the edge).
    lead = (bool(focus) and read.kind == "ground") or quakes_first
    led_at: float | None = None  # when they went (their abilities' clocks start there)

    far = (
        quakes_first and game.quake_screen
    )  # (the Earthquakes past the edge: the bar was seen to scroll)
    if fits is None:  # (a dark elixir run saw it before its Lightning)
        fits = bool(far) or bar_fits(game, cfg)
    scrolls = bool(far) or (not fits and scroll_bar(game, cfg))
    if scrolls:
        log.info("The troop bar scrolls: deploying it a screenful at a time")
        if not far:
            rewind_bar(game, cfg)
    waves = 1 if scrolls else acfg.waves  # waves only when the whole army is on show

    air = (
        read.air_defenses
    )  # an air army's Lightning goes on these (looked for below, if it wasn't yet)
    placed: list[Card] = []
    singles_seen = placed_total = 0
    troops_seen = 0
    troops_out = False  # a troop card's units went (some or all)
    over = False  # the battle ended meanwhile
    for page in range(BAR_PAGES):
        cards = _bar_cards(game, cfg)
        if not cards and page == 0:
            raise RuntimeError(
                "the game lost its connection before the army went in"
                if lost_connection(game)
                else "no cards found in the troop bar"
            )
        if page and not cards and battle_over(game, cfg):
            # (7 Dec: the bar was swiped on 5 times more over the result, 12 s)
            log.info("The battle is over: the rest of the troop bar stays")
            over = True
            break
        told = (
            cards if by_role else [c for c in cards if c.kind == "spell"]
        )  # (auto spells: not the troops)
        found = (
            roles.identify(game.screen, told, known) if known else {}
        )  # (one screen, before any tap)
        counts = {
            card: read_count(game, card, cfg)
            for card in cards
            if card.kind not in ("single", "siege", "castle")
        }
        log.info(
            "Troop bar%s: %s",
            f" (screen {page + 1})" if scrolls else "",
            ", ".join(
                f"{roles.label(c, found)} x{counts[c]}"
                if counts.get(c)
                else roles.label(c, found)
                for c in cards
            ),
        )
        if page == 0:
            commander.note_bar(game, cards, counts)
        # The commander holds troops back in waves only with the whole bar on show, from one side.
        commanding = (
            head is not None
            and focus == [head.plan.side]
            and mode != commander.FARMING
            and page == 0
            and not scrolls
        )
        # (Heroes out on an earlier screenful. On the first, a card without colour is one to try.)
        sent = [
            c
            for c in cards
            if (
                nothing_to_send(game, game.screen, c)
                if page
                else c.kind in ("single", "siege") and _out_already(game.screen, c)
            )
        ]
        troops = [c for c in cards if c.kind == "troop" and c not in sent]
        if found and by_role:
            troops = roles.troop_order(
                troops, found
            )  # tanks, up close, Wall Breakers, ranged
        singles = [
            c
            for c in cards
            if c.kind == "castle" or (c.kind in ("single", "siege") and c not in sent)
        ]
        note_heroes(game, singles)
        spells = [c for c in cards if c.kind == "spell"]
        if keep_lightning and spells:
            # Lightning is for the drills (or Air Defenses) only: what they left stays in the bar for the next battle.
            # (``known`` stays as it is, so nothing else is played by role. None: they can't be told apart.)
            from farmbot.tasks import darkrun

            names = found if known else darkrun.names_of(game, spells)
            # (With Lightning left on it, the card the run cast from is still selected, its picture a
            # little off: not told apart, it would be cast with the others. Only where that card was: used
            # up, the game selects another, which may be a spell to cast that there's no picture of.)
            own = (
                zapped.card if zapped and zapped.left and page == zapped.page else None
            )
            held = [
                c
                for c in spells
                if darkrun.is_lightning(c, names or {})
                or (
                    own is not None
                    and c not in (names or {})
                    and min(c.right, own.right) > max(c.left, own.left)
                    and (names is None or armybar.is_selected(game.screen, c))
                )
            ]
            if held:
                log.info(
                    "Lightning stays in the bar (%s left)",
                    sum(counts.get(c) or 0 for c in held) or "count not read",
                )
                spells = [c for c in spells if c not in held]
        spells = spells_to_cast(game, spells, cfg)
        quakes = quake_cards(game, spells) if acfg.spells in QUAKE_SPELLS else []
        if (
            far and page > 0
        ):  # (cast before anyone went down: a card on show here is spent, or nearly)
            spells = [
                c
                for c in spells
                if c not in quakes or not armybar.is_spent(game.screen, c, cfg.bar)
            ]
            quakes = [c for c in quakes if c in spells]
        # Totems go straight after the first troops, round where they go in, to tank for them
        # (league: with the other spells after the squad, as before).
        totems = [] if league else totem_cards(game, spells)
        revives = revive_cards(
            game, spells
        )  # (told by their picture: for the heroes, whatever's cast)
        spells = [c for c in spells if c not in totems]
        kept = [c for c in spells if roles.spell_role(c, found) == roles.KEEP]
        if (
            kept
        ):  # (a Recall: lifting units off to place them again is a step of its own)
            log.info("Leaving %d Recall Spell card(s) in the bar", len(kept))
            spells = [c for c in spells if c not in kept]

        def cast_totems() -> None:
            nonlocal totems
            for card in totems:
                along = ring_sides(sides, league)
                log.info(
                    "Totem Spell: card at x=%d %s, %d%% out",
                    card.left,
                    f"along the {' and '.join(along)} side(s)"
                    if along
                    else "round the base",
                    round(acfg.totem_reach * 100),
                )
                cast_round_rim(
                    game,
                    card,
                    edges,
                    center,
                    counts.get(card),
                    cfg,
                    acfg.totem_reach,
                    along,
                )
            totems = []

        if page == 0 and not league:
            set_warden_mode(game, cfg, cards, singles)

        # (A siege machine or Clan Castle card alone says nothing of the front: 24 Dec, the castle's went in none of 9.)
        a_hero = any(c.kind == "single" for c in singles)
        led_first: list[Card] | None = None  # (None: no one was sent)
        if heroes_lead and (quakes or far) and page == 0 and singles:
            # The heroes and siege first, where the troops go in: they clear the outside of the
            # way, then the Earthquakes open its walls, then the troops follow.
            log.info(
                "Heroes first, either side of the way in; the Earthquakes after them"
            )

            def heroes_in() -> list[Card] | None:
                return (
                    open_funnel(
                        game,
                        cfg,
                        ends,
                        troops,
                        singles,
                        counts,
                        edge_points,
                        how="heroes",
                        wait=HERO_LEAD_WAIT,
                    )
                    if ends
                    else place_singles(game, singles, edge_points, cfg, fixed_points)
                )

            led_first = heroes_in()
            if led_first == [] and a_hero and other_front():
                led_first = heroes_in()
            if led_first:
                led_at = game.clock()
                if not ends:
                    _wait(game, cfg, acfg.star_ground_lead, SETTLE)
        if quakes_first and (quakes or far) and page == 0:
            # Before anyone goes down: the walls are open when the troops get there.
            for card in quakes:
                cast_quakes(game, card, quake_at, counts.get(card), cfg)
            if (
                not quakes
            ):  # (on the bar's last screen: swiped on to them, and back after)
                cast_far_quakes(game, cfg, quake_at)
            spells = [c for c in spells if c not in quakes]
            _beat(game, cfg, SPELL_BEAT)

        jumps = (
            [c for c in spells if roles.spell_role(c, found) == roles.JUMP]
            if focus or quakes_first
            else []
        )
        for card in jumps if page == 0 else []:
            # On the walls in the army's way, before it gets there.
            log.info(
                "%s on the walls in from the %s side",  # (a Jump, or an Overgrowth on the defences there)
                found.get(card, "jump_spell").replace("_", " ").capitalize(),
                " and ".join(sides),
            )
            cast_together(
                game,
                card,
                next(path_spots(troop_edges, center, sides, game.size[0])),
                counts.get(card),
                cfg,
            )
        spells = [c for c in spells if c not in jumps]

        def zap(cards: list[Card]) -> None:
            """The Lightning among ``cards`` on the Air Defenses; what's left of it is cast as usual."""
            nonlocal spells
            for card in cards:
                front = plan.middle(
                    [p for side in sides for p in troop_edges.get(side, [])] or [spot]
                )
                left = (
                    zap_air_defenses(game, cfg, card, counts.get(card), air, front)
                    if air
                    else (counts.get(card) or SPELL_BURST)
                )
                if troops and page == 0:  # (nobody's out yet: the view may move)
                    left = zap_out_of_view(game, cfg, card, left, air, front, troops[0])
                counts[card] = left
                if not counts[card]:
                    spells = [c for c in spells if c is not card]

        zaps = (
            []
            if league or dark or lightning_at or head is not None
            else [c for c in spells if roles.spell_role(c, found) == roles.ZAP]
        )
        if zaps and not air:
            air = air_defenses(game, cfg, troops)
        if zaps and air is not None and page == 0:
            log.info(
                "Lightning first, on the Air Defenses: the air army goes in after it"
            )
            zap(zaps)

        walked: list[
            Card
        ] = []  # the walker: out already, her ability still to fire (if it didn't on the walk)
        if walking and page == 0:
            went = hero_walk.walk(
                game,
                cfg,
                abilities_to_fire(singles),
                troops,
                [c for c in cards if c.kind == "spell"],
                counts,
                troop_edges,
                sides,
                fixed_points,
                spear=hero_walk.spear_level(village),
                home=edge_points,
            )
            if went is not None:
                singles = [c for c in singles if c is not went.hero]
                troops = [c for c in troops if c not in went.healers]
                spells = [c for c in spells if c not in went.invisibility]
                walked = [] if went.fired else [went.hero]
                singles_seen += 1
                placed_total += (
                    went.fired
                )  # (one still to fire is counted with the others, in ``here``)

        here: list[Card] = list(led_first or [])
        if (
            ends and page == 0 and not here and led_first is None
        ):  # (not where the heroes were just refused)
            here = (
                open_funnel(game, cfg, ends, troops, singles, counts, edge_points) or []
            )
            if here:
                led_at = game.clock()
        # (heroes that opened a funnel led already: the Warden stays with the army)
        if lead and singles and not here and not commanding:
            log.info(
                "%s: the heroes and siege go first, to open the way",
                "Behind the Earthquakes" if quakes_first else "Ground army",
            )
            here = place_singles(game, singles, edge_points, cfg, fixed_points)
            if (
                not here and a_hero and page == 0 and not singles_seen and other_front()
            ):  # (no walker out already)
                here = place_singles(game, singles, edge_points, cfg, fixed_points)
            if here:
                led_at = game.clock() if led_at is None else led_at
                _wait(game, cfg, acfg.star_ground_lead, SETTLE)

        def cast_spells() -> None:
            nonlocal spells
            if spells and not league:  # (league: straight after the squad, no pause)
                _beat(game, cfg, SPELL_BEAT)
            if spells and league:
                log.info(
                    "Spells: %d card(s) round the base's outer part, straight after the squad",
                    len(spells),
                )
            for card in spells:
                role = (
                    roles.REVIVE if card in revives else roles.spell_role(card, found)
                )
                name = found.get(card) or (
                    roles.REVIVE_NAME if card in revives else None
                )
                if card in quakes and acfg.quake_aim == "ring":
                    # One on a spot: a second Earthquake on the same building does it far less damage.
                    along = ring_sides(sides, league)
                    log.info(
                        "Earthquakes: one a spot %s, %d%% out",
                        f"along the {' and '.join(along)} side(s)"
                        if along
                        else "round the base",
                        round(acfg.totem_reach * 100),
                    )
                    cast_round_rim(
                        game,
                        card,
                        edges,
                        center,
                        counts.get(card),
                        cfg,
                        acfg.totem_reach,
                        along,
                    )
                elif card in quakes:
                    cast_quakes(game, card, quake_at, counts.get(card), cfg)
                elif role == roles.ZAP and lightning_at:
                    log.info(
                        "Lightning Spells at the corner of the defense picked, %s",
                        lightning_at,
                    )
                    cast_together(game, card, lightning_at, counts.get(card), cfg)
                elif (
                    card in zaps and air and page > 0
                ):  # (a bar that scrolls: the troops went in already)
                    zap([card])
                elif role in (roles.CLONE, roles.SKELETON) and way():
                    depth = (
                        roles.CLONE_DEPTH
                        if role == roles.CLONE
                        else acfg.star_spell_depth + roles.AHEAD
                    )
                    at = plan.push_spot(troop_edges, center, sides, min(depth, 0.9))
                    log.info(
                        "%s Spell %s, %s",
                        role.capitalize(),
                        "on the troops"
                        if role == roles.CLONE
                        else "ahead of the troops",
                        at,
                    )
                    cast_together(game, card, at, counts.get(card), cfg)
                elif role in (
                    roles.CLONE,
                    roles.SKELETON,
                ):  # (no one side: with the troops, round the base)
                    cast_round_rim(game, card, edges, center, counts.get(card), cfg)
                elif role in roles.LATER and scrolls and waits_already(game, name):
                    log.debug("%s waits already", name.replace("_", " ").capitalize())
                elif role == roles.HEAL and way() and (counts.get(card) or 1) > 1:
                    depth = min(acfg.star_spell_depth + roles.DEEPER, 0.9)
                    for due, at in heal_plan(
                        counts.get(card),
                        game.clock() + roles.LATER[role],
                        troop_edges,
                        center,
                        sides,
                        depth,
                    ):
                        game.later_spells.append(
                            LaterSpell(
                                card,
                                role,
                                due,
                                at,
                                1,
                                edges,
                                center,
                                one=True,
                                name=found.get(card) if scrolls else None,
                                page=getattr(game, "bar_page", 0),
                            )
                        )
                    log.info(
                        "Heal: %d one at a time along the push, %.0f s apart",
                        counts.get(card),
                        HEAL_GAP,
                    )
                elif role in roles.LATER:
                    at = role_spot(
                        role, way(), troop_edges, edges, center, sides, read.castle, cfg
                    )
                    # (a bar that scrolls: the card may have gone from where it is now; found again when due)
                    game.later_spells.append(
                        LaterSpell(
                            card,
                            role,
                            game.clock() + roles.LATER[role],
                            at,
                            counts.get(card),
                            edges,
                            center,
                            name=name if scrolls else None,
                            page=getattr(game, "bar_page", 0),
                        )
                    )
                elif (
                    role == roles.PUSH
                    and not scrolls
                    and (
                        acfg.rage_ahead
                        and (focus or quakes_first)
                        or not focus
                        and way()
                    )
                ):
                    # (spells_follow: one at a time too, not all on one spot)
                    # (timed from when the troops went down: the Warden and the abilities take a while)
                    rage_after(
                        game,
                        card,
                        counts.get(card),
                        troops_at or game.clock(),
                        edges,
                        troop_edges,
                        center,
                        sides,
                    )
                elif role == roles.PUSH and not way():
                    cast_round_rim(
                        game, card, edges, center, counts.get(card), cfg
                    )  # where the troops are
                elif acfg.spell_placement == "together":
                    cast_together(game, card, spot, counts.get(card), cfg)
                elif league:
                    cast_round_rim(game, card, edges, center, counts.get(card), cfg)
                else:
                    deploy_card(game, card, over_base, cfg)
            spells = []

        if league and troops:
            # The biggest card (the squad) first, then the Totems that tank for it, then the rest.
            troops = sorted(troops, key=lambda c: -(counts.get(c) or 0))
        # Troops in waves: earlier waves send a share of each card (by its
        # count, or one batch when unreadable); the last wave empties them.
        if acfg.totem_timing == "before" and totems:
            log.info(
                "Totem Spells first, before the troops: the defences are on them as the troops get there"
            )
            cast_totems()
        if commanding:
            early = [
                c for c in spells if c in quakes or c in revives
            ]  # (cast, or set waiting, as they always are)
            spells = [c for c in spells if c not in early]

            def after_first_wave() -> None:
                nonlocal spells, early
                cast_totems()
                held, spells, early = spells, early, []
                cast_spells()
                spells = held

            singles = [c for c in singles if c not in here]
            out, brought = here + walked, len(singles)
            left = head.command(
                commander.Field(
                    troops,
                    singles,
                    list(spells),
                    counts,
                    found,
                    first=after_first_wave,
                    rescue=rescue,
                    view=lambda: (
                        edges,
                        troop_edges,
                        center,
                        edge_points,
                        fixed_points,
                    ),
                    out=list(out),
                    castle=read.castle,
                    air_defense=nearest_air_defense(read, troop_edges, sides),
                    zap_at=lambda: lightning_at,
                    other_front=other_front,
                )
            )
            # What it left (all of it, had it given up at once) goes in the usual way, from here on.
            troops, singles, here, walked = left.troops, left.singles, left.out, []
            spells = [] if left.ended else early + left.spells
            totems = [] if left.ended else totems
            singles_seen += brought - len(singles)
            placed_total += len(out) + left.placed - len(here)
            troops_out = troops_out or left.landed
            led_at = left.heroes_at if left.heroes_at is not None else led_at
        if acfg.rage_ahead and way() and troops and not (commanding or scrolls):
            # The first Rage lies on the way in before the troops do; the others follow once they're down.
            for card in [
                c
                for c in spells
                if c not in quakes and roles.spell_role(c, found) == roles.PUSH
            ]:
                at = plan.push_spot(troop_edges, center, sides, RAGE_BEFORE)
                log.info("Rage before the troops: one on %s", at)
                cast_one(game, card, at, cfg)
                if counts.get(card) == 1:
                    spells = [c for c in spells if c is not card]
                elif counts.get(card):
                    counts[card] -= 1
        remaining = dict(counts)
        unfinished: list[Card] = []
        troops_at = None  # when the troops went down (the last wave)
        for wave in range(waves):
            if waves > 1:
                log.info("Wave %d of %d", wave + 1, waves)
            last = wave == waves - 1
            for card in troops:
                # Wall Breakers a group to a spot, not one at a time round the cycle.
                points_for = (
                    roles.grouped(edge_points)
                    if roles.is_breaker(card, found)
                    else edge_points
                )
                if last:
                    went = deploy_card(
                        game,
                        card,
                        points_for,
                        cfg,
                        fixed_points,
                        remaining.get(card),
                        rescue=rescue,
                    )
                    troops_out = troops_out or went is not None
                    if went is False:
                        unfinished.append(card)
                    if league and card is troops[0]:
                        cast_spells()
                    if card is troops[0]:
                        cast_totems()
                    continue
                left = remaining.get(card)
                share = (
                    human.share(game.rng, left, waves - wave, _rhythm(cfg))
                    if left
                    else human.batch(game.rng, acfg.taps_per_batch, _rhythm(cfg))
                )
                deploy_taps(game, card, points_for, share, cfg)
                if left:
                    remaining[card] = left - share
            if not last:
                _wait(game, cfg, acfg.wave_delay)
        troops_at = game.clock()
        cast_totems()  # (no troops on this screen: still with the army)

        if league:
            # The squad, its Totems, the other troops, then the heroes (4x once all is down).
            cast_spells()
            spells = []
        rest = [c for c in singles if c not in here]
        own = warden_points(game, rest, edge_points)
        if acfg.hero_side == "troops":
            own = troop_side_points(rest, edge_points, own)
        here += place_singles(
            game, rest, edge_points, cfg, fixed_points, own, quick=league
        )
        for card in unfinished:
            # Troops a card still holds: another go, now the others are down.
            if not armybar.is_spent(game.refresh(), card, cfg.bar):
                log.info("Card at x=%d still has units; deploying the rest", card.left)
                deploy_card(game, card, edge_points, cfg, fixed_points)
        if spells and focus and acfg.star_spell_delay > 0 and not spells_held:
            # The troops are walking in: the spells go once they're at it, not ahead of them.
            log.info(
                "Spells: about %.0f s for the push to get going", acfg.star_spell_delay
            )
            began = game.clock()
            _wait(game, cfg, acfg.star_spell_delay, SETTLE)
            spells_held = game.clock() - began
        cast_spells()
        # One more go for any hero that was refused, now on other points.
        here += place_singles(
            game,
            [c for c in singles if c not in here],
            edge_points,
            cfg,
            fixed_points,
            own,
        )
        here += walked
        note_heroes(game, here)
        singles_seen += len(singles)
        troops_seen += len(troops)
        placed_total += len(here)
        # Abilities are fired from the cards on show at the end: earlier
        # screens' cards have scrolled away.
        placed = here if scrolls else placed + here
        if scrolls and here:
            keep_hero_art(game, game.refresh(), here)
        if not scrolls or not scroll_bar(game, cfg):
            break
    if singles_seen:
        log.info(
            "Placed %d of %d hero/siege/Clan Castle card(s)", placed_total, singles_seen
        )
    landed = (
        troops_out or placed_total or edge_points.seen_land or fixed_points.seen_land
    )
    if (troops_seen or singles_seen) and not landed:
        # Every card was given up on: plain taps, the fixed lines, a zoom-out, 4 points per hero.
        # (Only ever set here: the bot reads and clears it after the round, so a later battle in the
        # same round, ranked or war, doesn't wipe it.)
        game.deploy_failed = (
            f"No troop or hero went down: {troops_seen} troop card(s) and {singles_seen} "
            "hero/siege/Clan Castle card(s) were refused after every retry"
        )
        log.warning("%s", game.deploy_failed)
    if over:
        placed = []
    elif scrolls and len(placed) < placed_total:
        # Abilities need the cards on show: the bar's end may hold only some of them (or none).
        placed = heroes_on_show(game, cfg, placed_total)

    placed = abilities_to_fire(placed)
    for spell in game.later_spells:
        spell.heroes = list(placed)
    if scrolls:
        # (the bar took a while: the heroes these watch went out only now, screens after the spells were
        # seen; the spells of one role move together, keeping their gaps)
        for role in {s.role for s in game.later_spells if s.role in roles.WATCH_HEROES}:
            group = [s for s in game.later_spells if s.role == role]
            shift = max(
                0.0, game.clock() + roles.LATER[role] - min(s.due for s in group)
            )
            for spell in group:
                spell.due += shift
    if game.later_spells:
        log.info(
            "Later: %s",
            ", ".join(
                f"{s.role} in {s.due - game.clock():.0f} s"
                if s.role != roles.REVIVE
                else "revive once a hero falls"
                for s in game.later_spells
            ),
        )
    if placed and acfg.hero_abilities:
        # Heroes: a second tap fires the ability.
        # (Their clocks leave out the spells' wait for the push: the heroes were out meanwhile.)
        since = (
            game.clock() - spells_held if led_at is None else led_at
        )  # (heroes that led: from then)
        game.abilities_waiting = (
            True  # (a later spell found again doesn't scroll their cards away)
        )
        try:
            if acfg.ability_health > 0:
                fire_abilities_when_hurt(game, placed, cfg, since)
            else:
                fire_abilities_on_time(game, placed, cfg, since)
        finally:
            game.abilities_waiting = False
        log.info("Activated %d hero ability(s)", len(placed))
    place_reward_troops(
        game, cfg
    )  # (a popup during the deploy: its troop after the army)
    game.refresh()
    speed_up(
        game, cfg
    )  # everything is down: troops, spells, heroes and siege (and their abilities)
    try:
        taken = finish_battle(
            game, cfg, target, room, for_stars, league, dark=dark, war_map=war_map
        )
        commander.finish(game, cfg, mode, head, last_result, taken)
        return taken
    finally:
        game.bar_shift, game.bar_top = (
            (),
            None,
        )  # (the village's buttons are where they are)
        game.during_wait = None


REWARD_BAR_WAIT = 3.0  # s a picked troop's card is waited for, the battle held (it mostly takes 1-2 s)
REWARD_BAR_LATE = 5.0  # s more it is looked for while the battle goes on (seen: 5 s in all, at 74%, 12 Dec)
REWARD_USED_LOOK = 3.0  # s after a reward card's use to see it used up


def _reward_watch(game: Game, cfg: Config) -> Callable[[], None]:
    """A look for a reward popup, made while the battle waits (``Game.wait``):
    one showing is taken at once. The screen the wait began with is kept."""

    def look() -> None:
        if getattr(game, "in_reward", False):
            return  # (a wait inside the pick itself)
        game.in_reward = True
        saved = game.screen, game.raw, game._has
        try:
            game.refresh()
            if game.has(T.PICK_REWARD) and game.find(T.PICK_REWARD) is not None:
                took_reward(game, cfg, saved[1])
            else:
                _keep_look(game)
                check_late_reward(game, cfg)
        finally:
            game.in_reward = False
            game.screen, game.raw, game._has = saved

    return look


def took_reward(game: Game, cfg: Config, prior: np.ndarray | None = None) -> bool:
    """A reward popup on screen: its card taken (``pick_reward``) and, if it put a
    card in the bar, the bar followed at once (``follow_bar``). True if one showed.
    ``prior``: the screenshot from before this look (the bar without the popup)."""
    popup = getattr(game, "raw", None)
    if not pick_reward(game):
        _keep_look(game)
        return False
    before = (
        _bar_before(game, cfg) or _bar_on(game, cfg, popup) or _bar_on(game, cfg, prior)
    )
    game.bar_looks = ()
    if getattr(game, "reward_picked", False):
        follow_bar(game, cfg, before)
        place_reward_troops(
            game, cfg
        )  # (at once: not after the army, by which time the battle has moved on)
    return True


def follow_bar(
    game: Game, cfg: Config, before: list[tuple[Card, bool]] | None = None
) -> None:
    """After a pick: a troop or spell card the reward brought slides into the bar
    (at its left for a troop; a spell may go among the spells) and pushes the cards
    right of it along. From then on those cards (spells, heroes, troops left) are
    read and tapped that much further right; the new card itself is used by
    ``place_reward_troops``."""
    until = game.clock() + REWARD_BAR_WAIT
    if not before:  # (no bar seen with the popup up: the first look after it)
        before = _raw_bar(game, cfg)
    while True:
        game.wait(0.4, exact=True)
        after = _raw_bar(game, cfg)
        if not before:  # (still nothing read, the popup fading: the first look with cards is the one to compare to)
            before = after
            if game.clock() < until:
                continue
        new = came_in(before, after, getattr(game, "bar_known", ()))
        if new is not None:
            break
        if game.clock() >= until:
            # (a card can take longer to slide in, 5 s at 74% (12 Dec): looked for while the battle goes on)
            game.reward_pending = (before, game.clock() + REWARD_BAR_LATE)
            return
    _card_came_in(game, before, after, new)


def check_late_reward(game: Game, cfg: Config) -> None:
    """A picked reward's card still awaited (``follow_bar``): looked for now, and
    followed and used if it has come in; given up once its time is past."""
    pending = getattr(game, "reward_pending", None)
    if not pending:
        return
    before, until = pending
    after = _raw_bar(game, cfg)
    new = came_in(before, after, getattr(game, "bar_known", ()))
    if new is None and game.clock() < until:
        return
    game.reward_pending = None
    if new is None:
        log.info(
            "Reward popup: no card came into the bar (the reward wasn't a troop or spell)"
        )
        game.reward_picked = False
        return
    _card_came_in(game, before, after, new)
    place_reward_troops(game, cfg)


def place_reward_troops(game: Game, cfg: Config) -> int:
    """The troops and spells reward popups brought (``follow_bar`` saw their cards
    come in): troops placed on the battle's points, spells cast on its spell spot.
    Returns the cards used."""
    if not getattr(game, "reward_picked", False):
        return 0
    game.reward_picked = False
    waiting, game.reward_cards = getattr(game, "reward_cards", []), []
    points = getattr(game, "reward_points", None)
    if (
        not waiting or points is None or game.find(T.RETURN_HOME)
    ):  # (the battle over: nothing to use)
        return 0
    shift, game.bar_shift = (
        game.bar_shift,
        (),
    )  # (the bar as it is: taps where the cards really are)
    used = 0
    try:
        for left, kind, since in waiting:
            game.bar_shift = shift
            x = _shifted(game, left, since)
            game.bar_shift = ()
            # (looked at until it's ready: just in, the card can still be sliding and read grey for a moment)
            card, until = None, game.clock() + REWARD_BAR_WAIT
            while card is None:
                bar = armybar.find_cards(game.refresh(), cfg.bar)
                card = next(
                    (
                        c
                        for c in bar
                        if c.kind in ("troop", "spell")
                        and abs(c.left - x) <= CARD_MOVED * 2
                        and not armybar.is_spent(game.screen, c, cfg.bar)
                    ),
                    None,
                )
                if card is None and game.clock() < until:
                    game.wait(0.4, exact=True)
                elif card is None:
                    break
            if card is not None:
                kind = card.kind
            if card is None:
                log.info("Reward popup: the %s card at x=%d is gone or spent", kind, x)
                continue
            spot = getattr(game, "spell_spot", None)
            if kind == "spell" and spot is not None:
                log.info(
                    "Reward popup: casting the spell card at x=%d on %s",
                    card.left,
                    spot,
                )
                cast_together(game, card, spot, None, cfg)
            elif kind == "troop":
                log.info("Reward popup: placing the troop card at x=%d", card.left)
                deploy_card(game, card, points, cfg)
            else:
                log.info(
                    "Reward popup: a %s card at x=%d left as it is", kind, card.left
                )
                continue
            used += 1
            game.reward_used_at = game.clock()
            until, left_over = game.clock() + REWARD_USED_LOOK, True
            while (
                left_over and game.clock() < until
            ):  # (a held finger's troops still streaming out)
                game.wait(0.5, exact=True)
                after = next(
                    (
                        c
                        for c in armybar.find_cards(game.refresh(), cfg.bar)
                        if abs(c.left - card.left) <= CARD_MOVED * 2
                    ),
                    None,
                )
                left_over = after is not None and not armybar.is_spent(
                    game.screen, after, cfg.bar
                )
            log.info(
                "Reward popup: the %s card at x=%d %s",
                kind,
                card.left,
                "still has units after its use" if left_over else "is used up",
            )
        return used
    finally:
        game.bar_shift = shift
        game.screen = None


ABILITY_CHECK = 0.5  # seconds between looks at the heroes' health
SPELL_BEAT = 0.8  # human-like: about this long between the heroes and the spells


def fire_abilities_on_time(
    game: Game, cards: list[Card], cfg: Config, since: float | None = None
) -> None:
    """Fire each ability ``hero_ability_delay`` after the heroes landed:
    all together, or, human-like, each at its own time around it.
    ``since``: when the clock started (now, if not given)."""
    acfg = cfg.attack
    times = human.ability_times(
        game.rng, len(cards), acfg.hero_ability_delay, _rhythm(cfg)
    )
    start = game.clock() if since is None else since
    for card, at in zip(human.order(game.rng, cards, _rhythm(cfg)), times):
        cast_due(game, cfg)
        wait = at - (game.clock() - start)
        if wait > 0:
            game.wait(wait, exact=True)  # (to the moment: the battle goes on meanwhile)
        game.tap(*card.center)
        watch_ability(game, card)
        game.wait(0.2)


def fire_abilities_when_hurt(
    game: Game, cards: list[Card], cfg: Config, since: float | None = None
) -> None:
    """Watch each placed hero's health bar and fire its ability once it drops
    to ``ability_health``, or when its bar disappears (about to fall), or at
    ``ability_max_wait`` at the latest (counted from ``since``, or now).

    A bar that has never shown (just landed and not drawn yet, or a card
    with no bar the bot can read) is no sign of a fall: that card fires
    on the timer instead, ``hero_ability_delay`` from ``since``. Firing it
    at once wasted the ability (15 Nov trials: 68 of 125 went off so)."""
    acfg = cfg.attack
    on = _rhythm(cfg)
    waiting = list(cards)
    seen: set[int] = set()  # cards whose bar has shown (by id: a Card may not hash)
    # Human-like: each hero's own threshold, and its own last moment.
    limit = {card: human.threshold(game.rng, acfg.ability_health, on) for card in cards}
    start = game.clock() if since is None else since
    # "At the latest" stays the latest: a hero's own deadline is a little
    # before it, never after.
    deadline = {
        card: start
        + acfg.ability_max_wait * (game.rng.uniform(0.85, 1.0) if on else 1.0)
        for card in cards
    }
    while waiting:
        screen = game.refresh()
        if took_reward(game, cfg) and game.clock() < max(
            deadline[card] for card in waiting
        ):
            continue  # (a popup that stays: the abilities still go at their latest)
        cast_due(game, cfg)
        ability_again(
            game, cfg
        )  # (one fired early may be ready again before the rest go)
        now = game.clock()
        for card in list(waiting):
            health = armybar.hero_health(screen, card)
            late = now >= deadline[card]
            if health is not None:
                seen.add(id(card))
            gone = health is None and id(card) in seen
            unread = (
                health is None
                and id(card) not in seen
                and now - start >= acfg.hero_ability_delay
            )
            if late or gone or unread or (health is not None and health <= limit[card]):
                if on and not late and health is not None:
                    game.wait(human.reaction(game.rng), exact=True)  # seen, then tapped
                game.tap(*card.center)
                watch_ability(game, card)
                game.wait(0.15)
                waiting.remove(card)
                log.info(
                    "Ability at x=%d: %s",
                    card.left,
                    "time's up"
                    if late
                    else "health gone"
                    if gone
                    else "no bar seen, on the timer"
                    if unread
                    else f"health {health:.0%}",
                )
        if waiting:
            game.wait(ABILITY_CHECK)
