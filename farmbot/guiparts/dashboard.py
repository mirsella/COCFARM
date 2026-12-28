"""The Dashboard."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import (BodyLabel, CaptionLabel, FluentIcon as FIF, PlainTextEdit, PrimaryPushButton, ProgressBar,
                            PushButton, SimpleCardWidget, SubtitleLabel)

from farmbot.guiparts.cards import Wrapping
from farmbot.guiparts.log_panel import _LogLinks, _Watcher, LOG_LINES, LOG_MIN
from farmbot.guiparts.looks import _heading, _muted, RESOURCE_COLOURS, RESOURCES, tabular, tint
from farmbot.guiparts.pages import Group, Page
from farmbot.look import GOOD, LINE, MUTED, PET, WARN


class DashboardMixin:
    """The Dashboard (a part of :class:`farmbot.gui.FarmbotWindow`)."""

    # ------------------------------------------------------------ dashboard
    @staticmethod
    def _divider(vertical: bool = False) -> QFrame:
        line = QFrame()
        if vertical:
            line.setFixedWidth(1)
        else:
            line.setFixedHeight(1)
        tint(line, None, lambda: f"background: {LINE}; border: none;")
        return line

    @staticmethod
    def _metric(title: str, colour: Any = None, value: str = "0") -> tuple[QWidget, QLabel, QLabel]:
        """A number with a small heading over it and a note under it: no card,
        for sharing one."""
        box = QWidget()
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        head = _muted(CaptionLabel(title))
        if colour is not None:
            tint(head, colour)
        number = tabular(SubtitleLabel(value))
        note = _muted(CaptionLabel(""))
        for label in (head, number, note):
            label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            layout.addWidget(label)
        return box, number, note

    @staticmethod
    def _loot_figure(key: str, title: str) -> tuple[QWidget, QLabel, QLabel]:
        """An amount of one resource, big and in its colour, with a bar of the
        colour beside it: the Dashboard's loot, readable across the room."""
        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        bar = QFrame()
        bar.setFixedWidth(4)
        tint(bar, None, lambda: f"background: {RESOURCE_COLOURS[key]}; border-radius: 2px;")
        row.addWidget(bar)
        column = QVBoxLayout()
        column.setSpacing(0)
        head = CaptionLabel(title)
        tint(head, RESOURCE_COLOURS[key], "font-weight: 600;")
        value = tabular(SubtitleLabel("—"))
        font = value.font()
        font.setPixelSize(30)
        font.setWeight(QFont.DemiBold)
        value.setFont(font)
        note = _muted(CaptionLabel(""))
        for label in (head, value, note):
            label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            column.addWidget(label)
        row.addLayout(column, 1)
        return box, value, note

    def _scout_card(self) -> SimpleCardWidget:
        """The base on screen next to what it holds, and whether it's attacked."""
        card = SimpleCardWidget()
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 12, 18, 14)
        layout.setSpacing(10)
        header = QHBoxLayout()
        header.addWidget(_heading("Base being scouted"))
        header.addStretch(1)
        self.total_note = _muted(CaptionLabel(""))
        header.addWidget(self.total_note)
        header.addSpacing(8)
        self.verdict = QLabel("")
        self.verdict.setAlignment(Qt.AlignCenter)
        self.verdict.setMinimumWidth(150)
        self._verdict("wait")
        header.addWidget(self.verdict)
        layout.addLayout(header)

        loot = QHBoxLayout()  # gold, elixir and dark elixir side by side, big enough to read across the room
        loot.setSpacing(24)
        self.loot_value: dict[str, QLabel] = {}
        self.loot_note: dict[str, QLabel] = {}
        for key, name in RESOURCES:
            box, value, note = self._loot_figure(key, name)
            loot.addWidget(box, 1)
            self.loot_value[key], self.loot_note[key] = value, note
        layout.addLayout(loot)
        return card

    def _upgrades_card(self) -> SimpleCardWidget:
        """Builders: what each village's builders and laboratories have under
        way and the time left (from the village data), a column each, and
        B.O.B's four tasks under them while he's being unlocked. Hidden while
        the village data shows nothing of either."""
        card = SimpleCardWidget()
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 12, 18, 14)
        layout.setSpacing(10)
        header = QHBoxLayout()
        header.addWidget(_heading("Builders"))
        header.addStretch(1)
        self.upgrades_read = _muted(CaptionLabel(""))
        header.addWidget(self.upgrades_read)
        layout.addLayout(header)
        self.upgrades_body = QVBoxLayout()
        self.upgrades_body.setSpacing(10)
        layout.addLayout(self.upgrades_body)
        self._upgrades_shown: tuple | None = None
        self.upgrades_timer = QTimer(self)
        self.upgrades_timer.timeout.connect(self._show_upgrades)
        self.upgrades_timer.start(60_000)  # (the times left)
        card.hide()
        return card

    # (a column's colour: builders in gold's, research in elixir's, pets their own)
    VILLAGE_DATA_OLD = 26 * 3600  # (the village data is read once a day while the bot runs)
    UPGRADE_COLOURS = {"builders": RESOURCE_COLOURS["gold"], "lab": RESOURCE_COLOURS["elixir"], "pets": PET}

    def _upgrade_group(self, group: Any) -> QWidget:
        """One village's builders, or one laboratory: a bar of its colour, its
        name (and how many builders are busy), then each upgrade with its time left.
        The Laboratory & Pet House: each name in its own colour, and the bar
        fading from the first to the second when both have something under way
        (the Laboratory's rows are listed first)."""
        colour = self.UPGRADE_COLOURS.get
        tones = [colour(s, RESOURCE_COLOURS["gold"]) for s in (group.parts or (group.slot,))]
        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        bar = QFrame()
        bar.setFixedWidth(4)
        if len(tones) > 1:
            tint(bar, None, lambda: "background: qlineargradient(x1:0, y1:0, x2:0, y2:1, "
                                    f"stop:0 {tones[0]}, stop:1 {tones[-1]}); border-radius: 2px;")
        else:
            tint(bar, None, lambda: f"background: {tones[0]}; border-radius: 2px;")
        row.addWidget(bar)
        column = QVBoxLayout()
        column.setSpacing(4)
        head = QHBoxLayout()
        head.setSpacing(0)
        names = group.title.split(" & ")
        slots = group.slots if len(group.slots) == len(names) else (group.slot,) * len(names)
        for n, (name, slot) in enumerate(zip(names, slots)):
            if n:
                head.addWidget(_muted(CaptionLabel("\u00a0&\u00a0")))
            title = CaptionLabel(name)
            tint(title, colour(slot, RESOURCE_COLOURS["gold"]), "font-weight: 600;")
            head.addWidget(title)
        head.addStretch(1)
        if group.busy:
            head.addWidget(_muted(CaptionLabel(f"{group.busy[0]}/{group.busy[1]} busy")))
        column.addLayout(head)
        for name, left in group.rows:
            line = QHBoxLayout()
            line.setSpacing(8)
            label = BodyLabel(name)
            label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            label.setToolTip(name)
            line.addWidget(label, 1)
            line.addWidget(tabular(_muted(CaptionLabel(left))), 0, Qt.AlignRight)
            column.addLayout(line)
        if group.busy:
            free = group.busy[1] - group.busy[0]
            if free:
                column.addWidget(_muted(CaptionLabel(f"{free} free" if group.rows else "All free")))
        column.addStretch(1)
        row.addLayout(column, 1)
        return box

    def _bob_row(self, progress: Any) -> QWidget:
        """B.O.B, the home village's 6th builder, while he's being unlocked:
        how many of his four tasks are done, on a bar, then each task with how
        far it is (a tick once done; the game's wording when pointed at), on
        as many lines as they need."""
        from farmbot import bob

        box, first = QWidget(), QWidget()
        flow = Wrapping(box)
        flow.setContentsMargins(0, 0, 0, 0)
        flow.setHorizontalSpacing(20)
        flow.setVerticalSpacing(6)
        row = QHBoxLayout(first)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(14)
        flow.addWidget(first)
        head = _muted(CaptionLabel("Unlock B.O.B (6th builder)"))
        row.addWidget(head)
        bar = ProgressBar()
        bar.setRange(0, 4)
        bar.setValue(progress.done)
        bar.setFixedWidth(90)
        row.addWidget(bar)
        row.addWidget(_muted(CaptionLabel(f"{progress.done} of 4")))
        for name, have, need, tip in (
                ("Gear Ups", progress.gear_ups, bob.GEAR_UPS,
                 f"Do {bob.GEAR_UPS} Gear Ups in the home village (by hand: COCFARM doesn't)"),
                ("Best troop: level", progress.troop, bob.TROOP_LEVEL,
                 f"Upgrade any Builder Base troop to level {bob.TROOP_LEVEL}"),
                ("Best defense: level", progress.defense, bob.DEFENSE_LEVEL,
                 f"Upgrade any Builder Base defense to level {bob.DEFENSE_LEVEL}"),
                ("Heroes' levels", progress.heroes, bob.HERO_TOTAL,
                 f"Get the Builder Base heroes' levels to {bob.HERO_TOTAL} added up")):
            label = tabular(CaptionLabel(f"{name} {min(have, need)} of {need}"))
            label.setToolTip(tip)
            if have >= need:
                label.setText("\u2713 " + label.text())
                tint(label, GOOD, "font-weight: 600;")
            else:
                _muted(label)
            flow.addWidget(label)
        return box

    def _show_upgrades(self) -> None:
        from datetime import datetime

        from farmbot import bob, tracker

        if not hasattr(self, "upgrades_card"):
            return
        village = self.current_village()
        now = datetime.now().timestamp()
        groups = tracker.groups(village, now, idle=True)
        progress = bob.progress(village)
        shown = (tuple(groups), progress, village.timestamp if village else None)
        if shown == self._upgrades_shown:
            return
        self._upgrades_shown = shown
        while self.upgrades_body.count():
            item = self.upgrades_body.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        if groups:
            grid_box = QWidget()
            grid = QGridLayout(grid_box)
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setHorizontalSpacing(24)
            grid.setVerticalSpacing(14)
            for n, group in enumerate(groups):
                grid.addWidget(self._upgrade_group(group), n // 3, n % 3, Qt.AlignTop)
            for n in range(3):
                grid.setColumnStretch(n, 1)
            self.upgrades_body.addWidget(grid_box)
        if progress is not None:
            if groups:
                self.upgrades_body.addWidget(self._divider())
            self.upgrades_body.addWidget(self._bob_row(progress))
        when = datetime.fromtimestamp(village.timestamp) if village and village.timestamp else None
        old = when is not None and now - village.timestamp > self.VILLAGE_DATA_OLD
        if when is None:
            self.upgrades_read.setText("")
        elif old:  # (read once a day while the bot runs: an older reading may show builders free that aren't)
            self.upgrades_read.setText(f"Village data from {when:%a %d %b}: start the bot to read it again")
        else:
            self.upgrades_read.setText(f"Village data from {when:%a %d %b, %H:%M}")
        tint(self.upgrades_read, WARN if old else MUTED)
        self.upgrades_card.setVisible(bool(groups) or progress is not None)

    def _session_card(self) -> SimpleCardWidget:
        """Bases seen, attacks, time, loot gained and the last attack, in one card."""
        card = SimpleCardWidget()
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 12, 18, 12)
        layout.setSpacing(8)
        header = QHBoxLayout()
        header.addWidget(_heading("This session"))
        header.addStretch(1)
        self.town_hall_label = _muted(CaptionLabel(""))
        header.addWidget(self.town_hall_label)
        header.addSpacing(16)
        self.resources_label = _muted(CaptionLabel(""))
        header.addWidget(self.resources_label)
        layout.addLayout(header)

        # The loot gained first and biggest (what the bot is for), the counts under it.
        loot = QHBoxLayout()
        loot.setSpacing(24)
        self.gained_value: dict[str, QLabel] = {}
        self.gained_today: dict[str, QLabel] = {}
        for key, name in RESOURCES:
            box, value, note = self._loot_figure(key, f"{name.split()[0]} gained")
            value.setText("0")
            box.setToolTip(f"{name} gained this session (under it: today, from the attack history)")
            self.gained_value[key], self.gained_today[key] = value, note
            loot.addWidget(box, 1)
        layout.addLayout(loot)
        layout.addWidget(self._divider())
        row = QHBoxLayout()
        row.setSpacing(24)
        self.stat_value: dict[str, QLabel] = {}
        self.stat_note: dict[str, QLabel] = {}
        for key, name in (("bases", "Bases seen"), ("attacks", "Attacks"), ("runtime", "Running for")):
            box, value, note = self._metric(name)
            self.stat_value[key], self.stat_note[key] = value, note
            row.addWidget(box, 1)
        self.stat_value["runtime"].setText("—")
        layout.addLayout(row)
        self.gained_note = _muted(CaptionLabel(""))  # today's total: at the end of the last attack's row
        self.gained_note.setAlignment(Qt.AlignRight | Qt.AlignTop)
        self._show_today()

        layout.addWidget(self._divider())
        last = QHBoxLayout()
        last.setSpacing(16)
        head = _muted(CaptionLabel("Last attack"))
        last.addWidget(head, 0, Qt.AlignTop)
        text = QVBoxLayout()
        text.setSpacing(0)
        self.last_attack = tabular(BodyLabel("None yet"))
        self.last_attack_note = _muted(CaptionLabel("What the base offered, how much was taken, and what you "
                                                    "gained."))
        for label in (self.last_attack, self.last_attack_note):
            label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            text.addWidget(label)
        last.addLayout(text, 1)
        last.addWidget(self.gained_note, 0, Qt.AlignTop)
        layout.addLayout(last)
        return card

    def _home(self) -> Page:
        page = Page("home", "Dashboard", "What COCFARM is doing right now, and what it has earned.")
        self.status_card = page.add(self._status_panel())

        farm = self.farm_group = page.add(Group("What to do"))
        self._mode_card(farm)
        self.segments(farm, "bot.mode", FIF.HOME, "Village",
                      "Auto switch: one until its storages are full, then the other.",
                      {"home": "Home village", "builder": "Builder base", "auto": "Auto switch"}, width=120)
        self.segments(farm, "bot.auto_first", FIF.PIN, "Start with",
                      "The village Auto switch farms first. It stops once both villages' storages (picked under "
                      "How it plays → When to stop) are full.",
                      {"home": "Home village", "builder": "Builder base"}, width=130)
        self.shown_when("bot.mode", "bot.auto_first", when="auto")
        # What it's set to look for and fight with, each a click from where it's set.
        look, fight = PushButton(FIF.EDIT, "Change"), PushButton(FIF.EDIT, "Change")
        look.clicked.connect(lambda: self.show_page("Home village", "bases"))
        fight.clicked.connect(lambda: self.show_page("Home village", "army"))
        self.loot_row = self._card(farm, None, FIF.SEARCH, "Loot to look for", " ", look)
        self.army_row = self._card(farm, None, FIF.PEOPLE, "Army", " ", fight)
        self.shown_when("bot.mode", self.loot_row, self.army_row, when=("home", "auto"))
        # The builder panel is shorter than the page: keep this group from stretching into the gap.
        farm.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        # Builders above the battle's cards, so the scouting, the session and the log stay together.
        self.upgrades_card = page.add(self._upgrades_card())
        # Home village panel; a builder base panel replaces it in builder mode.
        self.home_panel = QWidget()
        home = QVBoxLayout(self.home_panel)
        home.setContentsMargins(0, 0, 0, 0)
        home.setSpacing(16)
        page.add(self.home_panel)
        self.builder_panel = self._builder_dashboard()
        page.add(self.builder_panel)
        self.scout_card = self._scout_card()
        self.scout_card.hide()  # (while it plays: _show_big_buttons)
        home.addWidget(self.scout_card)
        home.addWidget(self._session_card())

        details = QHBoxLayout()
        details.addWidget(_heading("Step-by-step log"))
        self.error_count = 0
        self.error_ticker = QLabel()
        self.error_ticker.setToolTip("Errors in the step-by-step log since COCFARM was opened (Clear starts again). "
                                     "To report one: Settings → Help.")
        details.addSpacing(8)
        details.addWidget(self.error_ticker, 0, Qt.AlignVCenter)
        self._show_error_count()
        details.addStretch(1)
        self.details_button = PushButton(FIF.VIEW, "Show the step-by-step log")
        self.details_button.setToolTip("Every step the bot takes, with times: useful when something goes wrong")
        self.details_button.clicked.connect(self._toggle_details)
        clear = PushButton(FIF.DELETE, "Clear")
        clear.clicked.connect(self._clear_log)
        self.clear_log_button = clear
        details.addWidget(self.details_button)
        details.addWidget(clear)
        page.layout_.addLayout(details)
        self.log_view = PlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMinimumHeight(LOG_MIN)
        self.log_view.setMaximumBlockCount(LOG_LINES)  # (a day's run held it all: 500 MB at 50,000 lines)
        mono = QFont("Cascadia Mono")
        mono.setStyleHint(QFont.Monospace)
        mono.setPointSize(9)
        self.log_view.setFont(mono)
        self.log_view.setPlaceholderText("Nothing yet. Press Start (F5) and each step will appear here.")
        self.log_links = _LogLinks(self.log_view, self.go_to_setting)
        page.add(self.log_view)
        self._show_details(False)
        # The window resized, or a panel above the log grew, shrank or swapped: fit the log again.
        watcher = _Watcher(page, (QEvent.Resize, QEvent.Show, QEvent.Hide), self._fit_log_soon)
        for widget in (page.viewport(), self.home_panel, self.builder_panel):
            widget.installEventFilter(watcher)
        # The status panel above grows and shrinks as its text wraps: keep the watched view still.
        page.verticalScrollBar().rangeChanged.connect(self._keep_watch_view)
        anchor = _Watcher(page, (QEvent.Resize,), self._hold_watch_view)
        for widget in (self.status_card, self.farm_group):
            widget.installEventFilter(anchor)
        page.viewport().installEventFilter(_Watcher(page, (QEvent.Wheel,), self._stop_watching))
        page.verticalScrollBar().actionTriggered.connect(self._stop_watching)
        return page

    def _toggle_details(self) -> None:
        self._show_details(self.log_view.isHidden())
        if not self.log_view.isHidden():
            self._stop_watching()
            page = self.pages["Dashboard"]
            QTimer.singleShot(0, page, lambda: (self._fit_log(), page.bring_in(self.log_view)))

    def _show_details(self, on: bool) -> None:
        self.log_view.setVisible(on)
        self.clear_log_button.setVisible(on)
        self.details_button.setText("Hide the log" if on else "Show the step-by-step log")
        if on:
            self._fit_log_soon()

    def _status_panel(self) -> QWidget:
        """The "what's happening" panel: what the bot does now or will do,
        a line each. The title bar has the state and Start; a strip down the
        left in the state's colour reads from across the room."""
        card = SimpleCardWidget()
        card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)  # as tall as its text, never stretched
        layout = QHBoxLayout(card)
        layout.setContentsMargins(20, 18, 24, 18)
        layout.setSpacing(18)
        self.state_strip = QFrame()
        self.state_strip.setFixedWidth(4)
        layout.addWidget(self.state_strip)
        self.big_state = QLabel("")  # (the state's word: the title bar shows it)
        self.big_state.hide()
        layout.addWidget(self.big_state)
        text = QVBoxLayout()
        text.setSpacing(4)
        text.addStretch(1)
        self.big_headline = SubtitleLabel("")
        self.big_headline.setWordWrap(True)
        self.big_hint = CaptionLabel("")  # (before Start: "Press Start (F5)", beside the title)
        tint(self.big_hint, MUTED)
        self.big_hint.hide()
        top = QHBoxLayout()
        top.addWidget(self.big_headline, 1)
        top.addWidget(self.big_hint, 0, Qt.AlignRight | Qt.AlignVCenter)
        text.addLayout(top)
        # Before Start, what it will do: a short heading over each thing, side by side.
        self.big_facts = QWidget()
        facts = QHBoxLayout(self.big_facts)
        facts.setContentsMargins(0, 8, 0, 0)
        facts.setSpacing(24)
        self.big_fact: list[tuple[QWidget, QLabel, QLabel]] = []
        for _ in range(4):
            box = QWidget()
            column = QVBoxLayout(box)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(2)
            name, what = _muted(CaptionLabel("")), BodyLabel("")
            what.setWordWrap(True)
            for label in (name, what):
                label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                column.addWidget(label)
            facts.addWidget(box, 1, Qt.AlignTop)
            self.big_fact.append((box, name, what))
        self.big_facts.hide()
        text.addWidget(self.big_facts)
        self.big_detail = BodyLabel("")
        self.big_detail.setWordWrap(True)
        self.big_detail.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        text.addWidget(self.big_detail)
        self.big_trouble = BodyLabel("")
        self.big_trouble.setWordWrap(True)
        tint(self.big_trouble, WARN)
        self.big_trouble.hide()
        text.addWidget(self.big_trouble)
        for w in (self.big_headline, self.big_detail, self.big_trouble):
            w.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        text.addStretch(1)
        layout.addLayout(text, 1)
        buttons = QVBoxLayout()
        buttons.setSpacing(8)
        buttons.addStretch(1)
        self.big_primary = PrimaryPushButton("")
        self.big_primary.setMinimumWidth(150)
        self.big_primary.clicked.connect(self._big_primary_clicked)
        self.big_secondary = PushButton("")
        self.big_secondary.setMinimumWidth(150)
        self.big_secondary.clicked.connect(self._big_secondary_clicked)
        buttons.addWidget(self.big_primary)
        buttons.addWidget(self.big_secondary)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        return card
