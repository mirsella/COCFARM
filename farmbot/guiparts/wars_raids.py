"""The Wars & raids page: the clan, wars, ranked battles and the Raid Weekend."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QTimer
from qfluentwidgets import CaptionLabel, FluentIcon as FIF

from farmbot import catalog
from farmbot.glyphs import Glyph
from farmbot.guiparts.cards import _add_expanding, _refit, FoldCard, MoreCard
from farmbot.guiparts.looks import _muted, _wrapping, tint
from farmbot.guiparts.pages import _on_resize, badged, Group, Page, Pieces, TabbedPage
from farmbot.guiparts.pickers import CastleArmies, UnitTile
from farmbot.look import WARN


class WarsRaidsMixin:
    """The Wars & raids page (a part of :class:`farmbot.gui.FarmbotWindow`)."""

    def _wars_and_raids(self) -> TabbedPage:
        page = TabbedPage("wars_and_raids", "Wars & raids", "The battles fought for stars, not loot: clan wars, "
                          "the Clan Capital's Raid Weekend and ranked battles.")
        page.tab("wars", "Clan wars", build=self._wars_tab)
        page.tab("raids", "Raid Weekend", build=self._raid_weekend_tab)
        page.tab("ranked", "Ranked", build=self._ranked_tab)
        return page

    def _ranked_tab(self, page: Page) -> Pieces:
        ranked = page.add(badged(Group("Ranked battles")))
        self.switch(ranked, "ranked.enabled", Glyph.TROPHY,
                    "Make the day's ranked attacks",
                    "Plays your ranked attacks for stars before farming. Sign up for the tournament in the game.")
        yield
        # Usable with the attacks off: another mode fights them all the same.
        self.fight_choice(ranked, "ranked.strategy", FIF.ROBOT, "Army and attack to use",
                          "This mode's, or always another mode's, whatever mode you're in.")
        yield
        self._explain("ranked.strategy", "Another mode: the day's ranked attacks are fought with its army and attack "
                      "settings, whatever mode this one is. This mode: they're made only if ranked attacks are on "
                      "in it.")

    def _clan_tab(self, page: Page) -> Pieces:
        from farmbot.units import SIEGE_MACHINES, SPELLS, TROOPS

        donate = page.add(Group("Donations and requests"))
        self.switch(donate, "clan.donate", FIF.SHARE, "Donate to requests",
                    "Fills every open request in clan chat. Units cost elixir or dark elixir, never gems.")
        yield
        more = MoreCard(FIF.PEOPLE, "More donating and requesting options", "How often, filling up what's left, and emptying "
                        "the Clan Castle")
        self.number_range(more, "clan.donate_every_min", "clan.donate_every_max", FIF.DATE_TIME,
                          "Look for requests every", "Minutes, picked at random each time. With attacking off, "
                          "it waits in the village in between. 0 to 0 = every round.", "min")
        yield
        self.switch(more, "clan.idle_actions", FIF.VIEW, "Look around while waiting",
                    "With attacking off, now and then opens and closes a menu, as a person passing time does.")
        yield
        self.depends("clan.donate", "clan.donate_every_min", "clan.donate_every_max", "clan.idle_actions")
        self.depends("search.maintain_only", "clan.idle_actions")
        # What to give: one army for every request, or one for each Clan Castle level
        # (troops, spells and siege machines alike, either way).
        self.segments(donate, "clan.donate_by", FIF.LIBRARY, "What to give",
                      "One army for every request, or one for each Clan Castle level.",
                      {"same": "Same to everyone", "level": "By Clan Castle level"}, width=150)
        yield
        self._explain("clan.donate_by", "Same to everyone: one army for every request. By Clan Castle level: an army "
                      "for each level, the requester's read from the room its request shows.")
        names = [u.name for u in TROOPS]
        dark, supers = names.index("Minion"), names.index("Super Barbarian")
        units = {"Troops": TROOPS[:dark], "Dark troops": TROOPS[dark:supers], "Super troops": TROOPS[supers:],
                 "Spells": SPELLS, "Siege": SIEGE_MACHINES}
        space = {u.name: f"{u.housing} space" for kind in units.values() for u in kind}
        yield from self._picker(
            donate, "clan.donate_army", {h: tuple(u.name for u in us) for h, us in units.items()},
            "The army", "Click the units to give, in order. Ones the request doesn't want or that "
                        "don't fit are skipped.", "units", tiles=lambda name: UnitTile(name, space[name]),
            counted=True,
            empty="Only what Fill the rest gives, if it's on",
            order_hint="The first goes first: drag to change it. Each gives all that fit, or one at most (click).",
            icon=FIF.PEOPLE)
        yield
        # By level: a set army for each Clan Castle level.
        from farmbot.castle import CASTLES

        yield from self._castle_armies(donate, "clan.donate_presets", CastleArmies(CASTLES, units),
                                       "Armies by Clan Castle level",
                                       "Each request gets the army of the requester's Clan Castle level, the first "
                                       "given first. A unit the request doesn't ask for, isn't boosted (a super troop) "
                                       "or doesn't fit is passed over.")
        # Only the chosen way's card: the other keeps its army, for switching back.
        self.shown_when("clan.donate_by", "clan.donate_army", when="same")
        self.shown_when("clan.donate_by", "clan.donate_presets", when="level")
        self.switch(more, "clan.donate_fill", FIF.ADD, "Fill the rest",
                    "After the army, fills the space left with the biggest troops that still fit.")
        yield
        self.shown_when("clan.donate", "clan.donate_by", "clan.donate_army", "clan.donate_presets")
        self.depends("clan.donate", "clan.donate_fill")

        request = donate
        self.switch(request, "clan.request_troops", FIF.SEND, "Request Clan Castle troops",
                    "Asks the clan for troops, then again as soon as the game lets you.")
        yield
        self.number(more, "clan.request_every_minutes", FIF.DATE_TIME,
                    "Ask again after (if the timer can't be read)",
                    "Minutes to wait between requests.", "min")
        yield
        self.switch(more, "clan.empty_castle", FIF.DELETE, "Empty the Clan Castle to request again",
                    "Empties the Clan Castle before each request, so it can be filled again. "
                    "What's removed is gone.")
        yield
        _add_expanding(donate, more)
        yield
        self.depends("clan.request_troops", "clan.request_every_minutes", "clan.empty_castle")
        self._missing_pictures(page, "Donating", "Requesting troops", "Emptying the Clan Castle")
        yield

        games = page.add(badged(Group("Clan Games")))
        self.switch(games, "clan_games.enabled", Glyph.TROPHY, "Play the Clan Games",
                    "Starts the best Clan Games challenge the bot can play between rounds, up to your score goal.")
        yield
        self.segments(games, "clan_games.goal", FIF.FLAG, "Play up to",
                      "The score to stop at. 4,000 is the tier with the bonus reward, where many players stop; "
                      "10,000 is the most a player can earn.", {"4000": "4,000", "10000": "10,000"}, width=80)
        yield
        stuck = MoreCard(FIF.GAME, "More Clan Games options", "Challenges it can't do, fighting on, and the rewards")
        _add_expanding(games, stuck)
        yield
        self.switch(stuck, "clan_games.trade_in", FIF.SYNC, "Trade in a challenge it can't do",
                    "With nothing playable on the board, trashes the lowest one (free) so a new one comes in.")
        yield
        self._explain("clan_games.trade_in", "If no challenge on the board can be played, starts the lowest one and "
                      "trashes it (free, but no challenge can start for 10 minutes) so a new one comes in.")
        self.switch(stuck, "clan_games.clear_out", FIF.DELETE, "Clear out challenges it can't do",
                    "Trades in a challenge the bot can't do when the board runs low. Needs \"Trade in\" on.")
        yield
        self.segments(stuck, "clan_games.stuck_after", FIF.HISTORY, "Trash a stuck challenge after",
                      "Trashes a challenge with no progress after this many battles. Needs \"Trade in\" on.",
                      {"0": "Never", "3": "3 battles", "5": "5 battles"}, width=90)
        yield
        self.depends("clan_games.trade_in", "clan_games.clear_out", "clan_games.stuck_after")
        self.switch(stuck, "clan_games.fight_on", Glyph.SWORDS, "Fight on for the challenge",
                    "During a stars or buildings challenge, battles are fought to the end.")
        yield
        self.switch(stuck, "clan_games.rewards", FIF.CERTIFICATE, "Pick the rewards",
                    "Once the games end, one in each tier you reached. New: check the picks in the game.")
        yield
        self._explain("clan_games.rewards", "Once the games end, picks a reward in each tier you reached: magic items "
                      "first, then gems, then the rest. New: check the picks in the game.")
        self.shown_when("clan_games.enabled", "clan_games.goal", stuck)
        self._missing_pictures(page, catalog.CLAN_GAMES)

    def _wars_tab(self, page: Page) -> Pieces:
        war = page.add(badged(Group("Clan wars")))
        self.switch(war, "war.enabled", Glyph.SWORDS, "Make your war attacks",
                    "Each war attack you have left is made on battle day, and fought for stars.")
        yield
        self._explain("war.enabled", "As soon as battle day starts, each war attack you have left is made and fought "
                      "for stars: the battle is never left early over loot.")
        self.segments(war, "war.target", FIF.PIN, "Which base",
                      "Recommended: the one the game marks for you. Bottom: from the bottom up. Most stars: where an "
                      "attack adds the most.",
                      {"mirror": "Recommended", "bottom": "Bottom", "gain": "Most stars"}, width=120)
        yield
        self._explain("war.target", "Recommended: the base the game marks \"Recommended target\" for you (about your "
                      "own strength; the game doesn't show which base is your mirror), then the nearest to it. "
                      "Bottom: from the bottom of the war map up. Most stars: the base where an attack is likely to "
                      "add the most stars (fewer above the recommended target, more below it, less the stars "
                      "already taken); \"Attack bases with at most\" doesn't apply to it.")
        self.stars(war, "war.max_stars", FIF.FEEDBACK, "Attack bases with at most",
                   "The stars already taken from a base. 0: only untouched bases. 3: any base.")
        yield
        self._explain("war.max_stars", "0: only bases nobody took a star from yet. 1 or 2: bases with that many stars "
                      "or fewer may be attacked again. 3: any base. In the last 3 hours the bot plays before the "
                      "war ends, any base with fewer than 3 stars is attacked if there's no other.")
        # Usable with the attacks off: another mode fights them all the same.
        self.fight_choice(war, "war.strategy", FIF.ROBOT, "Army and attack to use",
                          "This mode's, or always another mode's, whatever mode you're in.")
        yield
        self._explain("war.strategy", "Another mode: on battle day the war attacks are fought with its army and "
                      "attack settings, whatever mode this one is. This mode: they're made only if war attacks are "
                      "on in it.")
        self.shown_when("war.enabled", "war.target", "war.max_stars")
        yield
        yield from self._war_donations(page)
        self._missing_pictures(page, catalog.WAR, catalog.WAR_DONATING)

    def _war_donations(self, page: Page) -> Pieces:
        """Filling the clan's war bases on preparation day: what to give, as for clan chat's requests."""
        from farmbot.castle import CASTLES
        from farmbot.units import TROOPS

        group = page.add(badged(Group("War base donations")))
        self.switch(group, "war.donate", FIF.SHARE, "Fill your clan's war bases",
                    "On preparation day, gives troops to every base on your clan's war map. They cost elixir or dark "
                    "elixir, never gems.")
        yield
        self._explain("war.donate", "On preparation day, looks at every base on your clan's war map each hour. Full "
                      "ones are skipped, and what a base has already, from anyone, counts: only what's missing is given.")
        self.segments(group, "war.donate_by", FIF.LIBRARY, "What to give",
                      "One army for every base, or one for each size of Clan Castle.",
                      {"same": "Same to everyone", "room": "By Clan Castle size"}, width=150)
        yield
        names = [u.name for u in TROOPS]
        dark, supers = names.index("Minion"), names.index("Super Barbarian")
        units = {"Troops": TROOPS[:dark], "Dark troops": TROOPS[dark:supers], "Super troops": TROOPS[supers:]}
        yield from self._castle_armies(group, "war.donate_army", CastleArmies(CASTLES, units, by_room=True, single=True),
                                       "The army",
                                       "Given from the first to the last: drag to change the order, click a count to "
                                       "change it. A unit can be there more than once. One that doesn't fit is passed "
                                       "over.")
        yield from self._castle_armies(group, "war.donate_presets", CastleArmies(CASTLES, units, by_room=True),
                                       "Armies by Clan Castle size",
                                       "Each war base gets the army for the troop space its Clan Castle has, the first "
                                       "given first. Click a count to change it. A unit that isn't boosted (a super "
                                       "troop) or doesn't fit is passed over.")
        self.shown_when("war.donate_by", "war.donate_army", when="same")
        self.shown_when("war.donate_by", "war.donate_presets", when="room")
        self.shown_when("war.donate", "war.donate_by", "war.donate_army", "war.donate_presets")

    def _castle_armies(self, group, path: str, levels: CastleArmies, title: str, help_text: str) -> Pieces:
        """The card that folds ``levels`` away, an army for each Clan Castle
        level (or size), bound to ``path``."""
        card = FoldCard(FIF.LIBRARY, title)
        _add_expanding(group, card)
        yield
        card.viewLayout.setContentsMargins(48, 8, 24, 16)
        card.viewLayout.setSpacing(8)
        card.viewLayout.addWidget(_muted(_wrapping(CaptionLabel(help_text))))
        yield
        card.viewLayout.addWidget(levels)

        def fit() -> None:
            if card.isExpand:
                card._adjustViewSize()
                _refit(card)

        levels.resized = lambda: QTimer.singleShot(0, fit)
        card_width = {"w": -1}

        def new_width() -> None:
            # (a new width rewraps the level buttons; not its height, which changes every frame as it opens)
            if card.width() != card_width["w"]:
                card_width["w"] = card.width()
                QTimer.singleShot(0, fit)

        _on_resize(card, new_width)
        error = self.preset_errors[path] = CaptionLabel("")
        tint(error, WARN)
        card.viewLayout.addWidget(error)

        def level_summary(*_) -> None:
            if levels.single:
                card.card.setContent(", ".join(levels.get()) or "No units picked")
                return
            n = sum(bool(e.strip()) for e in levels.get().values())
            card.card.setContent(
                "No armies set" if not n else f"An army set for {n} of {len(levels.castles)} sizes" if levels.by_room
                else f"An army set for {n} of {len(levels.castles)} levels")

        presets = levels.binding()
        presets.connect(level_summary)
        presets.after_set(level_summary)
        self._bind(path, presets)
        self.fold_cards[path] = card
        yield

    def _raid_weekend_tab(self, page: Page) -> Pieces:
        raids = page.add(badged(Group("Clan Capital raids")))
        self.switch(raids, "capital.raid", Glyph.CASTLE, "Raid the Clan Capital on Raid Weekends",
                    "Friday to Monday (07:00 UTC): every raid attack, with the full capital army set in the game. "
                    "Never spends Capital Gold.")
        yield
        self.switch(raids, "capital.pick_army", Glyph.CASTLE, "Pick the army for each district",
                    "Sets the army that suits it before each attack. Your own army isn't kept. Off: the army set in "
                    "the game.")
        yield
        self._explain("capital.pick_army", "Before each attack, the army that suits the district is set from the "
                      "troops and spells your clan has unlocked, and the damage each army did there before. Your own "
                      "army isn't kept. Off: the army set in the game.")
        tuning = MoreCard(FIF.FLAG, "More raid options", "Which district first, when heals go down, and where spells land")
        _add_expanding(raids, tuning)
        yield
        self.segments(tuning, "capital.district_order", FIF.PIN, "Which district first",
                      "Most destroyed: the open district nearest to falling, by the map's %; finishing one "
                      "earns a bonus attack. Most stars: by stars alone.",
                      {"destroyed": "Most destroyed", "stars": "Most stars"}, width=130)
        yield
        self.number(tuning, "capital.miner_heal_at", FIF.HEART, "Heal Super Miners at",
                    "Heals go just ahead of the miners every 17 s from 25 s in; the first sooner once one "
                    "falls under this.", "%")
        yield
        self.number(tuning, "capital.fortress_heal_at", FIF.HEART, "Heal Flying Fortresses at",
                    "A heal goes on the fortresses once one falls under this.", "%")
        yield
        self.switch(tuning, "capital.late_heal", FIF.HEART, "Late heal for Flying Fortresses",
                    "A heal still unused 45 s in goes on the first fortress under 85%, rather than never.")
        yield
        self.number(tuning, "capital.heal_lead", FIF.HEART, "Lead the fortresses' heal by",
                    "The heal lands where the fortresses are heading this many seconds later. 0: on them.", "s")
        yield
        self.switch(tuning, "capital.spells_near_drop", Glyph.CASTLE, "Skeleton spell near the troops",
                    "On the buildings within reach of where the troops went down, so the skeletons fight "
                    "alongside them. Off: the most packed buildings anywhere in view.")
        yield
        self.switch(tuning, "capital.lightning_near_drop", Glyph.CASTLE, "Lightning near the troops",
                    "On the buildings within reach of where the troops went down when there are any. "
                    "Off: the most packed buildings anywhere in view.")
        yield
        self.shown_when("capital.raid", "capital.pick_army", tuning)
        self._missing_pictures(page, catalog.CAPITAL)

    def _has_unit_picture(self, name: str) -> bool:
        from farmbot.units import slug

        return (Path(self.config.bot.templates) / "donate" / f"{slug(name)}.png").is_file()
