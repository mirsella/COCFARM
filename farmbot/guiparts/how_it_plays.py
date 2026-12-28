"""The How it plays page: like a person, the hours, when to stop."""

from __future__ import annotations

import re
from typing import Any

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QWidget
from qfluentwidgets import BodyLabel, CaptionLabel, FluentIcon as FIF, PushButton, SimpleCardWidget, StrongBodyLabel

from farmbot import icons
from farmbot.glyphs import Glyph
from farmbot.guiparts.bindings import bind_toggles
from farmbot.guiparts.cards import _add_expanding, Card, FitCard, MoreCard
from farmbot.guiparts.looks import tint
from farmbot.guiparts.pages import Group, Page, Pieces, TabbedPage
from farmbot.guiparts.pickers import toggle_button
from farmbot.human import HABITS
from farmbot.look import BAD, MUTED
from farmbot.timings import cost, duration, Timings


def timings_phases(village: str) -> list[str]:
    from farmbot.timings import PHASES
    return list(PHASES[village])


class HowItPlaysMixin:
    """The How it plays page (a part of :class:`farmbot.gui.FarmbotWindow`)."""

    HABIT_ICONS = {"tap_spread": "MOVE", "tap_hold": "STOP_WATCH", "waits": "HISTORY", "swipes": "SCROLL",
                   "curved_swipes": "SCROLL", "chore_order": "ROTATE", "odd_hours": "DATE_TIME",
                   "battle_rhythm": "MUSIC", "look_at_bases": "VIEW", "result_pause": "STARS",
                   "end_spread": "STOP_WATCH", "scout_look": "ZOOM", "fatigue": "HISTORY",
                   "offline_breaks": "POWER_BUTTON", "uneven_days": "CALENDAR", "distracted": "CAFE",
                   "browse": "VIEW", "near_misses": "FILTER", "few_sides": "TILES",
                   "hold_deploy": "FINGERPRINT"}

    def _how_it_plays(self) -> TabbedPage:
        page = TabbedPage("how_it_plays", "How it plays", "The hours it may play, when it stops by itself, and how much "
                          "like a person it plays.")
        page.tab("hours", "Hours & breaks", build=self._hours_tab)
        page.tab("stop", "When to stop", build=self._stop_tab)
        page.tab("person", "Like a person", build=self._like_a_person)
        return page

    def _like_a_person(self, page: Page) -> Pieces:
        top = page.add(Group("Like a person"))
        self.switch(top, "human.enabled", FIF.FINGERPRINT, "Play like a person",
                    "Small habits that make it tap, wait and fight less like a machine. Off: the same way every time, "
                    "as fast as it can.")
        yield
        self.habit_cards: dict[str, Card] = {}
        choose = MoreCard(FIF.CHECKBOX, "Choose the habits", "Turn on the ones you want: taps and swipes, in the village, in battles")
        _add_expanding(top, choose)
        yield
        for group, title in (("touch", "Taps, waits and swipes"), ("village", "Village"), ("battle", "Battles")):
            yield from self._habits(choose, group, title)
        times = MoreCard(FIF.STOP_WATCH, "How much time they add", "A round with and without the habits, part by part")
        _add_expanding(top, times)
        yield
        # A round's time, part by part: without the habits, what the ones on
        # add, and with them; for each village.
        self.human_tables: dict[str, dict[str, tuple[QLabel, QLabel, QLabel, QLabel]]] = {}
        self.human_notes: dict[str, QLabel] = {}
        self._timings: Timings | None = None
        for village, name in (("home", "Home village: one round"), ("builder", "Builder base: one round")):
            card = SimpleCardWidget()
            grid = QGridLayout(card)
            grid.setContentsMargins(20, 14, 20, 14)
            grid.setHorizontalSpacing(24)
            grid.setVerticalSpacing(6)
            grid.addWidget(StrongBodyLabel(name), 0, 0)
            for col, head in enumerate(("Without habits", "Added", "With these"), start=1):
                label = CaptionLabel(head)
                tint(label, MUTED)
                grid.addWidget(label, 0, col, Qt.AlignRight)
            rows = {}
            for r, phase in enumerate(timings_phases(village) + ["total"], start=1):
                kind = StrongBodyLabel if phase == "total" else BodyLabel
                cells = tuple(kind("") for _ in range(4))
                for col, cell in enumerate(cells):
                    grid.addWidget(cell, r, col, Qt.AlignLeft if col == 0 else Qt.AlignRight)
                rows[phase] = cells
            note = CaptionLabel("")
            note.setWordWrap(True)
            tint(note, MUTED)
            grid.addWidget(note, len(rows) + 1, 0, 1, 4)
            grid.setColumnStretch(0, 1)
            self.human_tables[village] = rows
            self.human_notes[village] = note
            times.addSettingCard(card)
            yield
        self.shown_when("human.enabled", choose, times)

    def _habits(self, fold: MoreCard, group: str, title: str) -> Pieces:
        """One group of the Like a person habits: a switch each."""
        head = StrongBodyLabel(title)
        head.setContentsMargins(4, 10, 0, 4)
        fold.addSettingCard(head)
        habits = [h for h in HABITS if h.group == group]
        for habit in habits:
            name = self.HABIT_ICONS.get(habit.key, "PEOPLE")
            icon = Glyph[name] if name in Glyph.__members__ else getattr(FIF, name, FIF.PEOPLE)
            self.habit_cards[habit.key] = self.switch(fold, f"human.{habit.key}", icon, habit.title, habit.text)
            yield
        self.depends("human.enabled", *(f"human.{h.key}" for h in habits))
        if any(h.key == "odd_hours" for h in habits):
            self.depends("schedule.enabled", "human.odd_hours")  # (it shifts the playing hours: none, nothing to do)

    def timings(self) -> Timings:
        """The round timings the "Like a person" tab shows: typical ones."""
        if self._timings is None:
            self._timings = Timings()
        return self._timings

    def _show_human(self, form: dict[str, Any]) -> None:
        """The "Like a person" tabs: the round's times with the habits that
        are on, and what each habit costs."""
        if not hasattr(self, "habit_cards"):
            return
        on = bool(form.get("human.enabled"))
        habits = {h.key for h in HABITS if on and form.get(f"human.{h.key}")}
        timings = self.timings()
        for village, rows in getattr(self, "human_tables", {}).items():
            table = timings.summary(village, habits)
            for (name, plain, added, total), key in zip(table, timings_phases(village) + ["total"]):
                cells = rows[key]
                cells[0].setText(name)
                cells[1].setText(duration(plain))
                cells[2].setText(cost(added) if added >= 0.005 else "–")
                cells[3].setText(duration(total))
            self.human_notes[village].setText(
                "Typical times (from test runs). Upgrades and village care vary a lot with what there is to do.")
        for key, card in self.habit_cards.items():
            habit = next(h for h in HABITS if h.key == key)
            home, builder = timings.habit_cost("home", key), timings.habit_cost("builder", key)
            if key == "odd_hours":
                price = "Adds no time to a round: it plays a little less of the first and last hour each day."
            elif key in ("tap_spread", "chore_order") or max(home, builder) < 0.005:
                price = "Adds no time."
            else:
                price = f"Adds about {cost(home).lstrip('+')} per home round, {cost(builder).lstrip('+')} per " \
                        "builder base round."
            # The card says what it does; the rest, and what it costs, when pointed at.
            card.help_text = re.split(r"(?<=\.) ", habit.text, maxsplit=1)[0]
            card.setToolTip(f"{habit.text} {price}")
            if not card.contentLabel.text().startswith("⚠"):
                card.setContent(card.help_text)

    def _hours_tab(self, page: Page) -> Pieces:
        hours_group = page.add(Group("Playing hours"))
        self.switch(hours_group, "schedule.enabled", FIF.CALENDAR, "Only play at certain hours",
                    "Off: plays whenever it's running. On: pick the hours (your PC's time).")
        yield
        grid_card = FitCard()
        grid = QGridLayout(grid_card)
        grid.setContentsMargins(16, 14, 16, 14)
        grid.setSpacing(6)
        hour_buttons = {}
        for h in range(24):
            b = toggle_button(f"{h:02d}")
            b.setMinimumWidth(36)  # twelve share the card's width: fixed widths overlapped at the window's smallest
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            b.setToolTip(f"{h:02d}:00 to {h:02d}:59")
            grid.addWidget(b, h // 12, h % 12)
            hour_buttons[h] = b
            yield
        binding = self._bind("schedule.active_hours", bind_toggles(hour_buttons))
        presets = QHBoxLayout()
        preset_buttons = []
        for label, chosen in (("All day", range(24)), ("Nights off (00–07)", range(8, 24)),
                              ("Evenings (17–23)", range(17, 24)), ("None", ())):
            b = PushButton(label)
            b.clicked.connect(lambda _=False, c=chosen: binding.set(list(c)))
            presets.addWidget(b)
            preset_buttons.append(b)
            yield
        presets.addStretch(1)
        grid.addLayout(presets, 2, 0, 1, 12)
        binding.widgets.extend(preset_buttons)
        self.hours_error = CaptionLabel("")
        tint(self.hours_error, BAD)
        self.hours_error.hide()
        grid.addWidget(self.hours_error, 3, 0, 1, 12)
        hours_group.addSettingCard(grid_card)
        self.fold_cards["schedule.active_hours"] = grid_card
        self.switch(hours_group, "schedule.close_emulator", FIF.POWER_BUTTON, "Close the emulator outside these hours",
                    "Closed while it may not play, and opened again when it may.")
        self._explain("schedule.close_emulator",
                      "After Start, the emulator is closed while it may not play (outside these hours, a day off, "
                      "the day's attacks done) and opened again when it may. Started outside them, it opens when "
                      "they begin. Stop ends it: nothing opens again. Needs \"Open the emulator automatically\".")
        self.shown_when("schedule.enabled", "schedule.active_hours", "schedule.close_emulator")

        breaks = page.add(Group("Breaks"))
        self.switch(breaks, "schedule.breaks", FIF.CAFE, "Take breaks",
                    "Rests now and then, at random, to play more like a person.")
        yield
        self.segments(breaks, "schedule.break_by", FIF.SYNC, "Break after",
                      "Attacks: a break after a number of attacks. Minutes of play: after a time, attacks or "
                      "not (the one to use with attacking off).", {"attacks": "Attacks", "minutes": "Minutes of play"},
                      width=130)
        yield
        self.number_range(breaks, "schedule.break_every_min", "schedule.break_every_max", FIF.DATE_TIME,
                          "Break every", "A new random number of attacks after each break.", "attacks")
        yield
        self.number_range(breaks, "schedule.break_play_min", "schedule.break_play_max", FIF.DATE_TIME,
                          "Break every", "Minutes of play, a new random number after each break.", "min of play")
        yield
        self.number_range(breaks, "schedule.break_minutes_min", "schedule.break_minutes_max", FIF.STOP_WATCH,
                          "Break for", "Minutes, picked at random.", "min")
        yield
        self.shown_when("schedule.breaks", "schedule.break_by", "schedule.break_every_min", "schedule.break_play_min",
                        "schedule.break_minutes_min")
        self.shown_when("schedule.break_by", "schedule.break_every_min", when="attacks")
        self.shown_when("schedule.break_by", "schedule.break_play_min", when="minutes")
        self.number(breaks, "schedule.day_off_every", FIF.CALENDAR, "A day off about every",
                    "About one day in this many, it doesn't play at all. 0 = never.", "days")
        yield

        yours = page.add(Group("When you play it yourself"))
        self.segments(yours, "bot.other_device", FIF.PHONE, "Opened on another device",
                      "Take the account back at once, leave it to you for a while, or pause until you press Resume.",
                      {"reload": "Take back", "wait": "Wait", "pause": "Pause"}, width=100)
        yield
        self._explain("bot.other_device", "When you open this account on your phone, the game here says \"Another "
                      "device is connecting\". Take back: Reload at once (your phone is logged out). Wait: leave it "
                      "to you for a while first. Pause: until you press Resume.")
        self.number(yours, "bot.other_device_wait", FIF.STOP_WATCH, "Wait for",
                    "Then it takes the account back. If you're still playing, your phone is logged out.", "min")
        yield
        self.shown_when("bot.other_device", "bot.other_device_wait", when="wait")
        self.switch(yours, "bot.manual_pause", FIF.PAUSE, "Pause while you play in the emulator",
                    "Click or type in the emulator's window and the farm stops tapping at once. It carries on by "
                    "itself once you've left the window alone.")
        yield
        self.number(yours, "bot.manual_wait", FIF.STOP_WATCH, "Carry on after",
                    "This long without a click or a key press in the emulator. Under 3 min, it may end a battle you "
                    "left running.", "min")
        self.shown_when("bot.manual_pause", "bot.manual_wait")

    def _stop_tab(self, page: Page) -> Pieces:
        stop = page.add(Group("When to stop"))
        storages = QWidget()
        row = QHBoxLayout(storages)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        buttons = {}
        for key, name in (("gold", "Gold"), ("elixir", "Elixir"), ("dark", "Dark")):
            b = toggle_button(icons.icon(key, 28), f"  {name}")
            b.setMinimumWidth(104)
            b.setIconSize(QSize(28, 28))
            b.setMinimumHeight(44)
            b.setToolTip(f"Stop once your {name.lower()} storage is full")
            row.addWidget(b)
            buttons[key] = b
            yield
        self._bind("bot.stop_when_full", bind_toggles(buttons))
        self.stop_full_buttons = buttons
        card = self._card(stop, "bot.stop_when_full", FIF.POWER_BUTTON, "When these storages are full",
                          "Stops once every resource picked is full. With Auto switch, moves to the "
                          "other village first.",
                          storages)
        yield
        card.setFixedHeight(96)
        self.switch(stop, "bot.keep_on_when_full", FIF.SYNC, "Keep donating and collecting when full",
                    "Stops attacking only: donating, collecting and upgrades go on, and attacks start again "
                    "once there's room.")
        yield
        self._stop_amounts(stop)
        self.number_range(stop, "schedule.daily_attacks_min", "schedule.daily_attacks_max", FIF.FLAG,
                          "Attacks per day", "Randomly picks a number in this range each day, then waits for the "
                          "next day. 0 to 0 = no limit.", "attacks")
        yield
        farms = PushButton(FIF.APPLICATION, "Open Farms")
        farms.clicked.connect(lambda: self.show_page("Farms"))
        self._card(stop, None, FIF.PEOPLE, "Play another account when full",
                   "Farms has a switch for it: Switch accounts when full.", farms)
