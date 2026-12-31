"""What one player's own battles teach: which challenges pay, and when a loot offer is good enough."""

from __future__ import annotations

import hashlib
import json
import logging
from statistics import mean, median

from farmbot import gameslearn

log = logging.getLogger(__name__)
MIN_SEARCHES = 24


def account_key(village):
    """Never pool unrecognised players under an anonymous default."""
    identity = getattr(village, "tag", "")
    return hashlib.sha256(identity.encode()).hexdigest()[:20] if identity else None


class Challenges(gameslearn.Learned):
    """Prefer measurements for this army. Other armies still inform the prior."""

    army = ""

    def of(self, key, town_hall):
        all_rows = super().of(key, town_hall)
        mine = [r for r in all_rows if r.get("army") == self.army]
        return mine if len(mine) >= gameslearn.ENOUGH else all_rows


def search_rate(path, key, kind, room):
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
