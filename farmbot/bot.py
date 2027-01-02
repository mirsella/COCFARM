"""Main farming loop."""

from __future__ import annotations

import dataclasses
import json
import logging
import threading
from collections import Counter
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone  # noqa: F401
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from farmbot import (accounts, army, armydata, diag, display, gamedata, history, human, imagefile, instances, language, screens,
                     searchlog, starbonus, strategies, townhall, tracker, tuner, upgradable, wakeup)  # noqa: F401
from farmbot.timings import Timings
from farmbot.notify import Notifier
from farmbot.config import AttackConfig, BotConfig, Config, search_minimums_for, unreachable_minimums, unreachable_note
from farmbot.device import Device, DeviceError, GameNotInstalled, GaveUp
from farmbot.game import Game, GameLeft, GameNotInFront, Stopped, T, TakenOver, off_centre, view_shift
from farmbot.history import AttackRecord
# (What's imported in this block and used only in farmbot/botparts now is kept, as are the names that
# moved there: farmbot.bot.<name> is how tests and older code reach them)
from farmbot.tasks import army_build as army_task, attack, browse, builder, capital, clan, clan_games, craft, export, ranked, ready, recipes, search, snacks, super_troops, switch_account, upgrade, village, war  # noqa: F401
from farmbot.tasks import army as army_reading
from farmbot.tasks.search import Loot
from farmbot.botparts.builder_base import BuilderBaseMixin
from farmbot.botparts.clan import ClanMixin
from farmbot.botparts.clan_games import GAMES_QUIET, ClanGamesMixin  # noqa: F401 (GAMES_QUIET: its old path)
from farmbot.botparts.schedule import ScheduleMixin
from farmbot.botparts.wars import RANKED_LOOK, WAR_LOOK, WarsMixin, raid_report  # noqa: F401 (their old paths)
from farmbot.botparts.accounts import (AccountsMixin, NAME_REREAD_WAIT, SWITCH_AGAIN, SWITCH_LOAD_WAIT, SWITCH_TRIES,
                                       SWITCH_WHY)
from farmbot.botparts.recovery import (BLOCKED_WAIT, BLOCKED_WAIT_MAX, MAINTENANCE_LOOK, MAINTENANCE_MOST,
                                       OTHER_DEVICE_POLL, PINCH_REOPEN_WINDOW, PINCH_REOPENS, PLAYING_ELSEWHERE,
                                       RECENTRE, RECENTRE_RETIRE, RecoveryMixin, REFOCUS_SETTLE, STOP_APP_WAIT)
from farmbot.botparts.reports import ReportsMixin, upgrade_name
from farmbot.botparts.rests import IDLE_CHECK, IDLE_LOOK, IDLE_MOST, RestsMixin
from farmbot.botparts.upgrades import (LAB_LOOKS, RESEARCH_BUILDINGS, TOWN_HALL_LOOK, TOWN_HALL_ROUNDS, UpgradesMixin,
                                       WAKE_REREAD)
from farmbot.botparts.village import (_obstacles_file, OBSTACLES_EVERY, SETTLED_READ_GAP, SETTLED_READ_WAIT,
                                      SNACKS_LOOK, STORAGE_MAX_TRIES, STORAGE_RECHECK, TREASURY_EVERY,
                                      TREASURY_FULL_RETRY, VILLAGE_TRIES, VillageMixin, YOUNG_LOCKS, YOUNG_REREAD)

if TYPE_CHECKING:
    from farmbot.manual import Watcher

log = logging.getLogger(__name__)

MAX_CONSECUTIVE_ERRORS = 3  # failed rounds in a row, the game restarted after each, before the bot stops
# Extras (collecting, the clan, the Clan Capital, upgrades; the builder base
# in mode "auto") failing this many rounds in a row are left alone a while,
# and the farm goes on attacking: only the battles are the farm.
EXTRA_TRIES = 2
EXTRA_PAUSE = timedelta(hours=2)
NEVER_LEFT = ("war_attacks",)  # extras never left alone: looked at each half hour only, and the war doesn't wait
EXTRA_NAMES = {"_collect": "collecting", "_loot_cart": "the loot cart", "_gravestones": "gravestones",
               "_snacks": "snacks and potions",
               "_craft_orders": "Craft Event orders",
               "_treasury": "the Clan Castle treasury",
               "_clan_visit": "the clan (donations, requests)", "_capital": "Clan Capital raids",
               "_clan_games": "the Clan Games",
               "_request_troops": "troop requests", "_donate": "donations",
               "_clan_check": "the clan check", "_close_chat": "closing the clan chat",
               "_remove_home_obstacles": "removing obstacles",
               "_bb_obstacles": "removing builder base obstacles",
               "_upgrades": "upgrades", "builder": "the Builder Base", "_browse": "looking around the game",
               "ranked_attacks": "ranked battles", "war_attacks": "clan war attacks", "war_donations": "war base donations",
               "_army": "the army", "_army_recipe": "the army recipe"}
ERROR_SCREENS_KEPT = 200  # newest failed-round screens kept; older ones are deleted
MOST_REPEATS = 5  # times in a row a lockout, a refresh or the game's update is waited out as no failure
IDLE_WAIT = 60.0  # seconds between village rounds when not attacking
STAR_BONUS_WAIT = 4.0  # seconds, after an attack, for the Star Bonus window to open over the village
STARTUP_TIMEOUT = 90  # seconds to wait for the home village after starting the game
UPDATE_LOOK = 10.0  # seconds of an unknown screen while loading before its words are read (the update window)
# An emulator answers ADB before Android has finished starting up, and a game
# started then is closed again: start it once Android has been up this long.
BOOT_SETTLE = 20.0
START_TRIES = 3  # starts of the game, if it closes while loading
ARMY_TRIES = 3  # visits home attack.army is tried at when My Army couldn't be used
RECIPE_TRIES = 3  # visits home attack.recipe's saved recipes are tried at that couldn't be looked at
PAUSE_POLL = 0.5  # between looks while paused
APP_START_WAIT = 5  # after starting the game, before the first look
LOAD_POLL = 1  # between looks while the game loads
BOOT_POLL = 2  # between looks while Android boots
STAR_BONUS_POLL = 1  # between looks for the Star Bonus window
HOME_POLL = 1  # between looks for the village after a battle
HOME_CHESTS = 3  # chest rooms opened at most on the way home after a battle (each opens up to 3 chests)


class RoundsFailed(RuntimeError):
    """Rounds kept failing though the game was restarted after each: the bot stops."""


class SameAccount(RuntimeError):
    """Another farm already plays the account this emulator's game opened:
    two farms on one account log each other out, so this one stops."""


class UnknownAccount(SameAccount):
    """It can't be told whose village shows: farming on would use another
    account's settings on it, so the farm stops (restarting won't help)."""


def targets_reached(cfg: BotConfig, held: Loot | None) -> list[str]:
    """bot.stop_at_*: the resources with a target, once every one of them
    is reached (else, or with none set or nothing read, empty)."""
    targets = {k: getattr(cfg, f"stop_at_{k}") for k in ("gold", "elixir", "dark")}
    targets = {k: v for k, v in targets.items() if v > 0}
    if not targets or held is None or any(getattr(held, k) < v for k, v in targets.items()):
        return []
    return list(targets)


def _army_links() -> dict:
    """The log's link to where the army is picked, by its card's title."""
    return diag.links(("Army" if army.ENABLED else "Army recipe", "attack.recipe"))


_army_file = armydata.army_file


# What an extra failing with ends the round, not only the extra.
EXTRA_HARD = (Stopped, screens.NotLoggedIn, screens.MaintenanceBreak, SameAccount, DeviceError, GameNotInstalled,
              village.OtherDevice, GameLeft)

class Bot(ScheduleMixin, ClanMixin, ClanGamesMixin, WarsMixin, BuilderBaseMixin, VillageMixin, UpgradesMixin,
          AccountsMixin, RecoveryMixin, RestsMixin, ReportsMixin):
    _army_waits: tuple | None = None  # the strategy's army said to wait for the village to be read
    _was_paused = False  # the schedule paused the last round (set again in __init__)
    _search_kept: searchlog.Search | None = None  # the search going, as it's kept (farmbot/searchlog.py)
    _bonus_before: "starbonus.Stars | None" = None  # the Star Bonus strip before the last home battle (None: unread)

    _watching = False  # bot.manual_pause: your clicks in the emulator are looked for...
    _watcher: Watcher | None = None  # ...by this (None: they can't be here)

    def __init__(
        self,
        game: Game,
        config: Config,
        on_status: Callable[[str], None] | None = None,
        on_base: Callable[[Loot, bool], None] | None = None,
        now: Callable[[], datetime] = datetime.now,
        on_resources: Callable[[Loot], None] | None = None,
        on_attack: Callable[[AttackRecord], None] | None = None,
        on_builder: Callable[[dict], None] | None = None,
        pause_event: threading.Event | None = None,
        reopen_device: Callable[[], object] | None = None,
        notifier: Notifier | None = None,
        on_storage_max: Callable[[str, dict[str, int]], None] | None = None,
        on_account: Callable[..., str | None] | None = None,
        on_switch_list: Callable[[list[str], bool, set[str]], None] | None = None,
        reread_switch_list: threading.Event | None = None,
        play_next: list[str] | None = None,
        on_play_next: Callable[[str, bool], None] | None = None,
        list_accounts: Callable[[], bool] | None = None,
        read_army: set[str] | None = None,
        on_village: Callable[[str | None, townhall.Village], None] | None = None,
        village_path: Callable[[str | None], object] | None = None,
        supercell_ids: object | None = None,
        player_tags: object | None = None,
        schedule_wake: Callable[[datetime], bool] | None = None,
        hand_off: Callable[[float], bool] | None = None,
        sleep_device: Callable[[], None] | None = None,
        on_suggestion: Callable[[object], None] | None = None,
    ):
        self.game = game
        game.habits = config.human.active()
        self.config = config
        # A capped farm's turn (gui._run_bot): hand_off(0) after a round, hand_off(seconds) for a long wait.
        # True: it closed the emulator, waited, and is back with a fresh device.
        self._hand_off = hand_off
        # "Close the emulator outside these hours" (gui._run_bot): closes it, waits out the schedule's
        # pause, and comes back with it open again and a fresh device (Stop while closed: Stopped).
        self._sleep_device = sleep_device
        self.timings = Timings()  # what the human-like habits add to a round: typical numbers
        home = getattr(config, "home", None)
        # The game's village export (what the account has unlocked), kept
        # beside the profile: ``village_path(profile)`` says where.
        self._on_village = on_village
        self._village_path = village_path or (
            (lambda name: instances.resolve(config, townhall.VILLAGE_FILE)) if home else (lambda name: None))
        self.village: townhall.Village | None = None
        self._village_tries: dict[str | None, tuple[str, int]] = {}
        self._reread_due: set[str | None] = set()  # accounts whose village data is read again next round
        self._village_read_at: dict[str | None, datetime] = {}  # this session's last reading, per account
        self._said_locked: set[str] = set()
        self._edges: tuple[date, int, int] | None = None  # today's playing-hours edges (odd_hours)
        game.package = config.device.package  # taps stop if the game crashes to the emulator's home screen
        self.attacks = 0
        self.searched = 0
        self.errors = 0
        self._on_status = on_status
        self._on_base = on_base
        self._now = now
        self._today: date | None = None
        self.attacks_today = 0
        self._daily_limit: int | None = None  # today's attack limit, picked at random in the range
        self._next_request: float | None = None  # clock time the next troop request is due
        self._in_clan: bool | None = None  # checked once per run, in the chat
        self._on_resources = on_resources
        from farmbot.aiadvice import Adviser

        self._adviser = Adviser(on_suggestion)  # (ai.suggest_every: what to do next, from the AI)
        # Profiles: given the player name's picture, puts that account's
        # settings in place and returns its profile (None: not sure).
        self._on_account = on_account
        # The accounts the game's Switch ID list showed (their villages; whether that was all of it), and
        # the accounts found full this run.
        self._on_switch_list = on_switch_list
        # The profile each Supercell ID (a card's first line) loaded before: accounts.SupercellIds, or None.
        self._supercell_ids = supercell_ids
        # Which player tag each profile's account has: accounts.PlayerTags, or None (accounts told by name and card).
        self._player_tags = player_tags
        self._tag_fails = 0  # times running the tag couldn't be read
        self._by_tag = False  # the account was last told by its tag
        self._tag_export: tuple[str, str] | None = None  # (profile, the village export its tag was read from)
        self._cards_told: set[str] = set()  # the Supercell IDs whose account's tag was read this run
        self._card_key = ""  # the Supercell ID last switched to
        self._said_no_name = False
        self._account_unsure = False  # just switched, and it couldn't be told to which account
        self.reread_switch_list = reread_switch_list or threading.Event()  # set: read the list again (Farms page)
        # The account asked for by hand (Start on the browser page; none, or one), shared with the window:
        # switched to at the next round, and ``on_play_next`` told whether that worked.
        self.play_next: list[str] = play_next if play_next is not None else []
        self._on_play_next = on_play_next
        # Whether the accounts are to be listed though it doesn't switch by itself (the browser page starts them).
        self._list_accounts = list_accounts or (lambda: False)
        # Read my army from the game (Army tab): the profiles that asked ("": no profile, the main settings),
        # shared with the window. A profile's next visit home reads My Army into its army file, building
        # nothing that visit, and takes its name out (read, or given up on); other accounts leave it.
        self.read_army: set[str] = read_army if read_army is not None else set()
        self._army_read_tries: dict[str, int] = {}  # each account's visits home the army window didn't open at
        self._account: str | None = None
        self._account_mask = None  # the name seen when the profile was last picked
        # The profile was picked by the Supercell ID card the bot switched with, not
        # by the name in the village (emoji in it read differently each time): a
        # name read later only changes the profile if it plainly is another one's.
        self._account_by_card = False
        self._device_reload_next = False  # left to another device: the next round's Reload takes it back
        # Switch accounts when full (instances.switching()): whether this run read the emulator's
        # Switch ID list yet; the accounts found full this run, where each card of the
        # Switch ID list led (its key -> profile), and the cards that led nowhere new.
        self._full_accounts: set[str] = set()
        # Close/pause between upgrades with switching on: the accounts left with every builder
        # busy -> when (seconds since 1970) the first is free again; till then not switched to.
        self._busy_until: dict[str, float] = {}
        self._switch_led: dict[str, str | None] = {}
        self._switch_dead: set[str] = set()
        self._switch_none_at: float | None = None  # (game clock) when no account was left to switch to
        self._switch_list_read = False
        self._switch_list_tries = 0  # (the list not opening: tried once more, then left)
        self._switch_accounts: int | None = None  # how many accounts the list held (None: not read)
        # Switch every N attacks (instances.switch_every()): the account those are counted on, the
        # attack count when it began, and the accounts given their turn this time round.
        self._turn_account: str | None = None
        self._turn_from = 0
        self._bb_attacks = self._turn_bb_from = 0  # the Builder Base's of them, this run and at the turn's start
        self._turns_had: set[str] = set()
        self._on_attack = on_attack
        self._on_builder = on_builder
        self._on_storage_max = on_storage_max
        self.pause_event = pause_event or threading.Event()  # set: wait at the next safe point
        # Why it's paused, when it isn't the player (the phone's battery guard); "": by the player.
        self.pause_why: Callable[[], str] = lambda: ""
        self.hold: Callable[[], str] = lambda: ""  # why the device itself mustn't play now (a phone's battery)
        self.resources: Loot | None = None  # last reading of your resource bar
        self.gained = Loot(0, 0, 0)
        # This run's work besides battles, for the summary sent when it stops.
        self.session: Counter[str] = Counter()
        self._session_start: datetime | None = None
        self._progress_at = 0  # attacks at the last progress update (notify.progress_every)
        self._pending: AttackRecord | None = None  # attack waiting for its "after" reading
        # attack.recipe: the recipe made the army last (or looked for and not
        # there: not looked for again until it changes), and tries that couldn't look.
        self._recipe_done: str | None = None
        self._recipe_tries = 0
        self._army_done: tuple | None = None  # attack.army as last built (or given up on)
        self._army_tries = 0
        self.storage_full = False  # set when the storages in bot.stop_when_full are all full
        self.queue_only = False  # a quick pass: what's ready is used, nothing is fought, then the run is done
        self._base_went = False  # a quick pass began in the Builder Base and saw to it first
        self.past_full = False  # the player had it carry on after full storages: they don't stop this run
        self.resting_full = False  # bot.keep_on_when_full: full, so not attacking (the rest goes on)
        # Mode "auto": the village being farmed now, and the ones whose storages are already full.
        self.auto_village: str | None = None
        self._moved_on = False  # this round ended by going on to the other village: it's played next, with no idle wait
        self.full_villages: set[str] = set()
        # The player can switch between storage and bonus runs on the phone.
        self._bonus_villages: set[str] = set()
        self._bonus_stop: str | None = None  # last status of a daily run, including an unreadable strip
        self._bonus_progress: dict[str, tuple[starbonus.Stars, int]] = {}
        self._builders_left: int | None = None
        self._attack_touch: float | None = None
        # Mode "auto": no boat to sail to the builder base (it isn't repaired yet), so home only.
        self._no_boat = False
        self._maintenance_since: datetime | None = None  # when this maintenance break was first seen
        # Resting while the Town Hall upgrades: what this round's upgrades found, how many walls went up,
        # the rounds in a row with nothing to spend on, and whether a rest was taken.
        self._upgrade_idle = False
        self._upgrade_quiet = 0  # rounds left without a look at the upgrades (UPGRADE_QUIET_ROUNDS)
        self._round_walls = 0
        self._idle_rounds = 0
        self._town_hall_rested = False
        self._town_hall_asked: datetime | None = None  # when the village data was last asked for, for its timer
        # Upgrades → "Close COCFARM between upgrades": sets Windows to open COCFARM at a time (True: set).
        self._schedule_wake = schedule_wake
        self._upgrades_busy: dict[tuple, dict] = {}  # per account and kinds: when everything was last found busy
        self._upgrade_report: tuple[dict, int] | None = None  # this round's upgrades: what they found, started
        self.left_until: datetime | None = None  # closed until then (Windows opens COCFARM again)
        self.left_for = ""  # ...for the clan war (wars.BATTLE_DAY...), "" for the next upgrade
        self._lab_looks = 0  # rounds in a row the free laboratory had nothing to start, the storages full
        self._lab_spent: tuple | None = None  # what the account was like when that was seen (see _lab_state)
        self._wake_said: str | None = None  # why it doesn't close, once said
        self._wake_read_at: datetime | None = None  # when it last read the village data for that
        # The builder base's last upgrades: what they found, and when (seconds since 1970).
        self._bb_report: tuple[dict, float] | None = None
        self._bb_started = False  # the builder base started something the village data doesn't have yet
        self._bb_sent_home = False  # it sailed home to decide since the builder base last started something
        self._wake_visit: str | None = None  # the village it goes to next for that ("home", "builder")
        self._extra_fails: Counter = Counter()  # extras' failed rounds in a row, by name
        self._extra_paused: dict[str, datetime] = {}  # extras left alone until then
        self._since_cart = 0  # builder battles since the elixir cart was last emptied
        self._builder_attacks = 0  # builder battles this session (of ``attacks``)
        self._bb_collected_at: float | None = None  # when the builder collectors were last emptied (game.clock)
        self._since_home_collect: int | None = None  # home village rounds since the collectors were emptied
        self._cart_due: int | None = None  # battles between cart visits, picked at random
        self._clock_off = False  # set if a Clock Tower boost ever cost gems
        self._clock_boosted = False  # one was started in this run
        # Watchdog: restarting the game is tried first; if the errors carry on
        # (or ADB itself fails), the emulator is closed and opened again.
        self._reopen_device = reopen_device
        self.notifier = notifier or Notifier(config.notify)
        if not self.notifier.who and config.profiles.active:
            self.notifier.who = config.profiles.active
        self._since_break = 0  # attacks since the last break
        self._upgrade_watch: dict[str | None, tracker.Watch] = {}  # per account: seen under way, announced when done
        # Per account: how many upgrades the bot started that the village data hasn't been read
        # since (it's read again for them), and what the reading after showed of them.
        self._started_since_read: dict[str | None, int] = {}
        self._just_started: dict[str | None, list] = {}
        self._walls_known: dict = {}  # what the wall upgrades learnt (the price), per account
        self._builder_walls_known: dict = {}
        self._treasury_after: datetime | None = None  # when to look at the Clan Castle's treasury again
        self._craft_after: datetime | None = None  # when to look at the Craft Event's board again
        self._capital_after: datetime | None = None  # when to look for Clan Capital raids again
        self._raid_problems: set[tuple] = set()  # what kept raids from being made, told: (account, what, weekend)
        self._games_after: datetime | None = None  # when to look at the Clan Games board again
        self._games_memory = clan_games.Memory()  # challenges told apart, and the army's units
        self._games_choose = False  # a challenge was going at the last look: "Choose" means it's over
        self._games_going: tuple[str, str | None] | None = None  # the challenge going: its name and kind
        self._games_save = None  # keeps the Clan Games memory (set at a look: its file and the games' end)
        self._games_goal_said = False  # told the score reached its goal
        self._games_kept = False  # what's known of the games was loaded from beside the profile
        self._games_quiet = 0  # battles fought on since the last look, with no note of the challenge after them
        self._ranked_after: datetime | None = None  # ...and for ranked attacks
        self._war_after: datetime | None = None  # ...and at the clan war
        self._war_misses = 0  # looks at the war that failed, one after another
        # Armies made for war or ranked battles, as they looked then: by account and what they go by (_army_name).
        self._armies_seen: dict[tuple, ready.Look] = {}
        self._army_told: set[tuple] = set()  # what those armies were missing, told: (account, which battles, day, what)
        # War attacks waiting for Clan Castle troops, by account: the war's end, and until when.
        self._castle_waits: dict[str | None, tuple[datetime, datetime]] = {}
        # The end of the war an account can make no attack in, and whether that's sure, by account.
        self._war_out: dict[str | None, tuple[datetime, bool]] = {}
        # When each account's war has to be looked at again at the latest, and why (a farm closed between upgrades is
        # back by then); and the end of the war's day last opened to see whether it's battle day, and whether it was.
        self._war_next: dict[str | None, tuple[datetime, str]] = {}
        self._war_days: dict[str | None, tuple[datetime, bool]] = {}
        self._war_donate_after: dict[str | None, datetime] = {}  # ...and at the clan's war bases, by account
        # Upgrades, last before a battle, leave what they upgraded selected
        # (the battle drops it); if no battle came, it's dropped next round.
        self._left_selected = False
        self._left_zoomed_in = False  # the same: the battle's view needs zooming out
        # The home village as the game centres it when it loads (zoomed out):
        # a view moved off it since (the game pans to a Hero Journey challenge
        # after a battle, or an emulator's pinch slid it) is dragged back.
        self._home_view = None
        self._home_fresh = False  # the game just loaded: the next zoomed-out village is the centred one
        self._centre_due = False  # this round's village not looked at yet (looked at once, by the first job needing it)
        self._zoom_due = False  # back from a battle the village isn't zoomed out: done by the first job needing it
        self._centred_in_a_row = 0  # rounds the village came back centred by itself (RECENTRE_RETIRE: no more looks)
        self._warned_minimums: dict[str, int] = {}  # loot minimums no base meets, once logged
        self._repeats: dict[str, int] = {}  # recoveries since a round went well, by what they were for
        self._full_left_out: list[str] = []  # full storages whose minimum doesn't count now, once logged
        self._said_dark_full = False  # "dark elixir storage full: no dark elixir run" said, till there's room
        self._break_due: int | None = None  # attacks between breaks, picked at random
        self._break_at: float | None = None  # breaks by minutes of play: the clock when the next is due
        self._played_from: float | None = None  # ...and when this stretch of play began
        self._donate_at: float | None = None  # the clock when the clan chat is next looked at for requests
        self._chat_up_at: float | None = None  # ...and further up than what it opens on (None: the next time)
        self._collect_at: float | None = None  # the clock when the collectors are next emptied by time
        self._collect_back = False  # back from a break or a pause: the next round collects (collect_after_break)
        self._was_paused = False  # the schedule paused the last round
        self._updated_from: tuple[str, str] | None = None  # the game's update (old, new) not yet checked
        self._version_folder = None  # where the game's version is kept (farmbot/compat.py)
        self._plan_said = None  # the Town Hall plan last said in the log
        self._said_no_stops = False  # "stops don't apply while not attacking" said once
        self._look_at: float | None = None  # the clock when the next idle look is due (kept across waits)
        # The human-like habits that span rounds (farmbot/human.py):
        self._closed_for: str | None = None  # the pause the game was closed for ("Close the game when not playing")
        self._fresh_at: float | None = None  # the clock when it last was fresh: the start, or a break's end
        self._collect_due: int | None = None  # rounds until the collectors are emptied again
        self._since_browse = 0  # rounds since it last looked around the game
        self._browse_due: int | None = None
        # What each village's storages hold (config.storage) is read the first
        # time the bot is in that village each day (upgraded storages hold
        # more); a failed reading is tried again the next rounds, a few times.
        self._storage_max_reads: dict[str, tuple[date, int, bool]] = {}  # village -> (day, tries, read)
        self._storages_checked: dict[str, float] = {}  # village -> clock: measured last

    def _claim(self, name: str) -> None:
        """This farm plays account ``name`` (read in the game): unless another
        farm already does. Then this one closes the game, which hands the
        account back to that farm, and stops."""
        from farmbot import instances

        other = instances.claim_account(name)
        if other is None:
            return
        log.error("Farm %d is already playing %s: closing the game here so it keeps the account", other, name)
        try:
            self.game.device.stop_app(self.config.device.package)
        except Exception as exc:  # noqa: BLE001 - stopping anyway
            log.info("Couldn't close the game: %s", exc)
        raise SameAccount(f"farm {other} (in this or another COCFARM window) is already playing the account {name}, "
                          "and this emulator opened it too "
                          "(two farms on one account log each other out). Sign this emulator's game in to another "
                          "account, or farm it from one farm only.")

    def status(self, text: str) -> None:
        """Shows ``text`` as what the bot is doing (and keeps it for a failure's
        log line)."""
        log.debug("Status: %s", text)
        self._doing = text  # (for a failure's log line: what the bot was at)
        if self._on_status:
            self._on_status(text)

    def _base_seen(self, loot: Loot, accepted: bool) -> None:
        self.searched += 1
        if self._search_kept is not None:
            self._search_kept.base(loot)
        if self._on_base:
            self._on_base(loot, accepted)

    def _loot_reach(self, loot: Loot) -> float | None:
        """How far out the scouted base's loot sits (``farmbot/basescore.py``)."""
        from farmbot import basescore, buildings

        screen = self.game.screen
        if screen is None:
            return None
        found = basescore.reach(screen, self.config.zone,
                                lambda: buildings.find(self.game.vision, screen, T.LOOT_BUILDINGS), loot)
        if found is None:
            log.info("Loot reach: the base's edge or its loot wasn't seen plainly; the minimums decide")
            return None
        log.info("Loot reach: %d heap(s) of loot seen, %.0f%% of the way out on average", found.spots,
                 found.share * 100)
        return found.share

    def checkpoint(self) -> None:
        """A safe point between actions (never mid-battle): while paused,
        wait here. Stop still works, since ``game.rest`` raises it (and only
        it: your clicks, seen as Resume is pressed, don't end the wait)."""
        if not self.pause_event.is_set():
            return
        log.info("Paused")
        self.status(self.pause_why() or "Paused by you: press Resume to carry on")
        while self.pause_event.is_set():
            self.game.rest(PAUSE_POLL)
        if self._watcher is not None:
            self._watcher.clear()  # (you pressed Resume: your clicks before it don't hold it back)
        log.info("Resumed")
        self.status("Resuming")

    # -- game -----------------------------------------------------------
    def ensure_game_running(self) -> None:
        """Starts the game if it isn't in front, and waits until it shows
        something known (or gives up waiting and carries on). Starts it
        again if it closes while loading."""
        device, package = self.game.device, self.config.device.package
        if device.foreground_package() == package:
            return
        self._wait_for_android()
        # Phones: Android doesn't always report the game coming to the front,
        # so there only the screenshots tell whether it is still loading.
        watch_closing = not hasattr(device, "game_shown")
        for _ in range(START_TRIES):
            log.info("Starting %s", package)
            device.start_app(package)
            self.game.wait(APP_START_WAIT)
            # Loading takes 10-60 s depending on the PC: wait until the game
            # shows something known (a village, wherever it was left, or a
            # chest room or popup, which the round deals with next).
            deadline = self.game.clock() + STARTUP_TIMEOUT
            words_at = self.game.clock() + UPDATE_LOOK
            while (screen := screens.identify(self.game)) is screens.Screen.UNKNOWN:
                if self.game.clock() >= words_at:  # still loading, or the game's update window (its words)
                    words_at = self.game.clock() + UPDATE_LOOK
                    if self._update_game(package):
                        deadline = self.game.clock() + STARTUP_TIMEOUT
                        continue
                if self.game.clock() >= deadline:
                    log.info("Nothing known on screen after %ds; carrying on", STARTUP_TIMEOUT)
                    return
                if watch_closing and device.foreground_package() != package and not self._game_alive(package):
                    break  # it closed while loading
                self.game.wait(LOAD_POLL)  # a look takes ~0.3 s: the village is seen soon after it shows
            else:
                log.info("Game loaded: %s", screen.value)
                shown = getattr(device, "game_shown", None)  # phones: the screenshots prove it's in front
                if shown:
                    shown()
                self._home_view, self._home_fresh = None, True
                # Its "Update Available!" window can also open over the loaded village, which then
                # reads as home round it: its words are looked for once each start.
                self._update_game(package)
                return
            log.info("The game closed while loading; starting it again")

    def _update_game(self, package: str) -> bool:
        """The game's "new version" window over its loading screen: Update
        pressed and installed from the Play Store (``gameupdate``). True if
        the window showed."""
        from farmbot import gameupdate, wordbuttons

        try:
            button = gameupdate.find_button(wordbuttons.read(self.game.refresh()))
        except Exception as exc:  # (no OCR on this Windows)
            log.debug("Couldn't read the screen's words: %s", exc)
            return False
        if button is None or self._too_often("update", "The game's update didn't go through"):
            return False
        self.status("Updating Clash of Clans")
        gameupdate.update(self.game, button, package)
        return True

    def _game_alive(self, package: str) -> bool:
        """Whether the game's process still runs: another window (a system
        dialog) can have focus for a moment while it loads."""
        shell = getattr(self.game.device, "shell", None)
        if shell is None:
            return False
        try:
            return bool(shell("pidof", package, "||", "true").strip())
        except DeviceError:
            return False

    def _wait_for_android(self) -> None:
        """Wait for Android to finish booting and settle before launching."""
        shell = getattr(self.game.device, "shell", None)
        if shell is None:
            return
        deadline = self.game.clock() + STARTUP_TIMEOUT
        while self.game.clock() < deadline:
            up = None
            try:
                if shell("getprop", "sys.boot_completed").strip() == "1" and self.game.clock() < deadline:
                    up = float(shell("cat", "/proc/uptime").split()[0])
            except (DeviceError, ValueError, IndexError):
                pass  # ADB can come and go while Android is starting.

            remaining = deadline - self.game.clock()
            if remaining <= 0:
                break
            if up is None:
                self.game.wait(min(BOOT_POLL, remaining), exact=True)
                continue
            settle = max(0.0, BOOT_SETTLE - up)
            if settle > remaining:
                self.game.wait(remaining, exact=True)
                break
            if settle:
                log.info("Android started %ds ago: waiting %ds before starting the game", up, settle)
                self.status("Waiting for the emulator to finish starting up")
                self.game.wait(settle, exact=True)
            return
        raise DeviceError(f"Android wasn't ready after {STARTUP_TIMEOUT}s")

    def games_score(self) -> tuple[int | None, int | None]:
        """The Clan Games score as last read, and as first read off the board in this run (None: not read)."""
        return self._games_memory.score, self._games_memory.first_score

    def _take_up(self, exc: Exception) -> None:
        """Somebody used the phone: the next round starts from whatever shows."""
        log.info("%s: taking it up from here", exc)
        if mobile := getattr(self.game, "mobile", None):
            mobile.forget_village()
        self._left_selected = self._left_zoomed_in = True

    def _diagnostics(self) -> str:
        """The emulator (or the phone) and the scales the bot is using, the screen's size and
        what it last made of it, and what it was at: for a failure's log line."""
        g = self.game
        phone = getattr(g.device, "phone_name", None)  # (on a phone, the emulator setting means nothing)
        where = f"phone {phone}".strip() if isinstance(phone, str) else f"emulator {self.config.device.mode}"
        said = [where, f"UI scale {g.ui_scale or 1.0:.2f}",
                f"window scale {g.window_scale or g.vision.window_scale:.2f}"]
        screen = getattr(g, "screen", None)
        if screen is not None and hasattr(screen, "shape"):
            said.append(f"screen {screen.shape[1]}x{screen.shape[0]}")
        seen = getattr(g, "last_seen", None)
        if seen is not None:
            said.append(f"last seen {getattr(seen, 'value', seen)}")
        doing = getattr(self, "_doing", "")
        if doing:
            said.append(f"while: {doing}")
        return ", ".join(said)

    def _farmed(self, village: str, wanted: list[str], loot: Loot | None = None, games: bool = True) -> bool:
        """Whether ``village`` is done: the ``wanted`` storages are full (any one, with
        ``bot.stop_when_any``) and, with ``bot.finish_star_bonus``, its day's Star Bonus is earned.
        With ``past_full`` it's never done, but that mode "auto" goes on to the other village once
        this one's Star Bonus is earned, and stays there. It isn't done either while a Clan Games
        challenge is fought for in it, with ``past_full`` or extra battles for the games (unless ``games`` is off)."""
        cfg = self.config
        if games and (self._for_games(village) or self.past_full and self._games_here(village)):
            return False
        if self._bonus_only:
            # The Clan Games board asks before taking a challenge. Don't take
            # one for Home unless there's a battle left to play there.
            self.game.refresh()
            stars = starbonus.read(self.game) if village == "home" else starbonus.read_builder(self.game)
            return stars is None or stars.done
        if self.past_full:
            if cfg.bot.mode != "auto" or self.full_villages - {village} or (
                    village == "home" and (self._no_boat or "builder_base" in self.locked()
                                           or self._extra_off("builder"))):
                return False
            self.game.refresh()
            return starbonus.left(self.game, village) == 0
        maxes = self._storage_sizes(village)
        loot = loot or (self.read_resources() if maxes else None)
        if not wanted or not maxes or loot is None:
            return False
        full = set(wanted) & search.full_by_amount(loot, maxes, cfg.bot.full_share)
        if not (full if cfg.bot.stop_when_any else full == set(wanted)):
            return False
        if cfg.bot.finish_star_bonus:
            self.game.refresh()
            stars = starbonus.left(self.game, village)
            if stars != 0:
                log.info("The %s storage is full, but the Star Bonus %s: farming on", "/".join(sorted(full)),
                         "couldn't be read" if stars is None else f"has {stars} stars to earn")
                return False
        return True

    @property
    def _bonus_only(self) -> bool:
        return self.config.bot.star_bonus_only and not self.past_full

    def _daily_stars(self, where: str) -> starbonus.Stars | None:
        """A claim can reveal a stacked bonus. Confirm two consecutive
        completed strips before leaving a village."""
        read = starbonus.read if where == "home" else starbonus.read_builder
        done = False
        for attempt in range(3):
            if attempt:
                self.game.wait(0.6)
                village.clear_popups(self.game)
            self.game.refresh()
            stars = read(self.game)
            if stars is not None and (not stars.done or done):
                mobile = getattr(self.game, "mobile", None)
                if mobile:
                    mobile.saw_bonus(where, stars)
                return stars
            done = stars is not None and stars.done
        return None

    def _daily_done(self, where: str, balance: Loot | None = None) -> bool:
        """Check the selected village just before matchmaking. True means no
        battle here this round."""
        name = "home village" if where == "home" else "builder base"
        stars = self._daily_stars(where)
        if where == "home":
            self._bonus_before = stars
        if self._for_games(where):
            return False  # explicitly requested extra battles
        if stars is None:
            self._bonus_stop = f"Couldn't read the Star Bonus in the {name}"
            log.warning("%s: stopping before another battle", self._bonus_stop)
            return True
        if not stars.done:
            self._bonus_villages.discard(where)
            # A frozen count shouldn't leave a short daily run farming all night.
            played = self._builder_attacks if where == "builder" else self.attacks - self._builder_attacks
            previous, since = self._bonus_progress.get(where, (None, 0))
            if stars != previous:
                self._bonus_progress[where] = stars, played
            elif played - since >= 3:
                self._bonus_stop = f"Star Bonus unchanged for three battles in the {name}"
                log.warning("%s (%d/%d)", self._bonus_stop, stars.earned, stars.total)
                return True
            log.info("Star Bonus in the %s: %d/%d", name, stars.earned, stars.total)
            return False

        self._no_battle()
        self._bonus_villages.add(where)
        self._wake_visit = None
        other = "builder" if where == "home" else "home"
        if self.config.bot.mode == "auto" and other not in self._bonus_villages:
            if other == "builder" and (self._no_boat or self._extra_off("builder")):
                self._bonus_stop = "Home Star Bonus earned; couldn't reach the builder base"
                log.warning(self._bonus_stop)
                return True
            if other == "home" or "builder_base" not in self.locked():
                self.auto_village, self._moved_on = other, True
                self.status(f"Star Bonus earned in the {name}: switching villages")
                return True
        if self._games_waiting():
            self.auto_village = "home"
            self.rest_full("both villages")
            return True
        self._bonus_stop = ("Star Bonuses earned in both villages" if len(self._bonus_villages) == 2
                            else f"Star Bonus earned in the {name}")
        cfg = self.config
        if (cfg.bot.farm_for_builders and cfg.bot.mode != "builder"
                and cfg.upgrade.enabled and cfg.upgrade.buildings):
            if where == "builder":
                # Check the free count on the Home screen again: a job may
                # have finished while the second village was playing.
                self.auto_village, self._moved_on = "home", True
                self._bonus_stop = None
                self.status("Star Bonuses earned: checking Home builders")
            elif self._builders_left is None:
                self._bonus_stop += "; couldn't verify free Home builders"
            elif not self._builders_left:
                self._bonus_stop += "; Home builders busy"
            elif balance is None or not {"gold", "elixir"} <= self._storage_sizes().keys():
                self._bonus_stop += "; couldn't verify storage room"
            elif {"gold", "elixir"} <= self.full_storages(loot=balance):
                self._bonus_stop += "; gold and elixir full"
            else:
                log.info("Bonuses earned: farming for %d available Home builder(s)", self._builders_left)
                self._bonus_stop = None
                return False
        return True

    def _stars_to_earn(self) -> "starbonus.Stars | None":
        """The day's Star Bonus stars, when some are still to earn and the
        bot is set to earn them."""
        self.game.refresh()
        stars = self._bonus_before = starbonus.read(self.game)  # (also: whether a window can follow the battle)
        return None if not self.config.attack.star_bonus or stars is None or stars.done else stars

    def _star_bonus_due(self, daily: bool = False) -> "starbonus.Stars | None":
        """The day's Star Bonus stars, when some are still to earn and the
        bot is set to earn them: the next battle is then fought for stars."""
        if not daily:
            self.game.refresh()
            self._bonus_before = starbonus.read(self.game)  # also: whether a reward window can follow
        stars = self._bonus_before
        if stars is None or stars.done or not (daily or self.config.attack.star_bonus):
            return None
        if not daily:
            log.info("Star Bonus: %d of %d stars earned today; this battle is fought for stars", stars.earned, stars.total)
        return stars

    def _next_is_dark_run(self) -> bool:
        """Whether the round's battle would be a dark elixir run, asked before
        full storages are acted on. Nothing is said (they may still end the
        round), and with no such runs set, nothing is read."""
        acfg = self.config.attack
        if self._bonus_only or self.config.search.maintain_only or not attack.is_dark_run(acfg, for_stars=False):
            return False
        return attack.is_dark_run(acfg, for_stars=self._stars_to_earn() is not None or self._games_fighting())

    def _wants_with_room(self, wants, before: Loot | None):
        """The search minimums (``wants``) without those of full storages:
        what a base holds of that would be lost. Said when it changes."""
        full = set() if before is None or self._games_loot() else self.full_storages(loot=before)
        left = search.without_full(wants, full) if full else wants
        out = [k for k in ("gold", "elixir", "dark") if k in full and getattr(wants, f"min_{k}")] if left != wants else []
        if out != self._full_left_out:
            self._full_left_out = out
            if out:
                names = " and ".join("dark elixir" if k == "dark" else k for k in out)
                log.info("Search: your %s %s full, so a base isn't judged on %s", names,
                         "storage is" if len(out) == 1 else "storages are", "that" if len(out) == 1 else "those")
        return left

    def _room(self, before: Loot | None, wanted: list[str]) -> dict[str, int] | None:
        """What the home storages that count (``wanted``, or all whose size
        is known) can still take: the battle ends once that's taken."""
        if self._games_loot():
            return None  # (the battle's loot counts for the Clan Games, whether it fits or not)
        maxes = self._storage_sizes("home")
        if (self.past_full or self._for_games("home") or not self.config.attack.end_when_full
                or before is None or not maxes):
            return None
        kinds = [k for k in (wanted or maxes) if k in maxes]
        return {k: max(round(maxes[k] * search.FULL_AMOUNT) - getattr(before, k), 0) for k in kinds} or None

    def _army(self, attack: AttackConfig | None = None) -> None:
        """attack.army (or ``attack``'s, war battles' say): My Army made it, once each time the setting changes
        (fitted to what this account has unlocked and its army space). With
        none set the recipe (attack.recipe) is used, as before. A built-in
        strategy's army is sized to the space My Army shows, and the rows it
        doesn't name (siege machines) are left as they are."""
        if attack is None and (self._account or "") in self.read_army:
            self._read_my_army()
            return  # (the army read goes to the setting through the window: nothing built this visit)
        attack = attack or self.config.attack
        wanted, strategy = strategies.army_in_use(attack), strategies.bringing(attack)
        if not wanted:
            self._army_recipe()
            return
        key = tuple((e["id"], e["count"]) for e in wanted)
        if key == self._army_done and self._recipe_done is None:
            return
        self._army_done = self._recipe_done = None  # (a recipe used since, for a war say: this army is made again)
        links = _army_links()
        village = self._village_path(self._account)
        kept_file = None if village is None else _army_file(village)
        given_up = [list(pair) for pair in key]  # (as the army file keeps it)
        if kept_file is not None and armydata.load(kept_file).get("given_up") == given_up:
            log.info("Army: the shared army was given up on before on this account: not tried again until it "
                     "changes", extra=links)
            self._army_done, self._army_tries = key, 0
            return
        have = armydata.have(village, kept_file) if village is not None else army.Have(None, None)
        if strategy is not None and strategy.recipe and have.units is None:
            # (Barch is had by every account; what these need may not be unlocked, and would leave the camps part empty)
            if self._army_waits != key:
                log.warning("Army: \"%s\"'s army waits until the bot has read this village (what's unlocked): your "
                            "army is left as it is till then", strategy.name, extra=links)
                self._army_waits = key
            self._army_done = None
            return
        if strategy is not None:
            wanted = strategies.army_for(strategy, have)
        root = army_reading.library_root(self.game)

        def pictured(unit: int) -> bool:
            return army_reading.has_picture(unit, root)

        kept, problems = army.fit(wanted, have, pictured)
        if problems:
            log.warning("Army: the shared army was changed to fit this account: %s", "; ".join(problems), extra=links)
        if not kept:
            log.warning("Army: nothing of the shared army can be built on this account: My Army is left as it is",
                        extra=links)
            self._army_done, self._army_tries = key, 0
            return

        def refit(space: dict) -> list:
            """The shared army fitted to the space My Army shows (none may have been seen before)."""
            now = replace(have, space=space)
            again, more = army.fit(wanted if strategy is None else strategies.army_for(strategy, now), now, pictured)
            new = [line for line in more if line not in problems]
            if new:
                log.warning("Army: the shared army was changed to fit My Army's space: %s", "; ".join(new),
                            extra=links)
            return again

        def give_up(why: str, *args, kept_over_restarts: bool = False) -> None:
            log.warning("Army: " + why + ": the shared army isn't tried again until it changes", *args, extra=links)
            if kept_over_restarts and kept_file is not None:  # (a build that failed: a restart or an account switch
                # doesn't try it again. A window that wouldn't open or a read that broke may pass later: tried after a restart)
                armydata.save(kept_file, given_up=given_up, today=self._now().date())

        notes = {} if kept_file is None else {  # (the player's own army is kept, to go back to)
            "changing": lambda old: armydata.about_to_change(kept_file, old, self._now().date()),
            "changed": lambda now, made: armydata.changed(kept_file, now, made, self._now().date())}
        try:
            result, space = army_task.build_army(self.game, kept, fit=refit, **notes,
                                                 **({} if strategy is None else {"keep_rest": True}))
        except EXTRA_HARD:
            raise
        except Exception:  # (said by _extra, which puts the village back on screen)
            self._army_tries += 1
            if self._army_tries >= ARMY_TRIES:
                give_up("building it failed %d times", ARMY_TRIES)
                self._army_done, self._army_tries = key, 0
            raise
        if space is not None and kept_file is not None:
            armydata.save(kept_file, space=space, today=self._now().date())
        if result is None:
            self._army_tries += 1
            if self._army_tries < ARMY_TRIES:
                return  # (tried again at the next visit home)
            give_up("My Army couldn't be used %d times", ARMY_TRIES)
        elif result is False:
            give_up("couldn't build it (%s); your own army was put back", army.describe(kept), kept_over_restarts=True)
        elif kept_file is not None and "given_up" in armydata.load(kept_file):
            armydata.save(kept_file, given_up=[], today=self._now().date())
        self._army_done, self._army_tries = key, 0

    def _read_my_army(self) -> None:
        """Read my army from the game (Army tab): My Army's units and space
        kept in the account's army file, where the window takes them from."""
        links = _army_links()
        village = self._village_path(self._account)
        if village is None:
            log.warning("Army: there's no file to keep the army read in", extra=links)
            self.read_army.discard(self._account or "")
            return
        if clan._open_army(self.game) is not None:
            try:
                read, space = army_reading.read_army(self.game)
            except army_reading.ArmyReadError as exc:
                log.warning("Army: couldn't read My Army: %s", exc, extra=links)
                read = None
            finally:
                clan._close_army(self.game)
        else:
            account = self._account or ""
            self._army_read_tries[account] = self._army_read_tries.get(account, 0) + 1
            if self._army_read_tries[account] < ARMY_TRIES:
                return  # (tried again at the next visit home)
            log.warning("Army: the army window didn't open %d times: My Army wasn't read", ARMY_TRIES, extra=links)
            read = None
        if read is not None:  # (kept before the name goes: the window takes the file once it has)
            armydata.save(_army_file(village), army=read, space=space, today=self._now().date())
            log.info("Army: read My Army: %s", army.describe(read) or "nothing in it", extra=links)
        self.read_army.discard(self._account or "")
        self._army_read_tries.pop(self._account or "", None)

    def _army_recipe(self) -> None:
        """attack.recipe: the saved recipe of that name made the army, once
        each time the setting changes (an attack setup loaded, say)."""
        name = " ".join(self.config.attack.recipe.split())
        if not name or name == self._recipe_done:
            return
        village = self._village_path(self._account) if army.ENABLED else None
        # (the player's own army is kept, to pick again on the Army tab. "changed" isn't told: what a recipe
        # made isn't read, and it's never taken for the player's own while it's not known)
        done = recipes.use_recipe(self.game, name, **({} if village is None else {
            "using": lambda old: armydata.about_to_change(_army_file(village), old, self._now().date())}))
        if done is None:
            self._recipe_tries += 1
            if self._recipe_tries < RECIPE_TRIES:
                return  # (tried again at the next visit home)
            log.warning("Army: the saved recipes couldn't be looked at %d times: \"%s\" isn't tried again until "
                        "%s changes", RECIPE_TRIES, name, "the army picked" if army.ENABLED else "Army recipe",
                        extra=_army_links())
        self._recipe_done, self._recipe_tries = name, 0

    def _settle_attack(self, after: Loot | None) -> None:
        """Log the last attack once we know what it brought in."""
        record, self._pending = self._pending, None
        if record is None:
            return
        mobile = getattr(self.game, "mobile", None)
        if after is not None and (record.account != self.config.profiles.active or
                                  mobile and record.detail.get("player") != mobile.current_player()):
            # Its "after" wasn't read before the game switched account: this
            # one's storages less the other's "before" would be millions
            # "gained" (less than nothing; Discord, 6 Dec). Kept, gain unknown.
            log.info("The last attack's gain is unknown: the account changed before it was read")
            after = None
        record.interrupted = self._attack_touch != getattr(self.game.device, "player_touch", None)
        if record.interrupted:
            log.info("Player input during the attack: excluding its balance changes from the phone's loot")
        record.after = after
        if record.gained and not history.believable(record.target, record.gained, self.config.storage.of("home")):
            g = record.gained
            log.warning("The last attack's gain is unknown: a storage was misread (gold %s, elixir %s, dark %s can't "
                        "be right)", f"{g.gold:+,}", f"{g.elixir:+,}", f"{g.dark:+,}")
            record.after = None
        if record.gained:
            self.gained = history.add(self.gained, record.gained)
            g = record.gained
            log.info("Gained gold %s, elixir %s, dark %s", f"{g.gold:+,}", f"{g.elixir:+,}", f"{g.dark:+,}")
        if self.config.bot.history:
            try:
                history.append(instances.resolve(self.config, self.config.bot.history), record)
            except OSError as exc:
                log.warning("Could not write %s: %s", self.config.bot.history, exc)
        if mobile:
            mobile.sync()
            mobile.settled(record)
        if self._on_attack:
            self._on_attack(record)

    def _remove_home_obstacles(self) -> None:
        cfg = self.config
        storage = cfg.storage
        if (not callable(getattr(self.game.device, "tap_once", None)) or self._account_mask is None or
                (storage.read and storage.read_on != self._now().date().isoformat())):
            return
        keep = storage.keep("home", {"gold": cfg.search.min_own_gold_share, "elixir": cfg.walls.keep_elixir})
        options = ((cfg.bot.remove_gem_boxes, "gem_box", "elixir"),
                   (cfg.bot.remove_stones, "stone", "gold"),
                   (cfg.bot.remove_trees, "tree", "elixir"),
                   (cfg.bot.remove_bushes, "bush", "elixir"),
                   (cfg.bot.remove_trunks, "trunk", "elixir"),
                   (cfg.bot.remove_mushrooms, "mushroom", "elixir"))
        targets = [(kind, keep[resource]) for enabled, kind, resource in options
                   if enabled and resource in keep and village.obstacle_pictures(self.game, kind)]
        if not targets:
            return
        village.close_all_windows(self.game)
        if screens.identify(self.game) is not screens.Screen.HOME:
            return
        self._centred(zoom=True)
        # An obstacle still selected (its panel hiding the village's south)
        # from before: the Build list drops it. Only then: the removals drop
        # their own (see village.remove_home_obstacle).
        self.game.refresh()
        if self.game.find_all(village.OBSTACLE_REMOVE, village.OBSTACLE_CONFIDENCE, village.OBSTACLE_ACTION):
            village.deselect(self.game)

        def read_bank() -> Loot | None:
            screen = self.game.refresh()
            mask = accounts.name_mask(screen)
            if mask is None or accounts.likeness(mask, self._account_mask) < accounts.SAME:
                return None
            return search.own_resources(self.game, cfg.regions)

        # One after another, each kind in turn from the first again, until
        # none left can be paid for.
        def clear(shift: tuple[int, int]) -> int:
            removed = 0
            while removed < village.OBSTACLE_ROUND_MAX:
                for kind, floor in targets:
                    if village.remove_home_obstacle(self.game, kind, read_bank, floor, self.checkpoint, shift):
                        removed += 1  # (it's gone: nothing left selected; an obstacle can't be dragged anyway)
                        self.game.wait(village.OBSTACLE_GONE)
                        break
                else:
                    break
            return removed

        removed = clear((0, 0))
        # Then behind the buttons: the map dragged each way in turn, and put
        # back where it was after each look.
        if removed < village.OBSTACLE_ROUND_MAX:
            centred = self.game.refresh().copy()
            w, h = self.game.size
            middle = (w // 2, round(h * 0.42))
            for dx, dy in village.OBSTACLE_LOOKS:
                self.checkpoint()
                self.game._drag_view(*middle, dx, dy)
                shift = view_shift(centred, self.game.refresh())
                if shift is not None and screens.identify(self.game, refresh=False) is screens.Screen.HOME:
                    removed += clear(shift)
                # Put back with the same slow drags, as many as it takes: the
                # quick ones of Game.recentre fling the map on (one of 219
                # px moved it 330), and missed by 30 to 100 px.
                for _ in range(village.OBSTACLE_PUT_BACK):
                    shift = view_shift(centred, self.game.refresh())
                    if shift is None or off_centre(centred, self.game.screen) is None:
                        break
                    self.game._drag_view(*middle, -shift[0], -shift[1])
                if off_centre(centred, self.game.refresh()) is not None or view_shift(centred, self.game.screen) is None:
                    log.info("The village view didn't go back after looking behind the buttons: obstacles left for now")
                    break
        self._obstacles_done("home")
        if removed > 1:
            log.info("Removed %d obstacles this round", removed)

    def _extra_off(self, name: str) -> bool:
        """True while the extra ``name`` is left alone after failing."""
        until = self._extra_paused.get(name)
        if until is None:
            return False
        if self._now() < until:
            return True
        del self._extra_paused[name]
        log.info("Trying %s again", EXTRA_NAMES.get(name, name))
        return False

    def _extra_failed(self, name: str, exc: Exception) -> None:
        """An extra failed: after EXTRA_TRIES rounds in a row it's left
        alone for EXTRA_PAUSE (said once), so the farm keeps attacking."""
        what = EXTRA_NAMES.get(name, name)
        self._extra_fails[name] += 1
        log.warning("%s failed (%s); the farm goes on [%s]", what[0].upper() + what[1:], diag.failure(exc),
                    self._diagnostics())
        diag.traceback_to_file(log, exc, what)
        self._save_error_screen()
        if self._extra_fails[name] >= EXTRA_TRIES and name not in NEVER_LEFT:
            self._extra_fails[name] = 0
            self._extra_paused[name] = self._now() + EXTRA_PAUSE
            hours = EXTRA_PAUSE.total_seconds() / 3600
            log.warning("Leaving %s alone for %g hours: it failed %d rounds in a row (%s)", what, hours,
                        EXTRA_TRIES, exc)

    def _extra(self, job: Callable[[], None]) -> None:
        """Run one of the village's extras; its failure doesn't fail the
        round (the village is put back on screen), unless the game is gone."""
        name = job.__name__
        if self._extra_off(name):
            return
        try:
            job()
        except EXTRA_HARD:
            raise
        except Exception as exc:  # noqa: BLE001 - extras are extras
            self._extra_failed(name, exc)
            self._left_selected = self._left_zoomed_in = True  # (whatever it left open or zoomed)
            if screens.settle(self.game) is not screens.Screen.HOME:  # (raises StuckError if it can't)
                raise
            self.game.deselect()
            self.game.zoom_out()
        else:
            self._extra_fails[name] = 0

    def locked(self) -> dict[str, str]:
        """What this account can't do yet (``townhall.locked``)."""
        return townhall.locked(self.village)

    def _not_yet(self, feature: str, what: str) -> bool:
        """True if ``feature`` isn't unlocked; said once per account."""
        why = self.locked().get(feature)
        if why and feature + what not in self._said_locked:
            self._said_locked.add(feature + what)
            log.info("Skipping %s: %s", what, why)
        return bool(why)

    def playing(self) -> str:
        """The village being farmed: "home" or "builder" (mode "auto" starts
        at home and moves to the builder base once the storages are full)."""
        if self.queue_only:
            return "home"
        mode = self.config.bot.mode
        if self._games_building():
            return "builder"  # a Clan Games Builder Base challenge going
        village = (self.auto_village or self.config.bot.auto_first) if mode == "auto" else mode
        if mode == "auto" and self._for_games("home"):
            village = "home"  # a home one, its storages full or not
        if self._wake_visit and mode != "home" and self._wake_on():
            village = self._wake_visit  # (Close between upgrades: to read the village data, or for loot)
        if village == "builder" and self._not_yet("builder_base", "the Builder Base (farming the home village)"):
            return "home"
        if village == "builder" and mode == "auto" and (self._no_boat or self._extra_off("builder")):
            return "home"
        return village

    def cycle(self) -> bool:
        """One round: look after the village, then (unless told not to)
        find a base and attack it. Returns True if an attack happened."""
        cfg = self.config
        self.game.habits = cfg.human.active()  # a profile switched in may differ
        self.game.during_wait = None  # (a battle that failed part way: no more looks for its reward popups)
        self._closed_for = None  # playing: whatever it was closed for is over
        self._tire()
        self.ensure_game_running()
        self._mend_pinch()
        if self._check_account_first():
            return self.cycle()  # with that account's settings
        if self._play_asked():
            return False  # (the next round plays that account)
        if self.playing() == "builder" and self._games_look_due():
            self._extra(self._games_look)  # (it may start a challenge for the home village)
        if self.playing() == "builder":
            if self._turn_over():  # (accounts are switched from the home village)
                if not self._home_from_builder("to switch accounts"):
                    self._start_turn()  # (tried again after another N)
                elif self.check_account() or self._switch_after_attacks():
                    return False  # (the next round farms that account)
            self._war_from_builder()
            return self.builder_cycle()
        where = screens.settle(self.game)  # deal with chests, rewards, results, popups...
        if where in (screens.Screen.HOME, screens.Screen.BUILDER) and self.check_account():
            return self.cycle()  # with that account's settings (which may farm the other village)
        if self.reread_switch_list.is_set():
            self._forget_switch_list()
        if where is screens.Screen.HOME and not self._switch_list_read and self._wants_list():
            self._read_switch_list()
        if where is screens.Screen.HOME and self._switch_back_when_free():
            return False  # (the next round farms that account)
        if where is screens.Screen.HOME and self._switch_after_attacks():
            return False  # (the next round farms that account)
        known = False  # (a quick pass: whether it's surely the last run's village)
        if where is screens.Screen.BUILDER:
            # The game can open in the builder base (it opens where it was left).
            known = self.queue_only and self._base_first()
            self.status("Sailing to the home village")
            if not builder.go_to_home_village(self.game):
                raise builder.BuilderError("couldn't sail back to the home village")
        self._look_after_update(home=where in (screens.Screen.HOME, screens.Screen.BUILDER))
        self._upgrade_idle, self._round_walls = False, 0
        if self.queue_only:
            self._queue_visit(known)
            self._bonus_stop = self._queued()
            return False
        self.maintain_village()
        if self._games_building():  # a Clan Games Builder Base challenge just started: its battles are there
            self._no_battle()
            return self.builder_cycle()
        self._mend_pinch()  # (the village's zoom-out after the last battle is where it shows)
        self._extra(self.war_donations)
        self._extra(self.war_attacks)  # before farming, or closing for hours: the clan's war comes first
        self._extra(self.ranked_attacks)  # ...then the day's ranked attacks
        if self._leave_for_upgrades():
            return False
        self._attack_touch = getattr(self.game.device, "player_touch", None)
        before = self.read_resources()
        dark = self._next_is_dark_run()  # (then dark elixir's room counts, not gold's and elixir's)
        if self._rest_for_town_hall(before, dark_run=dark and self._dark_has_room(before)):
            return False
        # Attacking off (donating, collecting): full storages or a target reached
        # don't end the run; it goes on until stopped by hand (or the schedule).
        waiting = cfg.search.maintain_only
        stops = cfg.bot.stop_when_full or any((cfg.bot.stop_at_gold, cfg.bot.stop_at_elixir, cfg.bot.stop_at_dark))
        if waiting and stops and not self._said_no_stops:
            self._said_no_stops = True
            log.info("Attack bases is off: full storages and resource targets (When these storages are full, When "
                     "you have this much) don't stop the bot",
                     extra=diag.links(("Attack bases", "search.maintain_only"),
                                      ("When these storages are full", "bot.stop_when_full"),
                                      ("When you have this much", "bot.stop_at_gold")))
        wanted = [] if waiting else cfg.bot.stop_when_full
        if "dark" in wanted and self._not_yet("dark", "waiting for a full dark elixir storage"):
            wanted = [k for k in wanted if k != "dark"]  # (there's none to fill yet)
        if dark and "dark" not in wanted:
            wanted = []  # (a dark elixir run brings home nothing else: gold and elixir may be full)
        daily = self._bonus_only and not waiting
        if daily:
            if self._daily_done("home", before):
                return False
            if before is None:
                # The bonus check may have cleared a reward over the bars.
                log.info("Daily search: rechecking storage after the bonus strip became visible")
                before = self._settled_resources()
        elif wanted and self._farmed("home", wanted, before):
            if before is not None:  # (with stop_when_any, not all of them need to be)
                full = search.full_by_amount(before, self._storage_sizes("home"), cfg.bot.full_share)
                wanted = [k for k in wanted if k in full]
            if not self._games_at_home():
                return self._stop_storage_full(wanted)
            log.info("The storages are full: attacking on for the Clan Games challenge %r",
                     self._games_going[0] or "going")
        if self.resting_full:
            self.resting_full = False
            log.info("Attacking again")
        reached = [] if waiting or daily or self.past_full else targets_reached(cfg.bot, before)
        if reached:
            self._no_battle()
            if self._switch_when_full():
                return False
            self.storage_full = True  # (as good as full: the run ends here)
            names = {"gold": "gold", "elixir": "elixir", "dark": "dark elixir"}
            text = ", ".join(f"{getattr(before, k):,} {names[k]}" for k in reached)
            log.info("Resource target reached (%s): stopping", text)
            self.notifier.send("Target reached", f"You have {text}, so the bot stopped.", "on_storage_full", "good",
                               attacks=self.attacks, loot=self.gained, fields=self.session_fields())
            self.status(f"Stopped: target reached ({text})")
            return False
        if cfg.search.maintain_only:
            self._no_battle()
            return False
        least = cfg.storage.keep("home", {"gold": cfg.search.min_own_gold_share}).get("gold", 0)
        if least:
            gold = before.gold if before else search.own_gold(self.game, cfg.regions)
            if gold is not None and gold < least:
                self.status(f"Saving up: {gold:,} gold is below {least:,}")
                log.info("Not searching: %s gold is below %s", f"{gold:,}", f"{least:,}")
                self._no_battle()
                if daily:
                    self._bonus_stop = f"Not enough gold to search ({gold:,} of {least:,})"
                return False
        self.checkpoint()
        bonus, for_stars = None, False  # (as a dark elixir run is)
        if not dark:
            bonus = self._star_bonus_due(daily)  # (read on the village: the battle menu covers the strip)
            for_stars = bonus is not None or self._fight_for_games()
            dark = attack.is_dark_run(cfg.attack, for_stars)
        # (A dark elixir run brings home nothing else: its room counts, whichever storages are picked to stop at.)
        counted = ["dark"] if dark else wanted
        if dark and not self._dark_run_worth(self._room(before, counted)):
            return self._no_dark_run()
        self.game.ledger.begin("home", "search")
        self.status("Searching for a base")
        boosts = cfg.attack.super_troops and not self._not_yet("super_troops", "super troop boosts")
        boosted = search.start_search(self.game, boosts, before.dark if before else None)
        self.session["super troops"] += boosted
        if boosted and before is not None:
            # What the boosts cost isn't the battle's: it's counted from after them.
            before = replace(before, dark=before.dark - boosted * super_troops.BOOST_PRICE)
        too_high = unreachable_minimums(cfg.search.minimums())
        if too_high and too_high != self._warned_minimums:
            for k, v in too_high.items():
                log.warning("Search minimums: %s", unreachable_note(
                    k, v, cfg.search.match_any and len(cfg.search.minimums()) > 1))
        self._warned_minimums = too_high
        wants = cfg.search
        if wants.min_dark and self._not_yet("dark", "the dark elixir minimum (no base offers any yet)"):
            wants = replace(wants, min_dark=0)
        if cfg.attack.league_bonus and bonus is None:
            # League bonus farming: the bonus is the loot, whatever the base holds; every base is attacked.
            wants = wants.scaled(0)
        wants = self._games_wants(wants)
        targets = None
        mobile = getattr(self.game, "mobile", None)
        if daily and not dark and not self._games_here("home"):
            targets = search.daily_targets(wants, before, self._storage_sizes("home"), bonus.total - bonus.earned if bonus else 0,
                                           lambda: attack.dragon_approach(self.game, cfg),
                                           lambda: attack.exposed_loot(self.game, cfg),
                                           (lambda: attack.dragon_guards(self.game, cfg)) if mobile else None)
        if targets is None and not (cfg.attack.league_bonus and bonus is None):
            wants = self._wants_with_room(wants, before)
        seen = self.searched
        games = bool(cfg.clan_games.enabled and self._games_going)
        kept = self._search_kept = searchlog.Search(
            searchlog.path_for(self._village_path(self._account)) if cfg.bot.history else None, self.game.clock,
            self._now(), wants, searchlog.kind_of(cfg, for_stars, dark, games),
            self.full_storages(loot=before) if before is not None else None)
        if mobile:
            targets = mobile.matchmaking(kept, targets, dark, games)
        try:
            with screens.battling(self.game):
                target = search.search(self.game, wants, cfg.regions, self._base_seen, zoom_out=self._left_zoomed_in,
                                       look=self.game.uses("look_at_bases"),
                                       # (A dark elixir run takes no base under its minimum, near or not.)
                                       near=self.game.uses("near_misses") and not dark,
                                       judge=self._loot_reach, daily=targets)
        except Exception:
            kept.done()  # (what it was offered counts, found or not)
            raise
        self._left_zoomed_in = False
        self.game.ledger.begin("home", "battle")
        self.status("Attacking")
        self._pending = AttackRecord(self._now(), target, before, searches=self.searched - seen,
                                     account=self.config.profiles.active)
        if mobile:
            self._pending.detail["player"] = mobile.key
        if self._attack_touch is not None and before is not None and self.game.device.player_touch == self._attack_touch:
            # The accepted opponent's HUD already reflects all Next fees. Don't
            # turn an OCR error or an unrelated purchase into millions of loot.
            gold = search.own_gold(self.game, cfg.regions)
            if gold is not None and 0 <= before.gold - gold <= 3_000 * self._pending.searches:
                self._pending.search_cost = before.gold - gold
            else:
                log.info("Search cost not confirmed from the gold bar; reporting positive balance changes only")
        self.game.last_result = None  # (this battle's own, once its result screen is read)
        # (Its note is caught right after Return Home, and read once home.)
        self.game.note_wanted, self.game.games_note = bool(self.config.clan_games.enabled and self._games_going), None
        room = self._room(before, counted)
        # ("Learn from my battles": fought with a copy of the settings, a change being tried over them)
        learning = tuner.begin(self.game, cfg, tuner.path_for(self._village_path(self._account)),
                               tuner.kind_of(cfg, bonus is not None, dark, games=games),
                               self.village.town_hall if self.village else None, target, room)
        kept.battle(fills=tuner.fills_storages(target, room))
        self.game.castle_awaited = self._castle_awaited()  # (what came for a war attack isn't spent here)
        with screens.battling(self.game):
            self._pending.taken = attack.attack(self.game, learning.cfg, target, room=room,
                                                for_stars=for_stars,
                                                push=daily and bonus is not None,
                                                village=self.village)
        fought = getattr(self.game, "last_result", None)
        if fought is not None:
            self._pending.stars, self._pending.damage = fought.stars, fought.damage
        learning.done(self._pending.taken)
        if mobile:
            mobile.fought(self._pending, fought)
        else:
            kept.done(self._pending.taken, fought)
        self._left_selected = False  # the battle dropped it
        self.attacks += 1
        self.attacks_today += 1
        self._since_break += 1
        log.info("Attack #%d done", self.attacks)
        # Read the gain as soon as we're home, so the last attack of a run
        # is logged with it too.
        if self._home_after_battle():
            self._games_note()  # (it shows for a few seconds only)
            claimed = self._star_bonus_window()
            if claimed and cfg.bot.treasury_near_full:
                self._treasury_after = None
            village.clear_popups(self.game)
            after = self._settled_resources() if claimed else self.read_resources()
            if after is not None:  # otherwise the next round's reading settles it
                self._settle_attack(after)
        self._ai_suggest()
        self.status(f"Attack {self.attacks} done")
        return True

    def _dark_has_room(self, before: Loot | None) -> bool:
        """Whether dark elixir brought home has somewhere to go, as
        :meth:`_dark_run_worth` goes by (which says so too)."""
        return "dark" not in self.locked() and (self._room(before, ["dark"]) or {}).get("dark") != 0

    def _dark_run_worth(self, room: dict[str, int] | None) -> bool:
        """Whether a dark elixir run (attack.is_dark_run) has anything to bring
        home: not before the account has dark elixir (its minimum is dropped
        then, so any base would do), nor with no ``room`` for it at home (the
        battle would be left as soon as the army is down). Said once."""
        if self._not_yet("dark", "attacks (Dark elixir run is on)"):
            return False
        if room is None:
            return True  # (not known this time: as usual, and what was said stays said)
        full = room.get("dark") == 0
        if full and not self._said_dark_full:
            log.info("Your dark elixir storage is full: no dark elixir runs until there's room (Home village → "
                     "Attacking → End when storages are full; turn it off to keep attacking)",
                     extra=diag.links(("End when storages are full", "attack.end_when_full")))
        self._said_dark_full = full
        return not full

    def _no_dark_run(self) -> bool:
        """No dark elixir run to make: on to the builder base (mode "auto") or
        the next account (switching on), which full storages or attacks made
        would never bring about here. Else the rounds go on without attacks.
        False: no attack this round."""
        self._no_battle()
        if (self.config.bot.mode == "auto" and "builder" not in self.full_villages and not self._no_boat
                and "builder_base" not in self.locked() and not self._extra_off("builder")):
            self.auto_village = "builder"
            log.info("No dark elixir run to make in the home village: switching to the builder base")
            return False
        self._switch_when_full("no dark run")
        return False

    def _stop_storage_full(self, wanted: list[str]) -> bool:
        """The ``wanted`` storages are full: on to the builder base (mode "auto"), or the run
        stops. False: no attack this round."""
        cfg = self.config
        self._no_battle()
        if cfg.bot.mode == "auto" and "builder_base" not in self.locked() and not self._no_boat:
            self._village_full("home")  # on to the builder base (both full: kept on, resting at home)
            return False
        if self._switch_when_full():
            return False
        if cfg.bot.keep_on_when_full or self._games_waiting():
            self.rest_full(", ".join(wanted))
            return False
        self.storage_full = True
        log.info("Storage full (%s): stopping", ", ".join(wanted))
        full = {"gold": "gold", "elixir": "elixir", "dark": "dark elixir"}
        self.notifier.send("Storage full", f"Your {' and '.join(full.get(w, w) for w in wanted)} storage"
                           f"{'s are' if len(wanted) > 1 else ' is'} full, so the bot stopped.",
                           "on_storage_full", "good", attacks=self.attacks, loot=self.gained,
                           fields=self.session_fields())
        self.status(f"Stopped: storage full ({', '.join(wanted)})")
        return False

    def rest_full(self, what: str) -> None:
        """bot.keep_on_when_full, or the next Clan Games challenge can't start
        yet: the storages are full (``what``), so no attacks; donating,
        collecting and upgrades go on. Said once."""
        if self.resting_full:
            return
        self.resting_full = True
        log.info("Storage full (%s): not attacking; donating, collecting and upgrades go on", what)
        again = "with the next Clan Games challenge" if self._games_waiting() else "once there's room"
        self.notifier.send("Storage full", f"Storage full ({what}): the bot stopped attacking and goes on "
                           f"donating, collecting and upgrading. It attacks again {again}.",
                           "on_storage_full", "good", attacks=self.attacks, loot=self.gained,
                           fields=self.session_fields())
        self.status(f"Storage full ({what}): not attacking, the rest goes on")

    def _ai_suggest(self) -> None:
        """Every ai.suggest_every attacks: the AI asked what to do next
        (``farmbot/aiadvice.py``), off this thread; nothing waits for it."""
        cfg = self.config.ai
        if not (cfg.enabled and self._adviser.due(cfg.suggest_every, self.attacks)):
            return
        try:
            state, sensible = self._ai_state()
        except Exception as exc:  # noqa: BLE001 - a suggestion is never worth a round
            log.info("No AI suggestion: %s", exc)
            return
        self._adviser.ask_now(cfg.ollama_url, cfg.model, state, self.attacks, sensible)

    def _ai_state(self) -> tuple[str, dict[str, str]]:
        """How things stand, for the AI (numbers and settings only), and the
        next steps that make sense."""
        from farmbot import advice, aiadvice

        cfg = self.config
        try:
            rows = history.book(instances.resolve(cfg, cfg.bot.history)).rows  # (the last month's at least)
        except OSError:
            rows = []
        account = cfg.profiles.active
        recent = [r for r in rows if not account or r.account == account][-aiadvice.RECENT:]
        v = self.village
        now = self._now()
        free_in = advice.builder_free_in(v, now.timestamp())
        busy = None
        if v is not None and v.builders:
            busy = (min(v.builders, advice.builders_busy(v, now.timestamp())), v.builders)
        s = cfg.search
        settings = {
            "search minimums": search.asked(s),
            "searches at most": s.max_searches,
            "upgrades": "on" if cfg.upgrade.enabled else "off",
            "walls": "on" if cfg.walls.enabled else "off",
            "breaks": (f"every {cfg.schedule.break_every_min}-{cfg.schedule.break_every_max} "
                       f"{'attacks' if cfg.schedule.break_by == 'attacks' else 'min of play'}"
                       if cfg.schedule.breaks else "off"),
        }
        storage = cfg.storage.of("home")
        sensible = aiadvice.steps(self.resources, storage, busy, recent, self.attacks_today, self._daily_limit,
                                  self._since_break, cfg.schedule.breaks, any(s.minimums().values()))
        return aiadvice.describe(now, self.resources, storage, busy, free_in, recent, self.attacks,
                                 self.attacks_today, self._daily_limit, self._since_break, settings), sensible

    def _star_bonus_window(self) -> bool:
        """Whether the Star Bonus window opened over the village after a
        battle: it does a moment after the village shows (its button "Claim"
        since November 2026, "Okay" before), so it's waited for a few
        seconds; not when the strip read before the battle says this battle
        couldn't complete the bonus (done already, or more stars short than
        a battle wins)."""
        before = self._bonus_before
        if before is not None and not before.within_reach:
            return False
        closes = [name for name in (T.STAR_BONUS_CLAIM, T.OKAY) if self.game.has(name)]
        deadline = self.game.clock() + STAR_BONUS_WAIT
        while closes and not any(self.game.find(name) for name in closes) and self.game.clock() < deadline:
            self.game.wait(STAR_BONUS_POLL, exact=True)
            self.game.refresh()
        return bool(closes) and any(self.game.find(name) for name in closes)

    def _home_after_battle(self, timeout: float = 20) -> bool:
        """Until the village shows after a battle, opening any event chest
        that comes up first (one can follow the result a moment after Return
        Home). True once the village shows. A few chests at most: a chest room
        that stays whatever is tapped (a window over it) is left to the next
        round, which deals with what's on screen."""
        deadline = self.game.clock() + timeout
        chests = 0
        while True:
            self.game.refresh()
            if self.game.find(T.BATTLE):
                return True
            if chests < HOME_CHESTS and village.in_chest_room(self.game) and village.open_event_chests(self.game):
                chests += 1
                continue
            if self.game.clock() >= deadline:
                return False
            self.game.wait(HOME_POLL, exact=True)

    def _save_error_screen(self) -> None:
        """Keep what the bot was looking at when a round failed, for debugging."""
        folder, screen = self.config.bot.error_screens, self.game.screen
        if not folder or screen is None:
            return
        import cv2

        path = instances.resolve(self.config, folder) / f"{self._now():%Y%m%d-%H%M%S}.png"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            old = sorted(path.parent.glob("[0-9]" * 8 + "-" + "[0-9]" * 6 + ".png"))  # only the bot's own
            for stale in old[:max(0, len(old) - ERROR_SCREENS_KEPT + 1)]:
                stale.unlink()
            imagefile.write(str(path), screen)
            log.info("Saved the screen to %s", path)
        except OSError as exc:
            log.warning("Could not save %s: %s", path, exc)

    def run(self) -> None:
        """Plays until Stop, or ``max_attacks``: rounds of village jobs and
        attacks, with the schedule's pauses and breaks in between. A failed
        round is counted and the game restarted."""
        limit = self.config.bot.max_attacks
        self._session_start = self._now()
        language.warn_once(self.game.device)
        self._check_display()
        self._log_device()
        self._break_now()  # (breaks by minutes of play: counted from Start)
        try:
            self._play(limit)
        except Stopped:
            log.info("Stopped")
        except Exception as exc:
            from farmbot.friendly import explain

            problem = explain(str(exc))
            title, text = "Stopped by a problem", f"**{problem.title}**\n{problem.why}\n```{str(exc)[:900]}```"
            summary = dict(attacks=self.attacks, loot=self.gained, fields=self.session_fields())
            if self.config.notify.on_stopped:  # as always: every stop
                self.notifier.send(title, text, "on_stopped", "error", **summary)
            else:  # the alert alone: limited, as the window may start the farm again and again
                self.notifier.alert("stopped", title, text, "on_critical_error", "error", **summary)
            raise
        self._settle_attack(None)
        why = getattr(self, "_doing", "")  # (with storage_full: what it stopped for)
        if self._bonus_stop or self.storage_full:
            self._read_new_timers()
            if not self.queue_only:
                try:
                    self._visit_base()
                except Exception as exc:  # the bot is stopping anyway
                    log.warning("The last look at the Builder Base failed: %s", exc)
        if self.storage_full and self.config.clan_games.swap_at_end:
            try:
                self._extra(self._games_at_end)
            except Exception as exc:  # the bot is stopping anyway
                log.warning("The last look at the Clan Games failed: %s", exc)
        if self.playing() == "builder" and self.config.builder.return_home_after and self.left_until is None:
            try:
                builder.go_to_home_village(self.game)
            except Exception as exc:  # the bot is stopping anyway
                log.info("Couldn't sail home: %s", exc)
        if self.storage_full and self._doing != why:
            self.status(why)
        if self._bonus_stop:
            self.status(f"Stopped: {self._bonus_stop}")
        elif not self.storage_full and self.left_until is None:
            self.status(f"Stopped: all {limit} attacks played" if limit and self.attacks >= limit else "Stopped")
        log.info("Finished after %d attack(s)", self.attacks)
        if not self.storage_full and self.left_until is None:
            g = self.gained
            self.notifier.send("Bot stopped", f"Finished after {self.attacks:,} "
                               f"attack{'' if self.attacks == 1 else 's'}.", "on_stopped", "summary",
                               attacks=self.attacks, loot=g, fields=self.session_fields())

    def _play(self, limit: int) -> None:
        """:meth:`run`'s rounds, begun again each time you've played in the
        emulator yourself (bot.manual_pause)."""
        try:
            while True:
                try:
                    self._rounds(limit)
                    return
                except TakenOver:
                    self._wait_for_you()
        finally:
            self._watch_for_you(False)

    def _watch_for_you(self, on: bool) -> None:
        """Your clicks in the emulator looked for (``on``), or no more."""
        if on == self._watching:
            return
        self._watching = on
        if on:
            from farmbot import manual

            self._watcher = watcher = manual.watch(self.config.device, self.game.device)
            if watcher is not None:
                self.game.hands_off = lambda: (not self.pause_event.is_set()
                                               and watcher.left(self.config.bot.manual_wait * 60) > 0)
        elif self._watcher is not None:
            self.game.hands_off = None
            self._watcher.stop()
            self._watcher = None

    def _wait_for_you(self) -> None:
        """You're playing in the emulator: nothing is tapped until it's been
        left alone for bot.manual_wait minutes, or you press Pause and
        Resume. What the dropped round was in the middle of is forgotten."""
        game, minutes, watcher = self.game, self.config.bot.manual_wait, self._watcher
        log.info("You're playing in the emulator: farming again once it's left alone for %d min", minutes)
        game.during_wait, game.later_spells, game.bar_shift, game.screen = None, [], (), None
        self.status(f"You're playing in the emulator: farming again {minutes} min after your last click")
        while (self.config.bot.manual_pause and not self.pause_event.is_set()
               and (left := watcher.left(minutes * 60)) > 0):
            game.rest(min(1.0, left))
        if self.pause_event.is_set():
            self.checkpoint()
        else:
            self.status("Resuming")
        watcher.clear()
        log.info("Farming again after you played in the emulator")

    def _rounds(self, limit: int) -> None:
        """Rounds until the storages are full, COCFARM is to leave, or ``limit`` attacks."""
        while not limit or self.attacks < limit:
            self._watch_for_you(self.config.bot.manual_pause)
            self.checkpoint()
            self._leave_to_other_device()
            reason = self.pause_reason()
            if reason:
                self.status(f"Paused: {reason}")
                self.game.habits = self.config.human.active()
                self._fresh_at = None  # fresh when it plays again
                self._break_at = None  # (minutes of play counted afresh)
                self._was_paused = True
                if self._sleeps_through(reason):
                    log.info("Closing the emulator until it may play again (%s)", reason)
                    self._sleep_device()
                    self._closed_for = None  # (the game opened afresh with it)
                    continue
                self._go_offline(reason.split(" (")[0].split(" at ")[0], always=bool(self.hold()))
                self._wait_offline(IDLE_WAIT)
                continue
            if self._was_paused:  # back from the schedule's pause: as from a break
                self._was_paused = False
                self._collect_back = self.config.bot.collect_after_break
            attacked = False
            builder_extra = self.config.bot.mode == "auto" and self.playing() == "builder"
            try:
                attacked = self.cycle()
                self._deploy_alert()
                self._progress_update()
                self.errors = 0
                self._repeats.clear()
                if self._maintenance_since is not None:
                    log.info("The maintenance break is over: farming again")
                    self.notifier.send("Back after the maintenance break", "The game opened again, so the "
                                       "farm carries on.", "on_stopped", "good")
                    self._maintenance_since = None
                if builder_extra:
                    self._extra_fails["builder"] = 0
                if self.storage_full or self._bonus_stop or self.left_until is not None:
                    break
                if self._hand_off is not None and not (limit and self.attacks >= limit):
                    self._hand_off(0)  # a farm waiting for an emulator slot gets its turn
            except Stopped:
                raise
            except search.GameRefreshed as exc:  # the game reloaded itself for new content: search again
                if not self._too_often("refreshed", exc):
                    log.info("%s; searching again", exc)
                    continue
                self._round_failed(exc)
            except search.ConnectionLost as exc:  # Try Again tapped, the village back: search again
                self.errors += 1  # (offline for good, it still stops after MAX_CONSECUTIVE_ERRORS)
                if self.errors >= MAX_CONSECUTIVE_ERRORS:
                    raise RoundsFailed(f"{self.errors} rounds in a row failed: {exc}") from exc
                log.warning("%s; searching again (%d in a row)", exc, self.errors)
                continue
            except search.SearchBlocked as exc:  # a battle left midway: closing the game a while clears it
                if self._too_often("blocked", exc):
                    self._round_failed(exc)
                else:
                    try:
                        self._wait_out_blocked(exc)
                    except GameNotInFront as left:
                        self._take_up(left)
            except GameLeft as exc:
                self._take_up(exc)
                continue
            except screens.MaintenanceBreak as exc:  # over in an hour or so: waited out
                self._wait_out_maintenance(exc)
                continue
            except village.OtherDevice:  # you're playing it elsewhere: left to you a while
                self._wait_for_other_device()
                continue
            except (screens.NotLoggedIn, SameAccount, GameNotInstalled,
                    builder.DeploymentCountError) as exc:  # restarting won't help
                log.error("%s: stopping", exc)
                self._save_error_screen()
                raise
            except Exception as exc:  # keep farming through recoverable failures
                if self._other_device_shown():  # (failed on its window: a restart would take it back)
                    log.info("The round stopped on \"Another device is connecting\" (%s)", exc)
                    self._wait_for_other_device()
                    continue
                if builder_extra and not isinstance(exc, DeviceError):
                    # Mode "auto": the builder base is an extra, the home village goes on.
                    self._extra_failed("builder", exc)
                    self.errors = 0
                    self.notifier.alert("round_failed", "A builder base round failed: restarting the game",
                                        f"**{type(exc).__name__}**\n```{str(exc)[:900]}```\nThe home "
                                        "village carries on.", "on_critical_error", "error",
                                        attacks=self.attacks)
                    try:
                        self.recover()
                    except village.OtherDevice:
                        self._wait_for_other_device()
                    except (Stopped, GaveUp, GameNotInstalled):
                        raise
                    except Exception as again:  # noqa: BLE001 - the next round tries again
                        log.error("Recovery failed: %s", diag.failure(again))
                    self._rest_after_round(max(self.config.bot.loop_delay, IDLE_WAIT))
                    continue
                self._round_failed(exc)
            self.take_break()
            self.status("Waiting")
            # (After a first failure the game was just restarted: on with it. Only failing again waits.)
            played_on, self._moved_on = attacked or self._moved_on, False
            rest = (self.config.bot.loop_delay if played_on or self.errors == 1
                    else max(self.config.bot.loop_delay, IDLE_WAIT))
            self._rest_after_round(self._idle_wait(rest))
            self._round_over(attacked)

    def _too_often(self, what: str, exc: Exception | str) -> bool:
        """Counts a recovery that isn't a failed round. True once it has come
        round MOST_REPEATS times with no good round between: it's not
        helping, so from then on it counts as a failure (and is told)."""
        self._repeats[what] = self._repeats.get(what, 0) + 1
        if self._repeats[what] <= MOST_REPEATS:
            return False
        log.warning("%s: %d times in a row now, so it counts as a failed round", exc, self._repeats[what])
        return True

    def _round_failed(self, exc: Exception) -> None:
        """A round failed (not one to stop on): counted, its screen kept, and the game restarted.
        Raises :class:`RoundsFailed` after MAX_CONSECUTIVE_ERRORS in a row."""
        if self._update_game(self.config.device.package):
            # The game's update window, over the village since the round began (it opened after
            # the start's look): what the round's taps hit. Updated, the game is started again.
            log.warning("A round failed under the game's update window (%s): updated it instead of restarting",
                        diag.failure(exc))
            return
        self.errors += 1
        log.error("Cycle failed (%d in a row): %s [%s]", self.errors, diag.failure(exc),
                  self._diagnostics())
        diag.traceback_to_file(log, exc, "the round")
        self._save_error_screen()
        self._deploy_alert()  # a battle that failed after its army was refused
        if self.errors >= MAX_CONSECUTIVE_ERRORS:
            raise RoundsFailed(f"{self.errors} rounds in a row failed, though the game was restarted "
                               f"after each: {exc}") from exc
        self.notifier.alert("round_failed", "A round failed: restarting the game",
                            f"**{type(exc).__name__}**\n```{str(exc)[:900]}```\nFailure {self.errors} "
                            f"of {MAX_CONSECUTIVE_ERRORS} in a row before the bot stops.",
                            "on_critical_error", "error", attacks=self.attacks)
        self.status("Restarting the game")
        try:
            self.recover()
        except village.OtherDevice:  # the game restarted onto "Another device is connecting": left to you
            self._wait_for_other_device()
        except (Stopped, GaveUp, GameNotInstalled):  # GaveUp: the emulator was started 3 times, never answering
            raise
        except Exception as exc:  # the next round tries again
            log.error("Recovery failed: %s", diag.failure(exc))
