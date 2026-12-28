"""Clan Games: whether a challenge is being fought for, the board, and the
note after each battle."""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from farmbot import gameslearn, army, armydata, gamedata, screens, townhall
from farmbot.game import GameLeft, T
from farmbot.tasks import army_build, builder, clan_games, village
from farmbot.tasks.village import _keep_screen

log = logging.getLogger("farmbot.bot")  # (its lines keep the name they had in bot.py)

GAMES_QUIET = 5  # battles fought on for a challenge with no note after them: the board is looked at
SINGLE_SPARE = 1.15  # a single-battle loot challenge's base holds this much more than it asks (not all of it is taken)
GAMES_IDLE = 12  # ...its own ones: no more are fought for it (trading it in, tried before that, is off or failed)
OWN_ARMY_TRIES = 3  # times the player's own army is put back, if it fails, until another challenge ends
NOTE_SCREENS = Path("screens/notes")  # the last few challenge notes that didn't read, for a look later


class ClanGamesMixin:
    """Clan Games (a part of :class:`farmbot.bot.Bot`)."""

    _own_army_tries = 0
    _games_next: datetime | None = None  # one was traded in: until when the next is waited for

    def _games_on(self) -> bool:
        """The Clan Games are running."""
        return clan_games.phase(self._now().astimezone(timezone.utc))[0] == "games"

    def _games_fighting(self) -> bool:
        """A Clan Games challenge going that home battles are fought to their end for."""
        cfg = self.config.clan_games
        if not (cfg.enabled and cfg.fight_on and self._games_going) or self._games_going[1] not in clan_games.FIGHT_FOR:
            return False
        return self._games_on()

    def _games_building(self) -> bool:
        """A Clan Games Builder Base challenge going: builder base battles
        are fought for it (whatever the mode), until the board is due a look."""
        if not self._games_here("builder") or self._no_boat or "builder_base" in self.locked():
            return False
        if not self.config.clan_games.extra_battles and not self._still_farmed("builder"):
            return False
        return not (self._games_after is None or self._now() >= self._games_after or self._games_quiet >= GAMES_QUIET
                    or self._games_stuck())  # (the look is made at home)

    def _games_here(self, village: str) -> bool:
        """A Clan Games challenge going that this village's battles go on with."""
        if not (self.config.clan_games.enabled and self._games_going and self._games_going[1]):
            return False
        if (self._games_going[1] == "builder") != (village == "builder") or self._games_memory.idle >= GAMES_IDLE:
            return False
        return self._games_on() and not (village == "home" and self.config.search.maintain_only)

    def _for_games(self, village: str) -> bool:
        """Extra battles are fought in this village for the challenge going, its storages full or not
        (in the home village on a phone only: its controls have the switch)."""
        return (self.config.clan_games.extra_battles and self._games_here(village)
                and (village == "builder" or self.config.device.mode == "phone"))

    def _games_waiting(self) -> bool:
        """One was just traded in, with extra battles for them (on a phone, likewise): full storages
        don't end the run before the next can start."""
        return (self.config.clan_games.extra_battles and self.config.device.mode == "phone"
                and self._games_next is not None and self._now() < self._games_next)

    def _still_farmed(self, where: str) -> bool:
        """Whether battles are fought in this village whatever the Clan Games."""
        done = self._bonus_villages if self._bonus_only else self.full_villages
        return (self.config.bot.mode in (where, "auto") and where not in done
                and not self.storage_full)

    def _games_look_due(self) -> bool:
        """The board is due a look (made from the home village) while the builder base is farmed:
        its battles would go by with no challenge otherwise."""
        if not self.config.clan_games.enabled or "clan" in self.locked():
            return False
        if not self._games_on():
            return False
        return self._games_after is None or self._now() >= self._games_after or self._games_stuck()

    def _games_home(self) -> bool:
        """Home, from either village."""
        where = screens.settle(self.game)
        if where is screens.Screen.BUILDER:
            self.status("Sailing to the home village")
            if not builder.go_to_home_village(self.game):
                return False
        village.clear_popups(self.game)
        return True

    def _games_look(self) -> None:
        """The board, on the way through the home village."""
        if self._games_home():
            self._clan_games()

    def _games_at_end(self) -> None:
        """The bot is stopping by itself: a challenge it can't do is trashed for the next run."""
        cfg = self.config.clan_games
        if not cfg.enabled or not self._games_on():
            return
        if self._games_home():
            self._clan_games()  # (a challenge just done: its points; none is started, both villages being done)
            clan_games.swap_out(self.game, cfg, self._games_memory)

    def _challenge_over(self) -> None:
        """The challenge that was going is over: the player's own army is due back."""
        path = self._village_path(self._account)
        self._games_memory.army_due = False
        if path is not None and self.config.attack.army:
            self._own_army_tries = 0
            armydata.save(armydata.army_file(path), restored=[], today=self._now().date())

    def _own_army(self) -> None:
        """The player's own army (attack.army) put back on My Army, once
        after each challenge (and the first time it's set): one changed for
        a challenge doesn't stay on after it. Not while a challenge for a
        unit is going. An army changed by hand in between is left alone.
        (On a phone: elsewhere armies are off for now, ``army.ENABLED``.)"""
        if not (army.ENABLED or self.config.device.mode == "phone"):
            return
        wanted, path = self.config.attack.army, self._village_path(self._account)
        if not wanted or path is None:
            return
        if self._games_memory.army_due:
            self._challenge_over()
        going = self._games_memory.going
        if (going and going[1] == "unit") or self._own_army_tries >= OWN_ARMY_TRIES:
            return
        kept, own = armydata.army_file(path), [[e["id"], e["count"]] for e in wanted]
        if armydata.load(kept).get("restored") == own:
            return
        self._own_army_tries += 1
        self.status("Putting your own army back")
        self._games_memory.army.clear()  # (what the army had: looked at again for the next challenge)
        self._games_memory.army_read = None
        try:
            built, _ = army_build.build_army(self.game, list(wanted), force=True)
        except GameLeft:  # (somebody used the phone meanwhile: no failure of the army's)
            self._own_army_tries -= 1
            raise
        if built:
            log.info("Army: your own army is on: %s", army.describe(wanted))
            self._own_army_tries = 0
            armydata.save(kept, restored=own, today=self._now().date())
        elif self._own_army_tries < OWN_ARMY_TRIES:
            log.warning("Army: your own army couldn't be put back: tried again at the next visit home")
        else:
            log.warning("Army: your own army couldn't be put back %d times: not tried again until the next challenge "
                        "ends", OWN_ARMY_TRIES)
            self.notifier.send("Army", "Your own army couldn't be put back after a Clan Games challenge: check it "
                               "in the game.", "", "error")

    def _games_at_home(self) -> bool:
        """A Clan Games challenge going that home battles do (loot, stars,
        destroying): they're made for it though the storages are full, as the
        Builder Base's are, until the board is due a look."""
        if not self.config.clan_games.extra_battles or not (self._games_fighting() or self._games_loot()):
            return False
        if (self._games_after is None or self._now() >= self._games_after or self._games_quiet >= GAMES_QUIET
                or self._games_stuck()):
            return False
        return clan_games.phase(self._now().astimezone(timezone.utc))[0] == "games"

    def _loot_per_battle(self) -> dict[str, float]:
        """The loot this session's home battles brought each, on average
        (a few in at least): how fast a loot challenge goes."""
        home = self.attacks - self._builder_attacks
        if home < 3:
            return {}
        g = self.gained
        return {k: v / home for k, v in (("gold", g.gold), ("elixir", g.elixir), ("dark", g.dark)) if v > 0}

    def _games_stuck(self) -> bool:
        """The challenge going made no progress in its last few battles ("Trash a stuck
        challenge after"), or gets no more of them: the board is looked at, to trade it in."""
        cfg = self.config.clan_games
        stuck = clan_games.stuck_after(cfg, self._games_memory)
        return bool(cfg.enabled and cfg.trade_in and self._games_going
                    and (self._games_left() or stuck and self._games_memory.idle >= stuck))

    def _games_left(self) -> bool:
        """The challenge going is for a village that's done, with no extra battles for the games:
        the other's battles since the last look did nothing for it. (With both done it's kept: the
        next run may go on with it.)"""
        if self.config.clan_games.extra_battles or not (self._games_going and self._games_going[1]):
            return False
        its, other = ("builder", "home") if self._games_going[1] == "builder" else ("home", "builder")
        return self._games_quiet >= GAMES_QUIET and self._still_farmed(other) and not self._still_farmed(its)

    def _fight_for_games(self) -> bool:
        """This home battle is fought to its end for the Clan Games challenge going."""
        if not self._games_fighting():
            return False
        log.info("Clan Games: this battle is fought to its end for %r (%s)", self._games_going[0] or "the challenge",
                 self._games_going[1])
        return True

    def _clan_games(self) -> None:
        """Clan Games (beta): a challenge the farm can do while the games
        run (looked at again once it may be over, or sooner when the caravan
        says "Choose"), then the rewards once they're over."""
        cfg = self.config.clan_games
        if not cfg.enabled or self._not_yet("clan", "the Clan Games"):
            return
        now = self._now()
        stage, ends = clan_games.phase(now.astimezone(timezone.utc))
        kept = clan_games.memory_path(self._village_path(self._account))
        if stage != "games":
            self._games_going = None
            self._games_memory.new_going(None)
            if clan_games.left_going(kept):  # (the games ended with a challenge going)
                self._games_memory.army_due = True
        elif not self._games_kept:  # (a restart: the challenges told before aren't opened again)
            self._games_kept = True
            explore = self._games_memory.explore
            self._games_memory = clan_games.Memory.load(
                kept, ends.astimezone(now.tzinfo) if now.tzinfo else ends.astimezone().replace(tzinfo=None))
            self._games_memory.explore = explore
        self._own_army()
        if stage is None or (stage == "rewards" and not cfg.rewards):
            return
        ends = ends.astimezone(now.tzinfo) if now.tzinfo else ends.astimezone().replace(tzinfo=None)
        # After a battle the village notes how far the challenge is ("Completed!": the board is looked at
        # then, for its points). Fighting on with no note for a few battles, it's looked at anyway.
        if self._games_after and now < self._games_after and not (
                (self._games_fighting() or (self._games_going and self._games_going[1] == "builder"))
                and self._games_quiet >= GAMES_QUIET) and not self._games_stuck():
            # A challenge done (or run out) shows "Choose" over the caravan: the next one is taken now.
            # (Not after a trade-in or a board with nothing to do: "Choose" shows then too.)
            if stage != "games" or not self._games_choose or not (
                    self.game.has(T.CG_CHOOSE) and self.game.find(T.CG_CHOOSE)):
                return
        self.status("Clan Games")
        if stage == "games":
            # (Builder Base challenges: sailed over for, in any mode)
            memory = self._games_memory
            self._games_player(memory)
            if mobile := getattr(self.game, "mobile", None):
                mobile.clan_games(memory, clan_games.known_name)
            elif memory.learned is None:
                memory.learned = gameslearn.Learned(gameslearn.path_for(getattr(self.config, "home", None)),
                                                    known=clan_games.known_name)
            builder_too, home_too = "builder_base" not in self.locked() and not self._no_boat, True
            if not cfg.extra_battles:  # (only for the villages still farmed)
                builder_too = builder_too and self._still_farmed("builder")
                # (Full already, no battle follows this visit: it's known only after it, otherwise. The challenge
                # going may be done by now: it doesn't keep the village farmed for another one.)
                home_too = self._still_farmed("home") and not self._farmed("home", self.config.bot.stop_when_full,
                                                                           games=False)
            self._games_save = lambda: self._games_memory.save(kept, ends)  # (after each battle too)
            export = townhall.load(self._village_path(self._account))
            self._games_memory.hero_levels = {} if export is None else {
                slug: export.levels[i] for i, name in gamedata.HEROES.items()
                if (slug := name.lower().replace(" ", "_")) in clan_games.HOME_HEROES and i in export.levels}
            try:
                visit = clan_games.play(self.game, cfg, builder_too, self._games_memory, (),
                                        self._loot_per_battle(), home=home_too, ended=self._own_army,
                                        left=self._games_left())
            finally:  # (kept even when stopped during the look)
                if self._games_memory.army_due:
                    self._challenge_over()
                self._games_memory.save(kept, ends)
            self._own_army()  # (one trashed, or the last one)
            self._games_after = min(self._now() + timedelta(seconds=visit.wait), ends)  # (the look took a while)
            self._games_choose = visit.going or bool(visit.started)
            # (Some minutes more: that look comes first, whatever else the round does.)
            self._games_next = self._games_after + timedelta(minutes=5) if visit.traded else None
            if visit.capped and not self._games_goal_said:
                self._games_goal_said = True
                self.notifier.send("Clan Games", "Your Clan Games score reached its goal: no more challenges are "
                                   "taken.", "", "good")
            self._games_quiet = 0
            self._games_going = (visit.name, visit.kind) if visit.going or visit.started else None
            return
        mobile = getattr(self.game, "mobile", None)
        if mobile:
            before = mobile.before_collection()
        done = clan_games.collect_rewards(self.game)
        if mobile and done:
            mobile.transfer("Clan Games", before, self._settled_resources())
        self._games_after = ends if done is not None else now + timedelta(hours=3)
        if done:
            self.notifier.send("Clan Games", "Picked the Clan Games rewards: check them in the game.", "", "good")

    def _games_player(self, memory) -> None:
        """Who plays the challenges, for what's learned of them: the Town
        Hall (as last kept, with no village data read) and the army."""
        village = self.village or townhall.load(self._village_path(self._account))
        memory.town_hall = village.town_hall if village is not None else None
        attack = self.config.attack
        units = ", ".join("x".join(str(v) for v in entry.values()) for entry in attack.army)  # (the game's ids)
        memory.army_name = attack.army_name or attack.recipe or units or "as set in the game"

    def _games_loot(self) -> bool:
        """The challenge going is for loot: what a battle wins counts even with the storages full."""
        return bool(self.config.clan_games.enabled and self._games_going and self._games_going[1] == "loot")

    def _games_wants(self, wants):
        """The search minimums (``wants``) for the challenge going: one that a
        single battle must do needs a base that holds that much."""
        attempt = self._games_memory.attempt
        if not (self._games_loot() and attempt and attempt.get("need")
                and clan_games.single(attempt["name"], attempt.get("text", ""))):
            return wants
        kinds = clan_games.loot_for(attempt["name"], attempt.get("text", ""))
        if len(kinds) != 1:
            return wants
        least = f"min_{kinds[0]}"
        most = max(getattr(wants, least), round(attempt["need"] * SINGLE_SPARE))
        log.info("Clan Games: looking for a base with %s %s or more, for %r", f"{most:,}", kinds[0], attempt["name"])
        others = {} if not wants.match_any else {f"min_{k}": 0 for k in ("gold", "elixir", "dark") if k not in kinds}
        return replace(wants, match_any=False, **{**others, least: most})

    def _games_note(self, village: str = "home") -> None:
        """After a battle (in ``village``), the challenge going's note
        (caught right after Return Home: it shows a few seconds): how far
        it is, or "Completed!" (the board is looked at next round then: its
        points only go in then). Its battles with no progress are counted
        (a stuck challenge is traded in)."""
        if not (self.config.clan_games.enabled and self._games_going):
            return
        name = self._games_going[0] or "the challenge"
        part, self.game.games_note = getattr(self.game, "games_note", None), None
        note = None if part is None else clan_games.note_says(part, self.game.vision)
        if note == "":
            _keep_screen(NOTE_SCREENS, part)
        memory = self._games_memory
        try:
            self._note_battle(note, memory, name, village)
        finally:  # (a restart keeps the count)
            if getattr(self, "_games_save", None):
                self._games_save()

    def _note_battle(self, note, memory, name: str, village: str) -> None:
        # (Its battles only: a home battle doesn't go on with a Builder Base challenge, nor the other way.)
        its = (self._games_going[1] == "builder") == (village == "builder")
        if its:
            memory.battle()
        out = getattr(self.game, "heroes_out", None)
        if village == "home" and out:
            memory.saw_heroes(out)
        if note is None:
            self._games_quiet += 1
            if its:
                memory.idle += 1
                if self._games_stuck():
                    log.info("Clan Games: %r made no progress in %d of its battles: the board is looked at",
                             name, memory.idle)
            return
        self._games_quiet = 0
        if isinstance(note, tuple) and memory.progress is not None and note[0] <= memory.progress:
            memory.idle += its  # (a note, but no further)
        else:
            memory.idle, memory.unread = 0, False
        if isinstance(note, tuple):
            memory.progress = note[0]
        if note == "done":
            memory.completed = True
            log.info("Clan Games: %r is completed: the board is opened for its points", name)
            self._games_after = None
        elif note:
            log.info("Clan Games: %r: %d/%d done", name, *note)
        else:
            # (it may have said "Completed!": the points wait on the board, and battles for it are wasted)
            log.info("Clan Games: %r has a note that didn't read: the board is opened to see", name)
            self._games_after = None
