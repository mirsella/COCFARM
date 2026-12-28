"""The bases each search offered and what its battle brought, a line each, in
a file beside the account's village data (``x.searches.jsonl``).

The attack history (``farmbot/history.py``) has only the bases attacked. What
minimum brings the most loot an hour hangs on those passed over as well: how
much each offered, and how long looking at one takes. So every search in the
home village is kept, with its battle:

- ``bases``: gold, elixir and dark elixir of each base shown, in order (the
  last one was attacked, if there was a battle), a loot boost taken off;
- ``first_s``, ``looking_s``, ``battle_s``: seconds until the first base
  showed, from it to the last one, and the battle's, up to Return Home (what's
  done at home between two battles shows in the next line's ``time``);
- ``taken``: the share taken of the loot offered, and ``stars``;
- ``kind``: what it was for ("farm": plain farming; see :func:`kind_of`),
  ``wanted``/``any``: the minimums it went by, ``full``: the storages that
  were full, ``fills``: whether the base held enough to fill the storages.

TwinHalls reads comparable, credited searches for its daily
loot policy. For a minimum to suggest, two things matter. The share
taken and the time come from battles at bases that meet it, but what those
offer comes from every base seen: going by the attacked ones alone makes any
lower minimum look good. And what won battles pay on top doesn't grow with
the base. Tried that way on test battles, about 100 were enough to tell a minimum
far too low; between sensible ones the difference was too small to tell.

It stays on this device and never grows past ``MOST_BYTES`` (the oldest go).
Without an attack history (``bot.history`` "") nothing is kept.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from farmbot.config import Config, SearchConfig
    from farmbot.result import Result
    from farmbot.tasks.search import Loot

log = logging.getLogger(__name__)

MOST_BYTES = 300_000  # several hundred searches; the older half goes when it's reached


def path_for(village_path: str | Path | None) -> Path | None:
    """Beside the village data: ``x.village.json`` -> ``x.searches.jsonl``."""
    if village_path is None:
        return None
    p = Path(village_path)
    return p.with_name(p.name[:-len("village.json")] + "searches.jsonl" if p.name.endswith("village.json")
                       else p.stem + ".searches.jsonl")


def kind_of(cfg: Config, stars: bool, dark: bool, games: bool) -> str:
    """What the battle is for: a dark elixir run, a Clan Games challenge, the
    Star Bonus, the league bonus, or plain farming. Only the last says what
    the minimums bring."""
    if dark:
        return "dark"
    if games:
        return "games"
    if stars:
        return "stars"
    return "league" if cfg.attack.league_bonus else "farm"


class Search:
    """One search as it goes: each base shown (:meth:`base`), the battle
    begun (:meth:`battle`), and the line written once it's over (:meth:`done`)."""

    def __init__(self, path: Path | None, clock: Callable[[], float], now: datetime, wants: SearchConfig,
                 kind: str, full: set[str] | None = None):
        self.path = path  # None: nothing is kept
        self.clock = clock
        self.bases: list[list[int]] = []
        self.started = clock()
        self.first = self.last = self.fighting = self.finished = None
        self.line = {"time": now.isoformat(timespec="seconds"), "kind": kind, "wanted": wants.minimums(),
                     "any": wants.match_any, "full": sorted(full or ()), "fills": False}

    def base(self, loot: Loot) -> None:
        """A base shown (the same one again: a tap on Next that didn't take)."""
        self.last = self.clock()
        if self.first is None:
            self.first = self.last
        offered = [loot.gold, loot.elixir, loot.dark]
        if not self.bases or self.bases[-1] != offered:
            self.bases.append(offered)

    def battle(self, fills: bool = False) -> None:
        """The last base is attacked; ``fills``: it holds enough to fill the storages."""
        self.line["fills"] = fills
        self.fighting = self.clock()

    def done(self, taken: float | None = None, result: Result | None = None) -> None:
        """Write the line. Never fails the round."""
        if self.path is None or not self.bases:
            return
        try:
            _append(self.path, {
                **self.line, "first_s": round(self.first - self.started, 1),
                "looking_s": round(self.last - self.first, 1),
                "battle_s": None if self.fighting is None else round((self.finished or self.clock()) - self.fighting, 1),
                "taken": None if taken is None else round(taken, 3), "stars": result.stars if result else None,
                "bases": self.bases})
        except Exception as exc:  # noqa: BLE001 - a record is never worth a round
            log.debug("The search wasn't kept: %s", exc)


def _append(path: Path, line: dict) -> None:
    """Adds ``line`` to the file, the older ones let go when it gets too big."""
    data = (json.dumps(line, separators=(",", ":")) + "\n").encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.stat().st_size + len(data) > MOST_BYTES:
        kept = path.read_bytes()[-(MOST_BYTES // 2):]
        fresh = path.with_name(path.name + ".new")
        fresh.write_bytes(kept[kept.find(b"\n") + 1:])  # (from the first whole line on)
        fresh.replace(path)  # (never half written)
    with path.open("ab") as f:
        f.write(data)
