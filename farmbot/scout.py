"""Choose an approach to a visible objective, using the game's isometric map."""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np

from farmbot.geometry import Point
from farmbot.plan import TRUSTED
from farmbot.vision import TemplateLibrary, match_template

TOP_MARGIN = 18  # clearance for tap jitter and the system gesture area
BUILDER_WIDE_ZOOM = 0.79  # relative building size after a full pinch on the POCO
REFERENCE_MAP_SCALE = 1718 / 1605  # POCO building pictures, relative to the PC map


def map_scale(width: int, height: int) -> float:
    """At normal zoom, the game fits either the height or the width of the map."""
    return max(width / 1605, height / 920)


class Scout:
    """Building pictures are from the POCO at 1718 px. Search at half
    resolution, above the troop bar. These matches steer deployment only;
    they are never tapped."""

    def __init__(self, library: TemplateLibrary, screen: np.ndarray, bottom: int):
        self.library = library
        h, w = screen.shape[:2]
        self._visible = screen[:bottom]
        self._reference_scale = map_scale(w, h) / REFERENCE_MAP_SCALE
        self._zoom(1.0)

    def _zoom(self, zoom: float) -> None:
        self.scale = self._reference_scale * zoom
        k = 0.5 / self.scale
        self.map = cv2.resize(
            self._visible, None, fx=k, fy=k, interpolation=cv2.INTER_AREA
        )

    def find(
        self, folder: str, threshold: float, drop: int = 0, art_scale: float = 1.0
    ) -> list[Point]:
        """Find distinct buildings, moving from the roof to the footprint."""
        if not self.library.has(folder):
            return []
        hits = []
        for _, art in self.library.get(folder):
            picture = cv2.resize(
                art,
                None,
                fx=0.5 * art_scale,
                fy=0.5 * art_scale,
                interpolation=cv2.INTER_AREA,
            )
            hits.extend(match_template(self.map, picture, threshold))
        found = []
        for m in sorted(hits, key=lambda hit: -hit.score):
            point = (round(m.x * 2 * self.scale), round((m.y * 2 + drop) * self.scale))
            if all(math.dist(point, old) > 40 * self.scale for old in found):
                found.append(point)
        return found

    def town_hall(self) -> Point | None:
        halls = self.find("buildings/town_hall", 0.72, 20)
        return halls[0] if len(halls) == 1 else None

    def builder_base(self, first: bool) -> PekkaPlan | None:
        """Calibrate this stage from the roof before measuring defenses and distances."""
        objective = "builder/scout/" + ("hall" if first else "outpost")
        halls = self.find(objective, 0.76, 35)
        # A pinch can zoom the battlefield farther out without changing the
        # troop bar. Never use another zoom to break an ambiguous match.
        if not halls:
            self._zoom(BUILDER_WIDE_ZOOM)
            halls = self.find(objective, 0.76, 35)
        if len(halls) != 1:
            return None
        hazards = []
        for name in BUILDER_WEIGHTS:
            places = self.find("builder/scout/" + name, 0.8, 24)
            hazards.extend((name, p) for p in places[: 2 if name == "crusher" else 1])
        # Firecrackers on the darker stone map can score as low as 0.69.
        rockets = [] if first else self.find("builder/scout/firecrackers", 0.69, 20)
        return PekkaPlan(halls[0], hazards, rockets, self.scale)


def _delta(a: Point, b: Point) -> tuple[float, float]:
    return b[0] - a[0], (b[1] - a[1]) / 0.75


def _distance(a: Point, b: Point) -> float:
    return math.hypot(*_delta(a, b))


def clearance(start: Point, end: Point, defense: Point) -> float:
    """Distance to the segment the army travels, including both ends."""
    dx, dy = _delta(start, end)
    x, y = _delta(start, defense)
    t = min(1.0, max(0.0, (x * dx + y * dy) / max(1, dx * dx + dy * dy)))
    return math.hypot(x - dx * t, y - dy * t)


def zap_priority(start: Point, end: Point, defense: Point) -> float:
    # A launcher covering the approach matters more than a nearby one
    # behind the dragons. Among those on the route, take the first one first.
    return clearance(start, end, defense) + 0.22 * _distance(start, defense)


@dataclass(frozen=True)
class Entry:
    side: str
    middle: Point
    flanks: tuple[Point, Point]
    cost: float  # length including the narrow-entry and defense penalties


def dragon_entry(
    edges: dict[str, list[Point]],
    origins: dict[str, str],
    sides: list[str],
    hall: Point,
    air: list[Point],
    scale: float,
) -> Entry | None:
    """Shortest measured approach with room for a dragon on either flank.

    Keep the main group away from the ends of the legal line. With eleven
    bolts, budget for two kills; penalize exposure to the remaining defenses.
    Distances and penalties are in reference-screen pixels.
    """
    entry = None
    for side in sides:
        if origins.get(side) not in TRUSTED:
            continue
        points = [p for p in edges.get(side, []) if p[1] >= TOP_MARGIN * scale]
        for p in points:
            # Use actual drop points, including on an irregular red line.
            flanks = [q for q in points if 90 * scale <= math.dist(q, p) <= 290 * scale]
            pairs = [
                (a, b)
                for i, a in enumerate(flanks)
                for b in flanks[i + 1 :]
                if math.dist(a, b) >= 0.9 * (math.dist(a, p) + math.dist(b, p))
            ]
            if not pairs:
                continue
            a, b = min(
                pairs,
                key=lambda pair: sum(abs(math.dist(q, p) - 190 * scale) for q in pair),
            )
            cost = _distance(p, hall) / scale
            # A narrow opening is worth taking for an exposed hall, but
            # prefer a wider funnel when the two approaches are similar.
            if min(math.dist(a, p), math.dist(b, p)) < 110 * scale:
                cost += 65
            if origins[side] != "red line":
                cost += 45  # inferred from buildings, so the drop may be refused
            remaining = sorted(air, key=lambda ad: zap_priority(p, hall, ad))[2:]
            cost += sum(
                max(0, 240 - clearance(p, hall, ad) / scale) * 0.65 for ad in remaining
            )
            if entry is None or cost < entry.cost:
                entry = Entry(side, p, (a, b), cost)
    return entry


# Extra walking distance worth taking to avoid a direct encounter. A
# Crusher on top of a group of ground troops is the most expensive.
BUILDER_WEIGHTS = {"crusher": 270, "mega_tesla": 160, "giant_cannon": 125}


@dataclass(frozen=True)
class PekkaPlan:
    hall: Point
    hazards: list[tuple[str, Point]]
    firecrackers: list[Point]
    scale: float

    def _ground_risk(self, start: Point) -> float:
        return sum(
            BUILDER_WEIGHTS[name] * max(0, 1 - clearance(start, self.hall, pos) / (185 * self.scale))
            for name, pos in self.hazards
        )

    def entry(self, points: dict[str, Point], preferred: str) -> str:
        def cost(side: str) -> float:
            start = points[side]
            distance = _distance(start, self.hall) / self.scale
            # A clipped corner can sit inside the deployment exclusion zone.
            score = max(distance, 320) + max(0, 250 - distance)
            return score + self._ground_risk(start)

        return min(points, key=lambda side: (cost(side), side != preferred))

    def flank(self, start: Point, candidates: list[Point]) -> Point | None:
        """A nearby second lane, without diverting troops into a Crusher."""
        risk = self._ground_risk(start)
        choices = []
        for point in candidates:
            gap = _distance(start, point) / self.scale
            if not 85 <= gap <= 210:
                continue
            danger = self._ground_risk(point)
            if danger > risk + 30:
                continue
            length = _distance(point, self.hall) / self.scale
            choices.append((danger + 0.4 * length + abs(gap - 145), point))
        return min(choices)[1] if choices else None

    def switch_at(self, hero: str | None, start: Point, threshold: float) -> float:
        """Trade a wounded hero for a fresh one sooner on an unfavorable route."""
        if not hero or not threshold:
            return threshold
        anti_air = any(
            clearance(start, self.hall, pos) < 225 * self.scale
            for pos in self.firecrackers
        )
        ground = self._ground_risk(start)
        if (hero == "copter" and anti_air and ground < 100) or (
            hero == "machine" and not anti_air and ground > 135
        ):
            return max(threshold, 0.75)
        return threshold

    def blast_target(self, position: Point, blasted: set[Point]) -> Point | None:
        """One early Overcharge per building, with the objective first."""
        for target in (self.hall, *(p for _, p in self.hazards)):
            if target not in blasted and _distance(position, target) <= 94 * self.scale:
                return target
        return None
