"""The home village's chores: storages, village data, collecting, obstacles, the treasury."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path

from farmbot import diag, human, screens, townhall, upgradable
from farmbot.config import search_minimums_for
from farmbot.game import T
from farmbot.mobile import visit
from farmbot.tasks import craft, export, search, snacks, village
from farmbot.tasks.search import Loot

log = logging.getLogger("farmbot.bot")  # (its lines keep the name they had in bot.py)

SNACKS_LOOK = timedelta(hours=3)  # the snack box with nothing to use, its number unchanged: opened again after this
STORAGE_MAX_TRIES = 3  # readings a day of what a village's storages hold, until one works
# Obstacles grow back a few at a time while the account is away: each
# village's are removed once a day (kept beside the village data, so a
# restart doesn't bring the run forward).
OBSTACLES_EVERY = timedelta(days=1)
TREASURY_EVERY = timedelta(hours=6)  # between looks at the Clan Castle's treasury (it fills from wars and Star Bonuses)
TREASURY_FULL_RETRY = timedelta(hours=1)  # with the storages full, or nothing collected: looked at again after this
STORAGE_RECHECK = 3600.0  # seconds: a storage that looks full is measured again before spending, at most this often
SETTLED_READ_WAIT = 10.0  # s at most for the resources to settle after the Star Bonus is claimed
SETTLED_READ_GAP = 1.5  # s between those readings


VILLAGE_TRIES = 2  # a day, for the village export (failed reads in a row)
YOUNG_REREAD = timedelta(hours=2)  # a village still unlocking things is read again this often
YOUNG_LOCKS = {"research", "heroes", "pets", "clan"}  # what a new building or Town Hall level unlocks


def _obstacles_file(village: object) -> Path:
    """Kept beside the village export: ``x.village.json`` -> ``x.obstacles.json``."""
    p = Path(village)
    return p.with_name(p.name[:-len("village.json")] + "obstacles.json" if p.name.endswith("village.json")
                       else p.stem + ".obstacles.json")


class VillageMixin:
    """The home village's chores (a part of :class:`farmbot.bot.Bot`)."""

    def read_resources(self, shift: int = 0) -> Loot | None:
        """Your resources; ``shift``: the bar is that many pixels further
        left (pushed over by a window open on the right)."""
        self.game.refresh()
        loot = search.own_resources(self.game, self.config.regions, shift)
        if loot is not None:
            self.resources = loot
            if self._on_resources:
                self._on_resources(loot)
        return loot

    def _settled_resources(self) -> Loot | None:
        """The resources once the Star Bonus claimed has flown into the
        storages: claiming it slides the Treasury's own bars over the
        resource bars for a few seconds (read then, a battle "gained"
        millions less than nothing). Read until two readings agree."""
        last = None
        deadline = self.game.clock() + SETTLED_READ_WAIT
        while True:
            self.game.wait(SETTLED_READ_GAP, exact=True)
            loot = self.read_resources()
            if loot is not None and loot == last:
                return loot
            if self.game.clock() >= deadline:
                return None  # (the next round's reading settles the attack)
            last = loot

    def read_storage_max(self, village: str = "home", again: bool = False) -> None:
        """What the ``village``'s storages hold, if not read yet today or one
        of the amounts is missing (cleared after switching accounts, say),
        and not set by hand: storage.read / storage.builder_read off.
        ``again``: read even if read today (a storage looks full: a new or
        upgraded storage holds more)."""
        storage = self.config.storage
        if not (storage.read if village == "home" else storage.builder_read):
            return
        today = self._now().date()
        read_on = "read_on" if village == "home" else "builder_read_on"
        if (not again and getattr(storage, read_on) == today.isoformat()
                and {"gold", "elixir"} <= set(storage.of(village))):
            return  # read today (kept in the settings, so a new start doesn't read it again)
        day, tries, read = self._storage_max_reads.get(village, (None, 0, False))
        if day != today:
            tries, read = 0, False
        if tries >= STORAGE_MAX_TRIES and not (again and read):  # (a check again after a good read: allowed)
            return
        # Only in that village: the home village's third bar is dark elixir, the builder base's is gems,
        # and tapping the gem bar opens the Shop.
        wanted = screens.Screen.HOME if village == "home" else screens.Screen.BUILDER
        if screens.identify(self.game) is not wanted:
            log.info("Not reading what the storages hold: not in the %s", wanted.value)
            return
        kinds =("gold", "elixir", "dark") if village == "home" else ("gold", "elixir")  # then gems
        maxes = search.storage_maxes(self.game, self.config.regions, kinds)
        read = {"gold", "elixir"} <= set(maxes)  # dark elixir only from town hall 7
        self._storage_max_reads[village] = (today, tries + 1, read)
        if read:
            setattr(storage, read_on, today.isoformat())
            self._storages_checked[village] = self.game.clock()
        if maxes:
            storage.set(village, maxes)
            if self._on_storage_max:
                self._on_storage_max(village, maxes)
        if village == "home" and read:
            s = self.config.search
            self._fit_search_minimums()
        where = "Storages" if village == "home" else "Builder storages"
        if maxes:
            log.info("%s hold %s", where, ", ".join(f"{v:,} {k}" for k, v in maxes.items()))
        if not read:
            log.info("Couldn't read what all the %s hold; %s", where.lower(),
                     "trying again next round" if tries + 1 < STORAGE_MAX_TRIES else
                     "trying again tomorrow")

    def _recheck_storages(self, village: str) -> bool:
        """Before a full storage is spent: measure the storages again, if
        not in the last STORAGE_RECHECK seconds. A size read before a
        storage was built or upgraded makes it look full early, and each
        round would spend it before it holds enough for a big upgrade
        (the Town Hall's). Whether the sizes changed."""
        last = self._storages_checked.get(village)
        if last is not None and self.game.clock() - last < STORAGE_RECHECK:
            return False
        self._storages_checked[village] = self.game.clock()
        before = dict(self.config.storage.of(village))
        self.read_storage_max(village, again=True)
        after = dict(self.config.storage.of(village))
        if after != before:
            log.info("The storages hold more now: %s", ", ".join(f"{v:,} {k}" for k, v in after.items()))
        return after != before

    def full_storages(self, village: str = "home", loot: Loot | None = None) -> set[str]:
        """Which of the ``village``'s storages are full: what's in them
        (``loot`` if just read, else read now) against what they hold (a
        storage whose size isn't known never is)."""
        maxes = self._storage_sizes(village)
        if not maxes:
            return set()
        loot = loot or self.read_resources()
        return set() if loot is None else search.full_by_amount(loot, maxes)

    def _storage_sizes(self, village: str = "home") -> dict[str, int]:
        """The storage sizes known, less a dark elixir storage the account
        can't have yet (a size copied over with another farm's settings)."""
        maxes = self.config.storage.of(village)
        if village == "home" and "dark" in self.locked():
            maxes.pop("dark", None)
        return maxes

    def maintain_village(self) -> None:
        """A visit home: popups closed, the last attack's gain settled, then
        the village's jobs, each failing on its own without stopping the rest."""
        cfg = self.config
        self.game.ledger.begin("home", "village")
        self.status("Looking after the village")
        village.leave_battle(self.game)
        village.clear_popups(self.game)
        # A pinch finger on a building left selected would move it (one
        # being upgraded shows no Upgrade button to tell).
        if self._left_selected:
            village.deselect(self.game)
        else:
            self.game.deselect()
        self._left_selected = False
        # The village comes back from battles zoomed in a little: zoomed out
        # (and centred) only before a job that taps the map (see _centred).
        # A round without one leaves it be: the battle zooms out by itself.
        self._zoom_due = True
        self._centre_due = True  # (looked at by the first job that taps the map: see _centred)
        if self._home_fresh:
            self._centred()  # the village as the game just loaded it: kept as the centred one
        if self._pending:
            # Before collecting or training, which would blur the gain.
            after = self.read_resources()
            if after is None:
                log.info("Post-battle resources covered: checking for another reward before reading again")
                village.clear_popups(self.game)
                after = self._settled_resources()
            self._settle_attack(after)
        self.read_storage_max()
        self.know_village()
        self.checkpoint()
        # "Village jobs in a new order": none of these needs another first.
        for job in human.order(self.game.rng, [self._collect, self._loot_cart, self._gravestones],
                               self.game.uses("chore_order")):
            self._extra(job)
        self._extra(self._treasury)  # (after the others: their order stays as it was)
        self._extra(self._craft_orders)
        self._extra(self._army)
        self._extra(self._snacks)
        self.checkpoint()
        for job in human.order(self.game.rng, [self._clan_visit, self._capital, self._clan_games],
                               self.game.uses("chore_order")):
            # (The clan visit's steps are extras of their own: one failing,
            # the game crashing even, doesn't pause the others.)
            job() if job == self._clan_visit else self._extra(job)
        self._extra(self._browse)
        self._builders_left = None  # never farm extra on the strength of a previous visit
        if cfg.upgrade.enabled and (mobile := getattr(self.game, "mobile", None)):
            mobile.check_bonus()
        self._extra(self._upgrades)
        if cfg.bot.treasury_near_full and self._upgrade_report and self._upgrade_report[1]:
            # A payment can free enough space for the next bonus. Leave
            # the selected building before looking for the castle again.
            self._no_battle()
            self._centre_due = True
            self._treasury_after = None
            self._extra(self._treasury)
        if cfg.upgrade.enabled and cfg.upgrade.alchemist and getattr(self.game, "mobile", None):
            self._extra(self._alchemist)
        if cfg.bot.remove_obstacles is True and self._obstacles_due("home"):
            self._extra(self._remove_home_obstacles)

    def _queue_visit(self, known: bool = False) -> None:
        """A quick pass, for somebody waiting to have their phone back: what's
        ready is used (upgrades, helpers, the Clock Tower's boost, collectors
        about full) and nothing is fought. The village is as the last run
        left it, if it's still that one (``known``: seen to be already; else
        it's read as ever)."""
        self.game.ledger.begin("home", "village")
        self.status("Looking for free builders")
        village.leave_battle(self.game)
        village.clear_popups(self.game)
        if self._left_selected:
            village.deselect(self.game)
        else:
            self.game.deselect()
        self._left_selected = False
        self._zoom_due = self._centre_due = True
        mobile = getattr(self.game, "mobile", None)
        if not known and not (mobile and visit.recall(mobile)):
            self.read_storage_max()
            self.know_village()
        self.checkpoint()
        self._daily_stars("home")  # (for the app to tell when there's a bonus to earn)
        self._builders_left = self._upgrade_report = None
        if mobile and mobile.collectors_due("home"):  # (first: it may pay for an upgrade)
            self._extra(self._collect)
            self._extra(self._loot_cart)
        if self.config.upgrade.enabled:
            self._extra(self._queue_upgrades)
        self._visit_base()

    def _obstacles_ran(self) -> dict[str, datetime]:
        """When this account's obstacles were last removed, by village."""
        cache = self.__dict__.setdefault("_obstacles_at", {})
        account = getattr(self, "_account", None)
        if account not in cache:
            ran: dict[str, datetime] = {}
            path = self._obstacles_path()
            if path is not None and path.exists():
                try:
                    ran = {k: datetime.fromisoformat(v) for k, v in json.loads(path.read_text(encoding="utf-8")).items()}
                except (OSError, ValueError, TypeError, AttributeError) as exc:
                    log.debug("Couldn't read %s: %s", path, exc)
            cache[account] = ran
        return cache[account]

    def _raids_path(self) -> Path | None:
        """This account's raid results: ``x.village.json`` -> ``x.raids.json``."""
        village_path = getattr(self, "_village_path", None)
        village = village_path(getattr(self, "_account", None)) if village_path else None
        if not village:
            return None
        p = Path(village)
        return p.with_name(p.name[:-len("village.json")] + "raids.json" if p.name.endswith("village.json")
                           else p.stem + ".raids.json")

    def _obstacles_path(self) -> Path | None:
        village_path = getattr(self, "_village_path", None)
        village = village_path(getattr(self, "_account", None)) if village_path else None
        return _obstacles_file(village) if village else None

    def _obstacles_due(self, where: str) -> bool:
        """Whether ``where``'s ("home", "builder") obstacles are due: once a day."""
        last = self._obstacles_ran().get(where)
        try:
            return last is None or self._now() - last >= OBSTACLES_EVERY
        except TypeError:  # (a time saved with or without its zone, the other way now)
            return True

    def _obstacles_done(self, where: str) -> None:
        ran = self._obstacles_ran()
        ran[where] = self._now()
        path = self._obstacles_path()
        if path is None:
            return
        try:
            path.write_text(json.dumps({k: v.isoformat() for k, v in ran.items()}), encoding="utf-8")
        except OSError as exc:
            log.debug("Couldn't save %s: %s", path, exc)

    def know_village(self) -> None:
        """What this account has unlocked: the game's village export, read
        once a day (kept beside the profile). Only in the home village."""
        if not self.config.bot.read_village:
            return
        account = self._account
        path = self._village_path(account)
        now = self._now()
        # A phone can start another player's village under the same settings.
        if self.village is None and path is not None and not getattr(self.game, "mobile", None):
            self.village = townhall.load(path)
            if self.village is not None:
                self._village_read_at.setdefault(account, now)  # (kept: as good as read now)
        today = now.date().isoformat()
        if self._tag_export is not None:  # (read a moment ago, to tell whose village this is)
            (told, text), self._tag_export = self._tag_export, None
            if told == account:
                self._keep_village(text, now)
        if self._village_stale(account, now):
            day, tries = self._village_tries.get(account, ("", 0))
            tries = tries if day == today else 0
            if tries < VILLAGE_TRIES and screens.identify(self.game) is screens.Screen.HOME:
                self._village_tries[account] = (today, tries + 1)
                self.status("Reading the village data (Settings → Data Export)")
                mobile = getattr(self.game, "mobile", None)
                name = visit.look(mobile) if mobile else None
                self._keep_village(export.copy_village(self.game), now)
                if mobile and self.village is not None:
                    mobile.sync()
                    mobile.name = name
        if self.village is not None:
            self._fit_search_minimums()
            if self._on_village:
                self._on_village(self._account, self.village)

    def _keep_village(self, text: str | None, now: datetime) -> None:
        """The village export just read (``text``): what's known of the
        village from now on, kept beside its account's profile. Not the
        account's the profile is for (its player tag): the profile is put
        right first."""
        fresh = townhall.parse(text)
        if fresh is None or not self._check_tag(fresh.tag):
            return
        account, today = self._account, now.date().isoformat()
        path = self._village_path(account)
        fresh.read_on = today
        self._reread_due.discard(account)
        self._village_tries.pop(account, None)
        self._village_read_at[account] = now
        if path is not None:
            try:
                townhall.save(path, text, today)
            except OSError as exc:
                log.info("Couldn't keep the village data: %s", exc)
        if self.village is None or self.village.town_hall != fresh.town_hall:
            log.info("Village: Town Hall %d", fresh.town_hall)
        self._upgrade_started(self.village, fresh)
        self.village = fresh

    def _upgrade_survey(self) -> upgradable.Survey | None:
        """Where what's left to upgrade is kept (beside the village data):
        the lists are read through for it once a day, and the window told."""
        if self.village is None:
            return None  # (kept for the Town Hall level it was read at: not known)
        account = self._account
        path = upgradable.path_for(self._village_path(account))
        on_saved = (lambda: self._on_village(account, self.village)) if self._on_village else None
        return upgradable.Survey(path, self.village, self._now().date().isoformat(), on_saved)

    def _village_stale(self, account: str | None, now: datetime) -> bool:
        """Read the village data again: not read today, or, while the
        village is young (research, heroes... still locked), not read in
        YOUNG_REREAD this session; a Town Hall level or a Laboratory that
        finished since unlocks them the same day."""
        if self.village is None or self.village.read_on != now.date().isoformat() or account in self._reread_due:
            return True
        if not YOUNG_LOCKS & set(self.locked()):
            return False
        last = self._village_read_at.get(account)
        return last is None or now - last >= YOUNG_REREAD

    def _village_changed(self) -> None:
        """A new building went up (a Laboratory, say, unlocking research):
        the village data is read again next round, not tomorrow."""
        self.game.built_new = 0
        # Only while a building could still unlock something (each reading takes a trip to Settings).
        if self.village is not None and YOUNG_LOCKS & set(self.locked()):
            log.info("Upgrades: a new building went up; the village data is read again next round")
            self.village.read_on = ""
            self._village_tries.pop(self._account, None)
            self._village_read_at.pop(self._account, None)

    def _fit_search_minimums(self) -> None:
        """Search minimums never set by hand: from the Town Hall if it's
        known, else from the storages (``config.search_minimums_for``)."""
        s = self.config.search
        town_hall = self.village.town_hall if self.village is not None else None
        fitted = search_minimums_for(self._storage_sizes("home"),
                                     {k: getattr(s, f"min_{k}") for k in ("gold", "elixir", "dark")}, town_hall,
                                     s.minimums_by_hand)
        for kind, least in fitted.items():
            setattr(s, f"min_{kind}", least)
        if fitted:
            log.info("Search minimums set for %s: %s",
                     f"Town Hall {town_hall}" if town_hall else "your storages",
                     ", ".join(f"{v:,} {k}" for k, v in fitted.items()))

    def _collect_gap(self) -> float:
        """Seconds to the next collecting by time (bot.collect_minutes_*)."""
        bot = self.config.bot
        return self.game.rng.randint(max(1, bot.collect_minutes_min), max(1, bot.collect_minutes_max)) * 60.0

    def _collect(self) -> None:
        cfg = self.config
        if cfg.bot.collect_resources:
            now = self.game.clock()
            first = self._since_home_collect is None
            if first and not (cfg.bot.collect_on_start or self.queue_only):
                first, self._since_home_collect = False, 0  # (rounds counted from here)
            timed = bool(cfg.bot.collect_minutes_max)
            if not timed:
                self._collect_at = None
            elif self._collect_at is None:
                self._collect_at = now + self._collect_gap()
            # The first round of a session (bot.collect_on_start), the first after a
            # break (collect_after_break), every N rounds, and every N to M minutes.
            due = self._collect_due or cfg.bot.collect_every
            back, self._collect_back = self._collect_back, False
            by_time = self._collect_at is not None and now >= self._collect_at
            if first or back or by_time or self._since_home_collect + 1 >= due:
                if by_time:
                    log.info("Collectors: their timer is up")
                elif back:
                    log.info("Collectors: back from a break")
                kinds = tuple(k for k in ("gold", "elixir", "dark", "ice") if getattr(cfg.bot, f"collect_{k}")
                              and not (k == "dark" and self._not_yet("dark", "collecting dark elixir drills")))
                full = self.full_storages() if self._storage_sizes("home") else set()
                if full & set(kinds):
                    # A full storage takes nothing more: its collectors keep theirs.
                    log.info("Collectors: leaving the %s ones (storage full)", " and ".join(sorted(full & set(kinds))))
                    kinds = tuple(k for k in kinds if k not in full)
                if kinds:
                    self._centred()
                    mobile = getattr(self.game, "mobile", None)
                    if mobile:
                        initial = mobile.before_collection()
                    village.collect_resources(self.game, kinds)
                    if mobile:
                        mobile.emptied("home")
                        mobile.transfer("Collectors", initial, self.read_resources())
                self._since_home_collect = 0
                self._collect_at = now + self._collect_gap() if timed else None
                # ("Village jobs in a new order": not every N rounds on the dot.)
                self._collect_due = (human.collect_gap(self.game.rng, cfg.bot.collect_every)
                                     if self.game.uses("chore_order") and cfg.bot.collect_every > 1 else None)
            else:
                self._since_home_collect += 1
                minutes = (f" or {-(-(self._collect_at - now) // 60):.0f} min" if self._collect_at is not None
                           else "")
                log.info("Collectors: next in %d round(s)%s", due - self._since_home_collect, minutes)

    def _all_full(self) -> bool:
        """Whether every home storage is full (their sizes known): what a
        loot cart or collector holds would have nowhere to go."""
        sizes = self._storage_sizes("home")
        return {"gold", "elixir"} <= set(sizes) and set(sizes) <= self.full_storages()

    def _snacks(self) -> None:
        """Use the snacks waiting in the box. When it holds none to use (only
        grey "Full!" ones), it isn't opened again until its number changes
        or SNACKS_LOOK has passed."""
        if not self.config.bot.use_snacks:
            return
        game = self.game
        game.refresh()
        box = snacks._box(game)
        number = snacks.badge(game, box) if box is not None else None
        if number is None:
            return
        now = self._now()
        last = getattr(self, "_snack_badge", None)
        if last is not None and snacks.same_badge(last[0], number) and now < last[1]:
            return
        used = snacks.use_snacks(game)
        if used == 0:
            log.info("Snacks: none to use now (looked again when the box's number changes)")
            game.refresh()
            box = snacks._box(game)
            self._snack_badge = (snacks.badge(game, box) if box is not None else None, now + SNACKS_LOOK)
        else:
            self._snack_badge = None

    def _craft_orders(self) -> None:
        """The Craft Event's free orders, crafted once a material is full
        (looked at every craft.LOOK_EVERY): the station in the village is
        the event, whatever the date."""
        if not self.config.bot.craft_event or not craft.available(self.game):
            return
        now = self._now()
        if self._craft_after and now < self._craft_after:
            return
        self._craft_after = now + craft.LOOK_EVERY
        self._centred()
        craft.craft_orders(self.game)

    def _loot_cart(self) -> None:
        if self.config.bot.collect_loot_cart:
            if self._all_full():
                # It keeps what's in it until it's collected.
                log.info("Loot cart: left for later (the storages are full)")
                return
            if self._shows(T.LOOT_CART):
                self._centred()
                mobile = getattr(self.game, "mobile", None)
                if mobile:
                    before = mobile.before_collection()
                village.collect_loot_cart(self.game)
                if mobile:
                    mobile.transfer("Loot cart", before, self.read_resources())

    def _treasury(self) -> None:
        near_full = self.config.bot.treasury_near_full
        if not (self.config.bot.collect_treasury or near_full):
            return
        now = self._now()
        if self._treasury_after and now < self._treasury_after:
            return
        library = self.game.vision.library
        if not (library.has(T.CASTLE_LABEL) or library.has(T.CASTLE_BADGE) or library.has(T.TREASURY_BUBBLE)):
            log.info("Treasury: no picture of the Clan Castle's label or badge (Settings → Pictures); not collecting",
                     extra=diag.links(("Settings → Pictures", diag.page("Settings", "pictures"))))
            self._treasury_after = now + timedelta(days=1)
            return
        mobile = getattr(self.game, "mobile", None)
        if mobile:
            before = mobile.before_collection()
        if near_full:
            balance = before.balance if mobile else self.read_resources()
            room = {k for k, size in self._storage_sizes().items() if balance and getattr(balance, k) < size}
            if not room:
                log.info("Treasury: no confirmed room in Home storages")
                return
        elif self._all_full():
            # It keeps what's in it, protected, until it's collected. (With
            # some room, Collect takes what fits and the rest stays in it.)
            log.info("Treasury: left for later (the storages are full)")
            self._treasury_after = now + TREASURY_FULL_RETRY
            return
        self._centred()
        done = village.collect_treasury(self.game, near_full=room) if near_full else village.collect_treasury(self.game)
        if mobile and done:
            mobile.transfer("Treasury", before, self.read_resources())
        self._treasury_after = now + (TREASURY_EVERY if done else TREASURY_FULL_RETRY)

    def _alchemist(self) -> None:
        from farmbot.mobile import alchemist

        alchemist.visit(self)

    def _gravestones(self) -> None:
        if self.config.bot.clear_gravestones and self._shows(T.GRAVESTONE):
            self._centred()
            mobile = getattr(self.game, "mobile", None)
            if mobile:
                before = mobile.before_collection()
            village.clear_gravestones(self.game)
            if mobile:
                mobile.transfer("Gravestones", before, self.read_resources())
