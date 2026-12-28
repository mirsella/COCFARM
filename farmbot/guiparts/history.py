"""The History page."""

from __future__ import annotations

import logging
from datetime import datetime

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtWidgets import QHBoxLayout, QHeaderView, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import (BodyLabel, CaptionLabel, FluentIcon as FIF, PushButton, SegmentedWidget,
                            setCustomStyleSheet, SimpleCardWidget, TableWidget, ToolButton)

from farmbot import accounts, history_view, instances, look
from farmbot.guiparts.bindings import bind_segments
from farmbot.guiparts.log_panel import _Watcher
from farmbot.guiparts.looks import _heading, _muted, _short, _wrapping, RESOURCE_COLOURS, RESOURCES
from farmbot.guiparts.pages import Page
from farmbot.i18n import tr
from farmbot.look import MUTED

log = logging.getLogger("farmbot.gui")  # (its lines keep the name they had in gui.py)


def _battle_tip(stars: int | None, damage: int | None, searches: int | None) -> str:
    """The History table's Stars cell, hovered: the damage and the bases searched."""
    if stars is None and damage is None and searches is None:
        return "Not known: not read after this attack, or it was logged by an older COCFARM"
    parts = ["Stars not read" if stars is None else f"{stars} star{'' if stars == 1 else 's'}"]
    if damage is not None:
        parts.append(f"{damage}% damage")
    if searches is not None:
        parts.append(f"{searches} base{'' if searches == 1 else 's'} searched")
    return " · ".join(parts)


class HistoryMixin:
    """The History page (a part of :class:`farmbot.gui.FarmbotWindow`)."""

    # ------------------------------------------------------------ history
    # What the History page can show: key -> (its name, the days back it starts; None: the first attack).
    HISTORY_PERIODS = {"today": ("Today", 0), "week": ("Last 7 days", 6), "month": ("Last 30 days", 29),
                       "all": ("All time", None)}
    HISTORY_ROWS = 25  # attacks listed at first, and more with each "Show more"

    def _history(self) -> Page:
        page = self.history_page = Page("history", "History", "What COCFARM has earned, and every attack it made.")
        top = QHBoxLayout()
        top.setSpacing(8)
        periods = SegmentedWidget()
        self.history_period = bind_segments(periods, {k: name for k, (name, _) in self.HISTORY_PERIODS.items()})
        self.history_period.set("week")
        self.history_period.connect(self._pick_history_period)
        top.addWidget(periods)
        top.addStretch(1)
        refresh = ToolButton(FIF.SYNC)
        refresh.setToolTip("Refresh")
        refresh.setAccessibleName(tr("Refresh"))
        refresh.clicked.connect(lambda *_: self._show_history())
        top.addWidget(refresh)
        self.history_top = QWidget()
        self.history_top.setLayout(top)
        top.setContentsMargins(0, 0, 0, 0)
        page.layout_.addWidget(self.history_top)

        self.history_none = _muted(_wrapping(BodyLabel("")))
        page.layout_.addWidget(self.history_none, 0, Qt.AlignTop)
        self.history_some = QWidget()  # everything below the choice of time: once there's an attack to show
        some = QVBoxLayout(self.history_some)
        some.setContentsMargins(0, 0, 0, 0)
        some.setSpacing(look.PART_GAP)
        some.addWidget(self._history_loot())
        some.addWidget(self._history_accounts())
        some.addWidget(self._history_attacks())
        some.addWidget(self._history_months())
        page.layout_.addWidget(self.history_some)
        self._show_history()
        page.installEventFilter(_Watcher(page, (QEvent.Show,), self._catch_up_history))
        return page

    _history_behind = False  # attacks were made since the page was last filled in

    def _catch_up_history(self) -> None:
        """The page filled in again if attacks were made since: when it's in
        view, or as it comes into view."""
        if self._history_behind and self.history_page.isVisible():
            self._show_history()

    def _history_loot(self) -> SimpleCardWidget:
        """Each resource's total over its own bars (dark elixir comes in
        hundredths of the others: on their scale it couldn't be seen), and how
        the battles went under them."""
        card = SimpleCardWidget()
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(12)
        columns = QHBoxLayout()
        columns.setSpacing(28)
        self.history_value: dict[str, QLabel] = {}
        self.history_note: dict[str, QLabel] = {}
        self.history_bars: dict[str, history_view.LootBars] = {}
        for key, name in RESOURCES:
            column = QVBoxLayout()
            column.setSpacing(12)
            figure, value, note = self._loot_figure(key, name)
            note.setWordWrap(True)
            self.history_value[key], self.history_note[key] = value, note
            bars = self.history_bars[key] = history_view.LootBars(RESOURCE_COLOURS[key])
            column.addWidget(figure)
            column.addStretch(1)  # (a note on two lines: the bars still stand on one line)
            column.addWidget(bars)
            columns.addLayout(column, 1)
        for bars in self.history_bars.values():
            for other in self.history_bars.values():
                if other is not bars:
                    bars.pointed.connect(other.point_at)
        layout.addLayout(columns)
        layout.addWidget(self._divider())
        row = QHBoxLayout()
        row.setSpacing(28)
        for key, name in (("attacks", "Attacks"), ("wins", "Wins"), ("stars", "Stars"),
                          ("searches", "Bases searched")):
            metric, value, note = self._metric(name)
            note.setWordWrap(True)
            self.history_value[key], self.history_note[key] = value, note
            row.addWidget(metric, 1, Qt.AlignTop)
        layout.addLayout(row)
        return card

    @staticmethod
    def _history_table(headers: list[str], left: int = 1) -> TableWidget:
        """A table that's part of its panel: as tall as its rows (the page
        scrolls, not the table), its first ``left`` columns from the left and
        the numbers' headings over the numbers' ends."""
        table = history_view.FlatTable()
        table.setColumnCount(len(headers))
        table.setHorizontalHeaderLabels(headers)
        for c in range(len(headers)):
            side = Qt.AlignLeft if c < left else Qt.AlignRight
            table.horizontalHeaderItem(c).setTextAlignment(side | Qt.AlignVCenter)
        table.verticalHeader().hide()
        table.setEditTriggers(TableWidget.NoEditTriggers)
        table.setSelectionMode(TableWidget.NoSelection)
        table.setFocusPolicy(Qt.NoFocus)
        table.setAlternatingRowColors(False)
        table.setWordWrap(False)
        table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        qss = ("QTableView {{ background: transparent; border: none; }} QHeaderView {{ background: transparent; }} "
               "QHeaderView::section {{ background: transparent; border: none; color: {}; font-size: 12px; "
               "padding: 4px 12px; }}")
        setCustomStyleSheet(table, qss.format(MUTED.light), qss.format(MUTED.dark))
        return table

    @staticmethod
    def _fit_rows(table: TableWidget) -> None:
        table.setFixedHeight(table.horizontalHeader().sizeHint().height()
                             + sum(table.rowHeight(i) for i in range(table.rowCount())) + 2)

    def _history_accounts(self) -> SimpleCardWidget:
        """Each account beside the others, every farm's attacks: shown with two or more."""
        self.compare_card = SimpleCardWidget()
        layout = QVBoxLayout(self.compare_card)
        layout.setContentsMargins(6, 14, 6, 8)
        layout.setSpacing(6)
        head = QHBoxLayout()
        head.setContentsMargins(12, 0, 12, 0)
        head.addWidget(_heading("Accounts side by side"))
        layout.addLayout(head)
        self.compare_table = self._history_table(["Account", "Attacks", "Wins", "Stars", "Damage",
                                                  "Gold + elixir\nper hour", "Dark\nper hour"])
        header = self.compare_table.horizontalHeader()
        header.setMinimumSectionSize(50)
        header.setSectionResizeMode(QHeaderView.Stretch)
        for column in (5, 6):
            header.setSectionResizeMode(column, QHeaderView.Fixed)  # (_show_accounts)
        layout.addWidget(self.compare_table)
        return self.compare_card

    def _history_months(self) -> SimpleCardWidget:
        """What each month brought, for all time: the bars turn into quarters
        and years once there are many, and old attacks aren't listed."""
        self.months_card = SimpleCardWidget()
        layout = QVBoxLayout(self.months_card)
        layout.setContentsMargins(6, 14, 6, 8)
        layout.setSpacing(6)
        head = QHBoxLayout()
        head.setContentsMargins(12, 0, 12, 0)
        head.addWidget(_heading("Month by month"))
        layout.addLayout(head)
        self.months_table = self._history_table(["Month", "Attacks", "Gold", "Elixir", "Dark elixir"])
        header = self.months_table.horizontalHeader()
        header.setMinimumSectionSize(50)
        header.setSectionResizeMode(QHeaderView.Stretch)
        layout.addWidget(self.months_table)
        return self.months_card

    def _show_months(self, days: dict | None) -> None:
        """``days``: every day's totals; None (not all time is shown) or a single month hides the card."""
        from PySide6.QtWidgets import QTableWidgetItem

        from farmbot import history

        months = history.by_month(days, datetime.now().date()) if days else []
        self.months_card.setVisible(len(months) > 1)
        if len(months) < 2:
            return
        table = self.months_table
        table.setRowCount(len(months))
        for r, month in enumerate(months):
            for c, text in enumerate([month.name, f"{month.attacks:,}"]
                                     + [_short(getattr(month.gained, key)) for key, _ in RESOURCES]):
                item = QTableWidgetItem(text)
                if c:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if c > 1:
                    item.setToolTip(f"{getattr(month.gained, RESOURCES[c - 2][0]):,}")
                table.setItem(r, c, item)
            table.setRowHeight(r, 34)
        self._fit_rows(table)

    def _history_attacks(self) -> SimpleCardWidget:
        """Every attack, newest first under its day."""
        card = SimpleCardWidget()
        layout = QVBoxLayout(card)
        layout.setContentsMargins(6, 14, 6, 12)
        layout.setSpacing(6)
        head = QHBoxLayout()
        head.setContentsMargins(12, 0, 12, 0)
        head.addWidget(_heading("Attacks"))
        head.addStretch(1)
        open_file = PushButton(FIF.DOCUMENT, "Open in a spreadsheet")
        open_file.setToolTip("Opens every attack in your spreadsheet app, e.g. Excel")
        open_file.clicked.connect(self._open_history_file)
        head.addWidget(open_file)
        layout.addLayout(head)
        self.history_table = self._history_table(["Time", "Account", "Gold", "Elixir", "Dark elixir", "Stars",
                                                  "Damage"], left=2)
        header = self.history_table.horizontalHeader()
        header.setMinimumSectionSize(50)
        header.setSectionResizeMode(QHeaderView.Stretch)
        for column in (0, 1, 5, 6):
            header.setSectionResizeMode(column, QHeaderView.Fixed)  # (as wide as what's listed: _list_attacks)
        layout.addWidget(self.history_table)
        self.history_more = PushButton("Show more")
        self.history_more.clicked.connect(self._more_history)
        layout.addWidget(self.history_more, 0, Qt.AlignHCenter)
        self.history_older = _muted(_wrapping(CaptionLabel("Older attacks are added up by month below. The "
                                                           "spreadsheet lists every one.")))
        self.history_older.setContentsMargins(12, 0, 12, 0)
        layout.addWidget(self.history_older)
        self._history_listed = self.HISTORY_ROWS
        return card

    def _pick_history_period(self) -> None:
        self._history_listed = self.HISTORY_ROWS
        view = self.history_page.viewport()
        top = self.history_top.mapTo(view, QPoint(0, self.history_top.height())).y()
        before = history_view.Veil(view, max(top, 0))  # what it showed, fading off what it shows now
        self._show_history()
        for bars in self.history_bars.values():
            bars.grow()
        before.leave()

    def _more_history(self) -> None:
        self._history_listed += self.HISTORY_ROWS
        self._list_attacks()

    def _show_history(self) -> None:
        from datetime import timedelta

        from farmbot import history

        self._history_behind = False
        path = instances.resolve(self.config, self.config.bot.history) if self.config.bot.history else None
        book = history.book(path) if path else history.Book()
        now = datetime.now()
        back = self.HISTORY_PERIODS[self.history_period.get()][1]
        if back is None:  # (a week at least, so a first day isn't one bar on its own)
            counted, chosen, days = book.tally(), book.rows, book.days()
            first = min([*days, now.date() - timedelta(days=6)])
        else:
            first = now.date() - timedelta(days=back)
            chosen, days = [row for row in book.rows if row.time.date() >= first], None
            counted = history.tally(chosen)
        self.history_top.setVisible(bool(book.attacks))
        self.history_none.setVisible(not counted.attacks)
        self.history_some.setVisible(bool(counted.attacks))
        self._history_rows = chosen
        self._history_past = back is None and book.past.attacks > 0  # attacks only added up, not listed
        if not counted.attacks:
            self.history_none.setText("No attacks in this time. Pick a longer one above." if book.attacks else
                                      "No attacks yet. Once COCFARM has made some, the loot of each day and every "
                                      "attack show here.")
            return
        stats, hourly, total = counted.summary(), counted.per_hour(), counted.total()
        spans = history.spans(chosen, first, now, days)
        for key, name in RESOURCES:
            self.history_value[key].setText(_short(getattr(total, key)))
            each = _short(getattr(stats.gained, key)) if stats.gained else "—"
            self.history_note[key].setText(f"{_short(getattr(hourly, key))} an hour · {each} an attack" if hourly
                                           else f"{each} an attack")
            amounts = [getattr(span.gained, key) for span in spans]
            self.history_bars[key].show_values(
                amounts, [span.name for span in spans],
                [f"{span.name}\n{tr(name)}: {amount:,}\n{tr('Attacks')}: {span.attacks:,}"
                 for span, amount in zip(spans, amounts)])
        self._show_battle_stats(stats)
        self._show_accounts(None if back is None else first)
        self._show_months(days)
        self._list_attacks()

    @staticmethod
    def _of(text: str) -> str:
        """"of 800k" in the window's language: looked up before the amount goes
        in, being too short a text to be known with one (i18n.TEMPLATE_LETTERS)."""
        amount = "{amount}"
        return tr(f"of {amount}").replace(amount, text)

    def _list_attacks(self) -> None:
        """The attack list: the newest of the time chosen, each day under its heading."""
        from datetime import date, timedelta
        from itertools import groupby

        from PySide6.QtWidgets import QTableWidgetItem

        from farmbot import history

        rows, table = self._history_rows, self.history_table
        listed = rows[::-1][:self._history_listed]
        days = history.daily_totals(rows)
        today = date.today()
        names = {today: tr("Today"), today - timedelta(days=1): tr("Yesterday")}
        table.setUpdatesEnabled(False)
        table.clearSpans()
        table.setRowCount(0)
        table.setRowCount(len(listed) + len({row.time.date() for row in listed}))
        table.setColumnHidden(1, len({row.account for row in rows if row.account}) < 2)
        # The longest "of 1.1M" of each column: every row leaves room for it, so the gains line up.
        def amount(key: str, value: int) -> str:
            return f"{value:,}" if key == "dark" else _short(value)  # (dark: "2k of 2k" would say nothing)

        widest = {key: max((self._of(amount(key, getattr(row.target, key))) for row in listed), key=len, default="")
                  for key, _ in RESOURCES}
        r = 0
        for day, attacks in groupby(listed, key=lambda row: row.time.date()):
            count, loot = days[day]
            name = names.get(day, f"{day:%a %d %b}")
            earned = " · ".join([tr(f"{count:,} attacks") if count != 1 else tr("1 attack")]
                                + [f"{tr(label)} {_short(getattr(loot, key))}" for key, label in RESOURCES])
            item = QTableWidgetItem(f"{name}: {earned}")
            item.setData(history_view.DAY, (name, earned))
            table.setItem(r, 0, item)
            table.setSpan(r, 0, 1, table.columnCount())
            table.setRowHeight(r, 52 if r else 40)
            r += 1
            for row in attacks:
                table.setItem(r, 0, QTableWidgetItem(f"{row.time:%H:%M}"))
                table.setItem(r, 1, QTableWidgetItem(row.account or "—"))
                for c, (key, _) in enumerate(RESOURCES, 2):
                    offered = getattr(row.target, key)
                    gained = getattr(row.gained, key) if row.gained else None
                    item = QTableWidgetItem("—" if gained is None else f"{gained:,}")
                    item.setData(history_view.LOOT, ("—" if gained is None else amount(key, gained),
                                                     self._of(amount(key, offered)), widest[key]))
                    item.setToolTip("Not known: the loot screen after this attack couldn't be read"
                                    if gained is None else f"Gained {gained:,} of the {offered:,} the base offered")
                    table.setItem(r, c, item)
                tip = _battle_tip(row.stars, row.damage, row.searches)
                stars = QTableWidgetItem("—" if row.stars is None else f"{row.stars}★")
                if row.stars is not None:
                    stars.setData(history_view.STARS, min(row.stars, 3))
                damage = QTableWidgetItem("—" if row.damage is None else f"{row.damage}%")
                for c, item in ((5, stars), (6, damage)):
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    item.setToolTip(tip)
                    table.setItem(r, c, item)
                table.setRowHeight(r, 34)
                r += 1
        for column in (0, 1, 5, 6):
            history_view.fit_column(table, column, history_view.STARS_WIDTH if column == 5 else 0)
        table.setUpdatesEnabled(True)
        self._fit_rows(table)
        table.setVisible(bool(listed))
        self.history_more.setVisible(len(listed) < len(rows))
        self.history_older.setVisible(self._history_past and len(listed) == len(rows))

    def _histories(self) -> list[tuple[str, list]]:
        """Every farm's attacks: ("Farm N", its ``history.Book``), this farm's from its settings
        (the others' from theirs)."""
        from farmbot import history

        found = []
        for n in instances.numbers():
            try:
                cfg = self.config if n == self.farm else accounts.load_active(instances.config_path(n))
                if n != self.farm:
                    cfg.home = instances.folder(n)
                if cfg.bot.history:
                    found.append((f"Farm {n}", history.book(instances.resolve(cfg, cfg.bot.history))))
            except Exception as exc:  # (a farm whose settings don't read: left out)
                log.debug("Farm %d's history not read: %s", n, exc)
        return found

    def _show_accounts(self, since) -> None:
        """The accounts side by side (``since``: the first day counted; None:
        all time); with fewer than two, the table is hidden."""
        from PySide6.QtWidgets import QTableWidgetItem

        from farmbot import history

        books = [book for _, book in self._histories()]
        standings = history.standings([book.accounts() for book in books]) if since is None else \
            history.by_account([r for book in books for r in book.rows if r.time.date() >= since])
        table = self.compare_table
        shown = len(standings) >= 2
        self.compare_card.setVisible(shown)
        if not shown:
            return
        table.setRowCount(len(standings))
        for r, st in enumerate(standings):
            s, hour = st.summary, st.per_hour
            cells = [st.account, f"{s.attacks:,}", "—" if s.win_rate is None else f"{s.win_rate:.0%}",
                     "—" if s.stars is None else f"{s.stars:.1f} ★",
                     "—" if s.damage is None else f"{s.damage:.0f}%",
                     _short(hour.gold + hour.elixir) if hour else "—", _short(hour.dark) if hour else "—"]
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if c:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                table.setItem(r, c, item)
            table.setRowHeight(r, 34)
        for column in (5, 6):  # (long headings in some languages: as wide as they need, the rest share what's left)
            history_view.fit_column(table, column)
        self._fit_rows(table)

    def _show_battle_stats(self, s) -> None:
        """How the battles of the time chosen went (``s``: a ``history.Summary``):
        older attacks have no stars or searches logged."""
        unread = "Not read yet (older attacks have none)"
        self.history_value["attacks"].setText(f"{s.attacks:,}")
        won = s.win_rate is not None
        self.history_value["wins"].setText(f"{s.win_rate:.0%}" if won else "—")
        self.history_note["wins"].setText(f"{s.wins:,} won · {s.losses:,} lost" if won else unread)
        self.history_value["stars"].setText("—" if s.stars is None else f"{s.stars:.1f} ★")
        self.history_note["stars"].setText(f"{s.damage:.0f}% damage on average" if s.damage is not None
                                           else "Stars on average" if s.stars is not None else unread)
        self.history_value["searches"].setText("—" if s.searches is None else f"{s.searches:.1f}")
        self.history_note["searches"].setText(unread if s.searches is None
                                              else f"per attack · {s.total_searches:,} in all")
