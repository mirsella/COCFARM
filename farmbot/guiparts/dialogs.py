"""The window's dialogs."""

from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
from PySide6.QtCore import QEvent, QPoint, Qt, QTimer
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import QAbstractButton, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import (BodyLabel, CaptionLabel, FluentIcon as FIF, LineEdit, MessageBox, MessageBoxBase,
                            PushButton, SmoothScrollArea, StrongBodyLabel, SubtitleLabel, SwitchButton)

from farmbot import townhall
from farmbot.config import Config
from farmbot.form import form_values
from farmbot.geometry import Rect
from farmbot.guiparts.canvas import RedactEditor
from farmbot.guiparts.looks import _wrapping, tint
from farmbot.guiparts.pages import WheelScroll
from farmbot.i18n import tr
from farmbot.look import ACCENT, BAD, MUTED, WARN


class BelowTitleBar:
    """For a dimmed dialog over the window: the dimming starts below the
    title bar, so the window can still be dragged, and its minimise,
    maximise and close buttons light up and work in one click. (Mix in
    before the dialog class.)"""

    def _fit_below_title_bar(self) -> None:
        parent, main = self.parentWidget(), self.window()
        bar = getattr(main, "titleBar", None)
        if parent is None or bar is None:
            return
        top = max(0, bar.mapTo(main, QPoint(0, bar.height())).y() - parent.mapTo(main, QPoint(0, 0)).y())
        self.setGeometry(0, top, parent.width(), parent.height() - top)

    def showEvent(self, e) -> None:
        self._fit_below_title_bar()
        super().showEvent(e)

    def eventFilter(self, obj, e: QEvent) -> bool:
        if obj is self.window() and e.type() == QEvent.Resize:  # the base class would cover the title bar again
            self._fit_below_title_bar()
            return False
        return super().eventFilter(obj, e)


class Confirm(BelowTitleBar, MessageBox):
    """An "are you sure?" box."""


class ShareDialog(BelowTitleBar, MessageBoxBase):
    """Before an error screenshot is copied or saved: the picture just as it
    will go, to look over, with the same editor to block anything else."""

    def __init__(self, image: np.ndarray, areas: list[tuple[str, Rect]], found: list[tuple[str, Rect]],
                 action: str, parent: QWidget):
        super().__init__(parent)
        self.found = found
        self.viewLayout.setSpacing(8)
        self.viewLayout.addWidget(SubtitleLabel("Check it before you share it"))
        self.viewLayout.addWidget(_wrapping(tint(BodyLabel(
            "This is the picture that goes. Drag on it to block more; drag a box to move or resize it; "
            "right-click a box to take it off."), MUTED)))
        self.status = _wrapping(CaptionLabel(""))
        self.viewLayout.addWidget(self.status)
        self.editor = RedactEditor()
        # As big as the window leaves room for, with the words and buttons around it (the smallest window too).
        high = max(200, min(594, parent.window().height() - 400))
        self.editor.setMinimumSize(round(high * image.shape[1] / image.shape[0]), high)
        self.editor.set_image(image, areas)
        self.editor.on_change = self._changed
        self.viewLayout.addWidget(self.editor, 1)
        self.remove_button = PushButton(FIF.DELETE, "Remove box")
        self.remove_button.clicked.connect(self.editor.remove_selected)
        self.undo_button = PushButton(FIF.RETURN, "Undo")
        self.undo_button.clicked.connect(self.editor.undo)
        for i, w in enumerate((self.remove_button, self.undo_button)):  # beside Copy and Back: no row of their own
            self.buttonLayout.insertWidget(i, w)
        self.yesButton.setText(action)
        self.cancelButton.setText("Back")
        self.setClosableOnMaskClicked(True)  # a click beside it goes back too
        self.widget.setMinimumWidth(min(820, max(560, self.editor.minimumWidth() + 60)))
        self._changed()

    def _changed(self) -> None:
        from farmbot import redact

        text, warn = redact.describe(self.editor.areas, self.found)
        self.status.setText(text)
        tint(self.status, WARN if warn else MUTED)
        self.remove_button.setEnabled(self.editor.selected is not None)
        self.undo_button.setEnabled(self.editor.can_undo())


class NameDialog(BelowTitleBar, MessageBoxBase):
    """Ask for a profile's new name."""

    def __init__(self, title: str, name: str, parent: QWidget):
        super().__init__(parent)
        self.viewLayout.addWidget(SubtitleLabel(title))
        self.edit = LineEdit()
        self.edit.setText(name)
        self.edit.selectAll()
        self.viewLayout.addWidget(self.edit)
        self.yesButton.setText("Rename")
        self.widget.setMinimumWidth(360)


class DevicesDialog(BelowTitleBar, MessageBoxBase):
    """The dashboard page's PIN, and the browsers signed in to it."""

    def __init__(self, devices, parent: QWidget):
        super().__init__(parent)
        self.devices, self.shown = devices, None
        self.viewLayout.addWidget(SubtitleLabel("PIN and devices"))
        self.about = _wrapping(BodyLabel(""))
        self.viewLayout.addWidget(self.about)
        self.pin = LineEdit()
        self.pin.setMaxLength(8)
        self.pin.setPlaceholderText("4 to 8 digits")
        self.pin.setInputMethodHints(Qt.ImhDigitsOnly)
        self.pin.returnPressed.connect(self._set)
        self.set_button = PushButton(FIF.ACCEPT, "Set PIN")
        self.set_button.clicked.connect(self._set)
        self.none_button = PushButton(FIF.DELETE, "Remove PIN")
        self.none_button.clicked.connect(lambda: self._change(""))
        line = QHBoxLayout()
        line.addWidget(self.pin, 1)
        line.addWidget(self.set_button)
        line.addWidget(self.none_button)
        self.viewLayout.addLayout(line)
        self.said = _wrapping(CaptionLabel(""))
        self.said.hide()
        self.viewLayout.addWidget(self.said)
        self.locked = _wrapping(tint(BodyLabel("Too many wrong PINs were typed, so nobody can sign in with it now. "
                                               "If that wasn't you, set a new PIN."), BAD))
        self.allow_button = PushButton(FIF.ACCEPT, "Allow signing in again")
        self.allow_button.clicked.connect(lambda: (self.devices.allow(), self._tick()))
        self.viewLayout.addWidget(self.locked)
        self.viewLayout.addWidget(self.allow_button)
        self.rows = QVBoxLayout()
        self.viewLayout.addLayout(self.rows)
        self.all_button = PushButton(FIF.CLOSE, "Sign out every device")
        self.all_button.clicked.connect(lambda: (self.devices.sign_out_all(), self._tick()))
        self.viewLayout.addWidget(self.all_button)
        self.yesButton.setText("Done")
        self.cancelButton.hide()
        for button in (self.yesButton, self.set_button, self.none_button, self.allow_button, self.all_button):
            button.setAutoDefault(False)  # (Enter in the box sets the PIN; it doesn't press these)
        self.widget.setMinimumWidth(440)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(500)
        self._tick()

    def _set(self) -> None:
        if self.pin.text():  # (an empty box isn't "no PIN": that has its own button)
            self._change(self.pin.text())

    def _change(self, pin: str) -> None:
        problem = self.devices.set_pin(pin)
        tint(self.said, BAD if problem else MUTED)
        self.said.setText(problem or ("PIN set. Every device has to sign in with it." if pin else "PIN removed."))
        self.said.show()
        if not problem:
            self.pin.clear()
        self._tick()

    def _tick(self) -> None:
        now, has = self.devices.list(), self.devices.has_pin
        self.about.setText(
            "A PIN is set: each device types it once. Set a new one to sign every device out." if has else
            "No PIN: any device that can open the page sees it, and only this PC can control the farms. "
            "Pick one you don't use anywhere else.")
        self.none_button.setVisible(has)
        self.locked.setVisible(self.devices.locked)
        self.allow_button.setVisible(self.devices.locked)
        if now == self.shown:
            return
        self.shown = now
        while self.rows.count():
            self.rows.takeAt(0).widget().deleteLater()
        for id_, name, since, _seen in now:
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            label = BodyLabel(f"{name} (since {time.strftime('%b %d, %H:%M', time.localtime(since))})")
            label.setTextFormat(Qt.PlainText)
            out = PushButton("Sign out")
            out.clicked.connect(lambda _=False, i=id_: (self.devices.sign_out(i), self._tick()))
            line.addWidget(label, 1)
            line.addWidget(out)
            self.rows.addWidget(row)
        self.all_button.setEnabled(bool(now))

    def done(self, code: int) -> None:
        self.timer.stop()
        super().done(code)


class VillageDialog(BelowTitleBar, MessageBoxBase):
    """The account's village data, as the game's Data Export gave it: its
    Town Hall, buildings and army, and what isn't unlocked yet."""

    def __init__(self, path, parent: QWidget):
        super().__init__(parent)
        self.viewLayout.addWidget(SubtitleLabel("Village data"))
        kept = townhall.load_export(path)
        if kept is None:
            self.viewLayout.addWidget(_wrapping(BodyLabel(
                "Not read yet. With \"Read the village data once a day\" on, the bot reads it in the game "
                "(Settings → More Settings → Data Export) the next time it's in the home village.")))
        else:
            export, read_on = kept
            village = townhall.parse(json.dumps(export))
            when = f" · read {read_on}" if read_on else ""
            self.viewLayout.addWidget(tint(CaptionLabel(f"Town Hall {village.town_hall}{when} · from the game's "
                                                        "Data Export"), MUTED))
            body = QWidget()
            body.setStyleSheet("background: transparent;")
            lines = QVBoxLayout(body)
            lines.setContentsMargins(0, 0, 8, 0)
            lines.setSpacing(2)
            locked = townhall.locked(village)
            sections = ([("Not unlocked yet", [(townhall.NAMES[f], why) for f, why in locked.items()])]
                        if locked else []) + list(townhall.overview(export).items())
            for title, rows in sections:
                if not rows:
                    continue
                lines.addSpacing(8)
                lines.addWidget(tint(CaptionLabel(title), MUTED))
                for name, detail in rows:
                    row = QHBoxLayout()
                    row.setSpacing(12)
                    label = _wrapping(StrongBodyLabel(name))
                    label.setFixedWidth(170)
                    row.addWidget(label, 0, Qt.AlignTop)
                    row.addWidget(_wrapping(BodyLabel(detail[:1].upper() + detail[1:])), 1, Qt.AlignTop)
                    lines.addLayout(row)
                    lines.addSpacing(4)
            scroll = SmoothScrollArea()
            WheelScroll(scroll)
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
            scroll.setWidget(body)
            body.setFixedWidth(456)
            scroll.setFixedHeight(min(body.sizeHint().height(), 440))
            self.viewLayout.addWidget(scroll)
        self.yesButton.setText("Close")
        self.cancelButton.hide()
        self.setClosableOnMaskClicked(True)
        self.widget.setMinimumWidth(520)
        self.widget.setMaximumWidth(620)


SECTION_TITLES = {"attack": "Attack", "search": "Search", "zone": "Deploy zone", "redline": "Red line",
                  "clan": "Clan", "capital": "Clan Capital", "clan_games": "Clan Games", "ranked": "Ranked",
                  "war": "Clan War", "schedule": "Schedule", "human": "Human-like", "walls": "Walls",
                  "upgrade": "Upgrades", "builder": "Builder Base", "bot": "Bot"}
REVIEW_TEXT_MAX = 80


def _review_text(value: Any) -> str:
    """A setting's value as the Review window shows it."""
    if isinstance(value, bool):
        text = tr("On") if value else tr("Off")
    elif isinstance(value, (list, tuple)):
        text = ", ".join(_review_text(v) for v in value) or tr("None")
    elif isinstance(value, dict):
        text = ", ".join(f"{k}: {_review_text(v)}" for k, v in value.items()) or tr("None")
    elif value is None or value == "":
        text = "—"
    else:
        text = str(value)
    return text if len(text) <= REVIEW_TEXT_MAX else text[:REVIEW_TEXT_MAX - 1] + "…"


def review_rows(changed: list, cards: dict, old: Config, new: Config) -> list[tuple[str, str, str, str]]:
    """``snapshots.changes`` as the Review window lists them: (section,
    setting, old value, new value), by section; a setting's name is its
    card's title where the window has one."""
    from farmbot import army

    shown = (form_values(old), form_values(new))
    order = list(SECTION_TITLES)
    rows = []
    for change in sorted(changed, key=lambda c: order.index(c.path.split(".")[0])
                         if c.path.split(".")[0] in order else len(order)):
        if change.path == "attack.army_name":  # (the army's own row says it)
            continue
        section, key = change.path.split(".", 1)
        card = cards.get(change.path)
        name = card.titleLabel.text() if card is not None else key.replace("_", " ").capitalize()
        texts = []
        for values, value in zip(shown, (change.old, change.new)):
            if change.path == "attack.army":
                texts.append(army.describe(value) if value else tr("None"))
            else:
                texts.append(_review_text(values[change.path] if change.path in values else value))
        rows.append((tr(SECTION_TITLES.get(section, section.replace("_", " ").capitalize())), name, *texts))
    return rows


class ReviewDialog(BelowTitleBar, MessageBoxBase):
    """Before settings come in from elsewhere (a share code, a saved setup,
    another profile, a restore): each one that changes, from → to. Apply
    or Cancel; nothing to change, only Close."""

    def __init__(self, title: str, rows: list[tuple[str, str, str, str]], army_: list | None, short: set,
                 problems: list[str], root: Path, parent: QWidget, brings: list | None = None, recipe: str = "",
                 picked: str = ""):
        """``brings``: the army a built-in setup brings, with a switch for
        using it (``use_army``), off at first when the account's own saved
        ``recipe``, or the army ``picked`` for it, would no longer be used."""
        from farmbot import army

        super().__init__(parent)
        self.use_army: SwitchButton | None = None
        self.viewLayout.addWidget(SubtitleLabel(title))
        if not rows and not brings:
            self.viewLayout.addWidget(_wrapping(BodyLabel("Nothing would change.")))
            self.yesButton.setText("Close")
            self.cancelButton.hide()
        else:
            self.viewLayout.addWidget(_wrapping(tint(CaptionLabel(
                "These settings change. Your emulator, alerts and storages stay as they are. History (under "
                "Share codes) can put them back for 7 days."), MUTED)))
            body = QWidget()
            body.setStyleSheet("background: transparent;")
            lines = QVBoxLayout(body)
            lines.setContentsMargins(0, 0, 8, 0)
            lines.setSpacing(2)
            section = None
            for heading, name, before, after in rows:
                if heading != section:
                    section = heading
                    lines.addSpacing(8)
                    lines.addWidget(tint(CaptionLabel(heading), MUTED))
                row = QHBoxLayout()
                row.setSpacing(10)
                label = _wrapping(StrongBodyLabel(name))
                label.setFixedWidth(190)
                row.addWidget(label, 0, Qt.AlignTop)
                row.addWidget(_wrapping(tint(BodyLabel(before), MUTED)), 1, Qt.AlignTop)
                row.addWidget(BodyLabel("→"), 0, Qt.AlignTop)
                row.addWidget(_wrapping(BodyLabel(after)), 1, Qt.AlignTop)
                lines.addLayout(row)
                lines.addSpacing(2)
            scroll = SmoothScrollArea()
            WheelScroll(scroll)
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
            scroll.setWidget(body)
            body.setFixedWidth(560)
            high = int(parent.window().height() * 0.6) if parent is not None else 440
            scroll.setFixedHeight(max(120, min(body.sizeHint().height(), high)))
            if rows:
                self.viewLayout.addWidget(scroll)
            else:
                scroll.deleteLater()
            if brings:
                self.use_army = SwitchButton()
                self.use_army.setChecked(not recipe and not picked)
                line = QHBoxLayout()
                line.addWidget(StrongBodyLabel("Use this army too"), 1)
                line.addWidget(self.use_army)
                self.viewLayout.addLayout(line)
                self.viewLayout.addWidget(_wrapping(BodyLabel(army.describe(brings))))
                about = tr("The bot builds it at its next visit home, sized to your camps. Heroes and siege machines "
                           "stay as they are.")
                if recipe:
                    about += " " + tr(f"Your saved recipe \"{recipe}\" isn't used while it's on.")
                elif picked:
                    about += " " + tr(f"Your army \"{picked}\" isn't used while it's on.")
                self.viewLayout.addWidget(_wrapping(tint(CaptionLabel(about), MUTED)))
            if problems:
                self.viewLayout.addWidget(_wrapping(tint(CaptionLabel(
                    "This account can't take the whole army:\n" + "\n".join(f"  • {p}" for p in problems)), BAD)))
            self.yesButton.setText("Apply")
            if brings or (army_ and army.ENABLED):
                view = PushButton(FIF.PEOPLE, "View army")
                view.clicked.connect(lambda: ArmyDialog(brings or army_, short, root, self.window()).exec())
                self.buttonLayout.insertWidget(0, view)
        self.setClosableOnMaskClicked(True)
        self.widget.setMinimumWidth(620)


class HistoryDialog(BelowTitleBar, MessageBoxBase):
    """The settings kept before each copy, paste or setup load of the last
    week (``snapshots``), newest first, each with Restore."""

    def __init__(self, snaps: list, parent: QWidget):
        super().__init__(parent)
        self.chosen = None
        self.restore_buttons: list[QAbstractButton] = []
        self.viewLayout.addWidget(SubtitleLabel("History"))
        if not snaps:
            self.viewLayout.addWidget(_wrapping(BodyLabel("No copies or pastes in the last 7 days.")))
        else:
            self.viewLayout.addWidget(_wrapping(tint(CaptionLabel(
                "Your settings before each copy, paste or setup load, kept 7 days. Restore puts back only "
                "what that one changed, and can be undone here too."), MUTED)))
        for snap in snaps:
            row = QHBoxLayout()
            row.setSpacing(12)
            words = QVBoxLayout()
            words.setSpacing(0)
            words.addWidget(_wrapping(StrongBodyLabel(snap.label)))
            count = len(snap.values)
            when = datetime.fromtimestamp(snap.time).strftime("%d %b %H:%M")
            words.addWidget(tint(CaptionLabel(f"{when} · {count} setting" if count == 1 else
                                              f"{when} · {count} settings"), MUTED))
            row.addLayout(words, 1)
            button = PushButton(FIF.HISTORY, "Restore")
            button.clicked.connect(lambda _=False, chosen=snap: self._choose(chosen))
            self.restore_buttons.append(button)
            row.addWidget(button, 0, Qt.AlignVCenter)
            self.viewLayout.addLayout(row)
        self.yesButton.setText("Close")
        self.cancelButton.hide()
        self.setClosableOnMaskClicked(True)
        self.widget.setMinimumWidth(480)

    def _choose(self, snap) -> None:
        self.chosen = snap
        self.accept()


class ArmyDialog(BelowTitleBar, MessageBoxBase):
    """An army to look over: each unit's picture, count and name, by kind;
    the ones this account can't take all of in red."""

    KIND_TITLES = {"troop": "Troops", "spell": "Spells", "siege": "Siege machines", "hero": "Heroes"}

    def __init__(self, army_: list, short: set, root: Path, parent: QWidget):
        from farmbot import army
        from farmbot.tasks.army import picture_name

        super().__init__(parent)
        self.pictures: list[QLabel] = []
        self.viewLayout.addWidget(SubtitleLabel("Army"))
        for kind in army.KINDS:
            units = [e for e in army_ if army.kind_of(e["id"]) == kind]
            if not units:
                continue
            self.viewLayout.addWidget(tint(CaptionLabel(self.KIND_TITLES[kind]), MUTED))
            grid = QGridLayout()
            grid.setHorizontalSpacing(12)
            grid.setVerticalSpacing(2)
            for i, entry in enumerate(units):
                cell = QVBoxLayout()
                cell.setSpacing(2)
                picture = QLabel()
                picture.setFixedSize(48, 48)
                image = QPixmap(str(Path(root) / "army" / f"{picture_name(entry['id'])}.png"))
                if image.isNull():
                    image = QPixmap(48, 48)
                    image.fill(QColor("#80808060"))
                picture.setPixmap(image.scaled(48, 48, Qt.KeepAspectRatio, Qt.SmoothTransformation))
                self.pictures.append(picture)
                cell.addWidget(picture, 0, Qt.AlignHCenter)
                if kind != "hero":
                    cell.addWidget(StrongBodyLabel(f"×{entry.get('count', 1)}"), 0, Qt.AlignHCenter)
                name = _wrapping(CaptionLabel(army.name_of(entry["id"])))
                name.setFixedWidth(84)
                name.setAlignment(Qt.AlignHCenter)
                if entry["id"] in short:
                    tint(name, BAD)
                    name.setToolTip("This account can't take it all")
                cell.addWidget(name, 0, Qt.AlignHCenter)
                grid.addLayout(cell, i // 6, i % 6, Qt.AlignTop)
            self.viewLayout.addLayout(grid)
            self.viewLayout.addSpacing(6)
        if short:
            self.viewLayout.addWidget(_wrapping(tint(CaptionLabel(
                "In red: this account can't take all of it (not unlocked, or no room). The bot builds what it can."),
                BAD)))
        self.yesButton.setText("Close")
        self.cancelButton.hide()
        self.setClosableOnMaskClicked(True)
        self.widget.setMinimumWidth(560)


class SuggestedDialog(BelowTitleBar, MessageBoxBase):
    """The suggested search amounts for every Town Hall, yours marked."""

    def __init__(self, town_hall: int | None, parent: QWidget):
        from farmbot.config import MAX_TOWN_HALL, town_hall_minimums

        super().__init__(parent)
        self.viewLayout.addWidget(SubtitleLabel("Suggested amounts"))
        self.viewLayout.addWidget(_wrapping(tint(CaptionLabel(
            "What a base must offer to be attacked, by your Town Hall: about 1 base in 4 does, from the bases "
            "COCFARM's farms searched. Dark elixir stays 0: with \"Any one is enough\" off, a base would need "
            "it as well."), MUTED)))
        grid = QGridLayout()
        grid.setHorizontalSpacing(28)
        grid.setVerticalSpacing(4)
        for col, title in enumerate(("Town Hall", "Gold", "Elixir", "Dark elixir")):
            grid.addWidget(tint(CaptionLabel(title), MUTED), 0, col, Qt.AlignRight if col else Qt.AlignLeft)
        self.rows: dict[int, list[QLabel]] = {}
        for th in range(1, MAX_TOWN_HALL + 1):
            amounts = town_hall_minimums(th)
            yours = th == town_hall
            kind = StrongBodyLabel if yours else BodyLabel
            cells = [kind(f"{th}  (yours)" if yours else str(th)),
                     *(kind(f"{amounts[k]:,}") for k in ("gold", "elixir", "dark"))]
            for col, cell in enumerate(cells):
                if yours:
                    tint(cell, ACCENT)
                grid.addWidget(cell, th, col, Qt.AlignRight if col else Qt.AlignLeft)
            self.rows[th] = cells
        self.viewLayout.addLayout(grid)
        self.yesButton.setText("Close")
        self.cancelButton.hide()
        self.setClosableOnMaskClicked(True)
        self.widget.setMinimumWidth(460)
        self.widget.setMaximumWidth(560)


class WhatsNewDialog(BelowTitleBar, MessageBoxBase):
    """What changed in the versions since the player last looked."""

    def __init__(self, notes: list[tuple[str, list[tuple[str, str, str]]]], parent: QWidget):
        from farmbot.whatsnew import KINDS

        super().__init__(parent)
        title = f"What's new in COCFARM {notes[0][0]}" if len(notes) == 1 else "What's new in COCFARM"
        self.viewLayout.addWidget(SubtitleLabel(title))
        # Several versions at once can be taller than the window: they scroll.
        body = QWidget()
        body.setStyleSheet("background: transparent;")
        lines = QVBoxLayout(body)
        lines.setContentsMargins(0, 0, 8, 0)
        for version, changes in notes:
            if len(notes) > 1:
                lines.addSpacing(6)
                lines.addWidget(StrongBodyLabel(f"Version {version}"))
            for kind in KINDS:
                here = [(headline, detail) for k, headline, detail in changes if k == kind]
                if not here:
                    continue
                lines.addSpacing(4)
                section = CaptionLabel(kind)
                tint(section, MUTED)
                lines.addWidget(section)
                for headline, detail in here:
                    lines.addWidget(_wrapping(StrongBodyLabel(f"•  {headline}")))
                    if detail:
                        text = _wrapping(BodyLabel(detail))
                        text.setContentsMargins(18, 0, 0, 4)
                        tint(text, MUTED)
                        lines.addWidget(text)
        scroll = SmoothScrollArea()
        WheelScroll(scroll)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        scroll.setWidget(body)
        body.setFixedWidth(456)  # the window's width less its margins and the scroll bar
        scroll.setFixedHeight(min(body.sizeHint().height(), 420))
        self.viewLayout.addWidget(scroll)
        self.yesButton.setText("Got it")
        self.cancelButton.hide()
        self.setClosableOnMaskClicked(True)  # a click anywhere outside closes it too
        self.widget.setMinimumWidth(520)
        self.widget.setMaximumWidth(620)
