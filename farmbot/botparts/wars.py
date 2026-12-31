"""Battles beside farming: Raid Weekend, ranked attacks and clan war."""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime, timedelta

from farmbot import diag, instances, playmodes, screens, setups, strategies
from farmbot.botparts import schedule
from farmbot.config import Config
from farmbot.tasks import builder, capital, ranked, ready, recipes, war, war_donate

log = logging.getLogger("farmbot.bot")  # (its lines keep the name they had in bot.py)

WAR_LOOK = timedelta(minutes=30)  # between looks at the clan war (battle day may have started)
WAR_AGAIN = timedelta(minutes=5)  # ...and after one that failed (the war may be nearly over)
WAR_MISSES = 3  # failed looks in a row that are tried again that soon
WAR_SAME = timedelta(minutes=5)  # two ends read off the war's clock this near each other are the same war's
WAR_DONATE_LOOK = timedelta(hours=1)  # between looks at the clan's war bases on preparation day, and for a new war
WAR_DONATE_IDLE = timedelta(hours=6)  # ...and on battle day, when the war's clock can't be read
WAR_BATTLE_DAY = timedelta(hours=24)  # a battle day lasts
WAR_OVER = timedelta(minutes=5)  # past the end of a war, to be sure of it
WAR_BEGUN = timedelta(minutes=1)  # past the start of battle day, to be sure of it
WAR_INTO_LATE = timedelta(minutes=15)  # come back this far into the war's last hours, to be sure they count as those
# What it comes back for when it's closed between upgrades, besides the next upgrade (``Bot.left_for``, for the window).
BATTLE_DAY, LAST_HOURS, RETRY = "battle day", "last hours", "retry"
RANKED_LOOK = timedelta(hours=1)  # between looks for ranked attacks, once there are none to make
CASTLE_WAIT = timedelta(minutes=30)  # a war attack waits this long at most for Clan Castle troops, once a war
CASTLE_LOOK = timedelta(minutes=10)  # ...the army looked at again this often meanwhile


def raid_report(results: list[tuple[str, int | None, int | None]]) -> str:
    """One line a raid: "Wizard Valley: 27% → 81% (+54)", "?" where unread."""
    pct = lambda v: "?" if v is None else f"{v}%"  # noqa: E731
    return "\n".join(f"{name}: {pct(before)} → {pct(after)}"
                     + ("" if before is None or after is None else f" (+{after - before})")
                     for name, before, after in results)


class WarsMixin:
    """Raid Weekend, ranked attacks and clan war (a part of :class:`farmbot.bot.Bot`)."""

    def raid_capital(self) -> None:
        """Clan Capital raids, with every raid attack left, on Raid Weekends
        (looked for again an hour later)."""
        now = self._now()
        if not capital.raid_weekend(now) or (self._capital_after and now < self._capital_after):
            return
        self.checkpoint()
        self._centred()
        self.status("Raiding the Clan Capital")
        self._capital_after = now + timedelta(hours=1)
        try:
            raids = capital.raid_capital(self.game, self.config.capital, self._raids_path())
        except capital.NotAllowed:
            log.info("Clan Capital: you joined the clan after this Raid Weekend began, so the game allows no "
                     "raids until the next one")
            end = capital.weekend_end(now)
            if end is not None:
                self._capital_after = end.astimezone(now.tzinfo) if now.tzinfo else end.astimezone().replace(tzinfo=None)
            raids = 0
        self.session["raids"] += raids
        if raids:
            log.info("Clan Capital: %d raid(s) made", raids)
            self.notifier.send(f"Clan Capital · {raids} raid{'s' if raids > 1 else ''}", raid_report(capital.results),
                               event="on_raids")
        if capital.problem:
            self._raid_problem(capital.problem, now)
        # Back home the village is shown at its default zoom.
        self.game.zoom_out()

    def _raid_problem(self, text: str, now: datetime) -> None:
        """Tells the player what keeps the raids from being made: once a Raid
        Weekend for each account, though it's tried again every hour."""
        told = (self._account, text, capital.weekend_end(now))
        if told in self._raid_problems:
            return
        self._raid_problems.add(told)
        self.notifier.send("Clan Capital · raids not made", text, event="on_raids", kind="warning")

    def ranked_attacks(self) -> None:
        """"Make the day's ranked attacks": every one left, before farming,
        fought for stars. Once there are none (or the account isn't signed
        up), looked for again an hour later. A failure doesn't fail the
        round: the farming goes on."""
        now = self._now()
        if not (self.config.ranked.enabled or self._mode_rule(self.config.ranked.strategy)) or (
                self._ranked_after and now < self._ranked_after):
            return
        self.checkpoint()
        self.status("Ranked battles")
        self.game.town_hall = self.village.town_hall if self.village is not None else None  # (for the commander)
        self.game.ledger.begin("home", "battle")
        cfg = self._fight_config("Ranked", self.config.ranked.strategy)
        looks: list[ready.Look | None] = []
        mobile = getattr(self.game, "mobile", None)
        held = mobile.before_collection() if mobile else None

        def back(home: bool) -> None:
            nonlocal held
            self.session["ranked"] += 1
            if mobile and home:  # (its loot counts in the run's totals)
                mobile.transfer("Ranked battle", held, self._settled_resources())
                held = mobile.before_collection()

        made = ranked.attacks(self.game, cfg, prepare=lambda: looks.append(self._army_ready("Ranked", cfg)), back=back)
        self._ranked_after = now + RANKED_LOOK  # (not after a failure: tried again next round)
        if made:
            log.info("Ranked: %d attack(s) made", made)
            self._tell_missing("Ranked", looks[-1] if looks else None, cfg, now.date())
            # Back home the village is shown at its default zoom, and the army is spent.
            self.game.zoom_out()

    def _war_config(self) -> Config:
        return self._fight_config("War", self.config.war.strategy)

    def _modes_file(self):
        """The account's modes (``farmbot/playmodes.py``), kept beside its village export."""
        village_path = getattr(self, "_village_path", None)
        return playmodes.beside_village(village_path(getattr(self, "_account", None)) if village_path else None)

    def _mode_rule(self, choice: str) -> bool:
        """``choice`` (war.strategy, ranked.strategy) is one of the account's
        modes: those battles are made in any mode, fought with that one."""
        if choice in ("", "off", "auto"):
            return False
        path = self._modes_file()
        return path is not None and choice in playmodes.load(path).modes

    def _fight_config(self, who: str, choice: str) -> Config:
        """The settings war or ranked battles (``who``) are fought with, by
        ``choice`` (war.strategy, ranked.strategy): "off", the Attack tab's;
        "auto", the built-in war strategy for the village's Town Hall over
        them; else the account's mode of that name (its attack settings and
        army, with the built-in strategy over them if it fights so), or an
        attack setup, built in or saved (its settings in place of the Attack
        tab's). One that can't be had: the Attack tab's."""
        attacking = diag.links(("Home village → Attacking", diag.page("Home village", "attacking")))
        if choice in ("", "off"):
            return self.config
        base = self.config
        if choice != "auto":
            key = "ranked.strategy" if who == "Ranked" else "war.strategy"
            try:
                found = playmodes.fight_config(self.config, self._modes_file(), choice, key)
            except (ValueError, TypeError) as exc:
                log.warning("%s: the mode \"%s\" can't be read (%s): fought with the Home village → Attacking "
                            "settings", who, choice, exc, extra=attacking)
                return self.config
            if found is not None:
                base, builtin = found
                log.info("%s: fought with the mode \"%s\"", who, choice)
                if not builtin:
                    return base
                choice = "auto"
        if choice == "auto":
            level = self.village.town_hall if self.village is not None else None
            chosen = strategies.for_level(level, strategies.WAR)
            if chosen is None:
                log.info("%s: no built-in strategy for Town Hall %s: fought with the Home village → Attacking "
                         "settings", who, level if level is not None else "(not read yet)", extra=attacking)
                return base
        else:
            chosen = strategies.named(choice)
        if chosen is not None:
            log.info("%s: fought with \"%s\" (train: %s)", who, chosen.name, chosen.army)
            return replace(base, attack=strategies.applied(base.attack, chosen))
        data = setups.load_all(instances.resolve(self.config, setups.FILE)).get(choice)
        if data is None:
            log.warning("%s: no attack setup \"%s\" is saved: fought with the Home village → Attacking settings",
                        who, choice, extra=attacking)
            return self.config
        try:
            attack = setups.attack_of(data)
        except (ValueError, TypeError) as exc:
            log.warning("%s: the attack setup \"%s\" can't be read (%s): fought with the Home village → Attacking "
                        "settings", who, choice, exc, extra=attacking)
            return self.config
        log.info("%s: fought with the attack setup \"%s\"", who, choice)
        return replace(self.config, attack=attack)

    def _army_to_make(self, cfg: Config) -> str:
        """``cfg``'s army (or army recipe) by its name, if the army there
        isn't made with it now ("" if it is, or none is set)."""
        wanted = strategies.army_in_use(cfg.attack)
        if wanted:
            key = tuple((e["id"], e["count"]) for e in wanted)
            made = key == getattr(self, "_army_done", None) and self._recipe_done is None
            return "" if made else cfg.attack.army_name or "unsaved army"
        name = " ".join(cfg.attack.recipe.split())
        return "" if name == self._recipe_done else name

    def _fight_army(self, who: str, cfg: Config) -> None:
        """Before war or ranked battles (``who``) fought with ``cfg``: its army
        (or army recipe) made the army, when it has one the army isn't made
        with now. Farming's own is made again at the next visit home."""
        name = self._army_to_make(cfg)
        if not name:
            return
        if strategies.army_in_use(cfg.attack):
            from farmbot.bot import EXTRA_HARD  # (the failures that end the round, whatever runs)

            try:
                self._army(cfg.attack)
            except EXTRA_HARD:
                raise
            except Exception as exc:  # noqa: BLE001 - the battles are fought all the same
                log.warning("%s: making its army failed (%s)", who, exc)
                screens.settle(self.game)
            if self._army_to_make(cfg):
                log.warning("%s: its army \"%s\" isn't made: fought with the army there is", who, name)
            return
        done = recipes.use_recipe(self.game, name)
        if done is None:
            log.warning("%s: the saved recipes couldn't be looked at: fought with the army there is", who)
            return
        if not done:
            log.warning("%s: no saved recipe \"%s\" in the game: fought with the army there is", who, name)
            return
        self._recipe_done = name  # (farming's recipe differs: made again at the next visit home)

    def _army_name(self, cfg: Config) -> tuple | None:
        """What the army ``cfg`` is to be fought with goes by (its units, or its
        recipe's name); None if it has none and any will do."""
        wanted = strategies.army_in_use(cfg.attack)
        if wanted:
            return tuple((e["id"], e["count"]) for e in wanted)
        name = " ".join(cfg.attack.recipe.split())
        return (name,) if name else None

    def _army_ready(self, who: str, cfg: Config) -> ready.Look | None:
        """Before the first war or ranked battle (``who``) of a visit, from the
        home village: ``cfg``'s army made if it isn't, and the army looked at
        (``tasks/ready.py``). One that isn't what it was when it was made (you
        changed it in the game, say) is made again, once a visit; so is one
        not looked at yet since COCFARM started. What it showed, None if it
        couldn't be looked at: the battles are fought all the same."""
        from farmbot.bot import EXTRA_HARD  # (the failures that end the round, whatever runs)

        name, seen = self._army_name(cfg), self._armies_seen
        key = getattr(self, "_account", None), name
        fresh = name is not None and key not in seen
        if fresh:
            self._army_done = self._recipe_done = None  # (made a while ago, or by farming: it costs nothing)
        try:
            if self._army_to_make(cfg):
                self._fight_army(who, cfg)
        except EXTRA_HARD:
            raise
        except Exception as exc:  # noqa: BLE001 - the battles are fought all the same, in the end
            if who != "War" or self._war_misses < WAR_MISSES:
                raise  # (tried again: a war's soon, WAR_AGAIN)
            log.warning("%s: making its army failed (%s): fought with the army there is", who, exc)
            screens.settle(self.game)
        try:
            found = ready.look(self.game)
            if found is not None and not fresh and name is not None and found.differs(seen[key]):
                log.info("%s: the army isn't as it was made (%s): made again", who, found)
                self._army_done = self._recipe_done = None
                self._fight_army(who, cfg)
                found, fresh = ready.look(self.game) or found, True
            unmade = self._army_to_make(cfg)
            if unmade:
                found = replace(found or ready.Look(), unmade=unmade)
            elif found is not None and fresh and (found.units is not None or "troop" in found.rows):
                seen[key] = found  # (one that couldn't be read is nothing to go by)
            if found is not None:
                lacks = found.missing() + found.left_out(cfg.attack)
                log.info("%s: the army: %s%s", who, found, f". Mind: {'; '.join(lacks)}" if lacks else "")
            return found
        except EXTRA_HARD:
            raise
        except Exception as exc:  # noqa: BLE001 - the battles are fought all the same
            log.warning("%s: looking at the army failed (%s): attacking all the same", who, exc)
            screens.settle(self.game)
            return None

    def _tell_missing(self, who: str, look: ready.Look | None, cfg: Config, when: object) -> None:
        """Tells the player what the army of the battles just fought (``who``)
        was missing, once a day (``when``) for each account."""
        lines = [] if look is None else look.missing() + look.left_out(cfg.attack)
        told = getattr(self, "_account", None), who, when, tuple(lines)
        if not lines or told in self._army_told:
            return
        self._army_told.add(told)
        self.notifier.send(f"{'Clan war' if who == 'War' else 'Ranked battles'} · fought without the whole army",
                           "\n".join(line[0].upper() + line[1:] for line in lines), kind="warning")

    def _castle_awaited(self) -> bool:
        """Whether a war attack of this account waits for Clan Castle troops:
        farming leaves the ones that came in the bar meanwhile."""
        wait = self._castle_waits.get(getattr(self, "_account", None))
        return wait is not None and self._now() < wait[1]

    def _wait_for_castle(self, look: ready.Look | None, now: datetime) -> bool:
        """Whether the war attacks wait for the Clan Castle to be filled: it's
        empty, the bot asks your clan for troops, and there's plenty of the
        war left. Once a war, ``CASTLE_WAIT`` at most, and never where the
        farm may stop, close or switch account meanwhile."""
        if look is None:
            return False
        account = getattr(self, "_account", None)
        if look.castle is not False:
            self._castle_waited(now)
            return False
        ends = self._war_ends()
        if ends is None:
            return False
        before = self._castle_waits.get(account)
        if before is None or abs(before[0] - ends) > WAR_SAME:
            if not self._can_wait() or schedule.playing_time(self.config, now, ends - now) <= war.LATE + CASTLE_WAIT:
                return False
            self._castle_waits[account] = ends, now + CASTLE_WAIT
            log.info("War: the Clan Castle is empty, and there's time: the attacks wait for your clan's troops, until "
                     "%s at the latest", (now + CASTLE_WAIT).strftime("%H:%M"))
        if not self._castle_awaited():
            return False
        until = self._castle_waits[account][1]
        self._war_after = min(now + CASTLE_LOOK, until)
        self._war_next[account] = self._war_after, RETRY
        return True

    def _castle_waited(self, now: datetime) -> None:
        """The wait for Clan Castle troops is over for this war, if there was one."""
        account = getattr(self, "_account", None)
        if account in getattr(self, "_castle_waits", {}):
            self._castle_waits[account] = self._castle_waits[account][0], now

    def _can_wait(self) -> bool:
        """Whether troops are asked for, and this farm is sure to be playing this account in half an hour."""
        cfg, bot = self.config, self.config.bot
        stops = (bot.max_attacks, bot.stop_when_full, bot.stop_at_gold, bot.stop_at_elixir, bot.stop_at_dark,
                 cfg.schedule.daily_attacks_max)
        return bool(cfg.clan.request_troops and self._in_clan is not False and not any(stops)
                    and bot.mode == self.playing() == "home" and not self._wake_on() and not self._switching()
                    and schedule.playing_time(cfg, self._now(), CASTLE_WAIT) == CASTLE_WAIT)

    def _war_donations_due(self) -> bool:
        after = self._war_donate_after.get(getattr(self, "_account", None))
        return self.config.war.donate and not (after and self._now() < after)

    def _war_attacks_due(self) -> bool:
        return (self.config.war.enabled or self._mode_rule(self.config.war.strategy)) and not (
            self._war_after and self._now() < self._war_after)

    def _war_out_until(self) -> datetime | None:
        """The end of the war this account is known to have no attack to make in; None without one."""
        end, sure = getattr(self, "_war_out", {}).get(getattr(self, "_account", None), (None, False))
        return end if sure and self._now() < end + WAR_OVER else None

    def _war_ends(self) -> datetime | None:
        """When the war on ends, by the war button's clock on the home village; None if it can't be read."""
        self.game.refresh()
        button = war.war_button(self.game)
        left = war.time_left(self.game, button) if button is not None else None
        return self._now() + left if left else None

    def _note_war_out(self, why: str | None) -> None:
        """After a look at the war: ``why`` no attack can be made in it
        (``game.war_out``), kept with the war's end, or forgotten."""
        account = getattr(self, "_account", None)
        before = self._war_out.pop(account, None)
        end = self._war_ends() if why else None
        if end is None:
            return
        sure = why != war.ALL_GREY or before is not None and abs(before[0] - end) <= WAR_SAME
        self._war_out[account] = end, sure
        if sure:
            log.info("War: no attacks to make in this war: left alone until it's over, %s", end.strftime("%a %H:%M"))

    def _note_war_next(self, looked: datetime) -> None:
        """After a look at the war (at ``looked``): when it has to be looked at again at the
        latest, for a farm about to close between upgrades. When battle day
        begins, or, with an attack left no base qualified for, in the war's
        last hours (when any base will do)."""
        account, left = getattr(self, "_account", None), getattr(self.game, "war_next", None)
        self._war_next.pop(account, None)
        if left is None or self.game.war_out:
            return
        end = self._war_ends()
        if end is None:
            return
        if left == war.NONE_SHOWN:
            self._war_next[account] = end + WAR_BEGUN, BATTLE_DAY
            if self._wake_on() and self._war_begun(end):
                del self._war_next[account]  # (it's battle day already, with no attack to make)
        else:
            self._note_last_hours(looked, end)

    def _note_last_hours(self, looked: datetime, end: datetime) -> None:
        """To be back for the last hours of the war ending at ``end``; not if the look at ``looked`` was in them
        already (it took any base)."""
        if schedule.playing_time(self.config, looked, end - looked) > war.LATE:
            late = schedule.last_hours_from(self.config, looked, end, war.LATE - WAR_INTO_LATE)
            self._war_next[getattr(self, "_account", None)] = max(late, looked + WAR_LOOK), LAST_HOURS

    def _war_begun(self, end: datetime) -> bool:
        """Whether the day of the war that ends at ``end`` is battle day: the war is opened to
        see, once a day of it. False if that can't be told."""
        account = getattr(self, "_account", None)
        seen = self._war_days.get(account)
        if seen is None or abs(seen[0] - end) > WAR_SAME:
            day = war.begun(self.game)
            if day is None:
                return False
            seen = self._war_days[account] = end, day
        return seen[1]

    def _war_wake(self) -> datetime | None:
        """When this account's war has to be looked at again at the latest; None: nothing is known to come."""
        when = self._war_next.get(getattr(self, "_account", None))
        return when[0] if when is not None and (self.config.war.enabled or self._mode_rule(
            self.config.war.strategy)) else None

    def _war_first(self) -> bool:
        """Before closing between upgrades: the war was to be looked at again
        by now, and wasn't yet (battle day began since the last look, a
        round ago). The next round does, before anything closes. True: this round ends here."""
        when = self._war_wake()
        if when is None or when > self._now():
            return False
        self._war_next.pop(getattr(self, "_account", None))
        log.info("Close between upgrades: the clan war is looked at first")
        self._war_look_next()
        return True

    def _war_look_next(self) -> None:
        """The next round looks at the war first, and then again at whether to
        close: from home, for a farm playing the Builder Base too."""
        self._war_after = None
        self._upgrades_busy.clear()  # (the list of upgrades is opened again)
        self._bb_sent_home = False

    def _wake_reason(self, at: float) -> str:
        """What ``at`` (seconds since 1970) is waited for: BATTLE_DAY, LAST_HOURS or
        RETRY of an account's war, else "" (an upgrade)."""
        return next((why for when, why in self._war_next.values() if when.timestamp() == at), "")

    def _home_from_builder(self, why: str) -> bool:
        """A farm playing the Builder Base goes to the home village, ``why``. True if it's there."""
        where = screens.settle(self.game)
        if where is screens.Screen.BUILDER:
            log.info("Sailing home %s", why)
            self.status("Sailing to the home village")
            if builder.go_to_home_village(self.game):
                where = screens.settle(self.game)
        if where is not screens.Screen.HOME:
            log.warning("Couldn't get to the home village %s: tried again later", why)
        return where is screens.Screen.HOME

    def _war_from_builder(self) -> None:
        """Before a Builder Base round: the clan war is in the home village,
        so with a look at it due the farm sails there first (the round sails
        back). Not getting there costs only this look."""
        if not (self._war_attacks_due() and not self._extra_off("war_attacks") and not self._war_out_until()
                or self._war_donations_due() and not self._extra_off("war_donations")):
            return
        if not self._home_from_builder("for a look at the clan war"):
            self._war_after = self._now() + WAR_LOOK
            self._war_donate_after[getattr(self, "_account", None)] = self._now() + WAR_LOOK
            return
        if self.check_account():
            return  # (another account's settings now: the next round looks for it)
        if self.village is None:
            self.know_village()  # (its Town Hall picks the war strategy)
        self._extra(self.war_donations)
        self._extra(self.war_attacks)

    def war_donations(self) -> None:
        """"Fill your clan's war bases": on preparation day, every base gets
        the army picked, looked at again each hour. When nothing more can be
        given in this war (battle day, the end of preparation day, or an
        account that isn't in it), the next look is once the war is over, by
        the clock on the war button. Without a war there's no button, or it
        says "Ended", and nothing is opened. A failure doesn't fail the round: the farming goes
        on."""
        if not self._war_donations_due():
            return
        now, account = self._now(), getattr(self, "_account", None)
        self.checkpoint()
        self.status("Filling the clan's war bases")
        self._war_donate_after[account] = now + WAR_DONATE_LOOK
        self.game.refresh()
        button = war.war_button(self.game)
        if button is None:
            log.info("War donations: no war (no war button on the home village)")
            return
        # (The button's red "!" doesn't say whether there's anything to give: it's there for an account that isn't in
        # the war, and beside "Ended", and gone with the bases still empty.)
        left = war.time_left(self.game, button)  # of preparation day, or of battle day
        if left is not None and not left:
            log.info("War donations: the war has ended")
            return
        over = None
        try:
            war_donate.donate_to_all(self.game, self.config.war)
            if left is not None and left <= WAR_DONATE_LOOK:
                over = left + WAR_BATTLE_DAY  # an hour from now it's battle day
        except war_donate.NotInWar:
            over = (left or timedelta()) + WAR_BATTLE_DAY
        except war_donate.NotPreparationDay:
            over = left if left is not None else WAR_DONATE_IDLE
        if over is not None:
            self._war_donate_after[account] = after = now + over + WAR_OVER
            log.info("War donations: nothing more to give in this war: looked at again %s", after.strftime("%a %H:%M"))
        # Back home the village is shown at its default zoom.
        self.game.zoom_out()

    def war_attacks(self) -> None:
        """"Make your war attacks": each one left, as soon as battle day has
        started, fought for stars. The war is looked at every half hour, sooner
        after a look that failed. One this account can make no attack in isn't
        opened again: its clock on the home village tells it's the same one.
        A failure doesn't fail the round: the farming goes on."""
        if not self._war_attacks_due():
            return
        now = self._now()
        self.checkpoint()
        self._war_after = now + WAR_LOOK
        self._war_next.pop(getattr(self, "_account", None), None)
        out = self._war_out_until()
        if out is not None:
            ends = self._war_ends()
            if ends is not None and abs(ends - out) <= WAR_SAME:
                return
        self.status("Clan war")
        self.game.town_hall = self.village.town_hall if self.village is not None else None  # (for the commander)
        self.game.plays_for = lambda left: schedule.playing_time(self.config, self._now(), left)  # (of the war's end)
        self.game.ledger.begin("home", "battle")
        cfg = self._war_config()
        self.game.war_out = self.game.war_next = self.game.war_left = None
        try:
            look = self._army_ready("War", cfg) if war.attacks_to_make(self.game) else None
            if self._wait_for_castle(look, now):
                return
            made = war.attacks(self.game, cfg)
        except Exception:
            self._war_misses += 1
            if self._war_misses <= WAR_MISSES:
                self._war_after = now + WAR_AGAIN
                self._war_next[getattr(self, "_account", None)] = self._war_after, RETRY
            elif self.game.war_next == war.ATTACKS_LEFT and self.game.war_left:
                self._note_last_hours(now, now + self.game.war_left)  # (once more before the war is over)
            raise
        self._war_misses = 0
        self.session["war"] += made
        if made:
            log.info("War: %d attack(s) made", made)
            self._castle_waited(now)
            self._tell_missing("War", look, cfg, now.date())
        why = self.game.war_out
        if why or getattr(self, "_war_out", None):
            self._note_war_out(why)
        self._note_war_next(now)
        # Back home the village is shown at its default zoom.
        self.game.zoom_out()
