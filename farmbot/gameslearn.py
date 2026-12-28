"""What Clan Games challenges really took: one row for each one played,
kept for good (months and restarts) and shared by every account of this
COCFARM, told apart by Town Hall.

A challenge is ranked by its points for the minutes it takes. Until one was
done ``ENOUGH`` times at a Town Hall that's a guess; then the real minutes
count more with each result. One that fails often ranks lower, never out:
old failures fade, so it's tried again now and then.

The file holds a JSON row a line, only ever added to: a line that doesn't
read is skipped, and a file that can't be read or written only means less
is known. Nothing here may stop the farm.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from pathlib import Path
from statistics import median
from typing import Callable

log = logging.getLogger(__name__)

FILE = "clan_games_learned.jsonl"
UNKNOWN = "clan_games_unknown"  # beside it: pictures of challenges the bot can't tell yet
UNKNOWN_KEPT = 60
ENOUGH = 3  # results before the real minutes count
RECENT = 12  # ...of which the last few are used
FADE_DAYS = 2.0  # a result counts half as much toward the odds after this long
LEAST_ODDS = 0.1  # however often it failed
SCALE = 4.0  # an amount this many times another's at most is scaled from it
DONE, STUCK, TRASHED, TIMED_OUT = "done", "stuck", "trashed", "timed out"
FAILED = (STUCK, TIMED_OUT)  # (trashed: for the farm's own reasons, a full storage say)

_lock = threading.Lock()


def path_for(home: str | Path | None) -> Path | None:
    """The one file every farm of this COCFARM shares: in the main folder
    (another farm's own is ``instances/<n>`` under it)."""
    if home is None:
        return None
    home = Path(home)
    return (home.parent.parent if home.parent.name == "instances" and home.name.isdigit() else home) / FILE


def _number(value) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 else None


class Learned:
    """The rows, and what they say of a challenge."""

    def __init__(self, path: str | Path | None = None, now: Callable[[], float] = time.time,
                 known: Callable[[str], str | None] = lambda key: None):
        self.path = Path(path) if path is not None else None
        self.now = now
        self.known = known  # a key's proper name, if the bot knows it by now (it was kept as read before)
        self.rows: list[dict] = []
        self._stamp: tuple[int, int] | None = None
        self.refresh()

    def refresh(self) -> None:
        """Reads the file again if it changed (another farm added to it)."""
        if self.path is None:
            return
        try:
            stat = self.path.stat()
            stamp = (stat.st_mtime_ns, stat.st_size)
            if stamp == self._stamp:
                return
            text = self.path.read_bytes().decode("utf-8", errors="replace")
        except OSError as e:
            if not isinstance(e, FileNotFoundError):
                log.debug("Clan Games: what was learned couldn't be read: %s", e)
            return
        rows, bad = [], 0
        for line in text.splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                row = None
            if isinstance(row, dict) and isinstance(row.get("key"), str) and isinstance(row.get("result"), str):
                # (By its name as read: its key may be the nearest name known back then.)
                row["key"] = self.known(str(row.get("name") or "")) or self.known(row["key"]) or row["key"]
                rows.append(row)
            else:
                bad += 1
        if bad:
            log.debug("Clan Games: %d line(s) of what was learned skipped: not readable", bad)
        self.rows, self._stamp = rows, stamp

    def add(self, row: dict) -> None:
        """Keeps ``row`` (in memory at least, if it can't be written)."""
        self.refresh()
        row = {"at": round(self.now()), **row}
        self.rows.append(row)
        if self.path is None:
            return
        try:
            line = json.dumps(row, ensure_ascii=False).encode("utf-8") + b"\n"
            with _lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.path, "a+b") as f:
                    if f.tell():  # (a line cut off by a crash: the new one starts on its own)
                        f.seek(-1, 2)
                        if f.read(1) != b"\n":
                            line = b"\n" + line
                    f.write(line)
                    f.flush()
                stat = self.path.stat()
                self._stamp = None if self._stamp is None else (stat.st_mtime_ns, stat.st_size)
        except (OSError, TypeError, ValueError) as e:
            log.debug("Clan Games: a result couldn't be kept: %s", e)

    def of(self, key: str, town_hall: int | None) -> list[dict]:
        """The results of challenge ``key`` at ``town_hall``, oldest first."""
        return [r for r in self.rows if r.get("key") == key and r.get("town_hall") == town_hall]

    def odds(self, key: str, town_hall: int | None) -> float:
        """How likely it is to get done: 1 until one failed, less with each
        failure, and back up as they get old."""
        done = failed = 0.0
        for row in self.of(key, town_hall):
            age = max(0.0, self.now() - (_number(row.get("at")) or 0.0)) / 86400
            weight = 0.5 ** (age / FADE_DAYS)
            if row["result"] == DONE:
                done += weight
            elif row["result"] in FAILED:
                failed += weight
        return max(LEAST_ODDS, (done + 2) / (done + failed + 2))

    def minutes(self, key: str, town_hall: int | None, need: int | None, guess: float,
                scales: bool = True) -> tuple[float, float]:
        """The minutes it takes, and how much of that is known (0: all
        ``guess``, toward 1 with more results). ``scales``: twice the
        amount takes about twice as long."""
        took = []
        for row in self.of(key, town_hall):
            minutes = _number(row.get("minutes"))
            if row["result"] != DONE or not minutes:
                continue
            was = _number(row.get("need"))
            if scales and need and was:
                minutes *= min(SCALE, max(1 / SCALE, need / was))
            took.append(minutes)
        if len(took) < ENOUGH:
            return guess, 0.0
        took = took[-RECENT:]
        known = len(took) / (len(took) + 2)
        return known * median(took) + (1 - known) * guess, known

    def tried(self, key: str, town_hall: int | None) -> bool:
        """Whether one was played at this Town Hall."""
        return bool(self.of(key, town_hall))

    def keep_unknown(self, name: str, text: str, points: int | None, picture) -> None:
        """A challenge the bot can't tell: its picture and what was read, kept
        once, so it can be added."""
        if self.path is None:
            return
        try:
            folder = self.path.parent / UNKNOWN
            label = re.sub(r"[^a-z0-9]+", "_", f"{name} {points or ''}".lower()).strip("_")[:60] or "unread"
            note = folder / f"{label}.json"
            if note.exists() or (folder.is_dir() and len(list(folder.glob("*.json"))) >= UNKNOWN_KEPT):
                return
            from farmbot import imagefile

            folder.mkdir(parents=True, exist_ok=True)
            imagefile.write(str(folder / f"{label}.png"), picture)
            note.write_text(json.dumps({"name": name, "text": text, "points": points}, ensure_ascii=False),
                            encoding="utf-8")
            log.info("Clan Games: %r isn't one the bot knows: its picture is kept in %s", name or "?", UNKNOWN)
        except Exception as e:  # noqa: BLE001 - only a record
            log.debug("Clan Games: couldn't keep an unknown challenge: %s", e)
