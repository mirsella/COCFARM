"""Where and when spells land: spots, earthquake paths, the rim, the rages and heals to come."""

from __future__ import annotations

import itertools
import logging
import math
from dataclasses import dataclass, field
from typing import Iterator, TYPE_CHECKING

from farmbot import lootspots, plan, roles
from farmbot.armybar import Card
from farmbot.attackparts.opening import BaseRead
from farmbot.attackparts.points import base_center
from farmbot.config import Config
from farmbot.game import Game
from farmbot.geometry import Point, Rect, scaled, STANDARD_WIDTH

if TYPE_CHECKING:
    import random
    from farmbot.config import AttackConfig

log = logging.getLogger("farmbot.tasks.attack")  # (its lines keep the name they had in attack.py)

GOLDEN_ANGLE = math.pi * (3 - math.sqrt(5))  # each spread spell this far round from the last: evenly round, any count
SPREAD_JITTER = 0.15  # spread spells: this share in or out of the reach, and of a radian round, at random
RING_GAP = math.radians(15)  # no deploy point this near a direction (cut off by the buttons): the ring's ellipse there


def _ring(edges: dict[str, list[Point]], center: Point | None):
    """The base's centre and a function giving, for a direction (in the
    base's own proportions: radians round an ellipse), the point of the
    deploy ring that way."""
    every = [p for pts in edges.values() for p in pts]
    cx, cy = center or base_center(edges)
    rx = max(max(abs(x - cx) for x, _ in every), 1)
    ry = max(max(abs(y - cy) for _, y in every), 1)
    angles = [(math.atan2((y - cy) / ry, (x - cx) / rx), (x, y)) for x, y in every]

    def toward(angle: float) -> tuple[float, float]:
        def off(a: float) -> float:
            return abs((a - angle + math.pi) % math.tau - math.pi)

        gap, point = min(((off(a), p) for a, p in angles), key=lambda t: t[0])
        if gap > RING_GAP:
            return cx + rx * math.cos(angle), cy + ry * math.sin(angle)
        return point

    return (cx, cy), toward, min(rx, ry)


def spell_points(edges: dict[str, list[Point]], center: Point | None, reach: float,
                 rng: random.Random | None = None) -> Iterator[Point]:
    """Spread spells: points ``reach`` of the way from the centre to the
    deploy ring, evenly round the centre (each one a golden angle on from
    the last, from a random start), a little in or out at random. However
    many spells there are, they go all round the base, not in a row."""
    (cx, cy), toward, _ = _ring(edges, center)
    start = rng.random() * math.tau if rng is not None else 0.0
    for k in itertools.count():
        angle, out = start + k * GOLDEN_ANGLE, reach
        if rng is not None:
            angle += rng.uniform(-SPREAD_JITTER, SPREAD_JITTER)
            out *= 1 + rng.uniform(-SPREAD_JITTER, SPREAD_JITTER)
        x, y = toward(angle)
        yield round(cx + (x - cx) * out), round(cy + (y - cy) * out)


SPOT_REACH = 0.4  # random spell spot: this share of the way from the centre to the deploy ring, at most (the middle half)
SPOT_MOVE = 0.5  # a random spot is at least this share of SPOT_REACH from the last battle's
SPOT_TRIES = 30


def spell_spot(edges: dict[str, list[Point]], center: Point | None, how: str, rng: random.Random,
               last: Point | None = None) -> Point:
    """The one spot for spells cast together: the middle of the base, or a
    random spot within its middle half, a new one each battle (well away
    from ``last``, the last battle's). The deploy ring lies outside the
    walls, so "half the base" is under half the way out to it."""
    (cx, cy), toward, near = _ring(edges, center)
    if how != "random":
        return round(cx), round(cy)
    spot = (round(cx), round(cy))
    for _ in range(SPOT_TRIES):
        x, y = toward(rng.random() * math.tau)
        reach = SPOT_REACH * math.sqrt(rng.random())  # sqrt: spread evenly over the area, not bunched at the centre
        spot = round(cx + (x - cx) * reach), round(cy + (y - cy) * reach)
        if last is None or math.dist(spot, last) >= SPOT_MOVE * SPOT_REACH * near:
            break
    return spot


def spell_aim(edges: dict[str, list[Point]], center: Point | None, focus: list[str] | None,
              acfg: AttackConfig, rng: random.Random,
              last: Point | None = None) -> Point:
    """The spells' one spot this battle. Fought for stars, they follow the
    push (``focus``: its sides): its spot, or with "random" somewhere
    round it, new each battle. Else :func:`spell_spot`."""
    if not focus:
        return spell_spot(edges, center, acfg.spell_spot, rng, last)
    px, py = plan.push_spot(edges, center, focus, acfg.star_spell_depth)
    if acfg.spell_spot != "random":
        return px, py
    _, _, near = _ring(edges, center)
    spot = (px, py)
    for _ in range(SPOT_TRIES):
        angle, reach = rng.random() * math.tau, SPOT_REACH * near * 0.5 * math.sqrt(rng.random())
        spot = round(px + reach * math.cos(angle)), round(py + reach * math.sin(angle))
        if last is None or math.dist(spot, last) >= SPOT_MOVE * SPOT_REACH * near * 0.25:
            break
    return spot


def quake_spots(first: Point, edges: dict[str, list[Point]], center: Point | None,
                rng: random.Random) -> Iterator[Point]:
    """Where Earthquakes go, a few at a time: the spells' spot first, then
    new random spots in the middle half, each well away from the last."""
    spot = first
    while True:
        yield spot
        spot = spell_spot(edges, center, "random", rng, spot)


# Earthquakes on the troops' way in ("path"): each spot this share of the way
# from the stretch the troops go down on to the base's centre. The deploy
# line lies a little outside the walls: the first opens the outer walls in
# front of them, the next the walls round the core.
QUAKE_DEPTHS = (0.3, 0.55, 0.8)
QUAKE_CLEAR = 45.0  # px on a screen 860 wide: an Earthquake spot is this far from the troops' deploy points at least
QUAKE_STEP = 0.05  # ...moved this share further in at a time until it is
QUAKE_DEEPEST = 0.9


def path_spots(edges: dict[str, list[Point]], center: Point | None, sides: list[str],
               width: int = STANDARD_WIDTH) -> Iterator[Point]:
    """Where Earthquakes go on the troops' way in from ``sides`` (their
    stretches in ``edges``): the outer walls in front of them first, then
    deeper toward the core; any more spots on the deepest. Never on the
    grass the troops go down on: a deploy line far out from the walls (a
    wide field, the fixed lines) puts a share of the way in still outside
    them, so a spot that near the troops' points goes further in."""
    near = [p for s in sides for p in edges.get(s, [])]
    clear = scaled(QUAKE_CLEAR, width)
    for depth in itertools.chain(QUAKE_DEPTHS, itertools.repeat(QUAKE_DEPTHS[-1])):
        spot = plan.push_spot(edges, center, sides, depth)
        while near and depth < QUAKE_DEEPEST and min(math.dist(spot, p) for p in near) < clear:
            depth = min(depth + QUAKE_STEP, QUAKE_DEEPEST)
            spot = plan.push_spot(edges, center, sides, depth)
        yield spot


def quake_front(edges: dict[str, list[Point]], troop_edges: dict[str, list[Point]], center: Point | None,
                sides: list[str], push: list[str] | None, origins: dict[str, str],
                rng: random.Random, width: int
                ) -> tuple[list[str], dict[str, list[Point]]]:
    """Where the troops go in behind the Earthquakes: the push's sides when
    fought for stars, else one side (the widest found on the base itself; the
    one with the most points if none was), and on each only its stretch
    facing the quakes' line, so the whole army goes through the opening
    together. Returns those sides and the troops' points with the stretches."""
    have = [s for s in sides if troop_edges.get(s)]
    if not have:
        return sides, troop_edges
    entry = [s for s in push or [] if s in have]
    if not entry:
        entry = plan.focus_sides(troop_edges, origins, have, "side", rng) or [
            max(have, key=lambda s: len(troop_edges[s]))]
    at = plan.push_spot(troop_edges, center, entry, 0.0)  # the middle of the entry's points
    return entry, {**troop_edges, **{s: lootspots.front(troop_edges[s], at, width) for s in entry}}


RIM_REACH = 0.45  # league spells: this share of the way from the base's centre out to its deploy diamond (the outer buildings)
RIM_ISO = 0.75  # the map's diamond: its half-height at most this share of its half-width
SIDE_ROW = 4  # Totems along fewer sides: more than this on a side go in two rows...
SIDE_STAGGER = 0.2  # ...every other one this share of the reach nearer the middle
# Each side's quarter of the diamond, from this angle round (y down: 0 the right corner, pi/2 the bottom one).
CORNERS = {"se": 0.0, "sw": math.pi / 2, "nw": math.pi, "ne": 1.5 * math.pi}
BAR_CLEAR = 40  # px a spell spot keeps above the troop bar (it would pick a card there)


def rim_points(edges: dict[str, list[Point]], center: Point | None, count: int, rng: random.Random | None = None,
               reach: float = RIM_REACH, width: int | None = None, sides: list[str] | None = None) -> list[Point]:
    """``count`` spots evenly round the base's outer part (not its middle),
    from a random start, a little in or out and round at random. ``width``:
    the screen's, whose middle the base's is taken to be when the deploy
    points show on its left or right half only. ``sides``: the troops went
    in from these only (fewer than four): the spots go along those sides of
    the diamond, a line on each, not all round."""
    # A diamond, as the map is (an oval through the deploy points reaches out
    # past the base's corners, onto the grass the troops went down on). Its
    # width from the side points; its height no more than the map's shape
    # allows (the top and bottom points are cut short by the screen).
    every = [p for pts in edges.values() for p in pts]
    cx, cy = center or base_center(edges)
    left = [p for side in ("nw", "sw") for p in edges.get(side, [])]
    right = [p for side in ("ne", "se") for p in edges.get(side, [])]
    if left and right:
        # The diamond's left and right corners are level with its middle
        # (the top and bottom points are cut short by the screen's edges).
        low, high = min(left), max(right)
        cx, cy = (low[0] + high[0]) / 2, (low[1] + high[1]) / 2
    elif width and (left or right):
        # One half only (2 Dec: ne and se): the red line's own middle is that
        # half's, so the spots bunched there at half the size. The battle
        # opens with the base in the screen's middle; the corner found is
        # level with it.
        corner = max(right) if right else min(left)
        if (corner[0] - width / 2) * (1 if right else -1) > 0:
            cx, cy = width / 2, corner[1]
    rx = max(max(abs(x - cx) for x, _ in every), 1)
    ry = rx * RIM_ISO
    along = [s for s in CORNERS if s in (sides or ())]
    if along and len(along) < len(CORNERS):
        return _side_points(along, (cx, cy), rx, ry, count, rng, reach)
    start = rng.random() * math.tau if rng is not None else 0.0
    step = math.tau / max(count, 1)
    spots = []
    for k in range(count):
        angle, out = start + k * step, reach
        if rng is not None:
            angle += rng.uniform(-SPREAD_JITTER, SPREAD_JITTER) * step / 2
            out *= 1 + rng.uniform(-SPREAD_JITTER, SPREAD_JITTER) / 2
        c, s = math.cos(angle), math.sin(angle)
        edge = abs(c) + abs(s)  # (on the diamond |x|/rx + |y|/ry = 1)
        spots.append((round(cx + rx * c / edge * out), round(cy + ry * s / edge * out)))
    return spots


def _side_points(sides: list[str], middle: Point, rx: float, ry: float, count: int, rng: random.Random | None,
                 reach: float) -> list[Point]:
    """rim_points along ``sides`` only: the spots shared out between them,
    each side's evenly along its line (that side of the diamond, ``reach``
    of the way out), a little in or out and along at random. More than
    SIDE_ROW on one side: every other one SIDE_STAGGER nearer the middle,
    two rows, not bunched in one."""
    cx, cy = middle
    quarter = math.pi / 2
    spots = []
    for i, side in enumerate(sides):
        k = count // len(sides) + (i < count % len(sides))
        step = quarter / max(k, 1)
        for j in range(k):
            angle, out = CORNERS[side] + (j + 0.5) * step, reach
            if k > SIDE_ROW and j % 2:
                out *= 1 - SIDE_STAGGER
            if rng is not None:
                angle += rng.uniform(-SPREAD_JITTER, SPREAD_JITTER) * step / 2
                out *= 1 + rng.uniform(-SPREAD_JITTER, SPREAD_JITTER) / 2
            c, s = math.cos(angle), math.sin(angle)
            edge = abs(c) + abs(s)
            spots.append((round(cx + rx * c / edge * out), round(cy + ry * s / edge * out)))
    return spots


def ring_sides(sides: list[str], league: bool) -> list[str] | None:
    """The sides Totems (and ring Earthquakes) go along: the troops' when
    they went in from fewer than all four; None (all round) when from every
    side, or in a league bonus battle (everything round the whole base)."""
    if league or len(set(sides) & set(CORNERS)) >= len(CORNERS):
        return None
    return [s for s in sides if s in CORNERS] or None


def clear_of_bar(spots: list[Point], game: Game, cfg: Config) -> list[Point]:
    """``spots`` kept on the map: none on the troop bar (a tap there picks
    a card) or off the screen's edges (a spot far out, the base's bottom
    corner cut short by the screen)."""
    if game.screen is None:
        return spots
    h, w = game.screen.shape[:2]
    bar = Rect.from_list(cfg.bar.band).resolve(w, h).y
    low = (getattr(game, "bar_top", None) or bar) - BAR_CLEAR
    return [(min(max(x, BAR_CLEAR), w - BAR_CLEAR), min(max(y, BAR_CLEAR), low)) for x, y in spots]


RAGE_FIRST = 4.0  # rage_ahead: s after the troops are down that the first Rage goes, as they reach the walls
RAGE_GAP = 9.0  # ...and between one Rage and the next (Valkyries fight their way in slowly)
RAGE_DEPTH = 0.6  # the first this far in along the way (0: the deploy line, 1: the centre)
RAGE_STEP = 0.12  # each next one this much further in (30 Nov: 0.2 every 6 s ran well ahead of the Valkyries)
RAGE_DEEPEST = 0.85


def rage_plan(count: int | None, start: float, edges: dict[str, list[Point]], center: Point | None,
              sides: list[str]) -> list[tuple[float, Point]]:
    """rage_ahead: when (by the game's clock) and where each of a Rage card's
    ``count`` spells goes: one at a time, ahead of the troops on their way in
    from ``sides``, each further in than the last. None: the count wasn't
    read, so one card's worth is guessed at 3."""
    return [(start + RAGE_FIRST + i * RAGE_GAP,
             plan.push_spot(edges, center, sides, min(RAGE_DEPTH + i * RAGE_STEP, RAGE_DEEPEST)))
            for i in range(count or 3)]


def rage_after(game: Game, card: Card, count: int | None, start: float, edges: dict[str, list[Point]],
               troop_edges: dict[str, list[Point]], center: Point | None, sides: list[str]) -> None:
    """rage_ahead: the ``count`` Rages left on ``card`` set to follow, each when due (:func:`cast_due`)."""
    for due, at in rage_plan(count, start, troop_edges, center, sides):
        game.later_spells.append(LaterSpell(card, roles.PUSH, due, at, 1, edges, center, one=True))
    log.info("Rage: %d one at a time ahead of the troops, from %.0f s", count or 3, RAGE_FIRST)


HEAL_GAP = 7.0  # a Heal card's spells one at a time: s between one and the next (a Heal lasts about that long)
HEAL_STEP = 0.1  # ...each this much further in than the last, following the troops in
HEAL_DEEPEST = 0.85


def heal_plan(count: int | None, start: float, edges: dict[str, list[Point]], center: Point | None,
              sides: list[str], depth: float) -> list[tuple[float, Point]]:
    """When (by the game's clock) and where each of a Heal card's ``count``
    spells goes: one at a time, from ``start``, the first ``depth`` of the
    way in from ``sides``, each next one further in as the troops get there."""
    return [(start + i * HEAL_GAP, plan.push_spot(edges, center, sides, min(depth + i * HEAL_STEP, HEAL_DEEPEST)))
            for i in range(count or 1)]


@dataclass
class LaterSpell:
    """A spell card cast a while after the push's spells (see :mod:`farmbot.roles`)."""
    card: Card
    role: str
    due: float  # by the game's clock
    spot: Point | None  # one spot; None: round the base's outer part, where the troops are
    count: int | None
    edges: dict = field(default_factory=dict)
    center: Point | None = None
    heroes: list = field(default_factory=list)  # placed heroes: one hurt brings a Heal sooner, one gone a Revive
    one: bool = False  # just one spell of the card (rage_ahead), not all it holds
    tries: int = 0  # a Revive's taps that brought no one back: given up on after REVIVE_TRIES
    not_before: float = 0.0  # a Revive the game wouldn't select (no one down after all): looked at again from then
    name: str | None = None  # the spell, on a bar that scrolls: its card is found again by its picture when due
    page: int = 0  # the bar's screenful it was seen on (swipes on from the start): looked for that way first


def role_spot(role: str, focus: list[str] | None, troop_edges: dict[str, list[Point]], edges: dict[str, list[Point]],
              center: Point | None, sides: list[str], castle: Point | None, cfg: Config) -> Point | None:
    """Where a later spell of ``role`` goes: a Poison on the Clan Castle (or
    the middle); a Freeze or Ice Block on the base ahead of the troops, never
    on them (it freezes them too): further in than the Skeletons from one side,
    else the middle; a Heal a little further in than the push's spells when
    the army goes in from one side, else round the base's outer part with
    the troops."""
    if role in roles.AT_CASTLE:
        return castle or center or base_center(edges)
    if role in roles.FROZEN:
        if focus:  # (an Ice Block after the Freeze: the next stretch in)
            depth = cfg.attack.star_spell_depth + roles.AHEAD + roles.DEEPER * (2 if role == roles.ICE else 1)
            return plan.push_spot(troop_edges, center, sides, min(depth, 0.9 if role == roles.FREEZE else 0.95))
        return center or base_center(edges)
    if focus:
        return plan.push_spot(troop_edges, center, sides, min(cfg.attack.star_spell_depth + roles.DEEPER, 0.9))
    return None


def nearest_air_defense(read: BaseRead, troop_edges: dict[str, list[Point]], sides: list[str]) -> Point | None:
    """The Air Defense nearest where an air army goes in (a Lightning's
    target), or None: not an air army, or no Air Defense found."""
    front = [p for s in sides for p in troop_edges.get(s, [])]
    if read.kind != "air" or not read.air_defenses or not front:
        return None
    fx, fy = plan.middle(front)
    return min(read.air_defenses, key=lambda a: math.dist(a, (fx, fy)))


def waits_already(game: Game, name: str | None) -> bool:
    """A spell already waiting by its picture: a spell is one card, and on a
    bar that scrolls it shows on two screenfuls where they overlap."""
    return name is not None and any(s.name == name for s in getattr(game, "later_spells", []))
