"""A CSV log of every attack: the base's loot and what you actually gained.

Gains come from your own resource bar, read just before the search and
again when the bot is back home, so they include the star bonus and
anything the base had that the scouting numbers didn't show.

The log keeps every attack for good. What the attacks of past months add up
to is kept beside it (``-totals.json``), so only the last month or two are
read one by one: see :func:`book`. That file is only a shortcut: without it,
or when the log was changed by hand, it's made again.
"""

from __future__ import annotations

import copy
import csv
import hashlib
import json
import logging
import os
from bisect import bisect_right
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable, Iterator

from farmbot.tasks.search import Loot

log = logging.getLogger(__name__)

COLUMNS = ["time", "target_gold", "target_elixir", "target_dark",
           "gold_before", "elixir_before", "dark_before",
           "gained_gold", "gained_elixir", "gained_dark",
           "searches", "stars", "damage", "account"]  # (the last four added later: older lines leave them empty)


# A gain is what the storages' numbers say after a battle less before it: a
# digit too many or too few in either makes it millions.
BONUS_ROOM = Loot(3_000_000, 3_000_000, 100_000)  # more than any Star Bonus and league bonus on top of a base's loot
LARGEST_STORAGE = Loot(40_000_000, 40_000_000, 600_000)  # more than any village's storages hold


def believable(target: Loot, gained: Loot, holds: dict[str, int] | None = None) -> bool:
    """Whether a battle at a base offering ``target`` can have ended with
    ``gained``: no more than the base's loot and the bonuses, and no less
    than what one upgrade started meanwhile may cost, which is at most what
    the storage ``holds`` (by kind; not known: the largest there is)."""
    for kind in ("gold", "elixir", "dark"):
        got = getattr(gained, kind)
        if got > getattr(target, kind) + getattr(BONUS_ROOM, kind):
            return False
        if -got > ((holds or {}).get(kind) or getattr(LARGEST_STORAGE, kind)):
            return False
    return True


@dataclass
class AttackRecord:
    time: datetime
    target: Loot  # the "Available Loot" of the base attacked
    before: Loot | None  # your resources before the search
    after: Loot | None = None  # and once back home
    taken: float | None = None  # share of ``target`` taken, read during the battle
    searches: int | None = None  # bases looked at, the one attacked included
    stars: int | None = None  # off the result screen (None: not read)
    damage: int | None = None  # Total damage, %
    account: str = ""  # the profile playing ("": none yet)
    detail: dict = field(default_factory=dict)  # Android battle metadata; excluded from the raw CSV
    search_cost: int = 0  # observed gold spent up to the accepted opponent; CSV stays net
    interrupted: bool = False  # player input before the post-battle balance was read

    @property
    def gained(self) -> Loot | None:
        """The loot gained (after less before), or None if either is unknown."""
        if self.before is None or self.after is None:
            return None
        return Loot(self.after.gold - self.before.gold, self.after.elixir - self.before.elixir,
                    self.after.dark - self.before.dark)

    def row(self) -> list[str]:
        """The record as a row of the history CSV."""
        def triple(loot: Loot | None) -> list[str]:
            return [str(v) for v in (loot.gold, loot.elixir, loot.dark)] if loot else ["", "", ""]

        def num(value: int | None) -> str:
            return "" if value is None else str(value)

        return [self.time.isoformat(timespec="seconds"), *triple(self.target), *triple(self.before), *triple(self.gained),
                num(self.searches), num(self.stars), num(self.damage), self.account]


def append(path: str | Path, record: AttackRecord) -> None:
    """Appends ``record`` to the history CSV at ``path``, with a header if
    it's new (an older header is brought up to date first)."""
    path = Path(path)
    new = not path.exists() or path.stat().st_size == 0
    path.parent.mkdir(parents=True, exist_ok=True)
    if not new:
        _upgrade_header(path)
    with path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if new:
            writer.writerow(COLUMNS)
        writer.writerow(record.row())


def _upgrade_header(path: Path) -> None:
    """A file started by an older COCFARM has fewer columns: its header
    line is rewritten with today's, so the new columns get their names
    (its old lines just leave them empty)."""
    with path.open(newline="", encoding="utf-8") as f:
        header = next(csv.reader(f), None)
    if header is None or header == COLUMNS or header != COLUMNS[:len(header)]:
        return  # (current, or not one of ours: left alone)
    with path.open(newline="", encoding="utf-8") as f:
        f.readline()  # (the old header)
        rest = f.read()
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")  # (whole or not at all: it's the only copy)
    try:
        with temp.open("w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(COLUMNS)
            f.write(rest)
        os.replace(temp, path)
    except OSError as exc:  # (open in a spreadsheet, say: tried again at the next attack)
        log.debug("The attack log's header wasn't rewritten: %s", exc)
        temp.unlink(missing_ok=True)


def add(a: Loot, b: Loot) -> Loot:
    """``a`` and ``b`` added up."""
    return Loot(a.gold + b.gold, a.elixir + b.elixir, a.dark + b.dark)


def credited(change: Loot | None, search_cost: int = 0) -> Loot | None:
    """Amounts added to storage, excluding matchmaking and unrelated debits."""
    if change is None:
        return None
    return Loot(max(0, change.gold + search_cost), max(0, change.elixir), max(0, change.dark))


def sum_loot(amounts: Iterable[Loot | None]) -> Loot:
    """``amounts`` added up (None ones left out)."""
    total = Loot(0, 0, 0)
    for a in amounts:
        if a is not None:
            total = add(total, a)
    return total


@dataclass
class Row:
    """One attack as read back from the CSV (gained is ``None`` when it
    couldn't be read, or was misread: see :func:`believable`)."""

    time: datetime
    target: Loot
    gained: Loot | None
    searches: int | None = None
    stars: int | None = None
    damage: int | None = None
    account: str = ""


def _loot(row: dict, prefix: str) -> Loot | None:
    values = [row.get(prefix + k) or "" for k in ("gold", "elixir", "dark")]
    if not all(v.removeprefix("-").isdigit() for v in values):
        return None
    return Loot(*(int(v) for v in values))


def _gained(row: dict) -> Loot | None:
    """What a line's attack brought in; None: not known, or it can't be right."""
    gained = _loot(row, "gained_")
    if gained is not None and not believable(_loot(row, "target_") or Loot(0, 0, 0), gained):
        return None
    return gained


def _int(value: str | None) -> int | None:
    value = (value or "").strip()
    return int(value) if value.isdigit() else None


def read_all(path: str | Path) -> list[Row]:
    """Every attack in the history file, oldest first; bad lines skipped.
    (A year's takes a second and 50 MB: what plays or shows asks :func:`book`.)"""
    path = Path(path)
    if not path.is_file():
        return []
    header, start, data = _open(path)
    return [row for _, row in _parse(header, data[start:]) if row is not None]


def _open(path: Path) -> tuple[list[str], int, bytes]:
    """The log's column names, where its first attack starts, and all of it."""
    data = path.read_bytes()
    start = data.find(b"\n") + 1 or len(data)
    return next(csv.reader([data[:start].decode("utf-8", "replace")]), []), start, data


def _parse(header: list[str], data: bytes) -> Iterator[tuple[int, Row | None]]:
    """The attacks in ``data`` (whole lines), each with where its line ends;
    None: a line that isn't one."""
    lines = data.splitlines(keepends=True)
    reader = csv.reader(line.decode("utf-8", "replace") for line in lines)
    end = read = 0
    for values in reader:
        end += sum(len(line) for line in lines[read:reader.line_num])
        read = reader.line_num
        yield end, _row(dict(zip(header, values)))


def _row(row: dict) -> Row | None:
    try:
        when = datetime.fromisoformat(row["time"])
    except (KeyError, ValueError):
        return None
    return Row(when, _loot(row, "target_") or Loot(0, 0, 0), _gained(row), _int(row.get("searches")),
               _int(row.get("stars")), _int(row.get("damage")), (row.get("account") or "").strip())


def daily_totals(rows: list[Row]) -> dict[date, tuple[int, Loot]]:
    """Attacks and summed gains per day (unknown gains count as 0)."""
    days: dict[date, tuple[int, Loot]] = {}
    for row in rows:
        count, total = days.get(row.time.date(), (0, Loot(0, 0, 0)))
        days[row.time.date()] = (count + 1, add(total, row.gained) if row.gained else total)
    return days


SESSION_GAP = 30 * 60  # seconds between attacks that start a new session


@dataclass
class Summary:
    """Averages over some attacks; each one ``None`` while none of them
    recorded what it's made of."""

    attacks: int
    wins: int  # one star or more
    losses: int  # no star
    stars: float | None  # average stars
    damage: float | None  # average Total damage, %
    gained: Loot | None  # average gain per attack
    searches: float | None  # average bases looked at per attack
    total_searches: int

    @property
    def win_rate(self) -> float | None:
        """The share of the battles with a star known that won one; None: none known."""
        fought = self.wins + self.losses
        return self.wins / fought if fought else None


@dataclass
class Tally:
    """Attacks added up as they're counted, oldest first: what their averages
    and their gains per hour are made of."""

    attacks: int = 0
    wins: int = 0
    losses: int = 0
    stars: int = 0
    damage: int = 0
    damages: int = 0  # attacks whose damage is known
    searches: int = 0
    searched: int = 0  # attacks whose searches are known
    gained: list[int] = field(default_factory=lambda: [0, 0, 0])
    gains: int = 0  # attacks whose gain is known
    seconds: float = 0.0  # of play: time spent in runs of attacks less than SESSION_GAP apart
    played: list[int] = field(default_factory=lambda: [0, 0, 0])  # gained in that time
    last: datetime | None = None  # the last attack counted

    def count(self, row: Row) -> None:
        self.attacks += 1
        if row.stars is not None:
            self.stars += row.stars
            if row.stars:
                self.wins += 1
            else:
                self.losses += 1
        if row.damage is not None:
            self.damage += row.damage
            self.damages += 1
        if row.searches is not None:
            self.searches += row.searches
            self.searched += 1
        in_play = False
        if self.last is not None:
            gap = (row.time - self.last).total_seconds()
            in_play = 0 < gap < SESSION_GAP
            if in_play:
                self.seconds += gap
        self.last = row.time
        if row.gained is not None:
            self.gains += 1
            for i, amount in enumerate((row.gained.gold, row.gained.elixir, row.gained.dark)):
                self.gained[i] += amount
                if in_play:
                    self.played[i] += amount

    def add(self, other: Tally) -> None:
        """``other``'s attacks too (made on another farm: no play in between)."""
        for name, value in vars(other).items():
            if name in ("gained", "played"):
                setattr(self, name, [a + b for a, b in zip(getattr(self, name), value)])
            elif name != "last":
                setattr(self, name, getattr(self, name) + value)

    def total(self) -> Loot:
        return Loot(*self.gained)

    def summary(self) -> Summary:
        """Wins, losses and averages. Attacks logged before stars and
        searches were recorded only count where they say something."""
        def mean(total: int, n: int) -> float | None:
            return total / n if n else None

        gained = Loot(*(round(v / self.gains) for v in self.gained)) if self.gains else None
        return Summary(self.attacks, self.wins, self.losses, mean(self.stars, self.wins + self.losses),
                       mean(self.damage, self.damages), gained, mean(self.searches, self.searched), self.searches)

    def per_hour(self) -> Loot | None:
        """Gains per hour of play; ``None`` with too little to go on."""
        if self.seconds < 600:
            return None
        return Loot(*(round(v * 3600 / self.seconds) for v in self.played))


def tally(rows: Iterable[Row]) -> Tally:
    """``rows`` (oldest first) added up."""
    counted = Tally()
    for row in rows:
        counted.count(row)
    return counted


def summary(rows: list[Row]) -> Summary:
    """Wins, losses and averages over ``rows``."""
    return tally(rows).summary()


def per_hour(rows: list[Row]) -> Loot | None:
    """Gains per hour of play over ``rows``; ``None`` with too little to go on."""
    return tally(rows).per_hour()


@dataclass
class Standing:
    """One account's attacks, summed up to set beside the others'."""

    account: str
    summary: Summary
    per_hour: Loot | None


def by_account(rows: list[Row]) -> list[Standing]:
    """Each account's standing over its rows, the most attacks first."""
    return standings([_by_account(sorted(rows, key=lambda r: r.time))])


def _by_account(rows: Iterable[Row], found: dict[str, Tally] | None = None) -> dict[str, Tally]:
    found = {} if found is None else found
    for row in rows:
        found.setdefault(row.account, Tally()).count(row)
    return found


def standings(farms: Iterable[dict[str, Tally]]) -> list[Standing]:
    """The accounts of ``farms`` (each one's tallies), the most attacks
    first. Attacks logged before the account was (no account) are left out:
    which account made them isn't known."""
    together: dict[str, Tally] = {}
    for tallies in farms:
        for account, counted in tallies.items():
            if account:
                together.setdefault(account, Tally()).add(counted)
    found = [Standing(account, t.summary(), t.per_hour()) for account, t in together.items()]
    found.sort(key=lambda s: (-s.summary.attacks, s.account.lower()))
    return found


RECENT_DAYS = 31  # attacks of at least this many days back are read one by one
# Raise when the same log would add up to something else (a change to believable(), Tally or what _row reads):
# totals kept by an older COCFARM are then made again.
TOTALS_FORMAT = 1


@dataclass
class Book:
    """A log, read: its latest attacks one by one, and what the ones before
    them add up to. (Shared by everyone who asks: not to be changed.)"""

    rows: list[Row] = field(default_factory=list)  # since the start of last month or so, oldest first
    since: date = date.min  # ...all of them from this day on
    past: Tally = field(default_factory=Tally)
    past_accounts: dict[str, Tally] = field(default_factory=dict)
    past_days: dict[date, tuple[int, Loot]] = field(default_factory=dict)

    @property
    def attacks(self) -> int:
        return self.past.attacks + len(self.rows)

    def tally(self) -> Tally:
        """Every attack added up."""
        counted = copy.deepcopy(self.past)
        for row in self.rows:
            counted.count(row)
        return counted

    def accounts(self) -> dict[str, Tally]:
        """Every attack added up, by the account that made it."""
        return _by_account(self.rows, copy.deepcopy(self.past_accounts))

    def days(self) -> dict[date, tuple[int, Loot]]:
        """Every day's attacks and summed gains."""
        return _merge_days(self.past_days, daily_totals(self.rows))


def _merge_days(a: dict[date, tuple[int, Loot]], b: dict[date, tuple[int, Loot]]) -> dict[date, tuple[int, Loot]]:
    days = dict(a)
    for day, (count, loot) in b.items():
        known, total = days.get(day, (0, Loot(0, 0, 0)))
        days[day] = (known + count, add(total, loot))
    return days


def totals_path(path: str | Path) -> Path:
    """Where what the log at ``path`` adds up to is kept."""
    path = Path(path)
    return path.with_name(f"{path.stem}-totals.json")


_BOOKS: dict[Path, tuple[tuple, Book, _Start]] = {}  # books read, by log: (its size, time changed and the day, the
# book, what the log was then)


@dataclass
class _Start:
    """A log as it was read, to tell whether it has only been added to since."""

    header: list[str]
    size: int
    digest: Any  # (blake2b's own, to go on from)


def book(path: str | Path, today: date | None = None) -> Book:
    """The log at ``path``: quick however long it is. Whole months more than
    RECENT_DAYS back are added up once, then only their totals are read."""
    path = Path(path)
    since = ((today or date.today()) - timedelta(days=RECENT_DAYS)).replace(day=1)
    try:
        stat = path.stat()
    except OSError:
        return Book(since=since)
    key = (stat.st_size, stat.st_mtime_ns, since)
    known = _BOOKS.get(path)
    if known is None or known[0] != key:
        if not path.is_file():
            return Book(since=since)
        header, start, data = _open(path)
        added = _add_to(known[1], known[2], data) if known is not None and known[1].since == since else None
        known = _BOOKS[path] = (key, *(added or _read_book(path, since, header, start, data)))
    return known[1]


def _add_to(book: Book, was: _Start, data: bytes) -> tuple[Book, _Start] | None:
    """``book`` with the attacks logged since: after each battle only its line
    is read, not a month or two of them again. None: the log isn't what
    it was with lines added (changed by hand, say)."""
    old = memoryview(data)[:was.size]
    if not book.rows or len(old) < was.size or data[was.size - 1:was.size] != b"\n":
        return None  # (no recent attack yet: a new one may belong in the totals)
    if _digest(old) != was.digest.hexdigest():
        return None
    added = [row for _, row in _parse(was.header, data[was.size:]) if row is not None]
    digest = was.digest.copy()
    digest.update(memoryview(data)[was.size:])
    return replace(book, rows=sorted(book.rows + added, key=lambda r: r.time)), _Start(was.header, len(data), digest)


def _read_book(path: Path, since: date, header: list[str], start: int, data: bytes) -> tuple[Book, _Start]:
    found, end = _load_totals(path, data)
    end = max(end, start)
    fresh, kept = [], end  # attacks to add to the totals; where what they hold ends
    rows: list[Row] = []
    for at, row in _parse(header, data[end:]):
        if row is not None and (rows or row.time.date() >= since):
            rows.append(row)  # (and all after it, whatever their day: the totals hold the log's start, unbroken)
            continue
        if rows:
            continue  # (a broken line among the recent ones: the totals still end before those)
        kept = end + at
        if row is not None:
            fresh.append(row)
    if fresh:
        fresh.sort(key=lambda r: r.time)
        for row in fresh:
            found.past.count(row)
        _by_account(fresh, found.past_accounts)
        found.past_days = _merge_days(found.past_days, daily_totals(fresh))
        _save_totals(path, found, data[:kept])
    found.rows, found.since = sorted(rows, key=lambda r: r.time), since
    return found, _Start(header, len(data), hashlib.blake2b(data, digest_size=16))


def _digest(data: bytes | memoryview) -> str:
    return hashlib.blake2b(data, digest_size=16).hexdigest()


def _load_totals(path: Path, data: bytes) -> tuple[Book, int]:
    """The totals kept for the log and where in ``data`` (all of it) the
    attacks they hold end. Nothing, when there are none or they aren't this
    log's (its start is no longer what was added up)."""
    def tally_of(kept: dict) -> Tally:
        return Tally(**{**kept, "last": datetime.fromisoformat(kept["last"]) if kept["last"] else None})

    try:
        kept = json.loads(totals_path(path).read_text(encoding="utf-8"))
        end = kept["end"]
        if kept["format"] != TOTALS_FORMAT or end > len(data) or kept["digest"] != _digest(data[:end]):
            return Book(), 0
        return Book(past=tally_of(kept["all"]), past_accounts={k: tally_of(v) for k, v in kept["accounts"].items()},
                    past_days={date.fromisoformat(day): (n, Loot(*loot)) for day, (n, *loot) in kept["days"].items()}
                    ), end
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return Book(), 0


def _save_totals(path: Path, found: Book, data: bytes) -> None:
    """Keeps ``found``'s totals, of the attacks in ``data`` (the log's start)."""
    kept = {"format": TOTALS_FORMAT, "end": len(data), "digest": _digest(data), "all": asdict(found.past),
            "accounts": {k: asdict(v) for k, v in found.past_accounts.items()},
            "days": {f"{day}": [n, loot.gold, loot.elixir, loot.dark] for day, (n, loot) in found.past_days.items()}}
    target = totals_path(path)
    temp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    try:
        temp.write_text(json.dumps(kept, ensure_ascii=False, separators=(",", ":"), default=datetime.isoformat),
                        encoding="utf-8")
        os.replace(temp, target)
    except OSError as exc:  # (only slower without it)
        log.debug("The history's totals weren't kept: %s", exc)
        temp.unlink(missing_ok=True)


def totals_for(path: str | Path, day: date) -> tuple[int, Loot]:
    """Attacks logged on ``day`` and their summed gains (unknown and impossible ones count as 0)."""
    found = book(path)
    return _merge_days({day: found.past_days.get(day, (0, Loot(0, 0, 0)))},
                       daily_totals([row for row in found.rows if row.time.date() == day]))[day]


@dataclass
class Span:
    """A stretch of time on the History page's bars, and what it brought."""

    name: str
    attacks: int
    gained: Loot


DAYS_SHOWN = 31  # up to this many days: a bar each; longer, a bar a week
WEEKS_SHOWN = 27  # ...past this many weeks, a bar a month
MONTHS_SHOWN = 36  # ...past this many months, a bar a quarter
QUARTERS_SHOWN = 36  # ...and past this many quarters, a bar a year


def spans(rows: list[Row], first: date, now: datetime,
          days: dict[date, tuple[int, Loot]] | None = None) -> list[Span]:
    """``rows`` (from ``first`` on) summed by hour when ``first`` is today
    (from the first attack's hour), else by day, week, month, quarter or
    year: whichever keeps the bars few enough to read. ``days``: every day's
    totals, where the rows aren't all there. Stretches with no attack are
    there too, with nothing."""
    today = now.date()
    if first >= today:
        todays = [r for r in rows if r.time.date() == today]
        hours = range(min((r.time.hour for r in todays), default=now.hour), now.hour + 1)
        found = {hour: [r.gained for r in todays if r.time.hour == hour] for hour in hours}
        return [Span(f"{hour:02}:00", len(gains), sum_loot(gains)) for hour, gains in found.items()]
    length = (today - first).days + 1
    monday = first - timedelta(days=first.weekday())
    months = (today.year - first.year) * 12 + today.month - first.month + 1
    starts: list[date]
    if length <= DAYS_SHOWN:
        starts = [first + timedelta(days=i) for i in range(length)]
        name = lambda d: f"{d:%d %b}"  # noqa: E731
    elif length <= WEEKS_SHOWN * 7:
        starts = [monday + timedelta(days=i) for i in range(0, (today - monday).days + 1, 7)]
        name = lambda d: f"{d:%d %b} – {d + timedelta(days=6):%d %b}"  # noqa: E731
    else:
        step = 1 if months <= MONTHS_SHOWN else 3 if (months + 2) // 3 <= QUARTERS_SHOWN else 12
        start = first.year * 12 + (first.month - 1) // step * step  # (months counted from year 0)
        starts = [date(m // 12, m % 12 + 1, 1) for m in range(start, today.year * 12 + today.month, step)]
        name = {1: lambda d: f"{d:%b %Y}", 3: lambda d: f"{d:%b} – {d.replace(month=d.month + 2):%b %Y}",
                12: lambda d: f"{d:%Y}"}[step]
    found = [Span(name(start), 0, Loot(0, 0, 0)) for start in starts]
    for day, (count, loot) in (daily_totals(rows) if days is None else days).items():
        if first <= day <= today:
            span = found[bisect_right(starts, day) - 1]
            span.attacks += count
            span.gained = add(span.gained, loot)
    return found


def by_month(days: dict[date, tuple[int, Loot]], today: date) -> list[Span]:
    """What each month brought, newest first: this year's and last year's,
    then a line for each year before. Those with no attack are left out."""
    found: dict[tuple[int, int], Span] = {}
    for day in sorted(days, reverse=True):
        recent = day.year >= today.year - 1
        span = found.setdefault((day.year, day.month if recent else 0),
                                Span(f"{day:%b %Y}" if recent else f"{day:%Y}", 0, Loot(0, 0, 0)))
        span.attacks += days[day][0]
        span.gained = add(span.gained, days[day][1])
    return list(found.values())
