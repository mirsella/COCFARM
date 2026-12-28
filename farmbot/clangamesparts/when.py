"""When the games and their reward week are."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

# The games: the 22nd from 08:00 UTC for six days; then a week for the rewards.
START_DAY = 22
START_HOUR = 8
GAMES = timedelta(days=6)
REWARDS = timedelta(days=7)


# -- when ------------------------------------------------------------------
def _start_of(year: int, month: int) -> datetime:
    return datetime(year, month, START_DAY, START_HOUR, tzinfo=timezone.utc)


def phase(now: datetime) -> tuple[str | None, datetime | None]:
    """("games", their end), ("rewards", the end of the week to pick them)
    or (None, None), at ``now`` (UTC if it has no zone)."""
    now = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)
    last = (now.year, now.month) if now.day >= START_DAY else (
        (now.year - 1, 12) if now.month == 1 else (now.year, now.month - 1))
    for year, month in ((now.year, now.month), last):
        start = _start_of(year, month)
        if start <= now < start + GAMES:
            return "games", start + GAMES
        if start + GAMES <= now < start + GAMES + REWARDS:
            return "rewards", start + GAMES + REWARDS
    return None, None
