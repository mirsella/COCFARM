"""The Android side of the battle callbacks. No input, network or screen capture."""

from __future__ import annotations

import logging
import time
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from typing import NamedTuple

from farmbot import gameslearn, history, tuner
from farmbot.mobile import learning, progress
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
        self.available = {}
        self.balance = None
        self.home = {}
        self.trials = self.challenges = None
        self.search = None
        self.eligible = False
        self.epoch = 0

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
        enabled = bot.config.bot.mobile_learning and bool(bot.config.bot.history)
        if (key, enabled) == self.policy:
            return
        if self.key != key:
            self.reset_state()
        # A settings toggle during combat invalidates that comparison even
        # if the player switches learning back on before the result.
        self.eligible = False
        self.trials = self.challenges = None
        self.key, self.policy = key, (key, enabled)
        self.folder = self.root / key if key else None
        if not key or not enabled:
            return
        # A dashboard reset creates a new generation. Older search log lines
        # stay available as history but no longer influence decisions.
        marker = self.folder / "generation"
        try:
            if marker.exists():
                self.epoch = int(marker.read_text())
        except (ValueError, OSError) as exc:
            log.warning(
                "Cannot verify the learning generation; using standard tactics: %s", exc
            )
            return
        self.folder = self.folder / str(self.epoch)
        self.trials = learning.Trials(self.folder / "formations.json")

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
        self.payments[self.key].append(
            (item, int(time.time()), self.durations.get(item))
        )
        self.balance = after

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
        if self.trials is None:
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
        if self.trials:
            self.trials.current = None
        self.home = {"player": self.key}
        self.eligible = bool(
            self.trials
            and targets
            and not (
                games
                or dark
                or self.bot.config.bot.learn_attacks
                or tuner.planned_by_commander(self.bot.config)
            )
        )
        if not self.eligible:
            return targets
        kept.line.update(player=self.key, epoch=self.epoch)
        rate = learning.search_rate(
            kept.path, self.key, kept.line["kind"], targets.room, self.epoch
        )
        return replace(targets, rate=rate)

    def funnel(self, delay, event, count, routed, side):
        # One variable: give the same two flank dragons four instead of six
        # seconds. Do not mix the event reinforcement army into ordinary runs.
        if (
            self.eligible
            and event is not None
            and routed
            and count == 10
            and self.search.line["kind"] == "stars"
            and self.bot.config.bot.mobile_learning
        ):
            level = self.bot.village.town_hall if self.bot.village else 0
            if self.trials.choose(f"dragons-{level}-event{event}"):
                delay = 4.0
        self.home.update(
            strategy=f"Dragons · {int(delay)}s", entry=side, event=event, routed=routed
        )
        return delay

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
            # Do not reuse the previous battle's score or enter a trial.
            kept.done()
            return
        gain = (
            None
            if record.interrupted
            else history.credited(record.gained, record.search_cost)
        )
        valid = (
            not record.interrupted
            and self.bot.config.bot.mobile_learning
            and self.eligible
            and kept.line.get("player") == self.key == self.current_player()
            and not self.home.get("unconfirmed")
        )
        self.balance = None if record.interrupted else record.after
        if valid and gain is not None and record.detail.get("event") == 0:
            kept.line["credited"] = [gain.gold, gain.elixir, gain.dark]
        kept.done(record.taken, self.result)
        if self.trials:
            self.trials.finish(
                record.stars, record.damage, record.detail["seconds"], valid=valid
            )

    def builder(self, cfg, games):
        self.sync()
        self.stages = []
        if self.trials:
            self.trials.current = None
        self.eligible = bool(
            self.trials
            and cfg.scout_pekka
            and cfg.second_base
            and not (games or cfg.end_at_damage or cfg.end_at_stars)
        )
        if self.eligible:
            # Decide which stage to test before seeing the layout. Never
            # change both stages in one trial.
            self.stage = 1 + self.trials.state.get("builderRounds", 0) % 2
            self.trials.state["builderRounds"] = (
                self.trials.state.get("builderRounds", 0) + 1
            )

    def split(self, stage, hero, entry):
        if not (
            self.eligible
            and self.trials
            and hero
            and self.bot.config.bot.mobile_learning
        ):
            return True
        group = f"pekka-{stage}-{hero}-{entry}"
        if self.stage != stage:
            # Keep previously established choices on the other stage.
            return not self.trials.groups.get(group, {}).get("won", False)
        return not self.trials.choose(group)

    def builder_done(self, result, interrupted):
        if not self.eligible or not self.trials:
            return
        stages = self.stages
        if len(stages) < self.stage or "seconds" not in stages[self.stage - 1]:
            self.trials.current = None
            self.trials.save()
            return
        stage = stages[self.stage - 1]
        stars, damage = result.stars, result.damage
        if self.stage == 1 and result.stages == 2:
            stars, damage = 3, 100
        elif self.stage == 2 and stars is not None and damage is not None:
            stars, damage = stars - 3, damage - 100
        if not self.trials.current:
            self.trials.save()
            return
        self.trials.finish(
            stars,
            damage,
            stage["seconds"],
            survivors=stage.get("survivors", 0),
            valid=not (interrupted or stage["fallback"] or stage.get("refused"))
            and self.key == self.current_player()
            and self.bot.config.bot.mobile_learning
            and result.screen is not None,
        )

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
            self.payments[self.key],
        )
        result["started"] = [
            dict(name=name, resource=kind, cost=price, player=player)
            for player, jobs in self.payments.items()
            for (_, name, kind, price), _, _ in jobs
        ]
        result["transfers"] = self.transfers.copy()
        if self.unverified:
            result["unverified"] = self.unverified.copy()
        if self.key:
            result["player"] = self.key
        if self.trials:
            result["samples"] = sum(t["seen"] for t in self.trials.groups.values())
        if self.challenges:
            result["pointsMinute"] = self.challenges.pace()
        return result
