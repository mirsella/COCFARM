"""The strong defenses packed round a Town Hall.

Ten Electro Dragons reach a Town Hall with two or three of them beside it, and die on the way to one with
many. Of 17 bases fought on 29 December to 1 January, the two with PACKED or more gave one star each; the
five that fell whole had none to three.
"""

import logging

from farmbot import buildings, commander, scout
from farmbot.game import Rect

log = logging.getLogger(__name__)

KINDS = ("inferno_tower", "scattershot", "monolith", "eagle_artillery")
AROUND = 160  # px of a 1718 px wide screen, as the army flies
SAME = 32  # px: two kinds of picture this near each other matched one building
PACKED = 5
DRAWN_AT = 1.26  # of their pictures' size, until this screen's own size is known


def around(vision, screen, hall, scale=1.0):
    """Where they stand, each once, the surest first."""
    size = vision.building_size or DRAWN_AT
    reach = round((AROUND + 40) * scale)
    h, w = screen.shape[:2]
    left, top = max(0, hall[0] - reach), max(0, hall[1] - reach)
    region = Rect(left, top, min(w, hall[0] + reach) - left, min(h, hall[1] + reach) - top)
    seen = []
    for kind in KINDS:
        for folder, limit in commander.TARGETS[kind]:
            seen += [(score - limit, at, kind)
                     for score, at in buildings._at(vision, screen, f"buildings/{folder}", limit, size, region)]
    found = []
    for _, at, kind in sorted(seen, reverse=True):
        if (scout._distance(at, hall) <= AROUND * scale
                and all(scout._distance(at, other) > SAME * scale for _, other in found)):
            found.append((kind, at))
    return found


def near(game, screen, hall, scale=1.0):
    """``around``, for a battle: a failure counts as none, and is logged."""
    try:
        return around(game.vision, screen, hall, scale)
    except Exception:  # noqa: BLE001
        log.warning("The defenses round the Town Hall couldn't be counted: taken as none", exc_info=True)
        return []
