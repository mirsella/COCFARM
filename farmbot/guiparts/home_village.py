"""The Home village page: bases, attacking, army, village, upgrades and walls."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Callable, Iterator

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (BodyLabel, CaptionLabel, CheckBox, ComboBox, EditableComboBox, FluentIcon as FIF,
                            IconWidget, LineEdit, ListWidget, PushButton, SegmentedWidget, SimpleCardWidget,
                            StrongBodyLabel, SwitchButton, TogglePushButton, TransparentPushButton)

from farmbot import icons, upgradable
from farmbot.commander import TARGET_TEXT
from farmbot.config import Config
from farmbot.form import form_values
from farmbot.glyphs import Glyph
from farmbot.guiparts.bindings import (_OffFader, _shown_value, _summarised, bind_choice, bind_line, bind_switch, bind_toggles,
                                       Binding, with_commas)
from farmbot.guiparts.cards import _add_expanding, _fold_of, _refit, _show_card, Card, FoldCard, MoreCard, Wrapping
from farmbot.guiparts.looks import _muted, _wrapping, ICON_TOOLS
from farmbot.guiparts.pages import _all, _on_resize, Group, Page, Pieces, SettingSlider, TabbedPage
from farmbot.guiparts.pickers import LevelTile, Picks, toggle_button
from farmbot.i18n import tr
from farmbot.look import MUTED

log = logging.getLogger("farmbot.gui")  # (its lines keep the name they had in gui.py)

UPGRADE_HELP = ("Spends full storages on the most expensive upgrades while builders are free. Off by default: "
                "it spends loot.")
ORDER_HELP = ("Top first: each takes what it can before the next. The arrows move one; the switch turns it off.")
FIRST_HELP = ("Then the rest. Army: camps, barracks, the laboratory and the like. Any: the most expensive of any kind. "
              "Off while buildings are picked below.")
ONLY_HELP = ("Pick buildings and put them in order: the first gets a builder first. None picked: any building.")
EQUIPMENT_HELP = ("Pick equipment and put it in order: the Blacksmith upgrades the first your ore covers. "
                  "None picked: any.")
RESEARCH_HELP = ("Pick units and put them in order: the laboratory researches the first it can pay for. "
                 "None picked: any.")


NO_BUILDERS = -1  # "Builders to use" at 0: upgrades keep none busy (0 itself means all but one)


class HomeVillageMixin:
    """The Home village page (a part of :class:`farmbot.gui.FarmbotWindow`)."""

    # ------------------------------------------------------------ settings pages
    def _home_village(self) -> TabbedPage:
        page = TabbedPage("home_village", "Home village", "Everything for farming the home village: which bases to "
                          "attack, how to attack them, and the chores in between.")
        page.tab("bases", "Bases to attack", "Amounts accept 500k, 1.5m or 1,500,000.", self._bases_tab)
        page.tab("attacking", "Attacking", build=_all(self._attacking_tab, self._attacking_end))
        page.tab("army", "Army", build=self._army_tab)
        page.tab("village", "Collecting", build=self._village_tab)
        page.tab("upgrades", "Upgrades", "Both spend loot, so both start off. Turn one on to see its options.",
                 _all(self._upgrades_tab, self._walls_tab))
        page.tab("clan", "Clan", build=self._clan_tab)
        return page

    def _bases_tab(self, page: Page) -> Pieces:
        loot = page.add(Group("Bases to attack"))
        w = SwitchButton()
        bind_switch(w)  # On/Off labels
        # Stored the other way round: "only look after the village" = not attacking.
        self._bind("search.maintain_only", Binding(lambda: not w.isChecked(), lambda v: w.setChecked(not v),
                                                   w.checkedChanged.connect, [w]))
        self._card(loot, "search.maintain_only", FIF.FLAG, "Attack bases",
                   "Off: it only collects, donates and looks after the village.", w)
        yield
        for kind, name in (("gold", "Gold"), ("elixir", "Elixir"), ("dark", "Dark elixir")):
            self.amount(loot, f"search.min_{kind}", icons.icon(kind, 28), f"At least this much {name.lower()}",
                        "Bases offering less are skipped. 0 ignores it.")
            yield
        for kind in ("gold", "elixir", "dark"):  # typed by you: kept from now on
            self.bindings[f"search.min_{kind}"].widgets[0].textEdited.connect(self._minimums_typed)
        self.suggested_switch = SwitchButton()
        bind_switch(self.suggested_switch)  # On/Off labels
        self.suggested_switch.setChecked(not self.config.search.minimums_by_hand)
        self.suggested_switch.checkedChanged.connect(self._suggested_switched)
        table = TransparentPushButton(FIF.VIEW, "See all")
        table.clicked.connect(self.show_suggested_table)
        self.suggested_card = self._card(loot, None, FIF.CERTIFICATE, "Suggested amounts", " ",
                                         self.suggested_switch, table)
        yield
        more = MoreCard(FIF.FILTER, "More search options", "Which bases to skip, and when to stop looking")
        _add_expanding(loot, more)
        yield
        self.switch(more, "search.match_any", FIF.FILTER, "Any one is enough",
                    "On: one amount above is enough. Off: a base must have them all.")
        yield
        self.number(more, "search.min_loot_reach", FIF.ZOOM_OUT, "Skip bases whose loot sits deep",
                    "How far out the loot must sit, from the middle (0%) to the edge (100%). 0%: off.",
                    "% out")
        yield
        self.share(more, "search.min_own_gold_share", icons.icon("gold", 28), "Don't search while my gold is below",
                   "A share of your gold storages: each Next costs gold. 0% always searches.",
                   "storage.gold", "gold")
        yield
        self.number(more, "search.max_searches", FIF.CANCEL, "Give up after",
                    "Bases skipped before it goes back to the village and starts over.", "bases")
        yield
        self.number_range(more, "search.lower_after", "search.lower_by", FIF.DOWN, "Lower the minimums after",
                          "A long search takes a little less, never under half the minimums; the next search "
                          "starts from them again. 0 bases never lowers them.", "% each time", "bases, by")
        yield
        self.switch(more, "search.sound_on_match", FIF.RINGER, "Sound on match",
                    "Beeps when it finds a base worth attacking.")
        yield
        self.shown_when("search.maintain_only", "search.min_gold", "search.min_elixir", "search.min_dark",
                        self.suggested_card, more, when=False)
        self.depends("search.lower_after", "search.lower_by")

    def _attacking_tab(self, page: Page) -> Pieces:
        saved = page.add(Group("Saved attacks"))
        self.setup_name = EditableComboBox()
        self.setup_name.setFixedWidth(200)
        self.setup_name.setPlaceholderText("Name a setup")
        load = PushButton(FIF.DOWNLOAD, "Load")
        load.setToolTip("Set every attack setting on this tab as the setup named here has them")
        load.clicked.connect(self._load_setup)
        keep = PushButton(FIF.SAVE, "Save")
        keep.setToolTip("Save this tab's attack settings under the name here (replacing one of that name)")
        keep.clicked.connect(self._save_setup)
        drop = TransparentPushButton(FIF.DELETE, "Delete")
        drop.clicked.connect(self._delete_setup)
        self._card(saved, None, FIF.BOOK_SHELF, "Attack setups",
                   "Save your attack settings under a name and load them later. Built-in strategies for each Town "
                   "Hall are listed too.", self.setup_name, load, keep, drop)
        yield
        self._show_setups()
        self.share_part = ComboBox()
        self.share_part.addItems(["Attack settings", "All settings"])
        self.share_part.setFixedWidth(160)
        copy_code = PushButton(FIF.COPY, "Copy code")
        copy_code.setToolTip("Copy a share code of these settings, to paste in Discord")
        copy_code.clicked.connect(self._copy_share_code)
        paste_code = PushButton(FIF.PASTE, "Paste code")
        paste_code.setToolTip("Load the settings of a share code you've copied")
        paste_code.clicked.connect(self._paste_share_code)
        history = PushButton(FIF.HISTORY, "History")
        history.setToolTip("Undo a copy, paste or setup load from the last 7 days")
        history.clicked.connect(self._show_settings_history)
        self._card(saved, None, FIF.SHARE, "Share codes",
                   "Settings as one line of text to share. Your emulator, alerts and storages never go in one.",
                   self.share_part, copy_code, paste_code, history)
        yield
        deploy = self.attack_group = page.add(Group("Your attack"))
        grid = QWidget()
        grid.setLayoutDirection(Qt.LayoutDirection.LeftToRight)  # laid out like the map, in any language
        g = QGridLayout(grid)
        g.setContentsMargins(0, 6, 0, 6)
        g.setSpacing(6)
        buttons = {}
        for side, (r, c, label) in {"nw": (0, 0, "Top left"), "ne": (0, 1, "Top right"),
                                    "sw": (1, 0, "Bottom left"), "se": (1, 1, "Bottom right")}.items():
            b = toggle_button(label)
            b.setFixedWidth(max(128, b.sizeHint().width() + 10))  # (a longer language: on, its text is bolder too)
            g.addWidget(b, r, c)
            buttons[side] = b
            yield
        grid.setMinimumHeight(g.sizeHint().height())  # not squeezed: Arabic's dots below the line need it
        self._bind("attack.sides", bind_toggles(buttons))
        self._card(deploy, "attack.sides", FIF.MOVE, "Deploy from",
                   "Laid out like the map. Troops spread over the sides you turn on.", grid)
        yield
        self.segments(deploy, "attack.placement", FIF.MARKET,
                      "Troops go",
                      "Spread: all round. Toward the loot: next to the biggest loot. By the base: picked "
                      "for each base.",
                      {"spread": "Spread", "loot": "Toward the loot", "layout": "By the base"}, width=120)
        self.switch(deploy, "attack.dark_run", Glyph.BOLT, "Dark elixir run",
                    "Lightning on the dark elixir drills, then troops toward the dark elixir storage. Bring "
                    "Lightning Spells.")
        yield
        self.count(deploy, "attack.dark_lightning", Glyph.BOLT, "Lightning on each drill",
                   "How many Lightning Spells each drill gets, all in one go. Low-level Lightning needs more.",
                   none="One at a time")
        self._explain("attack.dark_lightning", "All the way left, they go one at a time and stop once a drill gives no "
                      "more: slower, but an empty drill gets no more. What's left stays for the next battle.")
        self.switch(deploy, "attack.dark_leave", FIF.RETURN, "Leave after the drills",
                    "Ends the battle once the Lightning is down. Your army stays home, but the battle is usually lost. "
                    "With no Lightning dropped, the army attacks as usual.")
        self.shown_when("attack.dark_run", "attack.dark_lightning", "attack.dark_leave")
        yield
        self.switch(deploy, "attack.star_bonus", Glyph.TROPHY, "Earn the daily Star Bonus",
                    "Battles are fought for stars until the day's five Star Bonus stars are lit.")
        yield
        self.switch(deploy, "bot.learn_attacks", FIF.EDUCATION, "Learn from my battles",
                    "Tries small attack changes, one at a time, and uses what does better for your army.")
        self._explain("bot.learn_attacks", "In farming and Star Bonus battles only, up to 200 for each change. Your "
                      "settings here stay as they are. Never in wars, ranked battles, raids or Clan Games challenges.")
        yield
        self.unlearn_button = TransparentPushButton(FIF.RETURN, "Undo last")
        self.unlearn_button.setToolTip("Stop using the change learned last")
        self.unlearn_button.clicked.connect(self._unlearn_last)
        forget = TransparentPushButton(FIF.DELETE, "Forget all")
        forget.setToolTip("Forget everything learned with this account and start again")
        forget.clicked.connect(self._forget_learned)
        self.learned_card = self._card(deploy, None, FIF.HISTORY, "What it learned", " ", self.unlearn_button, forget)
        self.shown_when("bot.learn_attacks", self.learned_card)
        self._show_learned()
        yield
        more = self.more_battle = MoreCard(FIF.SETTING, "More battle options", "Waves, speeds, the red line and event rewards")
        self.switch(more, "redline.enabled", Glyph.CROSSHAIR, "Follow the red line",
                    "Along the thin boundary the game draws around a base.")
        yield
        self.switch(more, "zone.enabled", FIF.LAYOUT, "Otherwise go around the buildings",
                    "Where there's no red line. Off: along fixed lines at the map's edges.")
        yield
        self.segments(more, "attack.waves", FIF.ALIGNMENT, "Waves", "Split each troop type into this many waves.",
                      ["1", "2", "3"])
        yield
        self.speed(more, "attack.troop_speed", FIF.SPEED_HIGH, "Troop speed", "How quickly single troops go down.")
        yield
        self.speed(more, "attack.wave_speed", FIF.SPEED_MEDIUM, "Wave speed", "How quickly one wave follows another.")
        yield
        self.switch(more, "attack.speed_up", Glyph.FAST, "Play battles at 4x",
                    "Presses the 1x button as soon as it shows, while the army goes down.")

    def _learned_file(self) -> Path | None:
        """Where what was learned from this account's battles is kept (None: no farm folder yet)."""
        from farmbot import tuner

        try:
            return tuner.path_for(self.village_file(self.config.profiles.active or None))
        except Exception:  # no farm folder yet
            log.debug("Nothing learned to read yet", exc_info=True)
            return None

    def _show_learned(self) -> None:
        """What "Learn from my battles" is trying and what it learned."""
        from farmbot import tuner

        card = getattr(self, "learned_card", None)
        if card is None:  # (the tab isn't built yet: shown when it is)
            return
        path = self._learned_file()
        card.contentLabel.setText("\n".join(tuner.status(path, self.config)))
        self.unlearn_button.setEnabled(bool(tuner.wins(path, self.config)))
        card._fit_soon()

    def _unlearn_last(self) -> None:
        from farmbot import tuner

        path = self._learned_file()
        self._learned_changed("No longer used", path and tuner.undo_last(path, self.config))

    def _forget_learned(self) -> None:
        from farmbot import tuner

        path = self._learned_file()
        self._learned_changed("Forgotten", path and tuner.forget(path))

    def _learned_changed(self, title: str, put_back: Callable[[], None] | None) -> None:
        from farmbot import gui

        self._show_learned()
        if put_back:
            gui.undo_notice(title, lambda: (put_back(), self._show_learned()), self)

    def _army_tab(self, page: Page) -> Pieces:
        from farmbot import army

        yours = page.add(Group("Your army"))
        if army.ENABLED:
            yield from self._army_list_cards(yours)
        else:
            yield from self._army_recipe_cards(yours)
        yield from self._army_options(yours)

    def _army_recipe_cards(self, yours) -> Pieces:
        """The army by a saved recipe's name (until army.ENABLED), and a built-in setup's army while there is one."""
        self.text(yours, "attack.recipe", FIF.PEOPLE, "Army recipe",
                  "The name of a recipe saved in the game. Empty: uses the army you have now.", 200)
        yield
        self._explain("attack.recipe", "One of the game's saved recipes (Battle, Edit Army, Saved Recipes), by its "
                      "name: the bot makes it your army, and a setup keeps it. Empty: the army is left as it is.")
        clear_army = TransparentPushButton(FIF.DELETE, "Clear")
        clear_army.clicked.connect(self._clear_army)
        self.army_card = self._card(yours, None, FIF.PEOPLE, "Army", "", clear_army)
        self._show_army()
        yield

    def _army_options(self, yours) -> Pieces:
        heroes = MoreCard(FIF.CERTIFICATE, "Hero options", "Abilities, hero walks, the Grand Warden and Revive Spells")
        self.switch(yours, "attack.super_troops", FIF.ASTERISK, "Activate super troops",
                    "Before a battle, boosts the super troops in your army for 25,000 dark elixir each. Never "
                    "with a Super Potion or gems.")
        yield
        self.switch(yours, "attack.use_siege", FIF.CAR, "Use siege machines",
                    "Off: they stay in the bar, and so do your Clan Castle troops, which ride inside one.")
        yield
        self.switch(heroes, "attack.hero_abilities", Glyph.BOLT, "Use hero abilities",
                    "Fires each hero's special ability once during the battle.")
        yield
        self.number(heroes, "attack.hero_ability_delay", FIF.STOP_WATCH, "Use abilities after",
                    "Seconds after the heroes land.", "s")
        yield
        self.number(heroes, "attack.ability_health", FIF.HEART, "Or when health drops to",
                    "Fires a hero's ability once it's this hurt instead of after the time above. 0% uses the time.", "%")
        yield
        self.number(heroes, "attack.ability_max_wait", FIF.STOP_WATCH, "At the latest after",
                    "Heroes still unhurt by then fire anyway.", "s")
        yield
        self.shown_when("attack.hero_abilities", "attack.hero_ability_delay", "attack.ability_health",
                        "attack.ability_max_wait")
        self.segments(heroes, "attack.hero_walk", FIF.PEOPLE, "Hero walk",
                      "The Queen or the Royal Champion walks round the base first; the army follows her in.",
                      {"off": "Off", "queen": "Queen", "champion": "Champion"}, width=90)
        yield
        self.segments(heroes, "attack.warden_mode", FIF.PEOPLE, "Grand Warden",
                      "Flies with an air army, walks with a ground one. Off: as the game has him.",
                      {"auto": "Like the army", "ground": "Walks", "air": "Flies", "off": "Off"}, width=100)
        yield
        revive = QWidget()
        row = QHBoxLayout(revive)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        buttons = {}
        for key, name in (("king", "King"), ("queen", "Queen"), ("warden", "Warden"), ("champion", "Champion"),
                          ("prince", "Prince"), ("duke", "Duke")):
            b = toggle_button(name)
            b.setMinimumWidth(76)
            row.addWidget(b)
            buttons[key] = b
            yield
        self._bind("attack.revive_heroes", bind_toggles(buttons))
        self._card(heroes, "attack.revive_heroes", FIF.HEART, "Revive Spells bring back",
                   "Once a hero you pick falls, a Revive Spell brings them back, one spell each time. None "
                   "picked: whichever hero falls.", revive)
        yield
        self.number(heroes, "attack.walk_time", FIF.STOP_WATCH, "The army follows at most after",
                    "Seconds after she goes down; the army goes in sooner if she falls.", "s")
        yield
        self.number(heroes, "attack.walk_invisibility_health", FIF.HEART, "Invisibility from health",
                    "Once her health drops to this, Invisibility Spells keep her hidden, one after another.", "%")
        yield
        self.segments(heroes, "attack.walk_fox", FIF.HIDE, "Her Spirit Fox",
                      "Its level: it hides her every so often, and the spells fill the gaps between.",
                      {"off": "None", "1-4": "1-4", "5-9": "5-9", "10": "10"}, width=55)
        yield
        self.switch(heroes, "attack.walk_spear_early", FIF.SEND, "Rocket Spear ability at once",
                    "With the Rocket Spear, her ability fires as she goes in. Off: it waits for her last stand.")
        yield
        _add_expanding(yours, heroes)
        yield
        self.shown_when("attack.hero_walk", "attack.walk_time", "attack.walk_invisibility_health",
                        "attack.walk_fox", when=("queen", "champion"))
        self.shown_when("attack.hero_walk", "attack.walk_spear_early", when=("champion",))

        spells = MoreCard(FIF.BRUSH, "Spell options", "Which spells to cast, and where they land")
        _add_expanding(yours, spells)
        yield
        self.segments(spells, "attack.spells", Glyph.FLASK, "Spells to cast",
                      "Auto: every spell in the bar, each in its own way. Bat Spells only: the others stay in the bar.",
                      {"auto": "Auto", "bat": "Bat Spells only"}, width=112)
        yield
        self._explain("attack.spells", "Auto: every spell in the bar, each played its own way (Earthquakes on the "
                      "walls, Rage with the troops, a Heal when a hero is hurt). Bat Spells only: the others stay "
                      "in the bar.")
        self.switch(spells, "attack.unit_roles", Glyph.TARGET, "Tanks first, then damage",
                    "Plays each troop and spell for its role: tanks first, then damage, with healers and spells "
                    "where they help.")
        yield
        self.number(spells, "attack.quakes_per_spot", Glyph.TARGET, "Earthquakes on one spot",
                    "Earthquake Spells go this many at a time on one spot (4 open the walls there for the troops); "
                    "the rest on another spot.")
        yield
        self.segments(spells, "attack.quake_aim", Glyph.TARGET, "Earthquakes go",
                      "On the walls before the troops, round the middle after them, or in a ring for damage.",
                      {"path": "Way in", "spots": "Middle", "ring": "Ring"}, width=90)
        yield
        self._explain("attack.quake_aim", "Way in: on the walls before the troops go in. Middle: after the troops, "
                      "round the middle. Ring: one on a spot for damage, where the Totems go.")
        self.segments(spells, "attack.funnel", Glyph.SPREAD, "Funnel first",
                      "Troops or heroes clear the way in before the army, so it walks straight in.",
                      {"troops": "Troops", "heroes": "Heroes", "off": "Off"}, width=80)
        yield
        self.segments(spells, "attack.push_lead", Glyph.SPREAD, "Goes in first",
                      "Which goes first behind the Earthquakes: the troops or the heroes.",
                      {"quakes": "Troops", "heroes": "Heroes"}, width=100)
        yield
        self.shown_when("attack.spells", "attack.quakes_per_spot", "attack.quake_aim", "attack.funnel",
                        "attack.push_lead", when=("auto",))
        self.shown_when("attack.quake_aim", "attack.quakes_per_spot", when=("path", "spots"))
        self.shown_when("attack.quake_aim", "attack.funnel", "attack.push_lead", when="path")
        self.number(spells, "attack.totem_reach", Glyph.SPREAD, "Totem Spell distance",
                    "How far out they land, from the base's middle (0%) to the red line (100%).", "% out")
        yield
        self._explain("attack.totem_reach", "From the base's middle (0%) to the red line (100%), a little more or "
                      "less each time. Troops from every side: all round the base. From fewer: along those sides. "
                      "Ring Earthquakes too.")
        targets = ComboBox()
        self._bind("attack.lightning_target", bind_choice(targets, {
            "auto": "Automatic", "strongest": "The strongest one", **TARGET_TEXT}))
        targets.setMinimumWidth(190)
        self._card(spells, "attack.lightning_target", Glyph.BOLT, "Lightning goes for",
                   "The defense your Lightning Spells hit. They land at its corner, to hit what's beside it too.",
                   targets)
        yield
        self._explain("attack.lightning_target", "Automatic: COCFARM picks the spot. If the defense you pick isn't "
                      "found on a base, the strongest one found is hit instead.")
        self.switch(spells, "attack.zap_air_defenses", Glyph.BOLT, "Lightning on the Air Defenses",
                    "When farming: Lightning Spells destroy the Air Defenses before your army goes in, for an army "
                    "that flies. War and ranked attacks with an air army always do this. A defense picked above goes first.")
        yield
        self.switch(spells, "attack.rage_ahead", Glyph.TARGET, "Rage ahead of the troops",
                    "From one side: Rage and Haste Spells one at a time just ahead of the troops, not all at once.")
        yield
        self._explain("attack.rage_ahead", "When the army goes in from one side: Rage (and Haste) Spells one at a "
                      "time just ahead of the troops as they get there, each further in, not all at once round the "
                      "base.")
        self.segments(spells, "attack.spell_placement", Glyph.SPREAD, "Drop spells",
                      "One spot: every spell at once, on one spot. Spread: over the base.",
                      {"together": "One spot", "spread": "Spread"}, width=90)
        yield
        self.segments(spells, "attack.spell_spot", Glyph.TARGET, "Which spot",
                      "Middle: the centre of the base. Random: a new spot each battle, in the middle half.",
                      {"middle": "Middle", "random": "Random"}, width=90)
        yield
        self.shown_when("attack.spell_placement", "attack.spell_spot", when="together")

    def _attacking_end(self, page: Page) -> Pieces:
        end = self.battle_end = MoreCard(FIF.STOP_WATCH, "When to end the battle", " ")  # (its line says what's set: _show_battle_end)
        _add_expanding(self.attack_group, end)
        yield
        self.switch(end, "attack.end_when_full", FIF.HOME, "End when storages are full",
                    "Ends the battle once the loot fills your storages. Off: it keeps attacking.")
        yield
        self.switch(end, "attack.league_bonus", Glyph.TROPHY, "League bonus farming",
                    "Attacks every base, drops the whole army at once and leaves at the damage below, "
                    "for the full league bonus.")
        yield
        self.number(end, "attack.league_bonus_damage", FIF.COMPLETED, "Leave at this damage",
                    "Overall Damage to reach before leaving (70% pays the full league bonus).", "%")
        yield
        self.shown_when("attack.league_bonus", "attack.league_bonus_damage")
        self.number(end, "attack.end_at_damage", FIF.COMPLETED, "End at this damage",
                    "Overall Damage to end the battle at; what's earned is kept. 0: off.", "%")
        yield
        self.number(end, "attack.end_at_stars", Glyph.TROPHY, "End at this many stars",
                    "Stars to end the battle at (3 ends it by itself). 0: off.")
        yield
        # (league bonus farming leaves at its own damage: these don't apply then)
        self.shown_when("attack.league_bonus", "attack.end_at_damage", "attack.end_at_stars", when=False)
        self.switch(end, "attack.end_when_no_loot", FIF.RETURN, "Leave when the loot stops",
                    "Ends the battle early once no more loot is coming in.")
        yield
        self.number(end, "attack.no_loot_seconds", FIF.STOP_WATCH, "Leave after no loot for",
                    "Seconds without any loot before leaving.", "s")
        yield
        self.shown_when("attack.end_when_no_loot", "attack.no_loot_seconds")
        self.number(end, "attack.end_at_loot_share", FIF.COMPLETED, "Leave once this much loot is taken",
                    "Share of the base's loot to take before leaving. 0 waits for the rules above.", "%")
        yield

        # (only some special events have them)
        picks = {"left": "Left", "middle": "Middle", "right": "Right", "recommended": "Recommended"}
        for path, title in (("attack.reward_first", "First reward popup"),
                            ("attack.reward_second", "Second reward popup"),
                            ("attack.reward_final", "Final reward popup (100%)")):
            self.segments(self.more_battle, path, FIF.CHECKBOX, title,
                          "Event battles offer cards to pick: the one taken here (Recommended: the game's "
                          "thumbs-up). A troop picked is placed, a spell cast.",
                          picks, width=105)
            yield
        _add_expanding(self.attack_group, self.more_battle)

    FOLD_SAYS = 3  # settings named on a closed fold's line

    def _show_folds(self, form: dict[str, Any]) -> None:
        """Each fold's line: what's set in it other than usual, else what's in it."""
        if len(self.cards) != self._folds_of:  # (more settings made since)
            self._folds_of, self._in_folds = len(self.cards), {}
            for path, card in self.cards.items():
                fold = _fold_of(card)
                if fold is not None and fold is not getattr(self, "battle_end", None) and path in self.bindings:
                    self._in_folds.setdefault(fold, []).append(path)
        if self._usual is None:
            self._usual = form_values(Config())
        for fold, paths in self._in_folds.items():
            said, seen = [], set()
            for path in paths:
                card = self.cards[path]
                title = getattr(card, "titleLabel", None)
                if (str(form.get(path)) == str(self._usual.get(path)) or title is None or id(card) in seen
                        or getattr(card, "hidden_for", None)):
                    continue
                seen.add(id(card))
                value = _shown_value(self.bindings[path])
                said.append(f"{title.text()}: {value}" if value else title.text())
            line = "  ·  ".join(said[:self.FOLD_SAYS])
            more = len(said) - self.FOLD_SAYS
            if more > 0:
                line = tr(f"{line}  ·  and {more} more")
            if (line or fold.help_text) != fold.__dict__.get("said"):
                fold.said = line or fold.help_text
                fold.card.setContent(fold.said)

    def _show_battle_end(self, form: dict[str, Any]) -> None:
        """The line on the "When to end the battle" fold: what ends one, as set."""
        fold = getattr(self, "battle_end", None)
        if fold is None:
            return
        said = []
        if form.get("attack.league_bonus"):
            damage = form.get("attack.league_bonus_damage")
            said.append(tr(f"at {damage}% damage"))
        else:
            damage, stars = form.get("attack.end_at_damage"), form.get("attack.end_at_stars")
            if str(damage or 0) not in ("0", "0.0"):
                said.append(tr(f"at {damage}% damage"))
            if str(stars or 0) != "0":
                said.append(tr(f"at {stars} stars"))
        if form.get("attack.end_when_no_loot"):
            said.append(tr("when the loot stops"))
        share = form.get("attack.end_at_loot_share")
        if str(share or 0) not in ("0", "0.0"):
            said.append(tr(f"once {share}% of the loot is taken"))
        if form.get("attack.end_when_full"):
            said.append(tr("when storages are full"))
        ends = ", ".join(said)
        fold.card.setContent(tr(f"It ends early: {ends}") if said else "Every battle is fought to its end")

    def _village_tab(self, page: Page) -> Pieces:
        village = page.add(Group("Collecting"))
        self.switch(village, "bot.collect_resources", Glyph.COLLECT, "Collect resources",
                    "Empties full collectors between attacks.")
        yield
        self.switch(village, "bot.use_snacks", FIF.CAFE, "Use snacks and potions",
                    "Uses every item marked Use in the box left of Build.")
        yield
        when = MoreCard(FIF.SHOPPING_CART, "More collecting options", "Which collectors and when, the loot cart, gravestones and "
                        "Craft Event orders")
        self.toggle_row(when, Glyph.COIN_DROP, "Collectors", "Which kinds it empties.",
                        {"bot.collect_gold": "Gold", "bot.collect_elixir": "Elixir", "bot.collect_dark": "Dark",
                         "bot.collect_ice": "Ice"})
        self.number(when, "bot.collect_every", FIF.DATE_TIME, "Collect every",
                    "1 = every round (a round is an attack, or a wait with attacking off).", "rounds")
        yield
        self.number_range(when, "bot.collect_minutes_min", "bot.collect_minutes_max", FIF.STOP_WATCH,
                          "Also collect every", "The timer to use with attacking off. 0 to 0 = not by time.", "min")
        yield
        self._explain("bot.collect_minutes_min", "Minutes, picked at random each time, whatever the rounds say. With "
                      "attacking off, this is the timer to use. 0 to 0 = not by time.")
        self.switch(when, "bot.collect_on_start", FIF.PLAY, "Collect when it starts",
                    "The first round after Start empties the collectors.")
        yield
        self.switch(when, "bot.collect_after_break", FIF.CAFE, "Collect after a break",
                    "The first round after a break, or after the schedule's off hours, empties them too.")
        yield
        self.depends("bot.collect_resources", "bot.collect_gold", "bot.collect_elixir", "bot.collect_dark",
                     "bot.collect_ice", "bot.collect_every", "bot.collect_minutes_min", "bot.collect_minutes_max",
                     "bot.collect_on_start", "bot.collect_after_break")
        self.switch(when, "bot.collect_loot_cart", FIF.SHOPPING_CART, "Collect the loot cart",
                    "Empties the loot cart when it shows \"Collect\".")
        yield
        self.switch(when, "bot.craft_event", ICON_TOOLS, "Craft Event orders",
                    "Crafts every free order once a material is full, while the Crafting Station is there.")
        yield
        self._explain("bot.craft_event", "While the Crafting Station is in the village: once a material is full, "
                      "crafts every free order it can. Never Refresh, Trade or the Craft Pass.")
        self.switch(when, "bot.clear_gravestones", FIF.BROOM, "Clear gravestones",
                    "After someone attacks you, taps a gravestone once: that clears them all.")
        yield
        obstacle_help = "Targets ordinary obstacles and Gem Boxes. Seasonal decorations are unsupported."
        obstacles = FoldCard(FIF.BROOM, "Remove obstacles", obstacle_help)
        _add_expanding(village, obstacles)
        yield
        master = SwitchButton()
        master.setAccessibleName(tr("Remove obstacles"))
        master.setToolTip(obstacle_help)
        self._bind("bot.remove_obstacles", bind_switch(master))
        obstacles.addWidget(master)
        obstacles.card.expandButton.setAccessibleName(tr("Choose obstacle types"))
        choices = QGridLayout()
        choices.setContentsMargins(24, 8, 24, 12)
        elixir = "Uses elixir above the configured wall reserve."
        for index, (kind, label, reserve) in enumerate((
            ("trees", "Trees", elixir), ("bushes", "Bushes", elixir), ("trunks", "Trunks", elixir),
            ("mushrooms", "Mushrooms", "Uses 100 elixir above the configured wall reserve."),
            ("stones", "Stones", "Uses gold above the configured matchmaking reserve."),
            ("gem_boxes", "Gem Boxes", "Uses 1,000 elixir above the configured wall reserve."),
        )):
            box = CheckBox(label)
            reserve = tr(reserve)
            box.setToolTip(f"{reserve} Add local obstacle pictures in Settings → Pictures.")
            self._bind(f"bot.remove_{kind}", Binding(box.isChecked, box.setChecked, box.toggled.connect, [box]))
            choices.addWidget(box, index // 3, index % 3)
            yield
        obstacles.viewLayout.addLayout(choices)
        for path in ("bot.remove_obstacles", *(f"bot.remove_{kind}" for kind in (
                "trees", "bushes", "trunks", "mushrooms", "stones", "gem_boxes"))):
            self.fold_cards[path] = obstacles
        self.switch(village, "bot.collect_treasury", Glyph.CASTLE, "Collect the Clan Castle treasury",
                    "Collects the Clan Castle's treasury every few hours, unless the storages are full.")
        yield
        _add_expanding(village, when)
        yield
        reads = yield from self._storage_group(village, "home")
        yield
        self.switch(reads, "bot.read_village", FIF.DICTIONARY, "Read the village data once a day",
                    "Reads your Town Hall and buildings from the game's Data Export, once a day.")
        yield
        look = PushButton(FIF.VIEW, "Show")
        look.clicked.connect(self.show_village)
        self.village_card = self._card(reads, None, FIF.DOCUMENT, "Your village data",
                                       "What the game's export says: your Town Hall, buildings and army.", look)
        yield
        self._missing_pictures(page, "Collecting resources", "Collecting the loot cart")

    def _upgrades_tab(self, page: Page) -> Pieces:
        self._advice_panel(page)
        ups = page.add(Group("Upgrades"))
        self.switch(ups, "upgrade.enabled", FIF.UP, "Upgrade automatically", UPGRADE_HELP)
        yield
        self.upgrade_list = yield from self.priority(ups, "upgrade.order", "What to upgrade first",
                      ORDER_HELP,
                      {"pets": ("upgrade.pets", FIF.LEAF, "Pets", ("dark",)),
                       "hero": ("upgrade.heroes", Glyph.CROWN, "Heroes", ("elixir", "dark")),
                       "research": ("upgrade.lab", FIF.EDUCATION, "Research", ("elixir", "dark")),
                       "equipment": ("upgrade.equipment", ICON_TOOLS, "Hero equipment", ("ore",)),
                       "building": ("upgrade.buildings", FIF.HOME, "Buildings", ("gold", "elixir", "dark")),
                       "walls": ("walls.enabled", FIF.TILES, "Walls", ("gold", "elixir"))},
                      elsewhere=("walls",))
        yield
        self.builders_card = self._builders(
            ups, "upgrade.builders", "Builders upgrades may keep busy; the rest stay free for walls. "
                                     "Default: all but one.")
        yield
        self.switch(ups, "upgrade.town_hall", FIF.HOME_FILL, "Upgrade the Town Hall",
                    "First among the buildings, once gold is full. While it can't be (the game wants other "
                    "buildings built first), the next upgrade is started instead.")
        yield
        self._when_builders_busy(ups)
        exact = MoreCard(FIF.CHECKBOX, "Pick exact upgrades", "Only the buildings, research and equipment you choose, and plans by "
                         "Town Hall level")
        _add_expanding(ups, exact)
        yield
        self.segments(exact, "upgrade.first", FIF.PIN, "Buildings: this kind first",
                      FIRST_HELP,
                      {"none": "Any", "defense": "Defenses", "resource": "Resources", "army": "Army"}, width=90)
        yield
        from farmbot.tasks.row_names import HOME_BUILDINGS, HOME_EQUIPMENT, HOME_RESEARCH

        self.pickers = getattr(self, "pickers", {})
        # The time left on what's upgrading, kept current.
        self.busy_timer = QTimer(self)
        self.busy_timer.setInterval(60_000)
        self.busy_timer.timeout.connect(lambda: self._grey_done(self.current_village()))
        self.busy_timer.start()
        self.pickers["upgrade.only"] = yield from self._picker(exact, "upgrade.only", HOME_BUILDINGS, "Only these buildings",
                                                    ONLY_HELP, "buildings")
        yield
        self.pickers["upgrade.research_only"] = yield from self._picker(
            exact, "upgrade.research_only", HOME_RESEARCH, "Only this research", RESEARCH_HELP,
            "troops and spells", tiles=True)
        yield
        self._plans_card(exact)
        self.pickers["upgrade.equipment_only"] = yield from self._picker(
            exact, "upgrade.equipment_only", HOME_EQUIPMENT, "Only this equipment", EQUIPMENT_HELP, "equipment",
            tiles=True)
        yield
        helpers = MoreCard(FIF.DEVELOPER_TOOLS, "More upgrade options", "When to start, new buildings, the helpers and resting")
        _add_expanding(ups, helpers)
        yield
        self._start_amounts(helpers)
        self._amounts_card(helpers, "upgrade.reserve_", "0",
                           "{name}: never spend below this amount. Empty: all of it.",
                           FIF.SAVE, "Never spend below",
                           "Upgrades only get what's above these amounts, so some loot is always kept back. "
                           "Empty: all of it.")
        self.switch(helpers, "upgrade.new_buildings", FIF.ADD, "Build new buildings",
                    "Builds what your Town Hall has unlocked before upgrading, new walls included.")
        yield
        self.switch(helpers, "upgrade.wait_for_town_hall", Glyph.MOON, "Rest while the Town Hall upgrades",
                    "With nothing left to upgrade, closes the game until the Town Hall upgrade is done.")
        yield
        self.switch(helpers, "upgrade.apprentice", FIF.PEOPLE, "Put the Builder's Apprentice to work",
                    "Puts him on the upgrade with the most time left. Nothing is paid.")
        yield
        self.switch(helpers, "upgrade.lab_assistant", FIF.EDUCATION, "Put the Lab Assistant to work",
                    "Puts him on the research with the most time left. Nothing is paid.")
        yield
        self.shown_when("upgrade.enabled", "upgrade.order", "upgrade.builders", "upgrade.town_hall", exact, helpers)
        # (the builder base's upgrades use it too)
        self.shown_when(("upgrade.enabled", "builder.upgrade"), "upgrade.wake_up")
        self.depends("upgrade.only", "upgrade.first", when=[])  # (picked buildings: no kind goes first)
        self.depends("upgrade.buildings", "upgrade.only")
        self.depends("upgrade.lab", "upgrade.research_only")
        self.depends("upgrade.equipment", "upgrade.equipment_only")
        # (the tab's note on missing pictures: after the walls, below)

    def _walls_tab(self, page: Page) -> Pieces:
        walls = page.add(Group("Walls"))
        self.switch(walls, "walls.enabled", FIF.TILES, "Upgrade walls with spare loot",
                    "Between attacks, as many of the cheapest walls as the spare loot covers. Off by default: "
                    "it spends loot.")
        yield
        more = MoreCard(FIF.LAYOUT, "More wall options", "Gold or elixir, full storages only, and saving up for a builder")
        self.segments(more, "walls.use", FIF.TAG, "Pay with", "Which resource may go on walls.",
                      {"gold": "Gold", "elixir": "Elixir", "both": "Either"}, width=90)
        yield
        self.share(walls, "walls.keep_gold", icons.icon("gold", 28), "Keep this much gold",
                   "A share of your gold storages; walls get only what's above it, and never the gold searching "
                   "needs.", "storage.gold", "gold")
        yield
        self.share(walls, "walls.keep_elixir", icons.icon("elixir", 28), "Keep this much elixir",
                   "A share of your elixir storages; walls get only what's above it.", "storage.elixir",
                   "elixir")
        yield
        self.switch(more, "walls.only_when_full", FIF.SAVE, "Only when storage is full",
                    "Spends gold or elixir on walls only once its storages are full.")
        yield
        self.number(more, "walls.save_minutes", FIF.STOP_WATCH, "Save for a builder about to finish",
                    "While an upgrade ends within this time, walls only take from full storages. 0: off.", "min")
        yield
        _add_expanding(walls, more)
        yield
        self.shown_when("walls.enabled", "walls.keep_gold", "walls.keep_elixir", more)
        self._missing_pictures(page, "Upgrading walls", "Upgrades")

    def _amounts_card(self, group, prefix: str, empty: str, tip: str, icon, title: str, help_text: str) -> None:
        """One card with an amount per resource (``prefix`` + gold/elixir/dark);
        ``tip``: each field's tooltip, with {name} for the resource's."""
        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        paths = []
        for kind, name in (("gold", "Gold"), ("elixir", "Elixir"), ("dark", "Dark elixir")):
            path = prefix + kind
            sign = IconWidget(icons.icon(kind, 28))
            sign.setFixedSize(20, 20)
            sign.setToolTip(name)
            edit = LineEdit()
            edit.setFixedWidth(118)
            edit.setAlignment(Qt.AlignRight)
            edit.setPlaceholderText(empty)
            edit.setToolTip(tip.format(name=name))
            self._bind(path, bind_line(with_commas(edit)))
            if paths:
                row.addSpacing(10)
            row.addWidget(sign)
            row.addWidget(edit)
            paths.append(path)
        card = self._card(group, paths[0], icon, title, help_text, box)
        for path in paths[1:]:
            self.cards[path] = card

    def _stop_amounts(self, group) -> None:
        """When to stop: a target per resource, on one card (empty: none)."""
        self._amounts_card(group, "bot.stop_at_", "no target",
                           "{name}: stop once you have this much (e.g. 8m). Empty: no target.",
                           FIF.ACCEPT, "When you have this much",
                           "Stop once every amount you filled in is reached (e.g. 8m gold for an upgrade). "
                           "Empty: no target.")

    def _start_amounts(self, group) -> None:
        """When upgrades may start: one card, a field per resource ("when
        full" while empty)."""
        self._amounts_card(group, "upgrade.start_", "when full",
                           "{name}: start upgrading at this amount (e.g. 4m). Empty: once it's full.",
                           FIF.SPEED_HIGH, "Start sooner",
                           "Start upgrading once a resource reaches an amount (e.g. 4m), so builders don't wait "
                           "for a full storage. Empty: when it's full.")

    # ------------------------------------------------------------ what to upgrade next (farmbot/advice.py)
    def _advice_panel(self, page: Page) -> None:
        card = SimpleCardWidget()
        layout = QVBoxLayout(card)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(8)
        top = QHBoxLayout()
        top.addWidget(StrongBodyLabel("Recommended next"))
        top.addStretch(1)
        self.advice_pick = PushButton(FIF.CHECKBOX, "Pick these for the bot")
        self.advice_pick.setToolTip("Adds the buildings and research named here to Only these buildings and "
                                    "Only this research below")
        self.advice_pick.clicked.connect(self._pick_advice)
        top.addWidget(self.advice_pick)
        layout.addLayout(top)
        self.advice_text = BodyLabel("")
        self.advice_text.setWordWrap(True)
        self.advice_text.setTextFormat(Qt.RichText)
        layout.addWidget(self.advice_text)
        self.advice_note = _muted(CaptionLabel(""))
        self.advice_note.setWordWrap(True)
        layout.addWidget(self.advice_note)
        page.add(card)
        self.advice = None
        self._show_advice(self.current_village())

    def _show_advice(self, village) -> None:
        if not hasattr(self, "advice_text"):
            return
        import html
        import time

        from farmbot import advice

        try:
            path = upgradable.path_for(self.village_file(self.config.profiles.active or None))
        except Exception:  # no farm folder yet
            log.debug("No Build list survey to read yet", exc_info=True)
            path = None
        found = advice.recommend(village, path, time.time(),
                                 research_wanted=tuple(self.config.upgrade.research_only or ()))
        self.advice = found
        lines = [f"<b>{html.escape(t.title)}</b><br><span style='color:{MUTED}'>{html.escape(t.why)}</span>"
                 for t in found.tips]
        self.advice_text.setText("<br><br>".join(lines) if lines else
                                 "Nothing stands out: every builder and the Laboratory are busy, and no "
                                 "building is behind the others." if village else "")
        self.advice_text.setVisible(bool(lines) or village is not None)
        self.advice_note.setText(found.note)
        self.advice_note.setVisible(bool(found.note))
        self.advice_pick.setEnabled(bool(found.picks or found.research))

    def _picker(self, group, path: str, groups: dict[str, tuple[str, ...]], title: str, help_text: str,
                what: str, tiles: bool | Callable[[str], TogglePushButton] = False, counted: bool = False,
                empty: str = "", order_hint: str = "The first goes first. Drag to change it.",
                icon=FIF.CHECKBOX) -> Iterator[None]:
        """Things to pick, as chips, one group at a time (a tab each, saying
        how many are picked in it, and All and None), beside their order: a
        card that folds away, its header saying what's picked. ``what``:
        what they are ("buildings"), for the header. ``tiles``: each a
        :class:`LevelTile` (its level shown) rather than a plain chip, or
        what it makes for a name. ``counted``: each pick says how many go
        (see :class:`Picks`). ``empty``: what nothing picked means, if not
        "any of them". Switched off, the card is greyed out and folded away.
        Gives back its :class:`Picks` (``yield from``: made in pieces)."""
        card = FoldCard(icon, title)
        _add_expanding(group, card)
        yield
        card.viewLayout.setContentsMargins(48, 10, 24, 16)
        card.viewLayout.setSpacing(6)
        card.viewLayout.addWidget(_muted(_wrapping(CaptionLabel(help_text))))
        # The groups' tabs over it all (narrow windows: the chips beside the order still fit).
        # Too wide for the card (six heroes in a small window), each tab says only its last
        # word ("King"), and All and None go on a row of their own under the tabs.
        head = QHBoxLayout()
        head.setContentsMargins(0, 6, 0, 0)
        tabs = SegmentedWidget()
        head.addWidget(tabs)
        head.addStretch(1)
        pair_box = QWidget()
        pair_row = QHBoxLayout(pair_box)
        pair_row.setContentsMargins(0, 0, 0, 0)
        pair = []
        for label in ("All", "None"):
            b = TransparentPushButton(label)
            b.setFixedHeight(28)
            b.setToolTip(f"{label} of this group")
            pair_row.addWidget(b)
            pair.append(b)
        head.addWidget(pair_box)
        card.viewLayout.addLayout(head)
        under = QHBoxLayout()  # (All and None, when they don't fit beside the tabs)
        under.setContentsMargins(0, 0, 0, 0)
        under.addStretch(1)
        card.viewLayout.addLayout(under)
        short = {h: h.split()[-1] for h in groups}
        if len(set(short.values())) < len(short):  # (two would read the same)
            short = {h: h for h in groups}
        narrow = {"tabs": False, "pair": False}
        columns = QHBoxLayout()
        columns.setContentsMargins(0, 4, 0, 0)
        columns.setSpacing(20)
        left = QVBoxLayout()
        left.setSpacing(10)
        columns.addLayout(left, 1)
        card.viewLayout.addLayout(columns)
        pages: dict[str, QWidget] = {}
        flows: dict[str, Wrapping] = {}
        for heading in groups:
            chips = QWidget()
            flow = Wrapping(chips)
            flow.setContentsMargins(0, 0, 0, 0)
            flow.setHorizontalSpacing(6)
            flow.setVerticalSpacing(6)
            left.addWidget(chips)
            pages[heading] = chips
            flows[heading] = flow
        left.addStretch(1)
        yield

        def make_chips() -> Pieces:
            """The chips, a hundred or so: made when the card first opens (it's
            closed until then), as making them held the tab up for most of a second."""
            made: dict[str, TogglePushButton] = {}
            for heading, names in groups.items():
                for name in names:
                    if callable(tiles):
                        b = tiles(name)
                    elif tiles:
                        b = LevelTile(name)
                    else:
                        b = toggle_button(name)
                        b.setFixedHeight(30)
                    flows[heading].addWidget(b)
                    b.show()  # (a flow doesn't, once it's in view itself)
                    made[name] = b
                    yield
            picks.add_buttons(made)
            show_only(only["names"])
        shown = {"group": next(iter(groups))}
        only: dict[str, set[str] | None] = {"names": None}
        # The order, beside the chips: seen while picking.
        panel = SimpleCardWidget()
        panel.setFixedWidth(290 if counted else 250)  # (room for each row's count)
        right = QVBoxLayout(panel)
        right.setContentsMargins(12, 10, 12, 12)
        right.setSpacing(4)
        right.addWidget(StrongBodyLabel("Order"))
        right.addWidget(_muted(_wrapping(CaptionLabel(order_hint))))
        order = ListWidget()
        order.setDragDropMode(ListWidget.InternalMove)
        right.addWidget(order)
        none_yet = _muted(_wrapping(CaptionLabel(f"{empty}." if empty else f"Nothing picked yet: any of the {what}.")))
        right.addWidget(none_yet)
        right.addStretch(1)
        columns.addWidget(panel, 0, Qt.AlignTop)
        yield

        def fit() -> None:
            if card.isExpand:
                card._adjustViewSize()
                _refit(card)

        def resized() -> None:
            none_yet.setVisible(order.isHidden())
            fit()

        # Once the order's new height is laid out, the card again: measured as the order
        # changes, it was a row short and the order's last row was cut off at its bottom.
        _on_resize(panel, fit)

        def show_group(heading: str) -> None:
            shown["group"] = heading
            for name, chips in pages.items():
                chips.setVisible(name == heading)
            resized()

        picks = Picks({}, order, resized, known=[n for names in groups.values() for n in names], counted=counted)
        picks.card = card

        def show_only(names: set[str] | None) -> None:
            """Only these picks' chips shown (None: all), and only the groups
            with one of them: what the player hasn't unlocked (a hero not
            had, a troop not yet researched) isn't offered."""
            only["names"] = None if names is None else set(names)
            picks.hidden = set() if names is None else {n for n in picks.known if n not in names}
            # Each group's flow holds only its shown chips (a hidden one in it would leave a gap).
            for heading, names_ in groups.items():
                flow = flows[heading]
                while flow.count():
                    flow.takeAt(0)
                for name in names_:
                    b = picks.buttons.get(name)
                    if b is not None:
                        b.setVisible(name not in picks.hidden)
                        if name not in picks.hidden:
                            flow.addWidget(b)
            open_ = [h for h, ns in groups.items() if any(n not in picks.hidden for n in ns)]
            for heading in groups:
                tabs.items[heading].setVisible(heading in open_)
            if open_ and shown["group"] not in open_:
                tabs.setCurrentItem(open_[0])
            show_group(shown["group"] if shown["group"] in open_ or not open_ else open_[0])
            for flow in flows.values():
                flow.invalidate()
            counted()  # (fewer tabs shown may fit at full length)

        picks.show_only = show_only
        card.fill = make_chips
        card.fill_soon = self._fill_soon
        self.fill_later.append(card)

        def labelled() -> None:
            chosen = set(picks.names())
            for heading, names in groups.items():
                n = len(chosen.intersection(names))
                label = short[heading] if narrow["tabs"] else heading
                tabs.items[heading].setText(f"{label} ({n})" if n else label)
                tabs.items[heading].setToolTip(heading if label != heading else "")

        def counted() -> None:
            """The tabs' labels (each saying how many are picked in it), as
            short as the card's width needs, and All and None beside them or under."""
            margins = card.viewLayout.contentsMargins()
            room = card.width() - margins.left() - margins.right()
            if room <= 0:
                labelled()
                return
            # One step as the window narrows: the tabs shorten while All and None stay beside
            # them; only if even short tabs don't leave room do All and None go under them.
            beside = 12 + pair_box.sizeHint().width()
            for want in (False, True):
                narrow["tabs"] = want
                labelled()
                if tabs.sizeHint().width() + beside <= room:
                    break
            wrap = tabs.sizeHint().width() + beside > room
            if wrap != narrow["pair"]:
                narrow["pair"] = wrap
                (under if wrap else head).addWidget(pair_box)
                fit()

        last_width = {"w": -1}

        def resized_card() -> None:
            """A new width: the labels for it, then the card's height once the chips have
            rewrapped (narrower, they take more rows: the last ones were cut off). Not on
            its height: that changes every frame as it opens and closes."""
            if card.width() == last_width["w"]:
                return
            last_width["w"] = card.width()
            counted()
            QTimer.singleShot(0, fit)

        _on_resize(card, resized_card)
        for heading in groups:
            tabs.addItem(heading, heading, lambda _=False, h=heading: show_group(h))  # (the click passes True first)  # (the click passes True first)
        tabs.setCurrentItem(shown["group"])
        show_group(shown["group"])
        for b, on in zip(pair, (True, False)):
            b.clicked.connect(lambda _=False, on=on: picks.pick(groups[shown["group"]], on))
        picks.callbacks.append(counted)
        binding = picks.binding
        binding.widgets.extend([*pair, tabs])
        picks.extra.extend(pair)
        binding.after_set(counted)

        def summary(names: list[str]) -> str:
            if not names:
                return f"None picked: {empty[0].lower() + empty[1:]}" if empty else f"None picked: any of the {what}"
            if counted:  # entries: "1 Super Wizard" → "Super Wizard (1 at most)"
                from farmbot.castle import parse_entry

                said = []
                for entry in names[:4]:
                    name, count = parse_entry(entry) or (entry, None)
                    said.append(name if count is None else f"{name} ({count} at most)")
                more = f" and {len(names) - 4} more" if len(names) > 4 else ""
                return f"{len(names)} picked, first to last: {', '.join(said)}{more}"
            open_ = [n for n in names if n not in picks.done]
            if not open_:
                return f"{len(names)} picked, with nothing left to upgrade of them for now: none upgraded"
            listed = ", ".join(f"{i}. {n}" for i, n in enumerate(names[:4], 1))
            more = f" and {len(names) - 4} more" if len(names) > 4 else ""
            gone = f" ({len(names) - len(open_)} with nothing left)" if len(open_) < len(names) else ""
            return f"{len(names)} picked, first to last: {listed}{more}{gone}"

        wrapped = _summarised(binding, card.card, summary=summary)

        def enable(on: bool) -> None:
            """Off (its kind of upgrade, or upgrades, switched off): greyed
            out and folded, the arrow too; back as it was once on again."""
            picks.enable(on)
            if not on and card.isExpand:
                card.setExpand(False)
            card.setEnabled(on)

        wrapped._enable = enable
        self._bind(path, wrapped)
        self.fold_cards[path] = card
        picks.on_done.append(lambda: card.card.setContent(summary(picks.names())))
        return picks

    def _builders(self, group, path: str, help_text: str) -> Card:
        """How many builders upgrades may keep busy: a slider up to the
        village's builders, shown once the village data says how many there
        are. All but one (0, kept as 0 so it follows a new hut) by default."""
        from farmbot.tasks.upgrade import builder_limit

        slider = SettingSlider(Qt.Horizontal)
        slider.setFixedWidth(180)
        shown = StrongBodyLabel("")
        shown.setFixedWidth(90)
        state = {"value": 0, "total": 0}

        def show() -> None:
            total = state["total"]
            if not total:
                return
            slider.blockSignals(True)  # (a new range isn't a change of the setting)
            slider.setRange(0, total)  # (from 0: "1 of 2" sits midway, not at the very start)
            slider.setValue(builder_limit(total, state["value"]))
            slider.blockSignals(False)
            shown.setText(f"{slider.value()} of {total}")

        def moved(v: int) -> None:
            total = state["total"]
            if total:
                state["value"] = 0 if v == builder_limit(total, 0) else v or NO_BUILDERS
                shown.setText(f"{v} of {total}")

        def set_value(v) -> None:
            state["value"] = int(v or 0)
            show()

        def set_total(total: int) -> None:
            state["total"] = total
            show()
            _show_card(card, total > 1, "builders")  # (one builder: nothing to choose)

        slider.valueChanged.connect(moved)  # (before the window's own handler: the value is set first)
        _OffFader(slider, shown)  # greyed out while what it depends on is off
        self._bind(path, Binding(lambda: state["value"], set_value, slider.valueChanged.connect, [slider, shown]))
        card = self._card(group, path, FIF.PEOPLE, "Builders to use", help_text, slider, shown)
        card.set_total = set_total
        _show_card(card, False, "builders")  # until the village data is read
        return card
