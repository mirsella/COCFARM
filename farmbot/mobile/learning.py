"""Private, reversible trials. A trial affects only one deployment decision.

The established strategy remains in the settings. Trials use the upstream
judge's paired schedule, early abandonment and fixed minimum winning sample.
"""

from __future__ import annotations

import hashlib
import json
import logging
import random
from pathlib import Path
from statistics import mean, median

from farmbot import gameslearn, tuner
from farmbot.tunerparts import judge

log = logging.getLogger(__name__)
WARMUP = 8
MIN_SEARCHES = 24


def account_key(village):
    """Never pool unrecognised players under an anonymous default."""
    identity = getattr(village, "tag", "")
    return hashlib.sha256(identity.encode()).hexdigest()[:20] if identity else None


def _winning(rows):
    decision = judge.verdict("stars", rows)
    if decision is None:
        return None
    if decision.outcome != "better":
        return False
    old, new = ([r for r in rows if r["side"] == s] for s in (judge.OWN, judge.NEW))

    # A damage gain alone should not buy slower bonuses or fewer survivors.
    def rate(group):
        return sum(r["stars"] for r in group) / sum(r["seconds"] for r in group)

    return (
        rate(new) >= rate(old)
        and mean(r["survivors"] for r in new)
        >= mean(r["survivors"] for r in old) - 0.25
    )


class Trials:
    def __init__(self, path: Path):
        self.path = path
        self.state = tuner.load(path)
        self.groups = self.state.setdefault("trials", {})
        self.current = None

    def choose(self, group: str) -> bool:
        if self.current is not None:
            return self.current == (group, judge.NEW)
        trial = self.groups.setdefault(group, {"seen": 0, "rows": []})
        if "won" in trial:
            return trial["won"]
        rows = trial["rows"]
        if trial["seen"] < WARMUP:
            side = None
        elif len(rows) % 2:
            side = judge.OWN if rows[-1]["side"] == judge.NEW else judge.NEW
        else:
            side = trial.setdefault("next", random.choice((judge.OWN, judge.NEW)))
        self.current = group, side
        return side == judge.NEW

    def finish(self, stars, damage, seconds, *, survivors=0, valid=True):
        if not self.current:
            return
        group, side = self.current
        self.current = None
        trial = self.groups[group]
        if (
            valid
            and stars is not None
            and damage is not None
            and 1 <= seconds <= tuner.LONGEST
            and 0 <= damage <= 100
            and 0 <= stars <= 3
        ):
            trial["seen"] += 1
            trial.pop("next", None)
            if side:
                trial["rows"].append(
                    dict(
                        side=side,
                        stars=stars,
                        damage=damage,
                        seconds=round(seconds, 2),
                        survivors=survivors,
                    )
                )
                won = _winning(trial["rows"])
                if won is not None:
                    trial["won"] = won
                    log.info(
                        "TwinHalls: %s after %d trials: %s",
                        group,
                        len(trial["rows"]),
                        "adopted" if won else "kept baseline",
                    )
        self.save()

    def save(self):
        try:
            tuner._save(self.path, self.state)
        except OSError as exc:
            log.warning("Could not save strategy trials: %s", exc)


class Challenges(gameslearn.Learned):
    """Prefer measurements for this army. Other armies still inform the prior."""

    army = ""

    def of(self, key, town_hall):
        all_rows = super().of(key, town_hall)
        mine = [r for r in all_rows if r.get("army") == self.army]
        return mine if len(mine) >= gameslearn.ENOUGH else all_rows

    def pace(self):
        attempts = [
            r
            for r in self.rows[-50:]
            if isinstance(r.get("minutes"), (int, float)) and r["minutes"] > 0
        ]
        minutes = sum(r["minutes"] for r in attempts)
        points = sum(
            r["points"]
            for r in attempts
            if r.get("result") == gameslearn.DONE and isinstance(r.get("points"), int)
        )
        return round(points / minutes, 1) if minutes else None


def search_rate(path, key, kind, room, since):
    """Estimate the value of continuing to search, in useful gold + elixir/s.

    Use *all* offers in comparable searches for the expected next base, and
    measured storage credits only for capture efficiency. Require a history
    with headroom; a capped balance tells little about the army's efficiency.
    """
    if not path or not path.is_file() or not key or kind not in ("farm", "stars"):
        return None
    samples, offers = [], []
    try:
        for line in path.read_bytes().splitlines():
            try:
                r = json.loads(line)
                if (
                    r.get("player") != key
                    or r.get("kind") != kind
                    or r.get("epoch") != since
                    or not r.get("credited")
                    or r["fills"]
                    or r["any"]
                ):
                    continue
                bases = r["bases"]
                battle = r["battle_s"]
                looking = r["first_s"] + r["looking_s"]
                if not bases or not 1 < battle < 600 or not 0 <= looking < 900:
                    continue
                values = [min(g, room.gold) + min(e, room.elixir) for g, e, d in bases]
                gold, elixir = r["credited"][:2]
                got = min(gold, room.gold) + min(elixir, room.elixir)
                if values[-1] > 0 and min(gold, elixir) >= 0 and min(values) >= 0:
                    samples.append(
                        (min(1.0, got / values[-1]), battle, looking, len(values))
                    )
                    offers.extend(values)
            except (ValueError, KeyError, TypeError, AttributeError, IndexError):
                continue  # interrupted write or pre-TwinHalls record
    except OSError as exc:
        log.warning("Search history unavailable: %s", exc)
        return None
    if len(samples) < MIN_SEARCHES:
        return None
    capture, battle, looking, counts = zip(*samples)
    seconds = sum(looking) / sum(counts)
    fight = median(battle)
    efficiency = median(capture)
    # Compare stopping thresholds by the expected time to see a qualifying
    # offer, not just how rich the accepted opponents were.
    best = 0.0
    for floor in range(0, 3_000_001, 150_000):
        eligible = [v for v in offers if v >= floor]
        if len(eligible) >= 8:
            best = max(
                best,
                mean(eligible)
                * efficiency
                / (fight + seconds * len(offers) / len(eligible)),
            )
    if best <= 0:
        return None
    return Rate(best, efficiency, fight, seconds)


class Rate:
    def __init__(self, best, capture, fight, search):
        self.best, self.capture, self.fight, self.search = best, capture, fight, search

    def worth(self, gold, elixir, count):
        # Waiting another search has a cost. Ignore elapsed (sunk) time.
        return (gold + elixir) * self.capture >= self.best * max(
            0, self.fight - self.search
        )
