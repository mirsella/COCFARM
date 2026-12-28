"""What units, armies and orders are picked with: tiles, counts and lists."""

from __future__ import annotations

from typing import Any, Callable, Iterable

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QListWidgetItem, QVBoxLayout, QWidget
from qfluentwidgets import (Action, CaptionLabel, FluentIcon as FIF, IconWidget, ListWidget, PushButton, RoundMenu,
                            setCustomStyleSheet, SimpleCardWidget, StrongBodyLabel, SwitchButton, TogglePushButton,
                            TransparentPushButton, TransparentToolButton)

from farmbot.guiparts.bindings import _fade, Binding
from farmbot.guiparts.cards import Wrapping
from farmbot.guiparts.looks import _muted, _wrapping, pill, RESOURCE_TAGS, tint
from farmbot.look import GOOD, INK, MUTED


def toggle_button(*args) -> TogglePushButton:
    """A toggle button that shows it's on by bolder text as well as its
    colour."""
    b = TogglePushButton(*args)
    qss = "TogglePushButton:checked { font-weight: 600; }"
    setCustomStyleSheet(b, qss, qss)
    return b


TILE_HEIGHT = 40  # a level tile: "Lv 27" in its top-right corner, right above the name
TILE_PAD = 10  # each side of the name: the tile is as wide as its name, like a plain chip
NAME_PX, LEVEL_PX = 13, 10  # the name's and the level's text


class LevelTile(TogglePushButton):
    """A pick's chip that also shows its level, right above its name at its
    top-right ("Lv 18": its last level is kept for the maxed look, not
    shown). As wide as its name, as a plain chip is. A pick at its last level is marked in green (an
    outline and the level) and its name greyed, so it stands apart from
    what can still go up, and from a pick that's merely switched off."""

    def __init__(self, name: str):
        super().__init__()
        self.name = name
        self.level: int | None = None
        self.top: int | None = None
        self.maxed = False
        self.setAccessibleName(name)
        font = QFont(self.font())
        font.setPixelSize(NAME_PX)
        font.setWeight(QFont.DemiBold)  # (picked, it's bold: room for that)
        small = QFont(font)
        small.setPixelSize(LEVEL_PX)
        width = max(QFontMetrics(font).horizontalAdvance(name), QFontMetrics(small).horizontalAdvance("Lv 99"))
        self.setFixedSize(width + 2 * TILE_PAD, TILE_HEIGHT)

    def set_level(self, level: int | None, top: int | None, maxed: bool) -> None:
        if (level, top, maxed) != (self.level, self.top, self.maxed):
            self.level, self.top, self.maxed = level, top, maxed
            self.update()

    def level_text(self) -> str:
        if self.level is None:
            return ""
        return f"Lv {self.level}"

    def paintEvent(self, e) -> None:  # noqa: N802 (Qt's name)
        super().paintEvent(e)  # (the button itself; it has no text of its own)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        on, enabled = self.isChecked(), self.isEnabled()
        ink = QColor(str(INK))
        marked = self.maxed and not on
        name_ink = QColor(str(MUTED)) if marked else QColor(ink)
        level_ink = QColor(str(GOOD)) if marked else QColor(ink)
        if not on and not self.maxed:
            level_ink.setAlphaF(0.65)
        if self.maxed:  # (picked too: the outline still says so)
            outline = QColor(str(GOOD))
            outline.setAlphaF(0.85 if enabled else 0.5)
            painter.setPen(QPen(outline, 1.5))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 5, 5)
        if not enabled and not marked:
            for c in (name_ink, level_ink):
                c.setAlphaF(c.alphaF() * 0.45)
        pad = TILE_PAD
        text = self.level_text()
        font = QFont(self.font())
        font.setPixelSize(NAME_PX)
        font.setWeight(QFont.DemiBold if on else QFont.Normal)
        name_h = QFontMetrics(font).height()
        # The level and the name under it, as one block in the tile's middle; no level
        # (no village data yet): the name alone in the middle.
        top = (self.height() - name_h) // 2
        if text:
            small = QFont(self.font())
            small.setPixelSize(LEVEL_PX)
            small.setWeight(QFont.DemiBold if self.maxed or on else QFont.Normal)
            level_h = QFontMetrics(small).height()
            top = (self.height() - level_h - name_h + 2) // 2
            painter.setFont(small)
            width = painter.fontMetrics().horizontalAdvance(text)
            painter.setPen(level_ink)
            painter.drawText(QRect(self.width() - pad - width, top, width, level_h), Qt.AlignRight | Qt.AlignVCenter, text)
            top += level_h - 2
        painter.setFont(font)
        painter.setPen(name_ink)
        painter.drawText(QRect(pad, top, self.width() - 2 * pad, name_h), Qt.AlignLeft | Qt.AlignVCenter, self.name)
        painter.end()


class UnitTile(LevelTile):
    """A unit's tile to donate: its housing space where an upgrade's tile
    shows its level ("20 space")."""

    def __init__(self, name: str, note: str):
        super().__init__(name)
        self.note = note
        font = QFont(self.font())
        font.setPixelSize(NAME_PX)
        font.setWeight(QFont.DemiBold)
        small = QFont(font)
        small.setPixelSize(LEVEL_PX)
        width = max(QFontMetrics(font).horizontalAdvance(name), QFontMetrics(small).horizontalAdvance(note))
        self.setFixedSize(width + 2 * TILE_PAD, TILE_HEIGHT)

    def level_text(self) -> str:
        return self.note


WAR_MOST = 5  # of a unit for each war base, picked with a click on its count


def count_text(count: int | None) -> str:
    """How many of a unit go to a request: as many as fit, or at most ``count``."""
    return "All that fit" if count is None else f"{count} at most"


def count_row(count: int | None, clicked: Callable[[TransparentPushButton], None],
              removed: Callable[[], None] | None = None) -> QWidget:
    """A row's controls in a list of units to donate, at its right end (its
    text shows through on the left, where a drag still moves the row): how
    many go (a click switches between all that fit and one at most), and
    with ``removed``, a cross that takes it off."""
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 4, 0)
    layout.setSpacing(0)
    layout.addStretch(1)
    button = TransparentPushButton(count_text(count))
    button.setFixedHeight(26)
    button.setToolTip("How many go to each request: all that fit, or one at most. Click to switch.")
    button.clicked.connect(lambda _=False: clicked(button))
    layout.addWidget(button)
    if removed is not None:
        cross = TransparentToolButton(FIF.CLOSE)
        cross.setFixedSize(26, 26)
        cross.setIconSize(QSize(10, 10))
        cross.setToolTip("Take it off")
        cross.clicked.connect(lambda _=False: removed())
        layout.addWidget(cross)
    return row


def next_count(count: int | None, most: int = 1) -> int | None:
    """All that fit → one at most (→ two... up to ``most``) → all that fit."""
    if count is None:
        return 1
    return count + 1 if count < most else None


def bind_unit_picker(w: ListWidget, units, has_picture: Callable[[str], bool]) -> Binding:
    """A tick-and-drag list of units ↔ the ticked names, in list order."""
    callbacks: list[Callable] = []

    def fill(chosen: list[str]) -> None:
        w.blockSignals(True)
        w.clear()
        order = [u for name in chosen for u in units if u.name == name] + [u for u in units if u.name not in chosen]
        for unit in order:
            text = f"{unit.name}  ·  {unit.housing} space" + ("" if has_picture(unit.name) else "  (no picture yet)")
            item = QListWidgetItem(text)
            item.setData(Qt.UserRole, unit.name)
            # Ticked by a click anywhere on the row (below), not only on the small box.
            item.setFlags((item.flags() | Qt.ItemIsDragEnabled) & ~Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if unit.name in chosen else Qt.Unchecked)
            w.addItem(item)
        w.blockSignals(False)

    def get() -> list[str]:
        return [w.item(i).data(Qt.UserRole) for i in range(w.count()) if w.item(i).checkState() == Qt.Checked]

    def changed(*_):
        for cb in callbacks:
            cb()

    def clicked(item: QListWidgetItem) -> None:
        # Ticked units gather at the top in the order they're ticked (the
        # order they're given in); unticked ones drop back below them.
        on = item.checkState() != Qt.Checked
        w.blockSignals(True)
        row = w.row(item)
        w.takeItem(row)
        ticked = sum(w.item(i).checkState() == Qt.Checked for i in range(w.count()))
        item.setCheckState(Qt.Checked if on else Qt.Unchecked)
        w.insertItem(ticked, item)
        w.setCurrentItem(item)
        w.blockSignals(False)
        changed()

    w.itemClicked.connect(clicked)
    w.itemChanged.connect(changed)
    w.model().rowsMoved.connect(changed)
    fill([])
    return Binding(get, fill, callbacks.append, [w])


ORDER_ROW = 34  # px a row of the picks' order takes (the list's look adds a little)
ORDER_ROWS = 6  # rows of the order shown at once; more scroll


class Picks:
    """Chips to pick with, and the picks in the order they go first (a list
    to drag, ORDER_ROWS high at most) ↔ the picked names, first to last. A
    chip picked goes to the bottom of the order. Picks with nothing left to
    upgrade (``set_done``) are greyed out: their chips can't be picked, and
    in the order they say so (they stay picked, for when there's more)."""

    def __init__(self, buttons: dict[str, TogglePushButton], order: ListWidget,
                 resized: Callable[[], None] = lambda: None, known: Iterable[str] | None = None,
                 counted: bool = False):
        self.buttons, self.order, self.resized = dict(buttons), order, resized
        # Counted (units to donate): how many of each pick go (None: as many as fit), switched
        # on its row; the binding then gives entries as a preset has them ("1 Super Wizard").
        self.counts: dict[str, int | None] | None = {} if counted else None
        # What can be picked: the chips' names, or (chips made later, see add_buttons) these.
        self.known = set(known) if known is not None else set(buttons)
        self.done: set[str] = set()
        self.why = ""
        self.busy: dict[str, tuple[str, str]] = {}  # name -> (a short note, a longer one): upgrading
        self.on = True
        self.callbacks: list[Callable] = []
        self.on_done: list[Callable] = []
        self.extra: list[QWidget] = []  # (more of its controls, on and off with it)
        # Each pick's level (and its last level, if known), for tiles that show it; those at their last.
        self.levels: dict[str, tuple[int, int | None]] = {}
        self.maxed: set[str] = set()
        self.hidden: set[str] = set()  # not unlocked (their chips hidden; see the picker's show_only)
        self.show_only: Callable[[set[str] | None], None] = lambda names: None
        for name, b in buttons.items():
            b.toggled.connect(lambda on, n=name: self._toggled(n, on))
        order.model().rowsMoved.connect(self._moved)
        self._show([])
        self.binding = Binding(self.entries if counted else self.names, self._set, self.callbacks.append,
                               [*buttons.values(), order], self.enable)

    def entries(self) -> list[str]:
        """The picks with their counts, as a preset has them: "1 Super Wizard", or "Dragon" (all that fit)."""
        counts = self.counts or {}
        return [f"{counts[n]} {n}" if counts.get(n) is not None else n for n in self.names()]

    def _count_clicked(self, name: str, button) -> None:
        self.counts[name] = next_count(self.counts.get(name))
        button.setText(count_text(self.counts[name]))  # (in place: the row stays as it is)
        self._changed()

    def add_buttons(self, buttons: dict[str, TogglePushButton]) -> None:
        """Chips made after the picks were set (when their card first opens)."""
        chosen = set(self.names())
        for name, b in buttons.items():
            self.buttons[name] = b
            self.known.add(name)
            b.setChecked(name in chosen)
            b.toggled.connect(lambda on, n=name: self._toggled(n, on))
        self.binding.widgets.extend(buttons.values())
        self.enable(self.on)
        self._paint_levels()

    def names(self) -> list[str]:
        return [self.order.item(i).data(Qt.UserRole) for i in range(self.order.count())]

    def _show(self, chosen: list[str]) -> None:
        order = self.order
        order.blockSignals(True)
        order.clear()
        for i, name in enumerate(chosen, 1):
            done = name in self.done
            short, long = self.busy.get(name, ("", ""))
            left = "  · maxed" if name in self.maxed else "  · nothing left"
            item = QListWidgetItem(f"{i}.  {name}" + (left if done else f"  · {short}" if short else ""))
            item.setData(Qt.UserRole, name)
            item.setSizeHint(QSize(0, ORDER_ROW))
            if done:
                item.setForeground(QColor(str(MUTED)))
                item.setToolTip(self.why)
            elif long:
                item.setToolTip(long)
            order.addItem(item)
            if self.counts is not None:
                order.setItemWidget(item, count_row(self.counts.get(name),
                                                    lambda button, n=name: self._count_clicked(n, button)))
        order.blockSignals(False)
        row = order.sizeHintForRow(0) if chosen else ORDER_ROW  # (the list's own look adds to a row)
        order.setFixedHeight(max(min(len(chosen), ORDER_ROWS), 1) * row + 2 * order.frameWidth() + 4)
        order.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded if len(chosen) > ORDER_ROWS
                                         else Qt.ScrollBarAlwaysOff)
        order.setVisible(bool(chosen))
        self.resized()

    def _changed(self) -> None:
        for cb in self.callbacks:
            cb()

    def _toggled(self, name: str, on: bool) -> None:
        if self.counts is not None and not on:
            self.counts.pop(name, None)  # (picked again: all that fit, as a new pick)
        self._show([n for n in self.names() if n != name] + ([name] if on else []))
        if name in self.done:
            self.enable(self.on)  # (taken off: greyed out now)
        self._changed()

    def _moved(self, *_) -> None:
        self._show(self.names())  # numbered again
        self._changed()

    def _set(self, chosen) -> None:
        if self.counts is not None:  # entries: "2 Valkyrie" → Valkyrie, at most 2
            from farmbot.castle import preset

            self.counts = preset(list(chosen or []))
            chosen = list(self.counts)
        chosen = [n for n in dict.fromkeys(chosen or []) if n in self.known]
        for name, b in self.buttons.items():
            b.blockSignals(True)
            b.setChecked(name in chosen)
            b.blockSignals(False)
        self._show(chosen)
        self.enable(self.on)

    def pick(self, names, on: bool) -> None:
        """All or None of a group: All only what can be picked (and is shown)."""
        for name in names:
            if (not on or (name not in self.done and name not in self.hidden)) and name in self.buttons:
                self.buttons[name].setChecked(on)

    def enable(self, on: bool) -> None:
        """A greyed-out pick that's picked can still be taken off."""
        self.on = on
        for name, b in self.buttons.items():
            b.setEnabled(on and (name not in self.done or b.isChecked()))
            b.setToolTip(self.why if name in self.done else "")
        for w in (self.order, *self.extra):
            w.setEnabled(on)

    def set_busy(self, busy: dict[str, tuple[str, str]]) -> None:
        """Picks being upgraded: name -> (a short note on its row, a longer one on its tooltip)."""
        if busy != self.busy:
            self.busy = dict(busy)
            self._show(self.names())

    def set_levels(self, levels: dict[str, tuple[int, int | None]], maxed: set[str]) -> None:
        """Each pick's level and last level (None: not known), and the ones
        at their last, for the tiles that show them."""
        if (levels, set(maxed)) != (self.levels, self.maxed):
            self.levels, self.maxed = dict(levels), set(maxed)
            self._paint_levels()
            self._show(self.names())

    def _paint_levels(self) -> None:
        for name, b in self.buttons.items():
            if isinstance(b, LevelTile):
                level, top = self.levels.get(name, (None, None))
                b.set_level(level, top, name in self.maxed)

    def set_done(self, done: set[str], why: str = "") -> None:
        """Greys out ``done`` (``why`` on their tooltips); all back with an empty set."""
        if (set(done), why) == (self.done, self.why):
            return
        self.done, self.why = set(done), why
        self.enable(self.on)
        self._show(self.names())
        for cb in self.on_done:
            cb()


def bind_picks(buttons: dict[str, TogglePushButton], order: ListWidget,
               resized: Callable[[], None] = lambda: None) -> Binding:
    return Picks(buttons, order, resized).binding


ARMY_ROWS = 8  # a level's army: rows shown at once; more scroll


class NumberButton(TogglePushButton):
    """A narrow toggle with a number in its middle (Fluent's padding cut "15" off a narrow one)."""

    def __init__(self, number: str):
        super().__init__()
        self.number = number
        self.setAccessibleName(number)

    def paintEvent(self, e) -> None:  # noqa: N802 (Qt's name)
        super().paintEvent(e)
        painter = QPainter(self)
        on = self.isChecked()
        ink = QColor(str(INK))
        if not self.isEnabled():
            ink.setAlphaF(0.45)
        font = QFont(self.font())
        font.setPixelSize(NAME_PX)
        font.setWeight(QFont.DemiBold if on else QFont.Normal)
        painter.setFont(font)
        painter.setPen(ink)
        painter.drawText(self.rect(), Qt.AlignCenter, self.number)
        painter.end()


class CastleArmies(QWidget):
    """The army for each Clan Castle level, one level at a time: a button
    per level, the room that level has, and its units first to last (each
    all that fit or at most some; drag to change the order), to add to and
    copy to the levels above. ↔ ``{level: "1 Super Yeti, Dragon"}``, as the
    form has the presets. ``by_room``: one for each troop space instead (war
    bases show that, not their level; they take troops only, and a unit can
    be there more than once). ``single``: one army for all, ↔ a list."""

    def __init__(self, castles, groups: dict[str, list], by_room: bool = False, single: bool = False):
        super().__init__()
        self.by_room, self.single = by_room, single
        self.castles = {str(c.troops if by_room else c.level): c for c in castles}
        if single:
            self.castles = dict(list(self.castles.items())[-1:])
        self.groups = groups  # heading -> its units, for the Add menu
        self.armies: dict[str, list[str]] = {level: [] for level in self.castles}
        self.level = list(self.castles)[-1]
        self.callbacks: list[Callable] = []
        self.resized: Callable[[], None] = lambda: None  # (its height may have changed)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        levels = QWidget()
        flow = Wrapping(levels)
        flow.setContentsMargins(0, 0, 0, 0)
        flow.setHorizontalSpacing(4)
        flow.setVerticalSpacing(4)
        self.level_buttons: dict[str, TogglePushButton] = {}
        for level in self.castles:
            b = NumberButton(level)
            b.setFixedSize(36, 30)  # (all fifteen on one row in the smallest window)
            b.setToolTip(f"Clan Castles with {level} troop space" if by_room else f"Clan Castle level {level}")
            b.clicked.connect(lambda _=False, lv=level: self.show_level(lv))
            flow.addWidget(b)
            self.level_buttons[level] = b
        layout.addWidget(levels)
        self.room = _muted(_wrapping(CaptionLabel("")))
        layout.addWidget(self.room)
        self.list = ListWidget()
        self.list.setDragDropMode(ListWidget.InternalMove)
        self.list.setMaximumWidth(460)  # (each count near its unit's name)
        self.list.model().rowsMoved.connect(self._moved)
        layout.addWidget(self.list)
        self.none = _muted(_wrapping(CaptionLabel(
            "No units picked: nothing is given." if by_room else
            "No units for this level: its requests get only what Fill the rest gives, if it's on.")))
        layout.addWidget(self.none)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.add_button = PushButton(FIF.ADD, "Add a unit")
        self.add_button.clicked.connect(self._add_menu)
        self.copy_button = PushButton(FIF.COPY, "Copy to the bigger sizes" if by_room else "Copy to the levels above")
        self.copy_button.setToolTip("Gives every bigger size this size's army (theirs is replaced)" if by_room else
                                    "Gives every higher level this level's army (theirs is replaced)")
        self.copy_button.clicked.connect(self._copy_up)
        self.copied = _muted(CaptionLabel(""))
        row.addWidget(self.add_button)
        row.addWidget(self.copy_button)
        row.addWidget(self.copied)
        row.addStretch(1)
        layout.addLayout(row)
        for w in (levels, self.room, self.copy_button):
            w.setVisible(not single)
        self.show_level(self.level)

    # -- the binding
    def get(self) -> dict[str, str] | list[str]:
        if self.single:
            return list(self.armies[self.level])
        return {level: ", ".join(entries) for level, entries in self.armies.items()}

    def set(self, value) -> None:
        value = {self.level: list(value or [])} if self.single else value or {}
        for level in self.castles:
            text = value.get(level, "")
            entries = text if isinstance(text, list) else str(text).split(",")
            self.armies[level] = [e.strip() for e in entries if str(e).strip()]
        self.show_level(self.level)

    def binding(self) -> Binding:
        return Binding(self.get, self.set, self.callbacks.append,
                       [self.list, self.add_button, self.copy_button, *self.level_buttons.values()])

    def _changed(self) -> None:
        for cb in self.callbacks:
            cb()

    # -- what's shown
    def show_level(self, level: str) -> None:
        from farmbot.castle import parse_entry

        self.level = level
        for lv, b in self.level_buttons.items():
            b.setChecked(lv == level)
        c = self.castles[level]
        spells = f"{c.spells} spell space" if c.spells else "no spells"
        siege = f"{c.siege} siege machine{'s' * (c.siege > 1)}" if c.siege else "no siege machines"
        self.room.setText(f"War bases with room for {c.troops} troop space." if self.by_room else
                          f"Level {level}: room for {c.troops} troop space, {spells}, {siege}. "
                          f"Units donated come at level {c.lab_cap} at most.")
        self.copy_button.setEnabled(level != list(self.castles)[-1] and self.isEnabled())
        self.copied.setText("")
        entries = self.armies[level]
        lst = self.list
        lst.blockSignals(True)
        lst.clear()
        for i, entry in enumerate(entries, 1):
            parsed = parse_entry(entry)
            name, count = parsed if parsed else (entry, None)
            item = QListWidgetItem(f"{i}.  {name}" + ("" if parsed else "  · not a unit"))
            item.setData(Qt.UserRole, entry)
            item.setSizeHint(QSize(0, ORDER_ROW))
            lst.addItem(item)
            lst.setItemWidget(item, count_row(count, lambda button, it=item: self._count_clicked(it, button),
                                              lambda it=item: QTimer.singleShot(0, lambda: self._remove(it))))
        lst.blockSignals(False)
        row = lst.sizeHintForRow(0) if entries else ORDER_ROW
        lst.setFixedHeight(max(min(len(entries), ARMY_ROWS), 1) * row + 2 * lst.frameWidth() + 4)
        lst.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded if len(entries) > ARMY_ROWS else Qt.ScrollBarAlwaysOff)
        lst.setVisible(bool(entries))
        self.none.setVisible(not entries)
        self.resized()

    def _entries_shown(self) -> list[str]:
        return [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())]

    def _moved(self, *_) -> None:
        self.armies[self.level] = self._entries_shown()
        self.show_level(self.level)  # (numbered again)
        self._changed()

    def _count_clicked(self, item: QListWidgetItem, button) -> None:
        from farmbot.castle import parse_entry

        parsed = parse_entry(item.data(Qt.UserRole))
        if parsed is None:
            return
        name, count = parsed
        count = next_count(count, WAR_MOST if self.by_room else 1)
        item.setData(Qt.UserRole, name if count is None else f"{count} {name}")
        button.setText(count_text(count))  # (in place: the row stays as it is)
        self.armies[self.level] = self._entries_shown()
        self._changed()

    def _remove(self, item: QListWidgetItem) -> None:
        row = self.list.row(item)
        if row < 0:
            return
        entries = self._entries_shown()
        del entries[row]
        self.armies[self.level] = entries
        self.show_level(self.level)
        self._changed()

    def _add(self, name: str) -> None:
        army = list(self.armies[self.level])
        if self.by_room:  # one of it, before a last unit that takes all the room left
            army.insert(len(army) - bool(army and not army[-1][:1].isdigit()), f"1 {name}")
        else:
            army.append(name)
        self.armies[self.level] = army
        self.show_level(self.level)
        self._changed()

    def _add_menu(self) -> None:
        """The units by kind, each saying its space; the ones in this level's army
        already, and a kind this level has no room for, greyed out."""
        from farmbot.castle import parse_entry

        c = self.castles[self.level]
        had = set() if self.by_room else {p[0] for p in map(parse_entry, self.armies[self.level]) if p}
        menu = RoundMenu(parent=self)
        for heading, units in self.groups.items():
            room = {"spell": c.spells, "siege": c.siege}.get(units[0].kind, c.troops) if units else 0
            sub = RoundMenu(heading if room else f"{heading} (no room at this level)", menu)
            for unit in units:
                action = Action(f"{unit.name}  ·  {unit.housing} space")
                action.setEnabled(bool(room) and unit.name not in had)
                action.triggered.connect(lambda _=False, n=unit.name: self._add(n))
                sub.addAction(action)
            sub.setEnabled(bool(room))
            menu.addMenu(sub)
        menu.exec(self.add_button.mapToGlobal(QPoint(0, self.add_button.height() + 2)))

    def _copy_up(self) -> None:
        levels = list(self.castles)
        above = levels[levels.index(self.level) + 1:]
        for level in above:
            self.armies[level] = list(self.armies[self.level])
        self._changed()
        if self.by_room:
            self.copied.setText(f"Copied to {above[0]}" if len(above) == 1 else f"Copied to {above[0]}–{above[-1]}")
        else:
            self.copied.setText(f"Copied to level {above[0]}" if len(above) == 1
                                else f"Copied to levels {above[0]}–{above[-1]}")


class PriorityList(QWidget):
    """Rows to put in order with up and down buttons, each with a switch:
    what gets upgraded first (:meth:`add_row` for each, then :meth:`set_order`)."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.layout_ = QVBoxLayout(self)
        self.layout_.setContentsMargins(0, 0, 0, 0)
        self.layout_.setSpacing(6)
        self.order: list[str] = []
        self.rows: dict[str, QWidget] = {}
        self.ranks: dict[str, QLabel] = {}
        self.switches: dict[str, SwitchButton] = {}
        self.tags: dict[str, dict[str, QLabel]] = {}  # key -> resource -> its tag
        self.buttons: list[QWidget] = []
        self.arrows: dict[str, tuple[QWidget, QWidget]] = {}  # key -> its Earlier and Later buttons
        self.callbacks: list[Callable] = []

    def add_row(self, key: str, icon: Any, title: str, resources: tuple[str, ...]) -> None:
        row = SimpleCardWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(12, 8, 12, 8)
        line.setSpacing(10)
        rank = StrongBodyLabel("")
        rank.setFixedWidth(24)
        rank.setAlignment(Qt.AlignCenter)
        tint(rank, MUTED)
        picture = IconWidget(icon)
        picture.setFixedSize(20, 20)
        name = StrongBodyLabel(title)
        name.setMinimumWidth(110)
        line.addWidget(rank)
        line.addWidget(picture)
        line.addWidget(name)
        self.tags[key] = {}
        for resource in resources:
            text, tone, background = RESOURCE_TAGS[resource]
            tag = self.tags[key][resource] = pill(text, tone, background)
            line.addWidget(tag)
        line.addStretch(1)
        up, down = TransparentToolButton(FIF.UP), TransparentToolButton(FIF.DOWN)
        up.setToolTip("Earlier")
        down.setToolTip("Later")
        up.clicked.connect(lambda _=False, k=key: self.move(k, -1))
        down.clicked.connect(lambda _=False, k=key: self.move(k, 1))
        switch = SwitchButton()
        # The first row has no Earlier and the last no Later: the one arrow left sits in the
        # middle of where the two go, so every row's arrows line up.
        arrows = QWidget()
        pair = QHBoxLayout(arrows)
        pair.setContentsMargins(0, 0, 0, 0)
        pair.setSpacing(line.spacing())
        pair.setAlignment(Qt.AlignCenter)
        pair.addWidget(up)
        pair.addWidget(down)
        arrows.setFixedWidth(up.sizeHint().width() + down.sizeHint().width() + line.spacing())
        self.arrows[key] = (up, down)
        line.addWidget(arrows)
        line.addSpacing(6)
        line.addWidget(switch)
        self.rows[key], self.ranks[key], self.switches[key] = row, rank, switch
        self.buttons += [up, down]
        row.installEventFilter(self)  # a row switched off (locked) fades whole: not just its switch
        self.layout_.addWidget(row)

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.EnabledChange and obj in self.rows.values():
            _fade(obj, not obj.isEnabled())
        return False

    def switch_elsewhere(self, key: str) -> None:
        """Row ``key`` without its switch: saying where that is instead."""
        self.switches[key].hide()
        self.rows[key].layout().addWidget(_muted(CaptionLabel("Switch below")))

    def lock(self, key: str, off: bool, why: str = "") -> None:
        """Row ``key`` greyed out (``off``), saying ``why`` when pointed at."""
        self.rows[key].setEnabled(not off)
        self.rows[key].setToolTip(why if off else "")

    def lock_resource(self, resource: str, off: bool, why: str = "") -> None:
        """Every row's ``resource`` tag faded (``off``): it isn't spent yet."""
        for tags in self.tags.values():
            if resource in tags:
                _fade(tags[resource], off)
                tags[resource].setToolTip(why if off else "")

    def move(self, key: str, step: int) -> None:
        i = self.order.index(key)
        j = min(max(i + step, 0), len(self.order) - 1)
        if i == j:
            return
        order = list(self.order)
        order[i], order[j] = order[j], order[i]
        self.set_order(order)
        for cb in self.callbacks:
            cb()

    def set_order(self, order: list[str]) -> None:
        known = [k for k in dict.fromkeys(order) if k in self.rows]
        self.order = known + [k for k in self.rows if k not in known]
        for row in self.rows.values():
            self.layout_.removeWidget(row)
        for n, key in enumerate(self.order, 1):
            self.layout_.addWidget(self.rows[key])
            self.ranks[key].setText(str(n))
            up, down = self.arrows[key]
            up.setVisible(n > 1)  # (nothing is earlier than the first, or later than the last)
            down.setVisible(n < len(self.order))

    def binding(self) -> Binding:
        return Binding(lambda: list(self.order), self.set_order, self.callbacks.append, self.buttons)
