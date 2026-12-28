"""Which account is playing, and switching to the next one."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Callable, NoReturn

import numpy as np

from farmbot import accounts, identity, instances, screens, townhall, wakeup
from farmbot.tasks import builder, clan_games, export, player_tag, switch_account

log = logging.getLogger("farmbot.bot")  # (its lines keep the name they had in bot.py)

# Waits in seconds, for the steps below.
NAME_REREAD_WAIT = 1  # before reading the account's name again
NAME_LOOKS = 5  # looks at a name just switched to, at most, for two running that agree
UNSURE_LOOKS = 4  # looks at a village whose account can't be told, before the farm stops
UNSURE_WAIT = 5  # between them
TAG_TRIES = 2  # at reading the player tag, each time only it can tell
TAG_FAILS = 2  # running, before it's left for the run (the emulator doesn't share its clipboard)
SWITCH_LOAD_WAIT = 6  # after picking another account: the game loading it
SWITCH_TRIES = 4  # accounts tried in a row when switching (one may lead back to a full one)
# Every account full (resting, with bot.keep_on_when_full): the list is looked at again after this
# long (seconds), the full marks forgotten (upgrades may have spent the loot since).
SWITCH_AGAIN = 3600
# Why an account hands over to the next (``_switch_when_full``): the status shown, then how the log
# and the notification put it, after the account's name.
SWITCH_WHY = {
    "full": ("Account full", " is full", "'s storages are full"),
    "busy": ("Every builder busy", " has every builder busy", "'s builders are all busy"),
    "no dark run": ("No dark elixir run to make", " has no dark elixir run to make", " has no dark elixir run to make"),
}


class AccountsMixin:
    """The accounts (a part of :class:`farmbot.bot.Bot`)."""

    def check_account(self) -> bool:
        """With profiles on, after ``screens.settle``: if another account
        is in the game, switch to its profile. True if the settings changed.
        Whose village it is can't be told: looked at a few times more, then
        :class:`farmbot.bot.UnknownAccount` (never farmed with another
        account's settings)."""
        if self._on_account is None:
            return False
        for look in range(UNSURE_LOOKS):
            if look:
                self.status("Looking again at whose village this is")
                self.game.wait(UNSURE_WAIT)
                self.game.refresh()
            changed = self._look_at_account(again=look > 0)
            if changed is not None:
                return changed
        self._cant_tell()

    def _look_at_account(self, again: bool) -> bool | None:
        """One look for :meth:`check_account`: whether the settings changed,
        or None when it can't be told whose village shows (``again``: it
        couldn't a moment ago, so a name out of sight says nothing)."""
        unsure = self._account_unsure
        mask = accounts.name_mask(accounts.name_screen(self.game))
        if mask is None:
            if self._account is None and not self._said_no_name and self._told_by_tag_alone():
                return True
            if self._account is None and not self._said_no_name:
                self._said_no_name = True
                log.info("No account name to read at the top left of the village: playing with the settings in use "
                         "(an account's name of emoji is told by its Supercell ID, once switched to)")
            return None if unsure or again else False
        if self._account_mask is not None and accounts.likeness(mask, self._account_mask) >= accounts.SAME:
            self._account_unsure = False
            return False  # the same account as before
        self.game.wait(NAME_REREAD_WAIT)  # a name half drawn, or a window opening over it, reads differently a second later
        self.game.refresh()
        seen = accounts.name_mask(accounts.name_screen(self.game))
        if seen is None or accounts.likeness(mask, seen) < accounts.SAME:
            return None if unsure or again else False
        picture = accounts.name_picture(accounts.name_screen(self.game))
        if unsure and self._reads_tags():
            name = self._tell(mask, picture, create=False)
        elif self._account_by_card or unsure:  # (only another profile's name plainly: no new profile)
            name = self._on_account(mask, picture, create=False)
            if name is None and not unsure:
                # No other profile's: still the one the card picked; not read again until it changes.
                self._account_mask = mask
                return False
        else:
            name = self._tell(mask, picture)
        if name is None:
            return None
        self._account_mask = mask
        # (The account it already was, told only by its tag: its name shows another way each
        # time, so from now on only a name that plainly is another profile's changes it.)
        self._account_by_card = self._by_tag and name == self._account
        self._account_unsure = False
        return self._became(name)

    def _reads_tags(self) -> bool:
        """The account's player tag can be read here (in the game's Settings, or its village export)."""
        return (self._player_tags is not None and self._tag_fails < TAG_FAILS
                and (player_tag.can_read(self.game) or export.can_copy(self.game)))

    def _tell(self, mask: np.ndarray | None, picture: np.ndarray | None, create: bool = True, **card) -> str | None:
        """The profile for the account playing (``_on_account``), its player
        tag read first where the name and card alone would make a new profile
        or can't tell: a name with emoji reads differently each time, the tag
        never does. ``create``: whether a profile may still be made if the
        tag can't be read."""
        self._tag_export, self._by_tag = None, False
        by_name = card if create else {**card, "create": False}
        if not self._reads_tags():
            return self._on_account(mask, picture, **by_name)
        key = card["card"][2] if card else ""
        name = self._on_account(mask, picture, ask=True, **card)
        # (No name in the village to hold the card against: its tag, once a run.)
        if name is None or name != accounts.ASK and not (key and mask is None and key not in self._cards_told):
            return name
        tag, text = self._read_tag()
        if not tag and self._reads_tags() and self._player_tags.any():
            return None  # (it can be read on this PC: not told, so looked at again)
        if not tag:
            log.warning("The account's player tag couldn't be read, so it's told by its name alone")
            return self._on_account(mask, picture, **by_name)
        self._cards_told.add(key)
        name = self._on_account(mask, picture, tag=tag, **card)
        if name is not None:
            self._by_tag, self._tag_export = True, (name, text) if text else None
        return name

    def _read_tag(self) -> tuple[str, str]:
        """The player tag of the account playing, and the village export it's
        in ("": told without). "", "" if it couldn't be read. As the Settings
        show it, if it's a known account's letter for letter; else exactly,
        from the export, which a reading never overrules. The clipboard not
        shared: as shown, once two visits to Settings read just the same."""
        before = ""
        for last in [False] * (TAG_TRIES - 1) + [True]:
            self.status("Checking which account this is (Settings)")
            shown = player_tag.read(self.game)
            self.game.refresh()
            known = self._player_tags.get(shown) if shown else None
            if known is not None and identity.reads_as(self._player_tags.of(known), shown):
                self._tag_fails = 0
                return shown, ""
            text = export.copy_village(self.game)
            self.game.refresh()
            village = townhall.parse(text)
            exact = village.tag if village is not None else ""
            if exact and shown and not last and not identity.same_tag(exact, shown):
                log.info("Player tag: the export isn't the account read in Settings: both read again")
                continue
            if exact or shown and identity.reads_as(before, shown):
                self._tag_fails = 0
                return exact or shown, text if exact else ""
            before = shown
        self._tag_fails += 1
        return "", ""

    def _told_by_tag_alone(self) -> bool:
        """The run's first look, with no name to read in the village (emoji):
        the account told by its tag. One no profile is kept for gets its own,
        unless it may be a profile's whose tag isn't known yet."""
        if not self._reads_tags():
            return False
        self._said_no_name = True  # (once a run)
        tag, text = self._read_tag()
        name = self._on_account(None, None, create=not self._player_tags.missing(), tag=tag) if tag else None
        if name is None:
            self._said_no_name = False
            return False
        self._by_tag, self._tag_export = True, (name, text) if text else None
        self._account_by_card, self._account_unsure = True, False
        self._became(name)
        return True

    def _check_tag(self, tag: str) -> bool:
        """The village data just read is the account ``tag``'s: the profile in
        use is kept as its, or, being another account's, left for the right
        one. False if that couldn't be put right (the data isn't kept)."""
        tags, account = self._player_tags, self._account
        if tags is None or not tag or not account:
            return True
        try:
            kept = tags.kept(account)
            if tags.holder(tag) in (None, account) and (not kept or identity.same_tag(kept, tag)):
                tags.link(tag, account)
                return True
        except OSError as exc:
            log.debug("Couldn't keep %s's player tag: %s", account, exc)
            return True
        log.warning("Accounts: this is another account's village than profile %s's (its player tag says so)", account)
        self.game.refresh()
        mask = accounts.name_mask(accounts.name_screen(self.game))
        name = self._on_account(mask, accounts.name_picture(accounts.name_screen(self.game)), tag=tag)
        if name is None:
            self._account_unsure = True  # (told, or the farm stopped, at the next look)
            return False
        if self._card_key and self._linked(self._card_key) == account:
            try:  # (its card led to the wrong profile)
                self._supercell_ids.link(self._card_key, name)
            except OSError:
                log.debug("Switch account: couldn't keep %s's Supercell ID", name)
            self._switch_led[self._card_key] = name
        self._account_mask, self._account_by_card = mask, True
        self._became(name)
        return True

    def _cant_tell(self) -> NoReturn:
        from farmbot.bot import UnknownAccount

        raise UnknownAccount("can't tell which account's village this is, so it isn't farmed with another one's "
                             "settings (the log's \"Account name read as\" lines say what was read). Make a profile "
                             "with the account's exact name on the Farms page, then start again")

    def _name_at_rest(self, linked: bool) -> tuple[np.ndarray | None, np.ndarray | None]:
        """The name in the village just loaded, and its picture, once two
        looks running agree: a profile made from a name still fading in isn't
        found by it again. None, None if it shows none, or none that holds."""
        last = accounts.name_mask(accounts.name_screen(self.game))
        if last is None and linked:
            return None, None
        for _ in range(NAME_LOOKS):
            self.game.wait(NAME_REREAD_WAIT)
            self.game.refresh()
            mask = accounts.name_mask(accounts.name_screen(self.game))
            if mask is not None and last is not None and accounts.likeness(mask, last) >= accounts.SAME:
                return mask, accounts.name_picture(accounts.name_screen(self.game))
            if mask is None and last is None:
                break
            last = mask
        return None, None

    def _identify(self, card: switch_account.Card) -> str | None:
        """Just switched with ``card``: which profile is playing now. The
        profile its Supercell ID loaded before, unless the village's name
        plainly is another profile's; for a card not known yet, the name's
        profile, or one made and named after the card (its name in the
        village unreadable: emoji). The card is linked to it. None if it's
        the same account as before, or can't be told (``_account_unsure``):
        nothing changed."""
        if self._on_account is None:
            return None
        self._account_unsure = False
        self._card_key = card.key
        linked = self._linked(card.key) if card.key else None
        mask, picture = self._name_at_rest(bool(linked))
        same = (mask is not None and self._account_mask is not None and
                accounts.likeness(mask, self._account_mask) >= accounts.SAME)
        # (Two accounts can have one name: their Supercell IDs tell them apart.)
        if same and not self._apart(self._account, card):
            return None  # the same account as before (the card led back to it)
        name = self._tell(mask, picture, card=(linked, card.name, card.key, card.beside))
        if name is None:
            self._account_unsure = True
            return None
        if name == self._account and (same or self._by_tag):
            return None  # (the game didn't switch: nothing learnt about the card)
        self._account_mask = mask
        self._account_by_card = True
        if card.key and self._supercell_ids is not None:
            try:  # (known next run too)
                self._supercell_ids.link(card.key, name)
            except OSError:
                log.debug("Switch account: couldn't keep %s's Supercell ID", name)
        self._became(name)
        return name

    def _apart(self, name: str | None, card: switch_account.Card) -> bool:
        """Profile ``name`` is known to be loaded by another Supercell ID than ``card``'s."""
        try:
            return bool(name and card.key and self._supercell_ids is not None
                        and self._supercell_ids.apart(name, card.key, card.beside))
        except OSError:
            return False

    def _led(self, card: switch_account.Card) -> str | None:
        """The profile ``card`` is known to load, this run or before."""
        return (self._switch_led.get(card.key) or self._linked(card.key)) if card.key else None

    def _passed_over(self, card: switch_account.Card, out: set[str]) -> bool:
        """``card`` isn't one to switch to: it led nowhere this run, or its
        account is one of ``out`` or another farm's. Told by the profile it
        loads, and by its names (not when that name's profile is known to be
        another Supercell ID's: two accounts can have one name)."""
        if card.key and card.key in self._switch_dead:
            return True
        led = self._led(card)
        if led is not None and (led in out or instances.account_taken(led)):
            return True
        return (any(card.names(name) and not self._apart(name, card) for name in out)
                or any(instances.account_taken(line) and not self._apart(line, card) for line in card.lines))

    def _became(self, name: str) -> bool:
        """Profile ``name`` is the account playing: unless it already was,
        what the bot learnt about the last account is dropped. True if the
        settings changed."""
        self._claim(name)
        if name == self._account:
            return False
        first, self._account = self._account is None, name
        log.info("Account: profile %s", name)
        self.notifier.who = name
        self.status(f"Playing with profile {name}")
        if not first:  # what the bot learnt about the last account
            self.resources = None
            self.storage_full = self.resting_full = False
            self.auto_village = None
            self.full_villages = set()
            self._bonus_villages.clear()
            self._builders_left = None
            self._bonus_progress.clear()
            self._no_boat = False
            self._idle_rounds, self._town_hall_rested, self._town_hall_asked = 0, False, None
            self._storage_max_reads = {}
            self._storages_checked = {}
            self._bb_collected_at = self._since_home_collect = None
            self._collect_at = self._donate_at = self._chat_up_at = None
            self._in_clan = self._next_request = self._treasury_after = self._capital_after = self._ranked_after = self._war_after = None
            self._games_after, self._games_memory, self._games_choose = None, clan_games.Memory(), False
            self._games_going, self._games_quiet, self._games_kept = None, 0, False
            self._games_save = None  # (the other account's file)
            self._walls_known, self._builder_walls_known = {}, {}
            self._upgrade_quiet = 0
            self.village, self._said_locked, self._said_dark_full = None, set(), False
            self._bb_report, self._bb_started, self._bb_sent_home, self._wake_visit = None, False, False, None
            self._recipe_done, self._recipe_tries = None, 0  # (that account's recipes)
            self._army_done, self._army_tries, self._own_army_tries = None, 0, 0  # (and army)
            self._lab_looks, self._lab_spent = 0, None
            self.game.free_rest_until = 0.0  # (the other village's room, and what it couldn't upgrade)
            self.game.unupgradable = {}
            self.game.none_picked = {}
            self.game.empty_filters = {}  # (the lists that had nothing, and the Blacksmith's rests)
            self.game.equipment_next, self.game.equipment_passed = 0.0, {}
        return True

    def _check_account_first(self) -> bool:
        """Before the round: whose account the game opened, so another farm's
        is found straight away. True if the settings changed."""
        if self._on_account is None or self._account is not None:
            return False
        where = screens.settle(self.game)
        return where in (screens.Screen.HOME, screens.Screen.BUILDER) and self.check_account()

    def _switching(self) -> bool:
        """Switch accounts when full is on (the Farms page: every farm's), and
        the window tells accounts apart (profiles)."""
        return self._on_account is not None and instances.switching()

    def _wants_list(self) -> bool:
        """The emulator's accounts are of use: to switch between, or for the browser page's Start on each."""
        return self._switching() or (self._on_account is not None and self._list_accounts())

    def _forget_switch_list(self) -> None:
        """Read again (Farms page): what this run knew of the emulator's
        accounts is dropped (an account may have been added to its game),
        so the list is read at the next Home and switching tries anew."""
        self.reread_switch_list.clear()
        log.info("Switch accounts: reading this emulator's accounts again")
        self._switch_list_read = False
        self._switch_list_tries = 0
        self._switch_accounts = None
        self._switch_none_at = None
        self._switch_dead.clear()

    def _read_switch_list(self) -> None:
        """Once a run, switching on: which accounts this emulator's game holds
        (its Switch ID list), for the Farms page and to know if it can switch."""
        self._switch_list_read = True
        cards = switch_account.read_list(self.game)
        # Not read (tried again next round, once; nothing kept): the list didn't
        # open, or a card's names were missed. The account playing is always
        # in it, and an account's card has three lines (names, Town Hall).
        if not cards or any(not c.whole for c in cards):
            log.info("Switch accounts: the list of accounts wasn't read%s",
                     f" ({len(cards)} card(s), not all read)" if cards else "")
            self._switch_list_read = self._switch_list_tries >= 1
            self._switch_list_tries += 1
            return
        names = [self._card_name(c) for c in cards]
        log.info("Switch accounts: this emulator holds %d account(s)%s", len(cards),
                 f" ({', '.join(names)})" if names else "")
        if self._on_switch_list is not None:
            self._on_switch_list(names, True, set(self._full_accounts))
        self._switch_accounts = len(cards)  # (the window keeps the names: in the farm's settings)

    def _card_name(self, card: switch_account.Card) -> str:
        """What to call a card's account: the profile its Supercell ID loaded
        before (its name in the village may be emoji, read as noise), else its name."""
        return (self._linked(card.key) if card.key else None) or card.name

    def _linked(self, key: str) -> str | None:
        """The profile the Supercell ID ``key`` loaded on an earlier switch."""
        try:
            return self._supercell_ids.get(key) if self._supercell_ids is not None else None
        except OSError:
            return None

    def _busy_now(self) -> set[str]:
        """The accounts left with every builder busy that still are."""
        now = self._now().timestamp()
        return {name for name, at in self._busy_until.items() if at > now}

    def _switch_while_busy(self, at: float) -> bool:
        """Close/pause between upgrades with switching on: every builder of
        this account is busy until ``at``, so another account on this
        emulator (not full, not busy, nor another farm's) is farmed
        meanwhile. True if it now plays another account."""
        if not self._switching():
            return False
        if self._account:
            self._busy_until[self._account] = at
        return self._switch_when_full("busy")

    def _first_free(self, at: float) -> float:
        """When the first account on this emulator is free again: this one's
        ``at``, or sooner another busy one's (switching on)."""
        if not self._switching():
            return at
        now = self._now().timestamp()
        others = [t for name, t in self._busy_until.items() if name != self._account and t > now]
        return min([at, *others])

    def _switch_when_full(self, reason: str = "full") -> bool:
        """Switch accounts when full: this account is full (or ``reason``, of
        SWITCH_WHY: "busy", its builders all are; "no dark run", it has no
        dark elixir run to make, and plays on if there's no other account to
        farm), so the game is signed in to the next account of its Switch ID
        list that is neither (nor played by another farm), and its profile
        put in place. True if it now plays another account (this round ends;
        the next farms it)."""
        busy = reason == "busy"
        shown, logged, told = SWITCH_WHY[reason]
        if not self._switching():
            return False
        if self._switch_accounts is not None and self._switch_accounts < 2:
            return False  # (one account on this emulator: nothing to switch to)
        if self._switch_none_at is not None:
            if self.game.clock() - self._switch_none_at >= SWITCH_AGAIN:
                self._switch_none_at = None
                self._full_accounts.clear()
                self._switch_dead.clear()
            elif not busy:  # (busy: a wait follows anyway, and a busy account may be free again)
                return False  # (every account was full a moment ago: not every round)
        if self._account and not busy:
            self._full_accounts.add(self._account)
        out = self._full_accounts | self._busy_now() | ({self._account} if self._account else set())

        def avoid(card: switch_account.Card) -> bool:
            return self._passed_over(card, out)

        first = was = self._account
        for _ in range(SWITCH_TRIES):
            self.status(f"{shown}: switching accounts")
            cards: list[switch_account.Card] = []
            card = switch_account.switch(self.game, avoid, cards)
            if cards and self._on_switch_list is not None:  # (a card with a line missed: its name unsure)
                read = [c for c in cards if c.whole]
                whole = card is None and len(read) == len(cards)  # (the list read to its end, every card)
                self._on_switch_list([self._card_name(c) for c in read], whole, set(self._full_accounts))
            if card is None:
                break
            self._load_card(card)
            if self._account != was and self._account not in out:
                log.info("Account %s%s: now farming %s", first, logged, self._account)
                self.notifier.send("Switching accounts", f"{first}{told}. Now farming {self._account}.",
                                   "on_storage_full", "info", attacks=self.attacks, loot=self.gained)
                return True
            if self._account_unsure:  # (not known full, only not told: on to the next, and never farmed as this one)
                if card.key:
                    self._switch_dead.add(card.key)
                continue
            # The same account again, or a full one: that card isn't tapped again. A busy one's
            # card is passed over by where it led (``_switch_led``), only till it's free.
            if (self._account == was or self._account in self._full_accounts) and card.key:
                self._switch_dead.add(card.key)
            was = self._account
        if self._account_unsure:
            self._go_back()
        log.info("Switch accounts: no other account to farm (every one is full, busy or another farm's)")
        free = self._first_free(float("inf"))
        if reason == "full" and free != float("inf"):
            # Full, with another account's builders busy only a while: waited out, then switched to.
            log.info("Switch accounts: %s is full; the next account is free at %s", first,
                     f"{datetime.fromtimestamp(free) + wakeup.AFTER:%a %H:%M}")
            return self._leave_until(free)
        self._switch_none_at = self.game.clock()
        return False

    def attacks_this_turn(self) -> int:
        """Attacks on the account playing since it was switched to (or the run began)."""
        if self._account != self._turn_account:
            self._start_turn()
        return self.attacks - self._turn_from

    def _start_turn(self) -> None:
        """The account playing has its attacks counted from here."""
        self._turn_account, self._turn_from, self._turn_bb_from = self._account, self.attacks, self._bb_attacks

    def _turn_over(self) -> bool:
        """Switch every N attacks (Farms page): the account playing has had its
        N, or its own number of Builder Base attacks if that's set."""
        every, builder_every = instances.switch_every(), instances.switch_every_builder()
        if not (every or builder_every) or not self._switching() or not self._account:
            return False
        if self._switch_accounts is not None and self._switch_accounts < 2:
            return False
        done, built = self.attacks_this_turn(), self._bb_attacks - self._turn_bb_from
        if builder_every:
            return built >= builder_every or bool(every) and done - built >= every
        return done >= every

    def _switch_after_attacks(self) -> bool:
        """Switch every N attacks (Farms page): the account has had its N, so
        the game is signed in to the next one in turn (each gets its turn
        before any gets a second; not a full one, a busy one or another
        farm's). True if it now plays another account."""
        if not self._turn_over():
            return False
        done, was = self.attacks_this_turn(), self._account
        self._turns_had.add(was)
        if self._switch_accounts is not None and len(self._turns_had) >= self._switch_accounts:
            self._turns_had = {was}  # every account had its turn: a new round of turns (the list not opened twice)
        skip = self._full_accounts | self._busy_now()

        def avoid_for(had: set[str]) -> Callable[[switch_account.Card], bool]:
            return lambda card: self._passed_over(card, skip | had | {was})

        log.info("Switch accounts: %d attacks on %s: on to the next account", done, was)
        self.status(f"{done} attacks on {was}: switching accounts")
        for _ in range(SWITCH_TRIES):
            card = switch_account.switch(self.game, avoid_for(self._turns_had))
            if card is None and len(self._turns_had) > 1:  # every account had its turn: a new round of turns
                self._turns_had = {was}
                card = switch_account.switch(self.game, avoid_for(self._turns_had))
            if card is None:
                break
            self._load_card(card)  # (by the card tapped: a name with emoji can't be read)
            if not self._account_unsure:
                break
            if card.key:  # (not told which account it is: on to the next)
                self._switch_dead.add(card.key)
        if self._account_unsure:
            self._go_back()
            card = None
        if card is None:
            log.info("Switch accounts: no other account to farm now: farming on with %s", was)
            self._start_turn()  # (asked again after another N)
            return False
        if self._account == was:
            if card.key:
                self._switch_dead.add(card.key)
            self._start_turn()
            return False
        self._start_turn()
        self.notifier.send("Switching accounts", f"{done} attacks on {was}. Now farming {self._account}.",
                           "on_storage_full", "info", attacks=self.attacks, loot=self.gained)
        return True

    def _load_card(self, card: switch_account.Card) -> str | None:
        """``card`` was tapped: the game loads its account. Which profile it is (:meth:`_identify`)."""
        self.game.wait(SWITCH_LOAD_WAIT)
        self._home_fresh = True  # (the game loaded again)
        screens.settle(self.game)
        self.game.refresh()  # (the village as it is now: its name)
        who = self._identify(card)
        if who is not None and card.key:
            self._switch_led[card.key] = who
        return who

    def _sign_in(self, want: str) -> bool:
        """The card of account ``want`` tapped, and its account loaded. False if the list has none."""

        def avoid(card: switch_account.Card) -> bool:
            return not (self._led(card) == want or card.names(want) and not self._apart(want, card))

        card = switch_account.switch(self.game, avoid)
        if card is None:
            log.info("Switch accounts: %s's card wasn't found in the list", want)
            return False
        self._load_card(card)
        return True

    def _go_back(self) -> None:
        """Switched to an account that can't be told: the game is signed in
        to the one whose settings are in use again. That failing, the farm stops."""
        if self._account:
            log.info("Switch accounts: couldn't tell which account that is: going back to %s", self._account)
            self.status(f"Going back to {self._account}")
            self._sign_in(self._account)
        if self._account_unsure or not self._account:
            self._cant_tell()

    def _switch_to(self, want: str, status: str) -> bool:
        """Sign the game in to account ``want`` (the village showing). True if it now plays another account."""
        self.status(status)
        was = self._account
        if not self._sign_in(want):
            log.info("Switch accounts: farming on with %s", was)
            return False
        if self._account_unsure:
            self._go_back()
        return self._account != was

    def _play_asked(self) -> bool:
        """An account was asked for by hand (``play_next``): the game is signed
        in to it, whatever the switching settings say. True if it now plays another account."""
        if not self.play_next:
            return False
        want, was, switched = self.play_next[0], self._account, False
        if want != was and self._on_account is not None and not instances.account_taken(want):
            where = screens.settle(self.game)
            if where is screens.Screen.BUILDER:
                self.status("Sailing to the home village")
                if builder.go_to_home_village(self.game):
                    where = screens.Screen.HOME
            if where is not screens.Screen.HOME:
                return False  # (tried again next round)
            if self.play_next[:1] == [want]:  # (once: a switch that fails isn't tried for ever)
                self.play_next.clear()
            log.info("Switch accounts: %s was asked for", want)
            switched = self._switch_to(want, f"Switching to {want}, as you asked")
            if switched:  # (only its own card is tapped: it's that account, whatever its profile is called)
                self._full_accounts.discard(want)
                self._busy_until.pop(want, None)
        elif self.play_next[:1] == [want]:
            self.play_next.clear()
        if self._on_play_next is not None:
            self._on_play_next(want, switched or self._account == want)
        return self._account != was

    def _switch_back_when_free(self) -> bool:
        """Switching on: an account left with every builder busy is free again
        (its upgrade done), so the game is signed in to it (the account
        playing farms again when that one's are busy or it's full). True if
        it now plays another account."""
        if not self._busy_until or not self._switching():
            return False
        now = self._now().timestamp()
        due = sorted((t, name) for name, t in self._busy_until.items() if t <= now)
        for _, name in due:
            del self._busy_until[name]
        fights = {name for t, name in due if self._wake_reason(t)}  # (back for the clan war, its builders still busy)
        due = [name for _, name in due if name != self._account and name not in self._full_accounts
               and not instances.account_taken(name)]
        if not due:
            return False
        want = due[0]
        why, shown = ((f"{want}'s clan war is due",) * 2 if want in fights
                      else (f"{want}'s upgrade is done", f"{want}'s builder is free"))
        log.info("Switch accounts: %s: going back to it", why)
        if not self._switch_to(want, f"{shown}: switching accounts"):
            return False
        self.notifier.send("Switching accounts", f"{why}. Now farming {self._account}.",
                           "on_storage_full", "info", attacks=self.attacks, loot=self.gained)
        return True
