"""Battles beside farming: Raid Weekend, ranked attacks and clan war."""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import timedelta

from farmbot import diag, instances, playmodes, setups, strategies
from farmbot.config import Config
from farmbot.tasks import capital, ranked, recipes, war

log = logging.getLogger("farmbot.bot")  # (its lines keep the name they had in bot.py)

WAR_LOOK = timedelta(minutes=30)  # between looks at the clan war (battle day may have started)
RANKED_LOOK = timedelta(hours=1)  # between looks for ranked attacks, once there are none to make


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
        # Back home the village is shown at its default zoom.
        self.game.zoom_out()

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
        self._ranked_after = now + RANKED_LOOK
        self.game.ledger.begin("home", "battle")
        cfg = self._fight_config("Ranked", self.config.ranked.strategy)
        made = ranked.attacks(self.game, cfg, prepare=(lambda: self._fight_army("Ranked", cfg))
                              if self._army_to_make(cfg) else None)
        self.session["ranked"] += made
        if made:
            log.info("Ranked: %d attack(s) made", made)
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
        """``cfg``'s army recipe, if the army isn't made with it now ("" if not)."""
        name = " ".join(cfg.attack.recipe.split())
        return "" if name == self._recipe_done else name

    def _fight_army(self, who: str, cfg: Config) -> None:
        """Before war or ranked battles (``who``) fought with ``cfg``: its army
        recipe made the army, when it has one the army isn't made with now.
        Farming's own recipe is made again at the next visit home."""
        name = self._army_to_make(cfg)
        if not name:
            return
        done = recipes.use_recipe(self.game, name)
        if done is None:
            log.warning("%s: the saved recipes couldn't be looked at: fought with the army there is", who)
            return
        if not done:
            log.warning("%s: no saved recipe \"%s\" in the game: fought with the army there is", who, name)
            return
        self._recipe_done = name  # (farming's recipe differs: made again at the next visit home)

    def war_attacks(self) -> None:
        """"Make your war attacks": each one left, as soon as battle day has
        started, fought for stars. The war is looked at every half hour. A
        failure doesn't fail the round: the farming goes on."""
        now = self._now()
        if not (self.config.war.enabled or self._mode_rule(self.config.war.strategy)) or (
                self._war_after and now < self._war_after):
            return
        self.checkpoint()
        self.status("Clan war")
        self._war_after = now + WAR_LOOK
        self.game.ledger.begin("home", "battle")
        cfg = self._war_config()
        if self._army_to_make(cfg) and war.attacks_to_make(self.game):
            self._fight_army("War", cfg)
        made = war.attacks(self.game, cfg)
        self.session["war"] += made
        if made:
            log.info("War: %d attack(s) made", made)
        # Back home the village is shown at its default zoom.
        self.game.zoom_out()
