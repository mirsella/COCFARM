"""Where the Lightning Spells go when a target is picked (``attack.lightning_target``).

The user picks a kind of defense. Of those found on the base, it's the one
with the most other strong defenses beside it, and the Lightnings land
toward its corner, on the side those stand: it's still well inside the
spell, and what's next to it is caught too.
"""

from __future__ import annotations

import logging
import math
from typing import TYPE_CHECKING

from farmbot import buildings, diag
from farmbot.game import T
from farmbot.geometry import Point

if TYPE_CHECKING:
    from farmbot.config import Config
    from farmbot.game import Game

log = logging.getLogger(__name__)

AUTO = "auto"  # the bot's own choice (as without the setting)
STRONGEST = "strongest"  # whichever of them hurts an army most
# One step along the base's grid on the screen, in shares of its width: across, down (24 Dec: the walls' rhythm
# on 63 kept bases, 11 and 8.25 px of 1177, the view zoomed all the way out).
TILE = (11 / 1177, 8.25 / 1177)
RADIUS = 2.0  # tiles a Lightning reaches round where it lands
HALF = 1.5  # tiles from a defense's middle to its side (they're 2 to 4 wide)
CORNER = 1.0  # tiles toward the corner along both ways of the grid: a corner itself (1.5) is 2.1 from the middle
# How far below where its picture matches a defense stands, in px of 1177 across: the picture is mostly its top
# (24 Dec: read off the average of each on 120 bases). Aimed at the top, a Lightning toward the far corner missed.
FEET = {"monolith": 17, "eagle_artillery": 10, "inferno_tower": 14, "scattershot": 5, "super_wizard_tower": 24,
        "firespitter": 15, "revenge_tower": 14, "air_defense": 13, "air_sweeper": 4, "wizard_tower": 11}
FEET_ELSE = 12
# Looked for only when picked, and never "the strongest": a sweeper hurts nothing, and every base has several Wizard
# Towers, each worth less than what stands further in.
ONLY_PICKED = {"air_sweeper": (T.AIR_SWEEPER, buildings.AIR_SWEEPER_LIKENESS),
               "wizard_tower": (T.WIZARD_TOWER, buildings.WIZARD_TOWER_LIKENESS)}
CORNERS = ((-1, -1), (1, -1), (1, 1), (-1, 1))  # top, right, bottom, left, in steps of the grid


def _apart(a: Point, b: Point, width: int) -> float:
    """How far apart two places on the screen are, in tiles."""
    across, down = (b[0] - a[0]) / (TILE[0] * width), (b[1] - a[1]) / (TILE[1] * width)
    return math.hypot((across + down) / 2, (down - across) / 2)


def stands_at(name: str, at: Point, width: int) -> Point:
    """The middle of the ground the defense ``name`` found at ``at`` stands on."""
    return at[0], round(at[1] + FEET.get(name, FEET_ELSE) * width / 1177)


def _toward(at: Point, corner: tuple[int, int], width: int) -> Point:
    """``CORNER`` tiles from the defense at ``at`` toward its ``corner``."""
    u, v = corner[0] * CORNER, corner[1] * CORNER
    return round(at[0] + (u - v) * TILE[0] * width), round(at[1] + (u + v) * TILE[1] * width)


def corner(at: Point, others: list[Point], center: Point | None, width: int) -> tuple[Point, int]:
    """Where to aim at the defense at ``at``, and how many of ``others`` are
    caught as well. With none in reach: the corner nearest the base's middle,
    where buildings stand closest together."""
    def worth(spot: Point) -> tuple:
        caught = sum(_apart(spot, o, width) <= RADIUS + HALF for o in others)
        return caught, -(math.dist(spot, center) if center is not None else 0.0)

    spot = max((_toward(at, c, width) for c in CORNERS), key=worth)
    return spot, worth(spot)[0]


def choose(found: list[tuple[str, Point]], wanted: str, center: Point | None, front: Point | None,
           width: int) -> tuple[str, Point, int] | None:
    """Of the defenses ``found`` (the most dangerous first), the one to aim
    at: its kind, the spot and how many others are caught. None of the kind
    ``wanted`` found: the most dangerous kind that was."""
    if not found:
        return None
    kinds = {name for name, _ in found}
    kind = wanted if wanted in kinds else found[0][0]
    best = None
    for name, at in found:
        if name != kind:
            continue
        spot, caught = corner(at, [p for _, p in found if p != at], center, width)
        rank = (caught, -(math.dist(at, front) if front is not None else 0.0))  # (else the nearest to the push)
        if best is None or rank > best[0]:
            best = rank, (name, spot, caught)
    return best[1]


def aim(game: Game, cfg: Config, edges: dict[str, list[Point]], center: Point | None,
        front: Point | None, flies: bool = False, known: list[tuple[str, Point]] | None = None) -> Point | None:
    """Where every Lightning goes this battle, on the screen as it is now;
    None: no target is picked, or none of the defenses the bot knows is found.
    ``flies``: the army does (an Air Defense hurts nothing else). ``known``:
    the strong defenses found on this screen already, the worst first."""
    wanted = cfg.attack.lightning_target
    if wanted == AUTO:
        return None
    from farmbot import commander
    from farmbot.tasks import darkrun

    screen = game.refresh()
    air = buildings.find(game.vision, screen, T.AIR_DEFENSE, buildings.AIR_DEFENSE_LIKENESS)
    if not known:
        known = [(t.name, t.at) for t in
                 commander.find_targets(game.vision, screen, edges, center, commander.Army(kind="air"), air)]
        known.sort(key=lambda k: -commander.DANGER["big"].get(k[0], 0))
    known = [(n, at) for n, at in known if n != "air_defense"]
    air = [("air_defense", at) for at in air]
    known = air + known if flies else known + air
    if wanted in ONLY_PICKED:
        seen = buildings.find(game.vision, screen, *ONLY_PICKED[wanted])
        if wanted == "wizard_tower":  # (off the base, a snowy tree or a rock can pass for one)
            hull = commander.outline(edges, center)
            seen = [at for at in seen if hull is not None and commander.within(hull, at)]
        known += [(wanted, at) for at in seen]
    width = screen.shape[1]
    found = [(n, stands_at(n, at, width)) for n, at in known]
    # (one under a button can't be hit: another is picked)
    picked = choose([(n, at) for n, at in found if darkrun.aimable(at, game, cfg)], wanted, center, front, width)
    links = diag.links(("Lightning goes for", "attack.lightning_target"))
    if picked is None:
        log.info("Lightning: none of the defenses it could go for was found on this base", extra=links)
        return None
    name, spot, caught = picked
    if not darkrun.aimable(spot, game, cfg):
        spot = min((at for n, at in found if n == name), key=lambda at: math.dist(at, spot))
    asked = commander.TARGET_TEXT.get(wanted)
    log.info("Lightning: at the corner of the %s, %s%s%s", commander.TARGET_TEXT[name], spot,
             f", {caught} more beside it" if caught else "",
             f" (no {asked} found)" if asked and name != wanted else "", extra=links)
    return spot
