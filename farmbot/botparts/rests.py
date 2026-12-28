"""The rests between rounds and the breaks."""

from __future__ import annotations

import logging

from farmbot import diag, human
from farmbot.game import Stopped, T
from farmbot.tasks import browse

log = logging.getLogger("farmbot.bot")  # (its lines keep the name they had in bot.py)

IDLE_MOST = 600.0  # attacking off: a wait for the next chat check or collecting is at most this long (s)
IDLE_LOOK = (40.0, 120.0)  # s between idle looks around while waiting (clan.idle_actions)
IDLE_CHECK = 15.0  # s between looks at the schedule (a play period ending) while waiting


class RestsMixin:
    """The rests (a part of :class:`farmbot.bot.Bot`)."""

    def _rest(self, seconds: float) -> None:
        """Wait between rounds, cut short when Pause is pressed."""
        end = self.game.clock() + seconds
        while not self.pause_event.is_set() and self.game.clock() < end:
            self.game.wait(min(1.0, end - self.game.clock()), exact=True)

    def _wait_offline(self, seconds: float) -> None:
        """A long wait with the game closed: a capped farm closes its emulator
        meanwhile, so another farm gets a turn."""
        if self._hand_off is None or not self._hand_off(seconds):
            self._rest(seconds)

    def _sleeps_through(self, reason: str) -> bool:
        """"Close the emulator outside these hours": whether this pause of the
        schedule's closes the emulator. Not the few minutes into the first
        hour it waits on "Start and stop off the hour" (it was just opened)."""
        return (self._sleep_device is not None and self.config.schedule.close_emulator
                and not reason.startswith("playing hours start at"))

    def _rest_after_round(self, seconds: float) -> None:
        """The rest between rounds: a little longer some times than others
        ("Waits run a touch longer"), never shorter than set."""
        varied = human.pause(self.game.rng, seconds, self.game.uses("waits"), shortest=1.0)
        ledger = self.game.ledger
        ledger.begin(ledger.village, "rest")
        self.game.note("waits", human.pause_extra(seconds, shortest=1.0), varied - seconds)
        # A short bonus run should check the next bonus promptly. Keep
        # the configured round delay, breaks and player-touch pauses.
        distracted = not self._bonus_only and self.game.uses("distracted")
        away = human.distraction(self.game.rng) if distracted else 0.0
        self.game.note("distracted", human.DISTRACTED_EXTRA, away)
        if away:
            log.info("Distracted: the next round starts %d s later", away)
        if self._waiting_only():
            self._idle_rest(varied + away)
        else:
            self._rest(varied + away)
        ledger.end()

    def _waiting_only(self) -> bool:
        """Attacking off in the home village: the rounds are only waits."""
        return self.config.search.maintain_only and self.playing() != "builder"

    def _idle_wait(self, rest: float) -> float:
        """Attacking off: the rest until the next thing due (a look at the
        chat, collecting, a troop request), at most IDLE_MOST, at least ``rest``."""
        if not self._waiting_only():
            return rest
        clan_cfg = self.config.clan
        due = [t for t in (self._donate_at if clan_cfg.donate and clan_cfg.donate_every_max else None,
                           self._collect_at if self.config.bot.collect_resources else None,
                           self._next_request if clan_cfg.request_troops else None) if t is not None]
        if not due:
            return rest
        return min(IDLE_MOST, max(rest, min(due) - self.game.clock()))

    def _idle_rest(self, seconds: float) -> None:
        """A wait with attacking off: cut short by Pause, a break by minutes
        coming due (taken here) or the schedule's playing hours ending;
        with clan.idle_actions (and donating on), a light look around now
        and then (farmbot/tasks/browse.py: ``idle``)."""
        game = self.game
        acts = self.config.clan.idle_actions and self.config.clan.donate
        end = game.clock() + seconds
        if self._look_at is None:
            self._look_at = game.clock() + game.rng.uniform(*IDLE_LOOK)
        check_at = game.clock() + IDLE_CHECK
        while not self.pause_event.is_set() and game.clock() < end:
            if self._break_now():
                self.take_break()
                return
            if game.clock() >= check_at:
                check_at = game.clock() + IDLE_CHECK
                if self.pause_reason():
                    return  # (the round loop says why)
            if acts and game.clock() >= self._look_at and end - game.clock() > 5:
                self._look_at = game.clock() + game.rng.uniform(*IDLE_LOOK)
                if not self._idle_look():
                    acts = False  # (not on the village, or it failed: the next round sorts it out)
                continue
            step = min(1.0, end - game.clock(), self._look_at - game.clock() if acts else 1.0)
            game.wait(max(0.05, step), exact=True)

    def _idle_look(self) -> bool:
        """One idle look around, from the village only. False if it isn't
        on screen, or the look failed."""
        game = self.game
        try:
            game.refresh()
            if not game.find(T.BATTLE):
                log.info("Idle looks: the village isn't on screen; none until the next round")
                return False
            self.status("Looking around while waiting")
            what = browse.idle(game)
            if what:
                log.info("While waiting: looked at %s", what)
            self.status("Waiting")
            return True
        except Stopped:
            raise
        except Exception as exc:  # noqa: BLE001 - a look is a look: the next round settles the screen
            log.warning("An idle look failed (%s); none until the next round", diag.failure(exc))
            return False

    def _round_over(self, attacked: bool) -> None:
        """The round's ledger is dropped: the "Like a person" tab shows
        typical times, not ones measured here (nothing is kept in a file)."""
        self.game.ledger.take()

    def _break_by_time(self) -> bool:
        sched = self.config.schedule
        return sched.breaks and sched.break_by == "minutes"

    def _break_now(self) -> bool:
        """Breaks by minutes of play: the next one is due (its time picked
        at random the first time it's asked)."""
        if not self._break_by_time():
            return False
        now = self.game.clock()
        if self._break_at is None:
            sched = self.config.schedule
            # ("Uneven days": further apart on a day it plays more.)
            minutes = self.game.rng.randint(sched.break_play_min, sched.break_play_max) * self._day_factor()
            self._played_from, self._break_at = now, now + max(1.0, minutes) * 60
            log.info("Next break in about %d min of play", round(minutes))
        return now >= self._break_at

    def take_break(self) -> None:
        """After a random number of attacks, or minutes of play, rest a
        random number of minutes (schedule.breaks), as a person would."""
        sched = self.config.schedule
        if not sched.breaks:
            return
        rng = self.game.rng
        if self._break_by_time():
            if not self._break_now():
                return
            after = f"{round((self.game.clock() - (self._played_from or self.game.clock())) / 60)} minutes of play"
        else:
            if self._break_due is None:
                # ("Uneven days": further apart on a day it plays more.)
                self._break_due = max(1, round(rng.randint(sched.break_every_min, sched.break_every_max)
                                               * self._day_factor()))
            if self._since_break < self._break_due:
                return
            after = f"{self._since_break} attacks"
        minutes = rng.randint(sched.break_minutes_min, sched.break_minutes_max)
        log.info("Taking a %d-minute break after %s", minutes, after)
        self.status(f"Taking a break: {minutes} min")
        self._since_break, self._break_due, self._break_at = 0, None, None
        self._go_offline("a break")
        self._wait_offline(minutes * 60)
        self._closed_for = None
        self._fresh_at = self.game.clock()  # rested
        self._collect_back = self.config.bot.collect_after_break
