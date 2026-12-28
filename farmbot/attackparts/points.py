"""Where troops go down: open ground, each side's points, the funnel's ends, the Warden's place."""

from __future__ import annotations

import itertools
import logging
import math
from typing import Callable, Iterator, TYPE_CHECKING

import numpy as np

from farmbot import result
from farmbot import armybar, deployzone, human, lootspots, redline as rl
from farmbot.armybar import Card
from farmbot.config import Config
from farmbot.game import Game, T
from farmbot.geometry import middle, Point, points_along, scaled, STANDARD_WIDTH

if TYPE_CHECKING:
    import random

log = logging.getLogger("farmbot.tasks.attack")  # (its lines keep the name they had in attack.py)

BUTTON_ROW_MARGIN = 24  # px on a screen 860 wide kept clear above End Battle's picture: the buttons' outlines
# (Boost Army's and Boost Heroes' too) start about 7 px above the picture's top there, and a troop tap lands up
# to 3 px off (Discord, 30 Nov: 12 px, unscaled, left 2 px at 1177 wide; taps pressed Boost Heroes, and the
# heroes were never placed)
RIGHT_CORNER = (0.88, 0.56, 0.86)  # the speed button and the Overall Damage: x from, y from, y to (screen shares)


def in_corner(point: Point, width: int, height: int) -> bool:
    """``point`` is on the speed button or the Overall Damage, right of the map."""
    x0, y0, y1 = RIGHT_CORNER
    return point[0] >= x0 * width and y0 * height <= point[1] <= y1 * height


def button_row_top(game: Game) -> int | None:
    """Top of the row of battle buttons (End Battle, Boost Army, Boost
    Heroes, Next): taps at or below it could press one of them, so no troop
    is dropped there. ``None`` if neither End Battle nor Next is seen."""
    tops = [m.y - m.h // 2 for name in (T.END_BATTLE, T.NEXT) if game.has(name)
            for m in game.find_all(name, first=True)[:1]]  # (any of End Battle's pictures)
    if not tops:
        return None
    h, w = game.screen.shape[:2] if game.screen is not None else (result.STANDARD_HEIGHT, STANDARD_WIDTH)
    w = min(w, h * STANDARD_WIDTH // result.STANDARD_HEIGHT)  # (a phone's wide screen: its buttons go by its height)
    return round(min(tops) - scaled(BUTTON_ROW_MARGIN, w))


POINT_MAX_BLOCKED = 0.5  # a red-line point with more non-ground around it is dropped
SIDE_MAX_BLOCKED = 0.2  # and a side whose points typically have more is not trusted
TEXTURE_SIDE_MAX = 0.2  # with no grass to judge by: a side whose points are typically busier with edges is a wall's
# Grass in shade (the skull jungle's forest) reads partly as non-ground: a
# side just over SIDE_MAX_BLOCKED is still trusted where its points sit on
# plain ground, hardly any edges round them.
SHADED_SIDE_MAX = 0.35
PLAIN_SIDE_MAX = 0.1


def on_open_ground(screen: np.ndarray, points: list[Point], cfg: Config, blocked: np.ndarray | None = None,
                   rims: bool = False) -> list[Point]:
    """Red-line points that sit on open ground. The real boundary runs over
    grass; wall edges that look like it (golden walls do) sit among
    buildings, so a side whose points are mostly cluttered is dropped.
    ``blocked``: the screen's ``deployzone.open_ground``, if already made.
    ``rims``: a line found along the rims of ground of its colour
    (``RedLine.rims``): wall edges inside a base can look like that too,
    so with no grass to judge by it isn't used.

    With hardly any grass or dirt on screen (a city's paving, a stone
    floor, snow, ice) the ground's colour tells nothing; there a point is
    judged by how busy with edges it is round about instead
    (:func:`deployzone.texture`): the line runs over plain ground, a
    (golden) wall's edge through a clutter of buildings. Texture also
    rescues a side on grass in shade, just over the grass limit
    (``SHADED_SIDE_MAX``), whose points are plain round about."""
    if not points:
        return points
    if blocked is None:
        blocked = deployzone.open_ground(screen, cfg.zone)
    most, side_most = POINT_MAX_BLOCKED, SIDE_MAX_BLOCKED
    if deployzone.unknown_ground(blocked):
        if rims:
            return []
        blocked, most, side_most = deployzone.texture(screen), deployzone.TEXTURE_BUSY, TEXTURE_SIDE_MAX
    shares = [float(blocked[y, x]) for x, y in points]
    kept = [p for p, b in zip(points, shares) if b <= most]
    if not kept:
        return []
    typical = sorted(b for b in shares if b <= most)[len(kept) // 2]
    if typical > side_most:
        if side_most != SIDE_MAX_BLOCKED or typical > SHADED_SIDE_MAX:
            return []
        busy = deployzone.texture(screen)
        if sorted(float(busy[y, x]) for x, y in kept)[len(kept) // 2] > PLAIN_SIDE_MAX:
            return []
    return kept


def fixed_lines(width: int, cfg: Config) -> dict[str, list[Point]]:
    """Points along the configured ``deploy_lines``. They are for a screen
    ``deploy_lines_width`` wide; the map is centred, so they shift with the
    screen's width, and points that end up off screen are dropped."""
    shift = (width - cfg.attack.deploy_lines_width) // 2
    lines = {}
    for side, (x1, y1, x2, y2) in cfg.attack.deploy_lines.items():
        line = points_along((x1 + shift, y1), (x2 + shift, y2), 12)
        lines[side] = [p for p in line if 10 <= p[0] < width - 10] or line
    return lines


ARMY_OUTS = 2  # times the push's side is tried further out before the others are brought in


class DeployPoints:
    """Endless deploy points that alternate between sides and walk along
    each side, so troops spread around the base. A batch can be taken from
    one side (:meth:`take`), so a side whose points the game refuses (a
    guessed line running through a base that fills the map, say) shows up,
    and is dropped: troops then go only where they land."""

    def __init__(self, edges: dict[str, list[Point]], sides: list[str], rng=None, human_like: bool = False,
                 spare: list[str] | tuple[str, ...] = ()):
        # ``spare``: sides kept back ("Fewer sides some battles"), brought in
        # if the game refuses the ones in use, so troops always have somewhere to go.
        # Human-like: each side's points from a random one, in a random
        # direction, and the sides in a new order each battle (the same
        # points: only where along them, and which side first).
        self.rng, self.human_like = rng, human_like and rng is not None
        on = self.human_like
        self.streams = {s: itertools.cycle(human.walk(rng, edges[s], on)) for s in [*sides, *spare]
                        if edges.get(s)}
        if not self.streams:
            raise RuntimeError("no deploy points on any side")
        first = [s for s in self.streams if s in sides] or list(self.streams)
        self.reserve = [s for s in self.streams if s not in first]
        self.live = human.order(rng, first, on) if on else first
        self.misses: dict[str, int] = {}
        self.turn = 0
        self.seen_land: set[str] = set()  # sides where troops have landed
        self.redrawn: set[str] = set()  # sides moved onto the red line a refusal showed
        self.war_map = False  # a clan war base: the red line isn't judged by the ground around it
        self.dropped: dict[str, int] = {}  # troop taps per side
        self.spots: list[tuple[str, Point, float]] = []  # where units went out: side, point, how many
        self.all_round = False  # league bonus farming: each batch round every side, a tap each (not one side's)
        self.round_sides: list[str] = []  # the sides the last :meth:`round` batch went to
        self.center = base_center(edges)
        self.stepped: dict[int, Point] = {}  # hero/siege cards (by x) the game refused: where to try next
        self.steps: dict[int, float] = {}  # ...and how far out from the base that is, px
        self.points = {s: list(edges[s]) for s in self.streams}
        self.outs = 0  # times the push's one side was moved out for the troops (:meth:`further`)

    def __iter__(self) -> DeployPoints:
        return self

    def _side(self) -> str:
        side = self.live[self.turn % len(self.live)]
        self.turn += 1
        return side

    def __next__(self) -> Point:
        return next(self.streams[self._side()])

    def take(self, count: int) -> tuple[str, list[Point]]:
        """``count`` points along one side, the sides taking turns. Human-
        like, now and then one is passed over: a person's taps along a side
        aren't evenly spaced."""
        side = self._side()
        stream = self.streams[side]
        batch = []
        for _ in range(count):
            if self.human_like and self.rng.random() < SKIP_POINT:
                next(stream)
            batch.append(next(stream))
        self.dropped[side] = self.dropped.get(side, 0) + count
        return side, batch

    def line(self, units: int) -> tuple[str, list[Point]]:
        """A stretch of one side for a finger to slide along with ``units``
        streaming out: its next points, as far as they follow on from one
        another (not across the gap between the side's two ends), about
        SLIDE_PER_UNIT of it for each unit. One point: no room to slide."""
        side = self._side()
        stream = self.streams[side]
        path = [next(stream)]
        length = 0.0
        while length < units * human.SLIDE_PER_UNIT and len(path) < LINE_POINTS:
            point = next(stream)
            step = math.hypot(point[0] - path[-1][0], point[1] - path[-1][1])
            if step > human.SLIDE_JUMP or point in path:
                break
            path.append(point)
            length += step
        self.dropped[side] = self.dropped.get(side, 0) + 1
        return side, path

    def round(self, count: int) -> list[Point]:
        """``count`` troop taps round the sides, a point each."""
        batch, self.round_sides = [], []
        for _ in range(count):
            side = self._side()
            self.dropped[side] = self.dropped.get(side, 0) + 1
            self.round_sides.append(side)
            batch.append(next(self.streams[side]))
        return batch

    def went(self, side: str, points: list[Point], units: int) -> None:
        """``units`` went out on ``points`` of ``side`` (seen on the card's count)."""
        if units > 0 and points:
            self.spots += [(side, point, units / len(points)) for point in points]

    def heart(self) -> tuple[str, Point, int] | None:
        """Where the troops are thickest: the point units went out on with
        the most of them within HEART_REACH of it, as (side, point, how
        many), or None if none were seen to go out."""
        best = None
        for side, (x, y), _ in self.spots:
            if side not in self.live:
                continue
            near = sum(n for _, (px, py), n in self.spots if math.hypot(px - x, py - y) <= HEART_REACH)
            if best is None or near > best[2]:
                best = (side, (x, y), near)
        return None if best is None else (best[0], best[1], round(best[2]))

    def busiest(self) -> str | None:
        """The side most troops went to (of those still in use), if any did."""
        sides = [s for s in self.live if self.dropped.get(s)]
        return max(sides, key=lambda s: self.dropped[s]) if sides else None

    def on_side(self, side: str) -> Iterator[Point]:
        """Points along just ``side``."""
        stream = self.streams[side]
        while True:
            yield next(stream)

    def refused(self, side: str) -> bool:
        """A batch from ``side`` went nowhere: after SIDE_REFUSALS of them
        in a row the side is dropped. True while there are other sides to
        try (False: this is the last one)."""
        if len(self.live) == 1 and self.reserve:
            log.info("Deploy points: the %s side is refused; bringing in %s", side, ", ".join(self.reserve))
            self.live += self.reserve
            self.reserve = []
        if len(self.live) == 1:
            return False
        self.misses[side] = self.misses.get(side, 0) + 1
        if self.misses[side] >= SIDE_REFUSALS and side in self.live:
            self.live.remove(side)
            log.info("Deploy points: the %s side is refused; using %s", side, ", ".join(self.live))
        return True

    def back(self, side: str, count: int) -> None:
        """``count`` taps on ``side`` were refused: they don't count as troops gone there."""
        self.dropped[side] = max(self.dropped.get(side, 0) - count, 0)

    def further(self, px: float, on_map: Callable[[Point], bool]) -> bool:
        """The push's one side took none of the troops: before the other
        sides are brought in, it's tried ``px`` further out, then twice as
        far again (live, 25 Dec: the heroes and Earthquakes went in on a side
        whose red line hadn't been found, and the army on another: 0 stars)."""
        if len(self.live) != 1 or not self.reserve or self.seen_land or self.outs >= ARMY_OUTS or px <= 0:
            return False
        self.outs += 1
        side = self.live[0]
        out = [p for p in (step_out(p, self.center, px * self.outs) for p in self.points[side]) if on_map(p)]
        if not out:
            return False
        self.points[side] = out
        self.streams[side] = itertools.cycle(human.walk(self.rng, out, self.human_like))
        log.info("Deploy points: the %s side is refused; trying it %.0f px further out", side, px * self.outs)
        return True

    def move_out(self, px: float, on_map: Callable[[Point], bool]) -> None:
        """The one side in use, ``px`` further out from the base: heroes were
        refused on it and went down that far out, so its own points are
        inside the red line too. (Else the army is refused there and goes in
        from another side, away from them.) Not once troops have landed."""
        if len(self.live) != 1 or self.seen_land:
            return
        side = self.live[0]
        out = [p for p in (step_out(p, self.center, px) for p in self.points[side]) if on_map(p)]
        if out:
            self.points[side] = out
            self.streams[side] = itertools.cycle(human.walk(self.rng, out, self.human_like))
            log.info("Deploy points: heroes went down %.0f px further out on the %s side; the army goes in from there",
                     px, side)

    def landed(self, side: str) -> None:
        """Troops landed on ``side``: its misses are forgotten."""
        self.misses[side] = 0
        self.seen_land.add(side)

    def redraw(self, side: str, screen: np.ndarray, cfg: Config) -> bool:
        """A batch from ``side`` was refused, and a refused tap makes the
        game show the red line: read it off ``screen`` and move the sides
        it shows (that haven't landed troops yet) onto it, once each. True
        if ``side`` moved."""
        if side in self.redrawn or not cfg.redline.enabled:
            return False
        self.redrawn.add(side)
        found = rl.detect(screen, cfg.redline)
        if found is None:
            return False
        moved = []
        for s, points in found.sides.items():
            if s not in self.streams or (s != side and (s in self.seen_land or s in self.redrawn)):
                continue
            if not self.war_map:
                points = on_open_ground(screen, points, cfg, rims=found.rims)
            if len(points) >= cfg.redline.min_side_points:
                self.streams[s] = itertools.cycle(human.walk(self.rng, points, self.human_like))
                self.points[s] = list(points)
                self.redrawn.add(s)
                self.misses[s] = 0
                moved.append(s)
        if moved:
            log.info("Deploy points: the red line showed; %s moved onto it", ", ".join(moved))
        return side in moved

    def restore(self) -> None:
        """Every side back (the taps were lost, not refused)."""
        self.live = [s for s in self.live if s in self.streams] + [s for s in self.streams if s not in self.live]
        self.reserve = []
        self.misses.clear()


SIDE_REFUSALS = 2  # batches in a row a side's points go nowhere before it's dropped
SKIP_POINT = 0.2  # human-like: chance a point along a side is passed over


def cycle_points(edges: dict[str, list[Point]], sides: list[str], rng: random.Random | None = None,
                 human_like: bool = False, spare: list[str] | tuple[str, ...] = ()) -> DeployPoints:
    """Deploy points round ``sides`` in turn (:class:`DeployPoints`)."""
    return DeployPoints(edges, sides, rng, human_like, spare)


FUNNEL_REACH = 1.6  # a funnel's two ends: this many FRONT_REACHes either way of the middle of the way in
TIGHT_REACH = 35.0  # px on a screen 860 wide: push_lead "heroes": the troops' drop either way of the way in's middle


def tight_front(points: list[Point], at: Point, width: int) -> list[Point]:
    """push_lead "heroes": the troops' drop, the few points of ``points``
    nearest ``at`` (the middle of the way in), so they all go through the
    opening the heroes cleared either side of, none wandering round outside."""
    nearest = min(points, key=lambda p: math.dist(p, at))
    reach = scaled(TIGHT_REACH, width)
    return [p for p in points if math.dist(p, nearest) <= reach] or [nearest]


def funnel_ends(edges: dict[str, list[Point]], sides: list[str], at: Point, width: int,
                share: float = FUNNEL_REACH) -> tuple[Point, Point] | None:
    """The two ends of a funnel round ``at`` (the middle of the way in), on
    the deploy points of ``sides`` (their whole length): the point nearest
    FUNNEL_REACH away on one side of it, then the one nearest that far on the
    other (well away from the first). None without points both ways.
    ``share``: how far, in FRONT_REACHes, if not FUNNEL_REACH."""
    points = [p for s in sides for p in edges.get(s, [])]
    if not points:
        return None
    reach = lootspots.scaled(lootspots.FRONT_REACH * share, width)
    first = min(points, key=lambda p: abs(math.dist(p, at) - reach))
    other = [p for p in points if math.dist(p, first) >= reach]
    if not other:
        return None
    second = min(other, key=lambda p: abs(math.dist(p, at) - reach))
    return first, second


def step_out(point: Point, center: Point, px: float) -> Point:
    """``point`` moved ``px`` further from ``center``, along the line from it."""
    dx, dy = point[0] - center[0], point[1] - center[1]
    far = math.hypot(dx, dy) or 1.0
    return round(point[0] + dx / far * px), round(point[1] + dy / far * px)


def base_center(edges: dict[str, list[Point]]) -> Point:
    """The middle of the deploy points' extent (:func:`geometry.middle`)."""
    x, y = middle([p for pts in edges.values() for p in pts])
    return int(x), int(y)


def batches_for(count: int | None, cfg: Config) -> int:
    """How many batches a card of ``count`` units may take: enough for half
    its taps to be refused (too close to the base, or lost in a burst), and
    never fewer than max_batches_per_card."""
    acfg = cfg.attack
    if not count:
        return acfg.max_batches_per_card
    needed = math.ceil(count * TAPS_PER_UNIT / max(acfg.taps_per_batch, 1)) + 2
    return min(max(acfg.max_batches_per_card, needed), MAX_BATCHES)


TAPS_PER_UNIT = 1.5  # taps allowed per unit on a card
MAX_BATCHES = 60  # a card's batches at most, whatever its count


def _landed(points: Iterator[Point], side: str | None, went_round: bool) -> None:
    """Troops went out on ``side``'s batch, or on a batch round every side
    (``went_round``: all its sides). Marked even when the batch emptied the
    card: else a battle whose cards each go down in one batch (league bonus
    farming) never shows a landing, and a later batch that seems to go
    nowhere is taken for a view still zoomed in: pinched mid-battle, its
    deploy points found again among the troops."""
    if side is not None:
        points.landed(side)
    elif went_round and isinstance(points, DeployPoints):
        for s in dict.fromkeys(points.round_sides):
            points.landed(s)


LINE_POINTS = 12  # of a side's points a slide goes through at most


HEART_REACH = 130  # px: troops this near a point count as with it (the Warden's aura reaches about as far)


def warden_points(game: Game, singles: list[Card], points: Iterator[Point]) -> dict[Card, Iterator[Point]]:
    """The Grand Warden's card (from its picture), with the point most
    troops went out at (then others on that side, should the game refuse
    it): a person puts him right with the troops he's to guard. Where
    they went wasn't seen (waves, an unread card): the side with the most."""
    if not singles or not isinstance(points, DeployPoints) or not game.vision.library.has(T.WARDEN_CARD):
        return {}
    heart = points.heart()
    side = heart[0] if heart else points.busiest()
    if side is None:
        return {}
    # His picture is just the mouth and beard: the card's corners show his equipment and the air/ground
    # button, which differ from one account to the next (with them in, it matched 0.77 on another account).
    pictures = [picture for _, picture in game.vision.library.get(T.WARDEN_CARD)]  # (his looks: one per portrait)
    screen = game.refresh()
    warden = next((c for c in singles if any(armybar.card_is(screen, c, p) for p in pictures)), None)
    if warden is None:
        log.debug("Grand Warden: his card isn't among the %d hero card(s) (not brought, or a look not known)", len(singles))
        return {}
    if heart is None:
        log.info("Grand Warden goes on the %s side, with the most troops (%d)", side, points.dropped[side])
        return {warden: points.on_side(side)}
    log.info("Grand Warden goes where most troops went out: (%d, %d) on the %s side, %d of them",
             heart[1][0], heart[1][1], side, heart[2])
    return {warden: itertools.chain([heart[1]], points.on_side(side))}


def troop_side_points(singles: list[Card], points: Iterator[Point],
                      own: dict[Card, Iterator[Point]]) -> dict[Card, Iterator[Point]]:
    """``hero_side`` "troops": every hero and siege machine with the troops,
    on the side most of them went out (from the point they were thickest, if
    seen); the Warden keeps his own points in ``own``."""
    if not singles or not isinstance(points, DeployPoints):
        return own
    heart = points.heart()
    side = heart[0] if heart else points.busiest()
    if side is None:
        return own
    together = itertools.chain([heart[1]] if heart else [], points.on_side(side))
    log.info("Heroes and siege go on the %s side, with the troops", side)
    return {c: own.get(c, together) for c in singles}
