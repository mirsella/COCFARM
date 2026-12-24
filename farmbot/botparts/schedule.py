"""When the bot plays: playing hours, the daily limit, days off, going
offline and the tired hand."""

from __future__ import annotations

import logging
from datetime import datetime

from farmbot import human, instances
from farmbot.device import DeviceError

log = logging.getLogger("farmbot.bot")  # (its lines keep the name they had in bot.py)


class ScheduleMixin:
    """When to play (a part of :class:`farmbot.bot.Bot`)."""

    def pause_reason(self) -> str | None:
        """Why the bot should not play right now, or ``None``."""
        sched = self.config.schedule
        now = self._now()
        if self._today != now.date():
            if self._today is not None:
                self._daily_summary(self._today)
            self._today, self.attacks_today, self._daily_limit = now.date(), 0, None
        self._upgrades_done(now)
        if held := self.hold():
            return held
        if human.day_off(self._seed(), now.date(), sched.day_off_every):
            return "a day off today (plays again tomorrow)"
        if not sched.enabled:
            return None
        if now.hour not in sched.active_hours:
            upcoming = next(((now.hour + i) % 24 for i in range(1, 25) if (now.hour + i) % 24 in sched.active_hours), None)
            return "outside active hours" + (f" (resumes {upcoming:02d}:00)" if upcoming is not None else "")
        edge = self._off_the_hour(now)
        if edge:
            return edge
        limit = self.daily_limit()
        if limit and self.attacks_today >= limit:
            return f"daily limit of {limit} attacks reached"
        return None

    def _off_the_hour(self, now: datetime) -> str | None:
        """"Start and stop off the hour": in the first hour of a stretch of
        playing hours, wait until today's minute; in the last, stop at
        today's minute before it ends. None: play."""
        sched = self.config.schedule
        hours = set(sched.active_hours)
        if not self.game.uses("odd_hours") or len(hours) >= 24:
            return None
        if self._edges is None or self._edges[0] != now.date():
            late, early = human.edge_minutes(self.game.rng)
            self._edges = (now.date(), late, early)
            log.info("Playing hours today: starting %d min into the hour, stopping %d min before it ends",
                     late, early)
        _, late, early = self._edges
        if (now.hour - 1) % 24 not in hours and now.minute < late:
            return f"playing hours start at {now.hour:02d}:{late:02d} today"
        if (now.hour + 1) % 24 not in hours and now.minute >= 60 - early:
            return f"playing hours ended at {now.hour:02d}:{60 - early:02d} today"
        return None

    def daily_limit(self) -> int:
        """Today's attack limit, picked at random in the range once a day (0 = none)."""
        sched = self.config.schedule
        if not sched.daily_attacks_max:
            return 0
        if self._daily_limit is None:
            low = max(1, min(sched.daily_attacks_min, sched.daily_attacks_max))
            self._daily_limit = max(1, round(self.game.rng.randint(low, sched.daily_attacks_max)
                                             * self._day_factor()))
            log.info("Attacks today: up to %d", self._daily_limit)
        return self._daily_limit

    def _seed(self) -> str:
        """What this farm's days are drawn from: its own folder, which never
        changes while it runs (the account isn't known before the first
        round), so each farm has its own days and keeps them."""
        return str(instances.resolve(self.config, "farm").parent)

    def _day_factor(self) -> float:
        """"Uneven days": today's factor (1 with the habit off)."""
        if not self.game.uses("uneven_days"):
            return 1.0
        return human.day_factor(self._seed(), self._now().date())

    def _go_offline(self, why: str, always: bool = False) -> None:
        """"Close the game when not playing" (or ``always``): close it for a break or a
        pause (once for each); the next round opens it again."""
        if self._closed_for == why or not (always or self.game.uses("offline_breaks")):
            return
        self._closed_for = why
        log.info("Closing the game (%s)", why)
        try:
            self.game.device.stop_app(self.config.device.package)
        except DeviceError as exc:
            log.info("Couldn't close the game: %s", exc)
            return
        self._left_selected = self._left_zoomed_in = False  # (the game opens afresh)

    def _tire(self) -> None:
        """"Slow down over a session": how tired the hand is this round."""
        now = self.game.clock()
        if self._fresh_at is None:
            self._fresh_at = now
        on = self.game.uses("fatigue")
        self.game.tiredness = human.tiredness((now - self._fresh_at) / 60) if on else 1.0
