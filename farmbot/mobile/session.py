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

log = logging.getLogger(__name__)


def protect(cfg):
    """Keep the phone's spending boundary even for a migrated desktop profile."""
    clear_measured_sizes(cfg.storage)
    for section, keys in (
        (cfg.upgrade, ("heroes", "equipment", "town_hall", "new_buildings")),
        (cfg.walls, ("enabled",)),
        (cfg.builder, ("walls", "upgrade", "remove_obstacles")),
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
        self.unfiltered = False  # the builders' list was read without its filter
        self.window_time = None  # how long the upgrade being paid for takes, by its window
        self.available = {}
        self.balance = None
        self.bonus = {}  # when each village's Star Bonus could be earned, or will be again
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

    def can_pay(self, tab):
        cfg = self.bot.config.upgrade
        return (
            cfg.enabled
            and {"buildings": cfg.buildings, "army": cfg.lab, "pets": cfg.pets}.get(
                tab, False
            )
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
        seen = {} if self.key else self.bonus  # before the player was known
        if self.key != key:
            self.reset_state()
        self.challenges = None
        self.key, self.policy = key, policy
        # What this player's battles taught: how loot offers and challenges turn out.
        self.folder = self.root / key if all(policy) else None
        self.bonus = {**visit.bonus(self), **seen, **self.bonus}

    def observe_tab(self, game, tab, lst):
        """Use a list the upgrade task already opened. No new taps or swipes."""
        from farmbot.mobile import jobs
        from farmbot.tasks import build_list

        slot = progress.SLOTS.get(tab)
        if lst.builder_base or not slot or not build_list.tab_open(game, tab, lst):
            return
        self.sync()
        self.available[slot] = build_list.tab_free(game, tab, lst)
        self.observed_at[slot] = int(time.time())
        rows = build_list.rows(game, lst=lst)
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

    def spent(self, tab, name, row, after):
        slot = progress.SLOTS.get(tab)
        if not slot:
            return
        if self.available.get(slot):
            self.available[slot] -= 1
        item = (slot, name, row.kind, row.price)
        seconds = self.window_time or self.durations.get(item)
        self.payments[self.key].append((item, int(time.time()), seconds))
        self.balance = after
        visit.remember(self)  # (Android can end the app before the run is over)

    def uncertain_payment(self, name):
        self.unverified.append(name)
        self.balance = None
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
        if not builder:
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
        self.observed_at.update(dict.fromkeys(self.available, now))

    def snapshot(self):
        self.sync()
        now = int(time.time())
        village = self.bot.village
        result = progress.snapshot(village)
        result["plan"] = progress.plan(
            village,
            self.spending(self.bot.config.upgrade),
            now,
            {
                slot: count
                for slot, count in self.available.items()
                if self.observed_at.get(slot, now) >= getattr(village, "timestamp", 0)
            },
            self.prices,
            None if self.unverified else self.balance,
            self.started,
            self.durations,
            [*self.carried, *self.payments[self.key]],
        )
        result["started"] = [
            dict(name=name, resource=kind, cost=price, player=player)
            for player, jobs in self.payments.items()
            for (_, name, kind, price), _, _ in jobs
        ]
        result["transfers"] = self.transfers.copy()
        if self.bonus:
            result["bonus"] = self.bonus.copy()
        if self.unverified:
            result["unverified"] = self.unverified.copy()
        if self.key:
            result["player"] = self.key
        return result
