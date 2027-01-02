"""The Android side of the battle callbacks. No input, network or screen capture."""

from __future__ import annotations

import logging
import time
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from typing import NamedTuple

from farmbot import gameslearn, history, tuner
from farmbot.mobile import learning, progress, visit
from farmbot.tasks.search import Loot
from farmbot.townhall import CLOCK_AGAIN
from farmbot.upgradeparts.builders import builder_limit

log = logging.getLogger(__name__)

BASE_AGAIN = 6 * 3600  # s before the Builder Base is looked at again for somebody it had no loot for
COLLECT_AGAIN = 20 * 3600  # s for collectors to be worth a quick pass's time (the Builder Base's fill in 24 h)


def protect(cfg):
    """Keep the phone's spending boundary even for a migrated desktop profile."""
    clear_measured_sizes(cfg.storage)
    for section, keys in (
        (cfg.upgrade, ("heroes", "equipment", "town_hall", "new_buildings")),
        (cfg.walls, ("enabled",)),
        (cfg.builder, ("walls", "upgrade_heroes", "toward_bob", "remove_obstacles")),
        (cfg.clan, ("donate",)),
        (cfg.war, ("donate",)),
        (cfg.attack, ("super_troops",)),
        (cfg.bot, ("remove_obstacles",)),
    ):
        for key in keys:
            if getattr(section, key):
                log.info("Unavailable on Android: %s.%s", type(section).__name__, key)
                setattr(section, key, False)
    cfg.attack.revive_heroes = []


def clear_measured_sizes(storage):
    """Keep manual settings, but never inherit another player's measurements."""
    if storage.read:
        storage.gold = storage.elixir = storage.dark = 0
        storage.read_on = ""
    if storage.builder_read:
        storage.builder_gold = storage.builder_elixir = 0
        storage.builder_read_on = ""


class Reading(NamedTuple):
    player: str | None
    touch: float
    balance: Loot | None


class Session:
    def __init__(self, bot):
        self.bot = bot
        self.root = Path(bot.config.home) / "learning"
        self.key = self.folder = self.policy = None
        # Activity belongs to the whole run. Keep each account's ledger even
        # when its short-lived planning and battle state is discarded.
        self.payments = defaultdict(list)
        self.transfers = []
        self.battles = []  # the Home village's, as battles.py keeps them
        self.checked_helpers = set()
        self.unverified = []
        self.reset_state()

    def reset_state(self):
        self.search_needed = True
        self.stages = []
        self.prices = set()
        self.durations = {}
        self.observed_at = {}
        self.observed_rows = set()
        self.name = None  # the player name's letters at the top left (see visit.py)
        self.recalled = set()  # the prices an earlier run saw, until this one opens their list
        self.carried = []  # what earlier runs paid for since the village export
        self.unfiltered = set()  # whose lists were read without their filter
        self.window_time = None  # how long the upgrade being paid for takes, by its window
        self.available = {}
        self.balance = None
        self.base_balance = None  # the Builder Base's
        self.base_look = 0  # when a run last had its list open, to start upgrades
        self.bonus = {}  # when each village's Star Bonus could be earned, or will be again
        self.boosts = []  # the Clock Tower's since the village export: (from, until) each
        self.clock_missed = 0  # when its free boost was last looked for in vain, though it was due
        self.clock_since = 0  # when that boost got ready, by the last run
        self.collected = {}  # when each village's collectors were last emptied, by any run
        self.home = {}
        self.challenges = self.search = None

    @property
    def quick(self):
        """A visit for the upgrades alone: the player is waiting for the phone."""
        return getattr(self.bot, "queue_only", False)

    @property
    def started(self):
        return [item for item, _, _ in self.payments[self.key]]

    def current_player(self):
        return learning.account_key(self.bot.village)

    def forget_village(self):
        """A profile may be shared by several Supercell accounts on this phone."""
        bot = self.bot
        bot.village = None
        clear_measured_sizes(bot.config.storage)
        bot._storage_max_reads.clear()
        bot._village_tries.clear()
        bot._bonus_villages.clear()
        bot._bonus_progress.clear()
        bot._bonus_before = bot._bonus_stop = bot._builders_left = None
        bot.auto_village = None
        bot._no_boat = False
        self.sync()

    def check_bonus(self):
        self.sync()
        cfg = self.bot.config
        if (
            self.bot._bonus_only
            and not cfg.search.maintain_only
            and cfg.search.min_own_gold_share
        ):
            stars = self.bot._daily_stars("home")
            self.search_needed = stars is None or not stars.done
            if self.search_needed and not cfg.storage.gold:
                log.info("Gold spending deferred: unknown capacity for matchmaking")
        else:
            self.search_needed = False

    def saw_bonus(self, where, stars):
        """Keep when the Star Bonus of the village on screen is there to earn, for the app to tell."""
        now = int(time.time())
        known = self.bonus.get(where)
        if not stars.done:
            if known is None or known > now:
                self.bonus[where] = now
        elif known is None or known <= now:  # earned since: the game counts down to the next one
            from farmbot.mobile import bonus

            self.bonus[where] = now + 86_400  # (first: a look that fails isn't made again every round)
            wait = bonus.next_in(self.bot.game, where)
            if wait is None:
                log.warning("Star Bonus: the next one's time is unknown; taken as a day from now, the latest it can be")
            else:
                self.bonus[where] = now + wait

    def clock_boosted(self):
        """The Clock Tower's boost has just begun: the Builder Base's upgrades end sooner than exported."""
        now = int(time.time())
        level = self.bot.village.bb_levels.get(progress.CLOCK_TOWER) if self.bot.village else None
        if not level:
            log.warning("Clock Tower: its level is unknown; its boost is taken to be the shortest there is")
        self.boosts.append((now, now + progress.clock_seconds(level or 1)))
        visit.remember(self)  # (a touch makes this run forget the village, and the boost with it)

    def clock_ready(self):
        """When the Clock Tower's free boost is there to start, or has been since; 0 if that isn't known."""
        village = self.bot.village
        if not getattr(village, "clock_at", 0):
            return 0
        ready = village.clock_at
        if ready == village.timestamp and ready - CLOCK_AGAIN < self.clock_since < ready:
            ready = self.clock_since  # (an export says only that it's there, not since when)
        known = [ready, *(until + CLOCK_AGAIN for _, until in self.boosts if until > village.timestamp)]
        if self.clock_missed > village.timestamp:  # started by hand, just before that look at the latest
            level = village.bb_levels.get(progress.CLOCK_TOWER, 1)
            known.append(self.clock_missed + progress.clock_seconds(level) + CLOCK_AGAIN)
        # (Not while the tower is being upgraded.)
        known += [progress.boosted(end, village.timestamp, self.boosts)
                  for _, end in village.bb_rising.get(progress.CLOCK_TOWER, ())]
        paid_for = [(paid, seconds) for (_, name, *_), paid, seconds in visit.running(self, time.time())
                    if name == "Clock Tower"]
        if any(not seconds for _, seconds in paid_for):
            return 0
        known += [progress.boosted(paid + seconds, paid, self.boosts) for paid, seconds in paid_for]
        return max(known)

    def clock_missing(self):
        """The Clock Tower shows no free boost."""
        now = int(time.time())
        if 0 < self.clock_ready() <= now:
            village = self.bot.village
            if village.clock_at <= village.timestamp and now - village.timestamp < visit.JUST_READ:
                log.warning("Clock Tower: its free boost is there by the village data just read, but wasn't seen: "
                            "the next visit looks again")
                return
            self.clock_missed = now
            log.warning("Clock Tower: its free boost should have been there. Taken as started by hand: the next "
                        "one is expected %s, unless the village data says otherwise",
                        time.strftime("%a %H:%M", time.localtime(self.clock_ready())))
            visit.remember(self)

    def spending(self, upgrade):
        """Leave enough gold for matchmaking until the Home bonus is complete."""
        cfg = self.bot.config
        if (
            self.search_needed
            and cfg.bot.star_bonus_only
            and not cfg.search.maintain_only
        ):
            share = cfg.search.min_own_gold_share
            minimum = cfg.storage.keep("home", {"gold": share}).get("gold")
            if minimum is None:
                minimum = self.balance.gold if share and self.balance else 0
            if minimum > upgrade.reserve_gold:
                return replace(upgrade, reserve_gold=minimum)
        return upgrade

    def emptied(self, where):
        """``where``'s collectors were just seen to (none to tap: somebody emptied them not long ago)."""
        self.collected[where] = int(time.time())

    def collectors_due(self, where):
        """Whether ``where``'s collectors are about full again: all a quick pass spends time on."""
        return time.time() - self.collected.get(where, 0) >= COLLECT_AGAIN

    def base_due(self):
        """Whether the Clock Tower's free boost is there, or somebody is free in the Builder Base whom no run
        has tried to give work since: a look there costs the sail. One that left them free for want of loot
        is made again after a while."""
        bot = self.bot
        village, cfg = bot.village, bot.config.builder
        workers = getattr(village, "builder_base_builders", 0)
        if not workers or bot.config.bot.mode == "home":
            return False
        now = int(time.time())
        if cfg.clock_tower and 0 < self.clock_ready() <= now:
            return True
        if not cfg.upgrade or self.unverified:
            return False
        going = progress.under_way(village, now, self.boosts)
        pending = [item[0] for item, paid, seconds in visit.running(self, now)
                   if not seconds or progress.boosted(paid + seconds, paid, self.boosts) > now]
        seen = self.seen_free(now)
        for slot, most, idle in (
            ("builders", workers, workers - builder_limit(workers, cfg.upgrade_builders) if cfg.upgrade_buildings
             else workers),
            ("lab", 1, 0 if cfg.upgrade_lab else 1),
        ):
            slot = progress.BASE + slot
            free = seen.get(slot)
            if free is None:
                free = most - len(going[slot]) - pending.count(slot)
            left = self.available.get(slot)  # by the last look, however long ago
            if free > idle and (now - self.base_look > BASE_AGAIN or left is not None and free > left):
                return True
        return False

    def seen_free(self, now):
        """The counts of free workers read on screen that nothing known has changed since."""
        since = getattr(self.bot.village, "timestamp", 0)
        return {
            slot: count
            for slot, count in self.available.items()
            if (at := self.observed_at.get(slot, now)) >= since
            and not (slot.startswith(progress.BASE) and self._ended_since(slot, at, now))
        }

    def _ended_since(self, slot, since, now):
        """Whether an upgrade of the Builder Base's ``slot`` has ended after ``since``."""
        village = self.bot.village
        ends = [
            progress.boosted(end, village.timestamp, self.boosts)
            for end in (village.builder_finishing.get(slot.removeprefix(progress.BASE), ()) if village else ())
        ]
        ends += [
            progress.boosted(paid + seconds, paid, self.boosts)
            for (kind, *_), paid, seconds in [*self.carried, *self.payments[self.key]]
            if kind == slot and seconds
        ]
        return any(since < end <= now for end in ends)

    def can_pay(self, tab, builder=False):
        if builder:
            cfg = self.bot.config.builder
            on = cfg.upgrade and {"buildings": cfg.upgrade_buildings, "army": cfg.upgrade_lab}.get(tab, False)
        else:
            cfg = self.bot.config.upgrade
            on = cfg.enabled and {"buildings": cfg.buildings, "army": cfg.lab, "pets": cfg.pets}.get(tab, False)
        return (
            on
            and not self.unverified
            and bool(self.key)
            and self.current_player() == self.key
        )

    def sync(self):
        bot = self.bot
        key = self.current_player()
        policy = key, bool(bot.config.bot.history)
        if policy == self.policy:
            return
        seen, boosts = ({}, []) if self.key else (self.bonus, self.boosts)  # before the player was known
        if self.key != key:
            self.reset_state()
        self.challenges = None
        self.key, self.policy = key, policy
        # What this player's battles taught: how loot offers and challenges turn out.
        self.folder = self.root / key if all(policy) else None
        kept = visit.times(self)
        self.bonus = {**kept.bonus, **seen, **self.bonus}
        self.boosts = sorted({*kept.boosts, *boosts, *self.boosts})
        self.clock_missed = max(self.clock_missed, kept.clock_missed)
        self.clock_since = self.clock_since or kept.clock_since
        self.collected = {**kept.collected, **self.collected}
        self.base_look = max(self.base_look, kept.base_look)
        self.base_balance = self.base_balance or kept.base_balance
        for slot, (count, at) in kept.base_free.items():
            if slot not in self.available:
                self.available[slot], self.observed_at[slot] = count, at
        # (Most runs end without that village's list open: what the last one that had it open saw.)
        offers = {offer: seconds for offer, seconds in kept.offers.items() if offer[0].startswith(progress.BASE)}
        self.recalled |= offers.keys() - self.prices
        self.prices |= offers.keys()
        self.durations = {**{offer: seconds for offer, seconds in offers.items() if seconds}, **self.durations}

    def counted(self, slot, free):
        """How many of ``slot``'s workers the screen shows free (None: not read)."""
        self.available[slot] = free
        self.observed_at[slot] = int(time.time())

    def observe_tab(self, game, tab, lst):
        """Use a list the upgrade task already opened. No new taps or swipes."""
        from farmbot.mobile import jobs
        from farmbot.tasks import build_list

        slot = progress.slot_of(tab, lst.builder_base)
        if not slot or not build_list.tab_open(game, tab, lst):
            return
        self.sync()
        self.counted(slot, build_list.tab_free(game, tab, lst))
        rows = build_list.rows(game, lst.resources, lst)
        # A filter change or scroll can reveal new rows. Avoid repeating
        # both OCR passes on an unchanged page.
        page = {(slot, row.kind, row.price, row.look) for row in rows}
        if page <= self.observed_rows:
            return
        names = jobs.eligible_names(game, tab, rows, lst)
        timers = jobs.durations(game.screen, names)
        self.observed_rows.update(page)
        if names and not getattr(game, "list_filtered", False):
            # This list's prices as they are now, over an earlier run's.
            old = {offer for offer in self.recalled if offer[0] == slot}
            self.recalled -= old
            self.prices -= old
        for row, name in names.items():
            if row.price > 0:
                offer = (slot, name, row.kind, row.price)
                self.prices.add(offer)
                if row in timers:
                    self.durations[offer] = timers[row]

    def spent(self, tab, name, row, after, builder=False):
        slot = progress.slot_of(tab, builder)
        if not slot:
            return
        if self.available.get(slot):
            self.available[slot] -= 1
        item = (slot, name, row.kind, row.price)
        seconds = self.window_time or self.durations.get(item)
        self.payments[self.key].append((item, int(time.time()), seconds))
        if builder:
            self.base_balance = after
        else:
            self.balance = after
        visit.remember(self)  # (Android can end the app before the run is over)

    def uncertain_payment(self, name):
        self.unverified.append(name)
        self.balance = self.base_balance = None
        self.available.clear()

    def before_collection(self):
        self.sync()
        return Reading(
            self.key, self.bot.game.device.player_touch, self.bot.read_resources()
        )

    def transfer(self, source, reading: Reading, after, *, builder=False):
        """Builder transfers have a different budget and no dark elixir bar."""
        self.sync()
        player, touch, before = reading
        if player != self.key:
            log.warning(
                "%s: account changed between readings; excluding transfer", source
            )
            player = None
            before = None
        known = (
            touch == self.bot.game.device.player_touch
            and before is not None
            and after is not None
        )
        if builder:
            self.base_balance = after if known else None
        else:
            self.balance = after if known else None
        item = dict(source=source, player=player, credited=None)
        if builder:
            item["builder"] = True
        if known:
            delta = [
                after.gold - before.gold,
                after.elixir - before.elixir,
                0 if builder else after.dark - before.dark,
            ]
            if not any(delta):
                return
            if min(delta) >= 0:
                item["credited"] = delta
        self.transfers.append(item)

    def clan_games(self, memory, known):
        self.sync()
        if self.folder is None:
            # Keep name resolution for attempts in progress, without recording.
            memory.learned = None
            return
        if self.challenges is None:
            self.challenges = learning.Challenges(
                self.folder / gameslearn.FILE, known=known
            )
        memory.learned = self.challenges
        self.challenges.army = memory.army_name

    def matchmaking(self, kept, targets, dark, games):
        self.sync()
        self.search = kept
        self.home = {"player": self.key}
        if (
            self.folder is None
            or not targets
            or games
            or dark
            or self.bot.config.bot.learn_attacks
            or tuner.planned_by_commander(self.bot.config)
        ):
            return targets
        kept.line["player"] = self.key
        rate = learning.search_rate(
            kept.path, self.key, kept.line["kind"], targets.room
        )
        return replace(targets, rate=rate)

    def fought(self, record, result):
        kept = self.search
        if kept is None:
            return
        start = kept.fighting if kept.fighting is not None else kept.started
        record.detail = dict(
            self.home,
            seconds=round(kept.clock() - start, 1),
            search=round(start - kept.started, 1),
            searches=record.searches,
            kind=kept.line["kind"],
        )
        # Keep the battle duration fixed while waiting for a settled balance.
        kept.finished = kept.clock()
        self.result = result

    def settled(self, record):
        kept, self.search = self.search, None
        if kept is None:
            return
        if "seconds" not in record.detail:
            # A stop after matchmaking can leave only the account id.
            # Do not reuse the previous battle's score.
            kept.done()
            return
        gain = (
            None
            if record.interrupted
            else history.credited(record.gained, record.search_cost)
        )
        valid = (
            not record.interrupted
            and kept.line.get("player") == self.key == self.current_player()
            and not self.home.get("unconfirmed")
        )
        self.balance = None if record.interrupted else record.after
        if valid and gain is not None and record.detail.get("event") == 0:
            kept.line["credited"] = [gain.gold, gain.elixir, gain.dark]
        kept.done(record.taken, self.result)

    def still_free(self):
        """The export just read is newer than the counts of free workers, which this run has kept right
        since it saw them: they hold for it too."""
        now = max(int(time.time()), getattr(self.bot.village, "timestamp", 0))
        home = [slot for slot in self.available if not slot.startswith(progress.BASE)]
        self.observed_at.update(dict.fromkeys(home, now))

    def snapshot(self):
        self.sync()
        now = int(time.time())
        village = self.bot.village
        result = progress.snapshot(village)
        result["plan"] = progress.plan(
            village,
            self.spending(self.bot.config.upgrade),
            now,
            self.seen_free(now),
            self.prices,
            None if self.unverified else self.balance,
            self.started,
            self.durations,
            [*self.carried, *self.payments[self.key]],
            self.boosts,
            self.bot.config.builder,
            None if self.unverified else self.base_balance,
        )
        result["started"] = [
            dict(
                name=name,
                resource=kind,
                cost=price,
                player=player,
                **({"builder": True} if slot.startswith(progress.BASE) else {}),
            )
            for player, jobs in self.payments.items()
            for (slot, name, kind, price), _, _ in jobs
        ]
        result["transfers"] = self.transfers.copy()
        result["battles"] = self.battles.copy()
        if self.bonus:
            result["bonus"] = self.bonus.copy()
        cfg = self.bot.config
        if cfg.builder.clock_tower and cfg.bot.mode != "home" and (ready := self.clock_ready()):
            result["clock"] = ready
        if self.unverified:
            result["unverified"] = self.unverified.copy()
        if self.key:
            result["player"] = self.key
        return result
