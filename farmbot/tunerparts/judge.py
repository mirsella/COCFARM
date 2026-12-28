"""Which of two ways to attack did better.

**Farming** goes by loot an hour: the share taken of what the base offered
(so a rich base on one side doesn't count for it), and the bonus a won
battle pays on top (``WIN_SHARE``), over the time a battle costs, the time between battles included. That time is the same for both
sides, so it's taken as one number: a change that ends battles sooner is
worth less than the battle's clock alone says.

**Star Bonus battles** go by damage; the change must not cost stars.

Single battles swing a lot (about 25 points of damage), so the number of
battles is fixed before the first one, and a change only wins on all of
them: a gain worth having, and a 90% interval above nothing. Before that a
trial can only be given up, never won, so looking early can't make a change
look good that isn't: at a quarter if the change is plainly worse, at half if
it isn't ahead at all (one that is truly better by the least gain counted is
still behind at half in about one trial in four, and would seldom have been
found with the other half either).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from farmbot.tunerparts.knobs import FARM

OWN, NEW = "own", "new"  # the sides: the settings as they are, and with the one change
PLAN = {FARM: 100, "stars": 45}  # battles a side: loot is noisier than damage, and farming battles come faster
LEAST = {FARM: 0.05, "stars": 5.0}  # the least gain worth taking: 5% loot an hour, 5 points of damage
# The loot bonus of a battle with a star, as a share of what a base offers: 0.46M gold and elixir against 0.08M
# without one, of 1.46M offered (49 battles at TH16, 25 Dec). Without it, giving up wins for speed looked free.
WIN_SHARE = 0.25
STARS_LOST = 0.1  # stars a battle the change may be behind by (the reading of two even sides)
USUAL_GAP = 60.0  # s between two battles, until enough are timed
Z = 1.645  # a 90% interval: this many standard errors either way


@dataclass(frozen=True)
class Verdict:
    """How a trial ended ("better", "worse" or "same"), and the gain with
    its 90% interval: a share of the loot an hour, or points of damage."""

    outcome: str
    gain: float
    low: float
    high: float


def _t(n: int) -> float:
    """``Z`` for ``n`` battles a side (Student's t, near enough from 5 on)."""
    return Z + (Z ** 3 + Z) / (4 * max(2 * n - 2, 1))


def _loot(rows: list[dict], gap: float) -> tuple[float, float]:
    """The log of the loot taken per second, and its variance."""
    share = np.array([r["share"] + WIN_SHARE * bool(r.get("stars")) for r in rows], float)
    time = np.array([r["seconds"] for r in rows], float) + gap
    if share.mean() <= 0:
        return -np.inf, 0.0
    rate = share.mean() / time.mean()
    return float(np.log(rate)), float((share - rate * time).var(ddof=1) / len(rows) / share.mean() ** 2)


def compare(kind: str, rows: list[dict]) -> tuple[float, float, float]:
    """The change's gain and its 90% interval, from ``rows`` of both sides."""
    own, new = ([r for r in rows if r["side"] == side] for side in (OWN, NEW))
    if kind == FARM:
        gaps = [r["gap"] for r in rows if r.get("gap") is not None]
        gap = float(np.median(gaps)) if len(gaps) >= 5 else USUAL_GAP
        (a, va), (b, vb) = _loot(own, gap), _loot(new, gap)
        if not np.isfinite(a) or not np.isfinite(b):  # (a side that never took any loot: nothing to go by)
            return 0.0, -1.0, 1.0
        room = _t(min(len(own), len(new))) * np.sqrt(va + vb)
        return tuple(float(np.expm1(v)) for v in (b - a, b - a - room, b - a + room))
    x, y = (np.array([r["damage"] for r in side], float) for side in (own, new))
    room = _t(min(len(x), len(y))) * np.sqrt(x.var(ddof=1) / len(x) + y.var(ddof=1) / len(y))
    gain = float(y.mean() - x.mean())
    return gain, float(gain - room), float(gain + room)


def _stars_kept(rows: list[dict]) -> bool:
    own, new = (np.mean([r["stars"] for r in rows if r["side"] == side]) for side in (OWN, NEW))
    return bool(new >= own - STARS_LOST)


def verdict(kind: str, rows: list[dict], plan: int | None = None) -> Verdict | None:
    """How the trial ends with ``rows`` in, or None: more battles to fight."""
    plan = plan or PLAN[kind]
    each = len(rows) // 2
    if len(rows) % 2 or each not in (plan // 4, plan // 2, plan):
        return None
    gain, low, high = compare(kind, rows)
    if each == plan:
        won = gain >= LEAST[kind] and low > 0 and (kind == FARM or _stars_kept(rows))
        return Verdict("better" if won else "worse" if high < 0 else "same", gain, low, high)
    if high < 0:
        return Verdict("worse", gain, low, high)
    if each == plan // 2 and gain <= 0:
        return Verdict("same", gain, low, high)
    return None
