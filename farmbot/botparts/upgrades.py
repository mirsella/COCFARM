"""Upgrades in both villages, and the rest until the next one can start."""

from __future__ import annotations

import dataclasses
import logging
from dataclasses import replace
from datetime import datetime, timedelta

from farmbot import gamedata, hud, screens, upgradable, wakeup
from farmbot.botparts.wars import BATTLE_DAY, LAST_HOURS, RETRY
from farmbot.device import DeviceError
from farmbot.mobile import base, visit
from farmbot.tasks import builder, upgrade, village
from farmbot.tasks.search import Loot

log = logging.getLogger("farmbot.bot")  # (its lines keep the name they had in bot.py)


UPGRADE_QUIET_ROUNDS = 2

TOWN_HALL_ROUNDS = 3  # rounds in a row with full storages and nothing to upgrade, before resting for the Town Hall
TOWN_HALL_LOOK = timedelta(hours=2)  # the rest is cut into these: a potion or a book ends the upgrade sooner
LAB_LOOKS = 2  # rounds in a row a free laboratory has nothing to start before it's taken as having nothing left
# The buildings whose level decides what the laboratory can research.
RESEARCH_BUILDINGS = tuple(i for i, name in gamedata.BUILDINGS.items() if name in (
    "Laboratory", "Barracks", "Dark Barracks", "Spell Factory", "Dark Spell Factory", "Workshop"))
WAKE_REREAD = timedelta(minutes=30)  # Close between upgrades: village data this old is read again (at most this often)


class UpgradesMixin:
    """Upgrades (a part of :class:`farmbot.bot.Bot`)."""

    def _upgrades(self) -> None:
        cfg = self.config
        self.game.ledger.begin("home", "upgrades")
        # Upgrades last, just before the battle: they leave the camera zoomed
        # in on what they upgraded, and a battle zooms out and centres its
        # view by itself, so nothing needs putting back.
        handed: dict = {}  # Buildings & Heroes, left open by the upgrades for the walls
        # The kinds of upgrade before the walls' place in "What to upgrade
        # first", and after it (none: the walls last, as by default). Those
        # before get a full storage first and the walls what's left (one
        # builder is kept for them); those after get what the walls leave.
        before, after = upgrade.around_walls(cfg.upgrade.order, upgrade.home_kinds(cfg.upgrade), cfg.walls.enabled)
        full: set[str] = set()
        if cfg.upgrade.enabled:
            full = self.full_storages()
            if full and self._recheck_storages("home"):
                full = self.full_storages()  # bigger now (a storage built or upgraded): maybe not full
            full |= self._upgrade_amounts_reached()  # (or holding the amount set to start at)
            if cfg.upgrade.wake_up or cfg.upgrade.pause_when_idle or hud.on_phone(self.game):
                full = {"gold", "elixir", "dark"}  # tried with the loot held: what it covers starts
            if not full:
                self._why_no_upgrades()
                if cfg.upgrade.equipment:  # (ore: not from the storages, so looked at with none full too)
                    self.status("Upgrading equipment")
                    self._count_started(upgrade.upgrade(self.game, cfg, self.read_resources, set(),
                                                        locked=self.locked(), kinds=["equipment"]))
            if full and self._upgrade_quiet and not (cfg.upgrade.wake_up or hud.on_phone(self.game)):
                self._upgrade_quiet -= 1
                log.info("Upgrades: nothing to start last time; looking again in %d round(s)", self._upgrade_quiet + 1)
                self._upgrade_idle = bool(cfg.upgrade.buildings)  # (as last time, for the Town Hall's rest)
                full = set()
            if full and (before or not after):
                self._home_upgrades(full, before, walls_after=cfg.walls.enabled, handed=handed)
        runs_after = bool(cfg.upgrade.enabled and full and after)  # (upgrades after the walls, this round)
        if cfg.walls.enabled:
            self.status("Upgrading walls")
            # (With the list still open, the numbers beside it aren't read: the upgrades say what's left.)
            walls_full = (self.full_storages(loot=handed.get("loot"))
                          if cfg.walls.only_when_full or self._saving_for_builder() else None)
            # Walls leave the gold searching needs: spent below it, there'd be no more battles to earn it back.
            search_gold = 0.0 if cfg.search.maintain_only else cfg.search.min_own_gold_share
            keep = cfg.storage.keep("home", {"gold": max(cfg.walls.keep_gold, search_gold),
                                             "elixir": cfg.walls.keep_elixir})
            walls = cfg.walls
            if walls.use != "gold" and self._not_yet("wall_elixir", "elixir on walls"):
                walls = dataclasses.replace(walls, use="gold")
            self._round_walls = village.upgrade_walls(self.game, walls, self.read_resources, keep, walls_full,
                                                      self._walls_known, last=not runs_after, handed=handed)
            self.session["walls"] += self._round_walls
            # Even with none paid for, walls tapped are left selected and zoomed in on (unless put back for the rest).
            self._left_selected = self._left_zoomed_in = not runs_after
        if runs_after:
            self.status("Upgrading")
            self._home_upgrades(full, after, walls_after=False, handed=None, first=not before)

    def _saving_for_builder(self) -> bool:
        """walls.save_minutes: a builder's job ends that soon, and building
        upgrades would start the next: walls take only from full storages."""
        from farmbot import advice

        cfg = self.config
        minutes = cfg.walls.save_minutes
        if not (minutes and cfg.upgrade.enabled and cfg.upgrade.buildings):
            return False
        left = advice.builder_free_in(self.village, self._now().timestamp())
        if left is None or left > minutes * 60:
            return False
        log.info("A builder is free in %d min: walls take only from full storages until then", max(1, left // 60))
        return True

    def _home_upgrades(self, full: set[str], kinds: list[str], walls_after: bool, handed: dict | None,
                       first: bool = True) -> None:
        """The home village's upgrades of ``kinds`` (see :meth:`_upgrades`),
        the list left open for the walls when they come next (``handed``).
        ``first``: the round's first look at the list, so it's surveyed."""
        cfg = replace(self.config, upgrade=self._planned_upgrade())
        self.status("Upgrading")
        report: dict = {}
        started = upgrade.upgrade(self.game, cfg, self.read_resources, full, last=not walls_after,
                                  hand_over=handed if walls_after else None, locked=self.locked(),
                                  total=self.village.builders if self.village else 0, report=report,
                                  survey=self._upgrade_survey() if first and not hud.on_phone(self.game) else None, kinds=kinds,
                                  walls_after=walls_after,
                                  busy_since=self._upgrades_busy.setdefault((self._account, tuple(kinds)), {}))
        self._count_started(started)
        if "building" in kinds:
            self._builders_left = report.get("builders_left")
        if first or self._upgrade_report is None:
            self._upgrade_report = (report, started)
        else:  # the round's second run (after the walls): its findings over the first's
            was, before = self._upgrade_report
            self._upgrade_report = ({**was, **{k: v for k, v in report.items() if v is not None}},
                                    before + started)
        if "building" in kinds or first:
            # (what the round's buildings did: whether more loot has anywhere to go)
            self._upgrade_idle = bool(report.get("idle")) and cfg.upgrade.buildings
        # Nothing to start, the list looked through: no look for the next rounds.
        round_started = self._upgrade_report[1]  # (both of the round's runs, before and after the walls)
        self._upgrade_quiet = UPGRADE_QUIET_ROUNDS if report.get("idle") and not round_started else 0
        if report.get("town_hall"):
            self._read_village_again()  # for when it'll be done
        if started:
            self._left_selected = self._left_zoomed_in = not walls_after
        if self.game.built_new:
            self._village_changed()

    def _read_village_again(self) -> None:
        """The village data is read again next round, not tomorrow."""
        if self.village is not None:
            self.village.read_on = ""
        self._reread_due.add(self._account)  # (kept per account: a switch reloads the village from the disk)
        self._village_tries.pop(self._account, None)

    def _queue_upgrades(self) -> None:
        """The upgrades of a quick visit: tried with whatever the storages hold."""
        self.game.ledger.begin("home", "upgrades")
        self._home_upgrades(set(upgrade.HOME.resources), upgrade.home_kinds(self.config.upgrade),
                            walls_after=False, handed=None)

    def _base_upgrades(self) -> None:
        """On a phone: the Builder Base's upgrades, from there."""
        self.status("Upgrading (builder base)")
        self._count_started(base.start(self.game, self.config.builder, self.read_resources,
                                       self.village.builder_base_builders if self.village else 0))

    def _base_first(self) -> bool:
        """A quick pass whose game opened in the Builder Base: what's due there is done before sailing home,
        not by sailing back. Whether the village is known to be the last run's."""
        mobile = getattr(self.game, "mobile", None)
        if not (mobile and visit.recall(mobile)):
            return False
        self._visit_base(there=True)
        return True

    def _visit_base(self, there: bool = False) -> None:
        """On a phone, the run about to end: over to the Builder Base if the Clock Tower's free boost
        is there, or somebody free whom no round has given work, for that boost and the upgrades alone (and,
        on a quick pass, collectors about full). ``there``: a quick pass beginning in that village, not ending.
        Its failure is only logged: everything else is done."""
        from farmbot.bot import EXTRA_HARD  # (the failures that end the round, whatever runs)

        mobile = getattr(self.game, "mobile", None)
        if not mobile or self._no_boat or "builder_base" in self.locked():
            return
        if self.queue_only and not there and not mobile.unverified:  # (no payments there then)
            self._read_new_timers()  # (can't be done from there, and may tell of somebody free)
        if self._base_went or not mobile.base_due():
            return
        try:
            if self._left_selected:
                village.deselect(self.game)
                self._left_selected = False
            if screens.settle(self.game) is not screens.Screen.BUILDER:
                self.status("Sailing to the builder base")
                self._centre_due = True  # (the boat: wherever the village was left)
                self._centred(zoom=True)
                builder.go_to_builder_base(self.game)
                self.game.refresh()
            self.game.ledger.begin("builder", "upgrades")
            builder.back_to_first_base(self.game)
            if self.queue_only and self.config.builder.collect_resources and mobile.collectors_due("builder"):
                self._bb_collect(self.config.builder)  # (before the boost: full ones would make nothing of it)
            self._clock_tower()
            if self.config.builder.upgrade:
                self._base_upgrades()
            self._base_went = there
        except EXTRA_HARD:
            raise
        except Exception as exc:  # noqa: BLE001 - see above
            log.warning("Couldn't see to the Builder Base's upgrades: %s", exc)

    def _queued(self) -> str:
        """The last words of a quick pass (``queue_only``)."""
        mobile = getattr(self.game, "mobile", None)
        names = [name for _, name, _, _ in mobile.started] if mobile else []
        done = ["Started " + ", ".join(names)] if names else []
        if self._clock_boosted:
            done.append("Clock Tower boosted")
        if mobile and mobile.transfers:
            done.append("Resources collected")
        if not done and not self.config.upgrade.enabled:
            return "Home upgrades and helpers is off"
        if self.config.upgrade.enabled and self._upgrade_report is None:
            done.append("Couldn't check the upgrades")
        said = "; ".join(done) or "Nothing was ready"
        if self._builders_left:
            said += f"; {self._builders_left} Home builder{'' if self._builders_left == 1 else 's'} still free"
        return said

    def _read_new_timers(self) -> None:
        """The run is done and started upgrades since the last village export: read it again for when
        they end, which is when the phone's app says a builder is free."""
        mobile = getattr(self.game, "mobile", None)
        if not mobile:
            return
        if self.queue_only:  # (the player is waiting: only for what nothing else tells)
            if visit.timers_known(mobile):
                return
            self._read_village_again()
        if self._account not in self._reread_due:
            return
        try:
            if self._left_selected:
                village.deselect(self.game)
                self._left_selected = False
            if screens.settle(self.game) is screens.Screen.HOME:
                self.know_village()
                if self._account not in self._reread_due:
                    mobile.still_free()
        except Exception as exc:  # the bot is stopping anyway
            log.warning("Couldn't read when the new upgrades end: %s", exc)

    def _town_hall_done_at(self, now: datetime) -> datetime | None:
        """When the Town Hall's upgrade under way ends, by the village data; None if none is."""
        until = self.village.town_hall_until if self.village is not None else 0
        if not until:
            return None
        done = datetime.fromtimestamp(until, now.tzinfo)
        return done if done > now else None

    def _rest_for_town_hall(self, loot: Loot | None, dark_run: bool = False) -> bool:
        """The Town Hall is being upgraded, gold and elixir are full, and
        for TOWN_HALL_ROUNDS rounds the upgrades found nothing to start
        (a builder free, the list looked through) and no wall went up:
        more loot has nowhere to go. The game is closed until the Town
        Hall is done, or TOWN_HALL_LOOK if that's sooner (then the round
        after looks again: a potion or a book ends the upgrade early, a
        laboratory that finished takes elixir), or another builder's job is.
        True if it rested.
        ``dark_run``: there's a dark elixir run to make: that loot has room.
        Nor while a Clan Games challenge is played at home."""
        from farmbot import advice

        cfg = self.config
        idle, walls = self._upgrade_idle, self._round_walls
        self._upgrade_idle, self._round_walls = False, 0
        alone = cfg.bot.mode != "auto" or "builder_base" in self.locked() or self._no_boat
        if not (cfg.upgrade.enabled and cfg.upgrade.wait_for_town_hall and alone and idle and not walls and not dark_run
                and not self._games_at_home()
                and {"gold", "elixir"} <= self.full_storages(loot=loot)):
            if self._town_hall_rested:
                log.info("Town Hall: there's something to spend loot on again: farming again")
                self.notifier.send("Farming again", "The Town Hall is done (or loot has somewhere to go again), "
                                   "so the farm carries on.", "on_stopped", "good")
            self._idle_rounds, self._town_hall_rested = 0, False
            return False
        self._idle_rounds += 1
        now = self._now()
        done = self._town_hall_done_at(now)
        if done is None:
            # Not known to be upgrading: the data may be from before it began (or it has ended since).
            # Asked for at most every TOWN_HALL_LOOK (each reading is a trip to Settings, and may fail).
            last = max(filter(None, (self._village_read_at.get(self._account), self._town_hall_asked)),
                       default=None)
            if self.village is not None and (last is None or now - last >= TOWN_HALL_LOOK):
                self._town_hall_asked = now
                self._read_village_again()
            return False
        if self._idle_rounds < TOWN_HALL_ROUNDS:
            return False
        # (Another builder done sooner: what it upgraded can go further, or new things can be started.)
        other = advice.builder_free_in(self.village, now.timestamp())
        back = min(done + timedelta(minutes=1), now + TOWN_HALL_LOOK,
                   *(() if other is None else (now + timedelta(seconds=other, minutes=1),)))
        if not self._town_hall_rested:
            log.info("Town Hall: it's being upgraded until %s, gold and elixir are full and there's nothing left "
                     "to upgrade: resting until then (looking in every %g hours)", f"{done:%a %H:%M}",
                     TOWN_HALL_LOOK.total_seconds() / 3600)
            self.notifier.send("Resting while the Town Hall upgrades", "Gold and elixir are full and nothing is "
                               f"left to upgrade, so the farm rests until the Town Hall is done ({done:%a %H:%M}).",
                               "on_stopped", "info")
        self._town_hall_rested = True
        self.status(f"Town Hall upgrading (done {done:%a %H:%M}), nothing left to upgrade: "
                    f"looking again at {back:%H:%M}")
        try:
            self.game.device.stop_app(cfg.device.package)
        except DeviceError as stop:
            log.info("Couldn't close the game: %s", stop)
        self._left_selected = self._left_zoomed_in = False  # (the game opens afresh)
        self._wait_offline((back - now).total_seconds())
        self.checkpoint()
        self._read_village_again()  # is it done? (and the new Town Hall's level)
        return True

    def _wake_note(self, why: str) -> None:
        if why != self._wake_said:
            self._wake_said = why
            log.info("Close between upgrades: %s", why)

    def _planned_upgrade(self):
        """The upgrade settings with the plan for the village's Town Hall
        level in place of the picks (``farmbot/thplans.py``); as set without
        one. Said in the log when the plan in use changes."""
        from farmbot import thplans

        u = self.config.upgrade
        th = self.village.town_hall if self.village is not None else None
        plan = thplans.plan_for(u.plans, th)
        if plan is None:
            self._plan_said = (th, None)
            return u
        said = (th, thplans.describe(plan))
        if self._plan_said != said:
            log.info("Upgrades: Town Hall %d's plan: %s", th, said[1])
        self._plan_said = said
        return replace(u, only=list(plan["only"]), research_only=list(plan["research_only"]))

    def _slots_left(self, wanted: dict[str, bool]) -> dict[str, bool]:
        """For each slot ("builders", "lab"): True if nothing is left to start
        with it (by the lists read through, and the village data)."""
        from farmbot import gamedata

        u = self._planned_upgrade()
        path = upgradable.path_for(self._village_path(self._account))
        now = self._now().timestamp()
        builders: tuple[str, ...] | None = None  # (anything in the list, walls aside)
        if u.only:  # the buildings picked, and what builders go to besides
            builders = (*u.only, *(("Town Hall",) if u.town_hall else ()),
                        *(gamedata.HEROES.values() if u.heroes and "heroes" not in self.locked() else ()))
        out = {}
        for slot, which, picks in (("builders", "buildings", builders),
                                   ("lab", "research", tuple(u.research_only) or None)):
            left = upgradable.left_to_start(path, self.village, which, picks, now) if wanted[slot] else set()
            if left is not None and picks is None:
                left.discard("Wall")  # (walls have settings of their own)
            out[slot] = left is not None and not left
        return out

    def _lab_state(self) -> tuple:
        """What decides which research there is to start: another account,
        a building that unlocks some, bigger storages or other picks, and
        there may be some again."""
        built = self.village.buildings if self.village is not None else {}
        sizes = self._storage_sizes("home")
        return (self._account, self.village.town_hall if self.village is not None else 0,
                tuple(built.get(i) for i in RESEARCH_BUILDINGS), sizes.get("elixir"), sizes.get("dark"),
                tuple(self._planned_upgrade().research_only))

    def _look_at_lab(self, report: dict, started: int) -> None:
        """Whether the laboratory is free with nothing left to start: the
        storages that pay for research full, and none started, LAB_LOOKS
        rounds in a row (one look could miss a row). The list read through
        once a day can't say so: it may be from before the last research."""
        if "lab_free" not in report:
            return  # (research wasn't looked at this round)
        if not (report.get("lab_nothing") and report["lab_free"]) or started:
            self._lab_looks = 0
            if report["lab_free"] == 0:
                self._lab_spent = None  # (researching: there was some)
            return
        pays = {"elixir", "dark"} - ({"dark"} & set(self.locked()))
        if not pays <= self.full_storages("home"):
            self._lab_looks = 0
            return
        self._lab_looks += 1
        state = self._lab_state()
        if self._lab_looks >= LAB_LOOKS and self._lab_spent != state:
            self._lab_spent = state
            log.info("Upgrades: the laboratory is free, but there's nothing left it can research: not waiting for it")

    def _village_recent(self) -> bool:
        """The village data is from the last WAKE_REREAD (its own time)."""
        stamp = self.village.timestamp if self.village is not None else 0
        return bool(stamp) and self._now() - datetime.fromtimestamp(stamp) < WAKE_REREAD

    def _fresh_village(self, now: bool = False) -> bool:
        """Read the village data again (when what's under way ends): at most
        every WAKE_REREAD, or ``now``. True if read."""
        when = self._now()
        if not now and self._wake_read_at is not None and when - self._wake_read_at < WAKE_REREAD:
            return False
        self._wake_read_at = when
        if self._left_selected:
            village.deselect(self.game)
            self._left_selected = False
        village.clear_popups(self.game)
        before = self.village
        self._read_village_again()
        self.know_village()
        return self.village is not None and self.village is not before

    def _wake_on(self) -> bool:
        """Upgrades → "Close COCFARM between upgrades" or "Pause when there's
        nothing left to upgrade" is on, with upgrades on in either village."""
        u = self.config.upgrade
        return bool((u.wake_up or u.pause_when_idle) and (u.enabled or self.config.builder.upgrade))

    def _home_slots_wanted(self) -> dict[str, bool]:
        """The home village's slots its upgrades use ("builders", "lab");
        none in mode "builder" (while the builder base can be farmed)."""
        u, locked = self.config.upgrade, self.locked()
        on = u.enabled and (self.config.bot.mode != "builder" or "builder_base" in locked)
        return {"builders": bool(on and (u.buildings or (u.heroes and "heroes" not in locked))),
                "lab": bool(on and u.lab and "research" not in locked)}

    def _bb_slots_wanted(self) -> dict[str, bool]:
        """The builder base's slots its upgrades use ("bb_builders",
        "bb_lab"): only while the builder base is farmed (mode "auto" or
        "builder", unlocked, its boat found)."""
        b, mode, locked = self.config.builder, self.config.bot.mode, self.locked()
        on = (b.upgrade and mode != "home" and "builder_base" not in locked
              and not (mode == "auto" and (self._no_boat or self._extra_off("builder"))))
        return {"bb_builders": bool(on and (b.upgrade_buildings or (b.upgrade_heroes
                                                                    and "builder_heroes" not in locked))),
                "bb_lab": bool(on and b.upgrade_lab)}

    def _bb_ended_since(self) -> set[str]:
        """The builder base's slots with an upgrade done since it last looked there."""
        if self._bb_report is None or self.village is None:
            return set()
        at, now = self._bb_report[1], self._now().timestamp()
        return {"bb_" + slot for slot, times in self.village.builder_finishing.items()
                if any(at < t <= now for t in times)}

    def _bb_free(self) -> dict[str, int | None]:
        """What the builder base's last upgrades found free; None (not
        known): not looked at yet, or one of its upgrades ended since."""
        if self._bb_report is None:
            return {"bb_builders": None, "bb_lab": None}
        report = self._bb_report[0]
        free = {"bb_builders": report.get("builders_left"), "bb_lab": report.get("lab_free")}
        for slot in self._bb_ended_since():
            free[slot] = None
        return free

    def _bb_spent(self) -> dict[str, bool]:
        """The builder base's slots free with nothing to start there (its
        storages full and nothing started), unless one ended since."""
        spent = dict(self._bb_report[0].get("spent") or {}) if self._bb_report is not None else {}
        for slot in self._bb_ended_since():
            spent.pop(slot, None)
        return spent

    def _bb_go_home(self) -> bool:
        """After the builder base's upgrades, with "Close COCFARM between
        upgrades": a builder or the Star Laboratory free there farms on
        here for the loot; all busy, it sails home (once after each start
        there) to read the village data and decide there. True: home."""
        needs = wakeup.needing(self._bb_slots_wanted(), self._bb_free(), self._bb_spent())
        if needs:
            self._wake_note("a builder or the Star Laboratory is free in the builder base: farming there for "
                            "the loot to start the next upgrade")
            known = self._bb_report is not None and any(self._bb_report[0].get(k) is not None
                                                        for k in ("builders_left", "lab_free"))
            self._wake_visit = "builder" if known and self.config.bot.mode == "auto" else None
            return False
        if self._bb_sent_home:
            return False  # (decided at home since: farming on here)
        self._bb_sent_home = True
        self._wake_visit = "home"
        log.info("Close between upgrades: every builder base builder busy: sailing home to read when they're done")
        return True

    def _leave_for_upgrades(self) -> bool:
        """Upgrades → "Close COCFARM between upgrades": after the round's
        upgrades, with every builder (and laboratory) the upgrades may use
        in both villages busy, or with nothing left to start, close the
        game; Windows opens COCFARM again when the first upgrade under way
        is done (``farmbot/wakeup.py``). Sooner than wakeup.SOON, or with
        the task not set, it's waited out here. A slot free with something
        left for it: farm on for the loot, in its village. Decided in the
        home village, where the village data is read. True if this round
        ends here (closed; or off to the builder base, to farm or look)."""
        found, self._upgrade_report = self._upgrade_report, None
        visiting = self._wake_visit == "home"
        if not self._wake_on() or (found is None and not visiting):
            return False
        self._wake_visit = None
        if not self.config.bot.read_village:
            self._wake_note("it needs the village data (Home village → Collecting → What it reads from the game) for when "
                            "upgrades are done: farming on")
            return self.playing() != "home"
        report, started = found if found is not None else ({}, 0)
        wanted = {**self._home_slots_wanted(), **self._bb_slots_wanted()}
        self._look_at_lab(report, started)

        def decide() -> tuple[str, float | None, list[str]]:
            free = {"builders": report.get("builders_left"), "lab": report.get("lab_free"), **self._bb_free()}
            spent = {**self._slots_left(wanted), **self._bb_spent()}
            if self._lab_spent is not None and self._lab_spent == self._lab_state():
                spent["lab"] = True
            what_, at_ = wakeup.decide(wanted, free, spent, wakeup.ends(self.village, self._now().timestamp()))
            return what_, at_, wakeup.needing(wanted, free, spent)

        if (started or self._bb_started) and self._fresh_village(now=True):  # (what was just started: busy now)
            self._bb_started = False
        what, at, needs = decide()
        if what != "farm" and not self._village_recent() and self._fresh_village():
            what, at, needs = decide()  # the time it closes until: from new data
        if what == "farm":
            if {"builders", "lab"} & set(needs):
                self._wake_note("a builder or the laboratory is free: farming for the loot to start the next "
                                "upgrade")
                self._wake_visit = "home" if self.config.bot.mode == "auto" else None
                return False
            self._wake_note("a builder or the Star Laboratory may be free in the builder base: going there")
            self._wake_visit = "builder"
            return self.playing() != "home"
        if not self._village_recent() or self._bb_started:
            self._wake_note("couldn't read the village data for when the upgrades are done: farming on")
            return self.playing() != "home"
        ends = wakeup.ends(self.village, self._now().timestamp())
        unknown = [s for s in ("bb_builders", "bb_lab") if wanted[s] and not ends[s] and not self._bb_spent().get(s)]
        if what == "stop" and unknown:
            self._wake_note("the builder base's upgrades are under way, but the village data doesn't say when "
                            "they're done: farming on")
            return self.playing() != "home"
        if what == "stop":
            self._wake_note("nothing is being upgraded and nothing is left to start: farming on")
            return self.playing() != "home"
        return self._close_or_pause_until(at)

    def _close_or_pause_until(self, at: float) -> bool:
        """Every slot the upgrades may use is busy until ``at`` (seconds since 1970): close the
        game, and COCFARM until Windows opens it again, or (sooner than wakeup.SOON, or that not
        set) wait it out here. Sooner if the clan war has to be looked at before then (``_war_next``).
        True: the round ends here."""
        self._wake_said = None
        if self._war_first():
            return True
        war = self._war_wake()  # (back for the clan war, if that's sooner)
        if war is not None:
            at = min(at, war.timestamp())
        if self._switch_while_busy(at):
            return True  # (another account on this emulator farms meanwhile)
        mine, at = at, self._first_free(at)
        if at < mine:
            log.info("Switch accounts: every account on this emulator is busy or full: the next is played at %s",
                     f"{datetime.fromtimestamp(at) + wakeup.AFTER:%a %H:%M}")
        return self._leave_until(at)

    def _leave_until(self, at: float) -> bool:
        """Close the game until ``at`` (seconds since 1970), and COCFARM till
        Windows opens it again, or (sooner than wakeup.SOON, or that not set)
        wait it out here. True: the round ends here."""
        if self._war_first():
            return True
        war = self._war_wake()
        if war is not None:
            at = min(at, war.timestamp())
        now = self._now()
        back = datetime.fromtimestamp(at) + wakeup.AFTER
        why = self._wake_reason(at)
        for_what = {"": "the next upgrade", BATTLE_DAY: "battle day in the clan war",
                    LAST_HOURS: "the clan war's last hours", RETRY: "another try at the clan war"}[why]
        try:
            self.game.device.stop_app(self.config.device.package)
        except DeviceError as stop:
            log.info("Couldn't close the game: %s", stop)
        self._left_selected = self._left_zoomed_in = False  # (the game opens afresh)
        closes = self.config.upgrade.wake_up and self._schedule_wake is not None  # (else: paused, COCFARM open)
        if back - now >= wakeup.SOON and closes and self._schedule_wake(back):
            self.left_until, self.left_for = back, why
            log.info("Close between upgrades: every builder and laboratory is busy: closing until %s, for %s",
                     f"{back:%a %H:%M}", for_what)
            self.notifier.send(f"Closed until {for_what}", "Every builder (and laboratory) is busy, so "
                               f"COCFARM closed. Windows opens it again at {back:%a %H:%M} for {for_what}.",
                               "on_stopped", "info")
            self.status(f"Closed until {back:%a %H:%M}: Windows opens COCFARM for {for_what}")
            return True
        if back - now >= wakeup.SOON and self.config.upgrade.wake_up:
            log.info("Close between upgrades: Windows wasn't set to open COCFARM: waiting with it open")
        log.info("Pause between upgrades: every builder and laboratory is busy (or has nothing left to start): "
                 "not attacking until %s, %s", f"{back:%a %H:%M}",
                 f"for {for_what}" if why else "when the next upgrade is done")
        if not self.config.upgrade.wake_up:
            self.notifier.send(f"Paused until {for_what}", f"Every builder (and laboratory) is busy, so the "
                               f"farm paused. It carries on at {back:%a %H:%M}, "
                               + (f"for {for_what}." if why else "once the next upgrade is done."),
                               "on_stopped", "info")
        self.status(f"Every builder busy: paused until {for_what} at {back:%a %H:%M}")
        self._wait_offline(max((back - now).total_seconds(), 0))
        self._upgrades_busy.clear()  # (what it waited for is done: the list is opened again)
        if why:
            self._war_look_next()
        self.checkpoint()
        return True

    def _upgrade_start_amounts(self) -> dict[str, int]:
        """The amounts set for upgrades to start at (resource -> amount),
        less dark elixir before the account has it."""
        u = self.config.upgrade
        starts = {"gold": u.start_gold, "elixir": u.start_elixir, "dark": u.start_dark}
        return {k: v for k, v in starts.items() if v > 0 and not (k == "dark" and "dark" in self.locked())}

    def _upgrade_amounts_reached(self) -> set[str]:
        """The resources holding at least the amount set for upgrades to
        start at (the storages' sizes needn't be known)."""
        starts = self._upgrade_start_amounts()
        if not starts:
            return set()
        loot = self.read_resources()
        return set() if loot is None else {k for k, v in starts.items() if getattr(loot, k) >= v}

    def _why_no_upgrades(self) -> None:
        """Say why no upgrade starts this round (they wait for a full
        storage, or the amount set): how full each is and the amounts set,
        or that the sizes aren't known yet, and when walls are what keeps
        them from filling."""
        maxes = self._storage_sizes("home")
        starts = self._upgrade_start_amounts()
        if not maxes and not starts:
            log.info("Upgrades: waiting to read how much the storages hold (from their \"Max\" box)")
            return
        loot = self.read_resources()
        if loot is None:
            return
        shares = ", ".join(f"{k} {min(getattr(loot, k) / most, 1):.0%}" for k, most in maxes.items() if most)
        amounts = ", ".join(f"{k} {getattr(loot, k):,} of {v:,}" for k, v in starts.items())
        walls = self.config.walls
        hint = ("; walls spend it down each round: turn on Walls → \"Only when storage is full\" to let it fill"
                if walls.enabled and not walls.only_when_full else "")
        if starts:
            log.info("Upgrades: they start once a storage is full or holds the amount set (%s)%s",
                     "; ".join(filter(None, (shares and f"full: {shares}", f"amounts: {amounts}"))), hint)
        else:
            log.info("Upgrades: they start once a storage is full (%s)%s", shares, hint)
