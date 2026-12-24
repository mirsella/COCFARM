"""The Builder base: its page and its part of the Dashboard."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, CaptionLabel, FluentIcon as FIF, SimpleCardWidget

from farmbot import icons
from farmbot.glyphs import Glyph
from farmbot.guiparts.cards import _add_expanding, MoreCard
from farmbot.guiparts.home_village import ORDER_HELP, UPGRADE_HELP
from farmbot.guiparts.looks import _heading, _muted, _short, tabular, tint, to_pixmap
from farmbot.guiparts.pages import _all, Group, Page, Pieces, TabbedPage
from farmbot.look import GOOD, MUTED, SUBTLE


class BuilderBaseMixin:
    """The Builder base page (a part of :class:`farmbot.gui.FarmbotWindow`)."""

    def _builder_dashboard(self) -> QWidget:
        """Builder base mode, in one card: the battle's stage, this session's
        builder loot (big, in its colours), the counts, and the last battle."""
        panel = QWidget()
        box = QVBoxLayout(panel)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(12)
        card = SimpleCardWidget()
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 12, 18, 14)
        layout.setSpacing(10)
        header = QHBoxLayout()
        header.addWidget(_heading("Builder battle"))
        header.addSpacing(8)
        self.bb_stage = QLabel("")
        self.bb_stage.setAlignment(Qt.AlignCenter)
        header.addWidget(self.bb_stage, 0, Qt.AlignVCenter)
        header.addStretch(1)
        layout.addLayout(header)
        self._bb_stage("Waiting")

        self.bb_value: dict[str, QLabel] = {}
        self.bb_note: dict[str, QLabel] = {}
        self.bb_empty = _muted(BodyLabel("Loot and battle counts appear after the first battle."))
        self.bb_empty.setWordWrap(True)
        layout.addWidget(self.bb_empty)
        self.bb_loot = QWidget()  # shown from the first battle, in the empty line's place
        loot = QHBoxLayout(self.bb_loot)
        loot.setContentsMargins(0, 0, 0, 0)
        loot.setSpacing(24)
        for key, name in (("gold", "Builder gold"), ("elixir", "Builder elixir")):
            figure, value, note = self._loot_figure(key, name)
            self.bb_value[key], self.bb_note[key] = value, note
            loot.addWidget(figure, 1)
        loot.addStretch(1)  # (two resources: the same columns as the home village's three)
        layout.addWidget(self.bb_loot)
        layout.addWidget(self._divider())
        row = QHBoxLayout()
        row.setSpacing(24)
        for key, name in (("battles", "Battles"), ("runtime", "Running for"), ("cart", "Elixir cart"),
                          ("walls", "Walls upgraded")):
            metric, value, note = self._metric(name)
            note.setWordWrap(True)  # four share the row: "Off (Builder base → Upgrades)" wraps, not cut short
            self.bb_value[key], self.bb_note[key] = value, note
            row.addWidget(metric, 1, Qt.AlignTop)  # (a wrapped note: the headings stay in line)
        layout.addLayout(row)
        self.bb_last = QWidget()
        last_box = QVBoxLayout(self.bb_last)
        last_box.setContentsMargins(0, 0, 0, 0)
        last_box.setSpacing(10)
        last_box.addWidget(self._divider())
        last = QHBoxLayout()
        last.setSpacing(16)
        head = _muted(CaptionLabel("Last battle"))
        last.addWidget(head, 0, Qt.AlignTop)
        text = QVBoxLayout()
        text.setSpacing(0)
        self.bb_value["last"] = tabular(BodyLabel("—"))
        self.bb_note["last"] = _muted(CaptionLabel(""))
        for label in (self.bb_value["last"], self.bb_note["last"]):
            label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            text.addWidget(label)
        last.addLayout(text, 1)
        last_box.addLayout(last)
        layout.addWidget(self.bb_last)
        box.addWidget(card)
        self.bb_value["runtime"].setText("—")
        self.bb_session = {"gold": 0, "elixir": 0, "battles": 0, "second": 0, "walls": 0}
        self._bb_show({})
        self.bb_view = QLabel()
        self.bb_view.setAlignment(Qt.AlignCenter)
        self.bb_view.setToolTip("The result screen of the last builder battle.")
        self.bb_view.hide()
        box.addWidget(self.bb_view)
        return panel

    def _bb_stage(self, text: str) -> None:
        colours = {"Waiting": (MUTED, SUBTLE), "First base": ("#ffffff", "#c2410c"),
                   "Second base": ("#0b2e13", GOOD), "Done": ("#0b2e13", GOOD)}
        fg, bg = colours.get(text, (MUTED, SUBTLE))
        self.bb_stage.setText(text)
        tint(self.bb_stage, fg, f"background: {bg}; border-radius: 11px; padding: 3px 12px; font-weight: 600;")

    def _bb_show(self, battle: dict) -> None:
        """Update the builder panel; ``battle`` is the Bot's report on one battle (or empty)."""
        s = self.bb_session
        if battle:
            s["battles"] += 1
            s["second"] += battle.get("stages", 0) >= 2
            s["walls"] += battle.get("walls", 0)
            gained = battle.get("gained")
            if gained:
                s["gold"] += gained.gold
                s["elixir"] += gained.elixir
        played = bool(s["battles"])
        self.bb_empty.setVisible(not played)  # one line until there's something to show
        self.bb_loot.setVisible(played)
        self.bb_last.setVisible(played)
        for key in ("gold", "elixir"):
            self.bb_value[key].setText(_short(s[key]) if played else "—")
            self.bb_note[key].setText("Gained this session")
        self.bb_value["battles"].setText(f"{s['battles']:,}")
        self.bb_note["battles"].setText(f"Second base reached {s['second']}×" if s["battles"] else "")
        if battle:
            mins, secs = divmod(int(battle.get("seconds", 0)), 60)
            gained = battle.get("gained")
            self.bb_value["last"].setText(("Both bases" if battle.get("stages", 0) >= 2 else "First base only")
                                          + f"  ·  {mins}m {secs:02d}s")
            self.bb_note["last"].setText(f"Gained gold {gained.gold:+,} · elixir {gained.elixir:+,}" if gained
                                         else "Gain unknown: the resource bar couldn't be read.")
            if battle.get("screen") is not None:
                self.bb_view.setPixmap(to_pixmap(battle["screen"]).scaled(760, 320, Qt.KeepAspectRatio,
                                                                          Qt.SmoothTransformation))
                self.bb_view.show()
            cart_in = battle.get("cart_in")
            self.bb_value["cart"].setText("Collected" if battle.get("cart") else
                                          f"In {cart_in} battle{'s' if cart_in != 1 else ''}" if cart_in is not None else "Off")
        else:
            self.bb_value["last"].setText("—")
            self.bb_note["last"].setText("How far it got, how long it took, and what it brought in.")
            self.bb_value["cart"].setText("—" if self.config.builder.collect_cart else "Off")
        self.bb_note["cart"].setText(f"Every {self.config.builder.cart_every_min}"
                                     + (f"-{self.config.builder.cart_every_max}"
                                        if self.config.builder.cart_every_max != self.config.builder.cart_every_min else "")
                                     + " battles" if self.config.builder.collect_cart else "Turn it on: Builder base → Collecting")
        self.bb_value["walls"].setText(f"{s['walls']:,}")
        self.bb_note["walls"].setText("This session" if self.config.builder.walls else "Off (Builder base → Upgrades)")

    def _builder_base(self) -> TabbedPage:
        page = TabbedPage("builder_base", "Builder base", "Builder battles: pick Builder base as the Village on the Dashboard "
                          "to play them. An all Night Witch army works best.")
        page.tab("attacking", "Attacking", build=self._builder_attack_tab)
        page.tab("village", "Collecting", build=self._builder_village_tab)
        page.tab("upgrades", "Upgrades", "Both spend loot, so both start off. Turn one on to see its options.",
                 _all(self._builder_upgrades_tab, self._builder_walls_tab))
        return page

    def _builder_attack_tab(self, page: Page) -> Pieces:
        deploy = page.add(Group("Your attack"))
        corner = self.segments(deploy, "builder.corner", FIF.MOVE, "Go in from",
                               "Auto picks the map corner farthest from the enemy buildings.",
                               {"auto": "Auto", "left": "Left", "top": "Top", "right": "Right"}, width=80)
        yield
        corner.controls[0].setLayoutDirection(Qt.LayoutDirection.LeftToRight)  # Left, Top, Right as on the map
        self.segments(deploy, "builder.drop_distance", FIF.MOVE, "Drop point",
                      "Far: out at the map's edge, so troops walk longer first (witches summon more bats). "
                      "Near: just off the buildings.",
                      {"close": "Near", "far": "Far"}, width=80)
        self.switch(deploy, "builder.use_hero", Glyph.CROWN, "Hero goes first", "Off: troops only.")
        yield
        self.segments(deploy, "builder.first_hero", Glyph.CROWN, "First hero",
                      "The hero for the first base. Keep: whichever is set in the game.",
                      {"any": "Keep", "machine": "Battle Machine", "copter": "Battle Copter"}, width=120)
        yield
        self.switch(deploy, "builder.second_base", FIF.SYNC, "Attack the second base too",
                    "Off: ends the battle once the first base falls, a minute sooner (the second base's stars are given up).")
        yield
        more = MoreCard(FIF.SETTING, "More battle options", "Hero swap, abilities, timing, and when to end the battle")
        _add_expanding(deploy, more)
        yield
        self.switch(more, "builder.switch_hero", FIF.ROTATE, "Switch hero when hurt",
                    "Before a base, swaps to your other builder hero if this one's health is low.")
        yield
        self.number(more, "builder.switch_below", FIF.HEART,
                    "Switch below", "Hero health that triggers the swap.", "%")
        yield
        self.number(more, "builder.troop_delay", FIF.STOP_WATCH, "Troops follow after",
                    "Seconds after the hero lands.", "s")
        yield
        self.speed(more, "builder.troop_speed", FIF.SPEED_HIGH, "Troop speed",
                   "How quickly the troops go down, one after another.")
        yield
        self.shown_when("builder.use_hero", "builder.first_hero")
        self.depends("builder.use_hero", "builder.troop_delay", "builder.switch_hero")
        self.depends("builder.switch_hero", "builder.switch_below")

        self.switch(more, "builder.hero_ability", Glyph.BOLT, "Hero ability",
                    "Fired whenever the three charge bars over its card are full (and by the game when it's "
                    "about to die).")
        yield
        self.switch(more, "builder.troop_abilities", Glyph.BOLT, "Troop abilities",
                    "Taps the cards of troops still on the field, a few at a time. A Power P.E.K.K.A.'s waits until she's down to half health.")
        yield
        self.number(more, "builder.hero_ability_after", FIF.STOP_WATCH, "If the bars can't be seen",
                    "Fires the hero's ability once this many seconds after the hero lands instead.", "s")
        yield
        self.depends("builder.hero_ability", "builder.hero_ability_after")
        self.number(more, "builder.ability_delay", FIF.STOP_WATCH, "Between taps",
                    "Seconds from one round of troop ability taps to the next.", "s")
        yield
        self.number(more, "builder.ability_batch", FIF.ALBUM, "Cards per tap",
                    "How many troop cards are tapped together.")
        yield
        self.depends("builder.troop_abilities", "builder.ability_delay", "builder.ability_batch")

        self.switch(more, "builder.speed_up", Glyph.FAST, "Play battles at 4x",
                    "Presses the 1x button whenever it shows.")
        yield
        self.number(more, "builder.stage_delay", FIF.STOP_WATCH, "Wait before the second base",
                    "Seconds after the first base falls, while the second loads.", "s")
        yield
        self.depends("builder.second_base", "builder.stage_delay")
        self.number(more, "builder.end_at_damage", FIF.COMPLETED, "End at this damage",
                    "Overall Damage of both bases together (up to 200%) to end at; what's earned is kept. 0: off.",
                    "%")
        yield
        self.number(more, "builder.end_at_stars", Glyph.TROPHY, "End at this many stars",
                    "Stars to end at: up to 3 a base, 6 in all. 0: off.")
        yield
        self.switch(more, "builder.return_home_after", FIF.AIRPLANE, "Sail home when the bot stops",
                    "Ends in the home village rather than the builder base.")

    def _builder_village_tab(self, page: Page) -> Pieces:
        loot = page.add(Group("Collecting"))
        self.switch(loot, "builder.collect_resources", Glyph.COLLECT,
                    "Collect the gold mines, elixir collectors and gem mine",
                    "Looks over both bases, so it takes a trip to the second base and back.")
        yield
        self.switch(loot, "builder.remove_obstacles", FIF.BROOM, "Remove obstacles",
                    "Once a day, on both bases: trees, roots and ponds, paid with gold or elixir above the "
                    "walls' reserves. Never gems.")
        yield
        more = MoreCard(FIF.SHOPPING_CART, "More collecting options", "How often, the elixir cart and the Clock Tower's boost")
        _add_expanding(loot, more)
        yield
        self.number(more, "builder.collect_minutes", FIF.DATE_TIME, "Collect every",
                    "Time since the last collection. 0 = before each battle. Always the first battle after Start.",
                    "min")
        yield
        self.depends("builder.collect_resources", "builder.collect_minutes")
        self.switch(more, "builder.collect_cart", FIF.SHOPPING_CART, "Collect the elixir cart",
                    "The cart by the dock that holds your defense rewards.")
        yield
        self.number_range(more, "builder.cart_every_min", "builder.cart_every_max", FIF.DATE_TIME, "Collect the cart every",
                          "A random number of battles in this range each time.",
                          "battles")
        yield
        self.depends("builder.collect_cart", "builder.cart_every_min", "builder.cart_every_max")
        self.switch(more, "builder.clock_tower", FIF.SPEED_HIGH, "Use the Clock Tower's free boost",
                    "Whenever its clock shows (once a day). Never the Boost that uses a magic item.")
        yield
        yield from self._storage_group(loot, "builder")

    def _builder_upgrades_tab(self, page: Page) -> Pieces:
        ups = page.add(Group("Upgrades"))
        self.switch(ups, "builder.upgrade", FIF.UP, "Upgrade automatically",
                    UPGRADE_HELP)
        yield
        yield from self.priority(ups, "builder.upgrade_order", "What to upgrade first",
                      ORDER_HELP,
                      {"research": ("builder.upgrade_lab", FIF.EDUCATION, "Research", ("elixir",)),
                       "hero": ("builder.upgrade_heroes", Glyph.CROWN, "Heroes", ("elixir",)),
                       "building": ("builder.upgrade_buildings", FIF.HOME, "Buildings", ("gold", "elixir")),
                       "walls": ("builder.walls", FIF.TILES, "Walls", ("gold", "elixir"))},
                      elsewhere=("walls",))
        yield
        self.builder_builders_card = self._builders(
            ups, "builder.upgrade_builders", "Builder base builders upgrades may keep busy; the rest stay free. "
                                             "Default: all but one.")
        yield
        more = MoreCard(FIF.DEVELOPER_TOOLS, "More upgrade options", "Which buildings go first, and unlocking B.O.B")
        _add_expanding(ups, more)
        yield
        self.segments(more, "builder.upgrade_first", FIF.PIN, "Buildings: this kind first",
                      "Then the rest. Army: camps, barracks, the laboratory and the like. Any: the most expensive "
                      "of any kind.",
                      {"none": "Any", "defense": "Defenses", "resource": "Resources", "army": "Army"}, width=90)
        yield
        self.switch(more, "builder.toward_bob", FIF.PEOPLE, "Work toward B.O.B",
                    "Upgrades what B.O.B, the home village's 6th builder, still needs before anything else.")
        yield
        self._explain("builder.toward_bob", "Upgrades what B.O.B, the home village's 6th builder, still needs first: "
                      "B.O.B Control, a defense to level 9, a troop to 18, heroes to 45 levels together (heroes even "
                      "if they're off above). Gear Ups are yours to do. Nothing changes once B.O.B is unlocked.")
        self.shown_when("builder.upgrade", "builder.upgrade_order", more, "builder.upgrade_builders")

    def _builder_walls_tab(self, page: Page) -> Pieces:
        walls = page.add(Group("Walls"))
        self.switch(walls, "builder.walls", FIF.TILES, "Upgrade walls with spare loot",
                    "Before each battle, as many of the cheapest walls as the spare loot covers. Off by default: "
                    "it spends loot.")
        yield
        self.segments(walls, "builder.walls_use", FIF.TAG, "Pay with", "Which resource may go on walls.",
                      {"gold": "Gold", "elixir": "Elixir", "both": "Either"}, width=90)
        yield
        self.share(walls, "builder.walls_keep_gold", icons.icon("gold", 28), "Keep this much gold",
                   "A share of your gold storages; walls get only what's above it.",
                   "storage.builder_gold", "gold")
        yield
        self.share(walls, "builder.walls_keep_elixir", icons.icon("elixir", 28), "Keep this much elixir",
                   "A share of your elixir storages; walls get only what's above it.",
                   "storage.builder_elixir", "elixir")
        yield
        self.shown_when("builder.walls", "builder.walls_use", "builder.walls_keep_gold", "builder.walls_keep_elixir")
        self._missing_pictures(page, "Builder base upgrades", "Upgrades")
