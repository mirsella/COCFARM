"""What the bot tells: a session's numbers, upgrades started and done, the day's summary."""

from __future__ import annotations

from datetime import date, datetime

from farmbot import gamedata, history, instances, townhall, tracker


def upgrade_name(where: str, what: int | str) -> str:
    """What an upgrade under way is, for its message: the game's id's name
    in the home village; the builder base's are known by who works on them."""
    if where == "builder":
        return "Star Laboratory research" if what == "lab" else "a builder base upgrade"
    for names in (gamedata.BUILDINGS, gamedata.TRAPS, gamedata.HEROES, gamedata.TROOPS, gamedata.SPELLS,
                  gamedata.PETS, gamedata.EQUIPMENT):
        if what in names:
            return names[what] + (" research" if names is gamedata.TROOPS or names is gamedata.SPELLS else "")
    return "an upgrade"


class ReportsMixin:
    """The reports (a part of :class:`farmbot.bot.Bot`)."""

    def session_fields(self) -> list[tuple[str, str]]:
        """This run, beside its attacks and loot, for the message sent when
        it stops: how long it ran, and what it upgraded and boosted."""
        fields = []
        if self._session_start is not None:
            minutes = int((self._now() - self._session_start).total_seconds() // 60)
            fields.append(("⏱️ Ran for", f"{minutes // 60}h {minutes % 60:02d}m" if minutes >= 60 else f"{minutes}m"))
        for key, label in (("walls", "🧱 Walls upgraded"), ("upgrades", "🔨 Upgrades started"),
                           ("super troops", "⭐ Super troops boosted"), ("raids", "🏰 Capital raids"),
                           ("ranked", "🏆 Ranked attacks"), ("war", "⚔️ War attacks")):
            if self.session[key]:
                fields.append((label, f"{self.session[key]:,}"))
        return fields

    def _progress_update(self) -> None:
        """Every notify.progress_every attacks: the run so far, as the stop
        message has it."""
        every = self.config.notify.progress_every
        if every <= 0 or self.attacks - self._progress_at < every:
            return
        self._progress_at = self.attacks - self.attacks % every
        self.notifier.send(f"Progress · {self.attacks:,} attacks", "Still farming: the run so far.", kind="summary",
                           attacks=self.attacks, loot=self.gained, fields=self.session_fields())

    def _deploy_alert(self) -> None:
        """The last battle's army wouldn't go down (attack.attack set why)."""
        why, self.game.deploy_failed = getattr(self.game, "deploy_failed", None), None
        if why:
            self.notifier.alert("deploy_failed", "Troops won't deploy", f"{why}. If this keeps happening, "
                                "look at the emulator.", "on_deploy_failed", "warn",
                                attacks=self.attacks)

    def _upgrades_done(self, now: datetime) -> None:
        """notify.on_upgrade_done: a message once upgrades the village data
        showed under way are done (one message for all that finished since
        the last look). Those already done when first seen aren't announced."""
        village = self.village
        if village is None or not self.config.notify.on_upgrade_done:
            return
        done = self._upgrade_watch.setdefault(self._account, tracker.Watch()).see(
            village, now.timestamp(), self._just_started.pop(self._account, ()))
        if not done:
            return
        names = [job.name for job in done]  # (the done post)
        title = "Upgrade done" if len(names) == 1 else f"{len(names)} upgrades done"
        self.notifier.send(title, "Finished: " + ", ".join(names) + ".", "on_upgrade_done", "good")

    def _count_started(self, started: int) -> None:
        """Upgrades the bot just started: counted, and the village data is read
        again (next time at home) for what they are and when they end."""
        self.session["upgrades"] += started
        if started:
            self._started_since_read[self._account] = self._started_since_read.get(self._account, 0) + started
            self._read_village_again()

    def _upgrade_started(self, before: "townhall.Village | None", after: "townhall.Village") -> None:
        """notify.on_upgrade_started: what a reading made after the bot started
        upgrades has under way that the one before didn't."""
        count = self._started_since_read.pop(self._account, 0)
        if not count:
            return
        now = self._now()
        # Of what's new since, as many as the bot started: the last to end (one started by
        # hand since the reading before most likely ends sooner).
        new = sorted(tracker.started(before, after, now.timestamp()), key=lambda j: j.ends)[-count:]
        self._just_started[self._account] = new
        if not new or not self.config.notify.on_upgrade_started:
            return
        new.sort(key=lambda j: (j.ends, j.where != "home", str(j.what)))
        lines = [f"{job.name}, done {datetime.fromtimestamp(job.ends, now.tzinfo):%a %H:%M}" for job in new]
        title = "Upgrade started" if len(new) == 1 else f"{len(new)} upgrades started"
        self.notifier.send(title, "; ".join(lines) + ".", "on_upgrade_started", "good")

    def _daily_summary(self, day: date) -> None:
        if not self.config.bot.history:
            return
        count, gained = history.totals_for(instances.resolve(self.config, self.config.bot.history), day)
        text = "What COCFARM farmed yesterday." if count else "No attacks yesterday."
        self.notifier.send(f"Daily summary · {day:%a %d %b}", text, "daily_summary", "summary",
                           attacks=count, loot=gained)
