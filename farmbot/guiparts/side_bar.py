"""The side bar's search and its motion, and the ring round what the keyboard is on."""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

from PySide6.QtCore import (QAbstractAnimation, QEvent, QObject, QPoint, QRect, QRectF, QSize, QStringListModel, Qt,
                            QTimer)
from PySide6.QtGui import QAction, QColor, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QCompleter, QWidget
from qfluentwidgets import FluentIcon as FIF, LineEdit, MenuAnimationType, NavigationWidget, TransparentToolButton
from qfluentwidgets.components.widgets.line_edit import CompleterMenu

from farmbot import motion
from farmbot.guiparts.cards import _mirror_text_margins
from farmbot.i18n import tr
from farmbot.look import INK

if TYPE_CHECKING:
    from farmbot.gui import FarmbotWindow


class FocusRing(QWidget):
    """A line around what the keyboard is on, while it's moved with the
    keyboard (Fluent's controls hardly show it). It sits beside the control
    in its parent, so it scrolls with it."""

    KEYS = (Qt.Key_Tab, Qt.Key_Backtab, Qt.Key_Up, Qt.Key_Down, Qt.Key_Left, Qt.Key_Right)

    def __init__(self) -> None:
        super().__init__()
        self.on: QWidget | None = None
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.NoFocus)

    def follow(self, widget: QWidget | None) -> None:
        if self.on is not None:
            with contextlib.suppress(RuntimeError):  # (deleted meanwhile)
                self.on.removeEventFilter(self)
        self.on = widget
        parent = widget.parentWidget() if widget is not None else None
        if parent is None:
            self.hide()
            return
        self.setParent(parent)
        widget.installEventFilter(self)
        self._place()
        self.show()
        self.raise_()

    def _place(self) -> None:
        self.setGeometry(self.on.geometry().adjusted(-3, -3, 3, 3))

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt's name)
        if obj is self.on:
            if event.type() in (QEvent.Move, QEvent.Resize):
                self._place()
            elif event.type() == QEvent.Hide:
                self.hide()
        return False

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(str(INK)), 2))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 7, 7)


# ====================================================================== pages
class FoundMenu(CompleterMenu):
    """The search box's results: as wide as the longest (the box is narrower
    than a setting's name and place), lined up with the box."""

    def popup(self) -> None:
        words = QFontMetrics(self.view.font())
        self.view.setMinimumWidth(max([self.lineEdit.width(), *(words.horizontalAdvance(i) + 60 for i in self.items)]))
        self.adjustSize()
        super().popup()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt's name)
        """Enter: the result picked with the arrows, else the first. (The
        library's list would do both, and stay open.)"""
        if event.type() == QEvent.KeyPress and event.key() in (Qt.Key_Return, Qt.Key_Enter):
            row = self.view.currentRow()
            self.close()
            if row >= 0:
                self.activated.emit(self.items[row])
            else:
                self.lineEdit.returnPressed.emit()
            return True
        return super().eventFilter(obj, event)

    def exec(self, pos, ani=True, aniType=MenuAnimationType.DROP_DOWN):  # noqa: N803 (the library's names)
        box, edge = self.lineEdit, self.layout().contentsMargins()
        left = box.mapToGlobal(QPoint(0, 0)).x() - edge.left()
        if box.isRightToLeft():  # (the side bar is on the right)
            left = box.mapToGlobal(QPoint(box.width(), 0)).x() + edge.right() - self.width()
        return super().exec(QPoint(left, pos.y()), ani, aniType)


class SideBarMotion(QObject):
    """How the side bar opens and closes (its ≡ button). Fluent's own took
    150 ms, a third of the way in its first step, and the names, the current
    page's highlight and the search box stayed their full width until they
    snapped at the end. Here it sets off gently, they shrink, grow and fade
    along with it, and another click part-way turns it round."""

    CLOSED = 48  # px, as Fluent's

    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.ani = panel.expandAni
        self.ani.setEasingCurve(motion.GLIDE)
        self.ani.setDuration(motion.length(motion.SIDE))
        self.ani.valueChanged.connect(lambda *_: self._along())
        self.ani.finished.connect(self._settled)
        panel.menuButton.clicked.disconnect(panel.toggle)
        panel.menuButton.clicked.connect(self.toggle)

    def toggle(self, *_) -> None:
        panel, ani = self.panel, self.ani
        if ani.state() != QAbstractAnimation.Running:
            panel.toggle()
            return
        width, opening = panel.width(), bool(ani.property("expand"))
        ani.stop()
        if opening:
            panel.collapse()
            return
        panel.expand()  # (it starts from closed: from where it is instead)
        ani.stop()
        ani.setStartValue(QRect(panel.pos(), QSize(width, panel.height())))
        ani.start()

    def _along(self) -> None:
        """What's in the side bar, as wide and as clear as it's open."""
        width = self.panel.width()
        open_ = max(0.0, min(1.0, (width - self.CLOSED) / max(self.panel.expandWidth - self.CLOSED, 1)))
        for item in self.panel.items.values():
            w = item.widget
            if w.isCompacted:
                continue
            across = round(40 + (w.EXPAND_WIDTH - 40) * open_)  # (40: as Fluent's closed ones)
            for part in (w, getattr(w, "itemWidget", None)):
                if part is not None:
                    part.setFixedWidth(across)
            self._names(w, max(0.0, open_ * 1.4 - 0.4))  # (gone before there's no room for them)
        # The page makes room in the same step, not the next (in Arabic and
        # Persian, the side bar stood past the window's edge until it did).
        self.panel.window().layout().activate()

    @staticmethod
    def _names(w: QWidget, clear: float) -> None:
        light, dark = QColor(w.lightTextColor), QColor(w.darkTextColor)
        light.setAlphaF(clear)
        dark.setAlphaF(clear)
        w.setTextColor(light, dark)

    def _settled(self) -> None:
        self._along()
        for item in self.panel.items.values():
            self._names(item.widget, 1.0)  # (closed: not drawn, but there when it's opened at once)


class FindSetting(NavigationWidget):
    """The side bar's search box: type a word or two of any setting, pick it,
    and the window goes to it. With the side bar collapsed: a button that opens it."""

    MOST = 8  # settings listed at once

    def __init__(self, window: FarmbotWindow):
        super().__init__(isSelectable=False)
        self.window_ = window
        self.found: dict[str, QWidget] = {}
        self.looking = False  # more pages are on their way
        self.entered = False  # Enter pressed: the first one found is gone to
        self.box = LineEdit(self)
        self.box.setPlaceholderText("Find a setting")
        self.box.setToolTip("Type a word of the setting you're after (Ctrl+F)")
        self.box.addAction(QAction(FIF.SEARCH.qicon(), "", self.box), LineEdit.ActionPosition.LeadingPosition)
        self.box.leftButtons[0].setFocusPolicy(Qt.NoFocus)
        _mirror_text_margins(self.box)
        self.model = QStringListModel(self)
        completer = QCompleter(self.model, self.box)
        completer.setCompletionMode(QCompleter.UnfilteredPopupCompletion)  # (search() has picked them)
        completer.setMaxVisibleItems(self.MOST)
        completer.activated[str].connect(self._picked)
        self.box.setCompleter(completer)
        self.box.setCompleterMenu(FoundMenu(self.box))
        self.box.textEdited.connect(self.search)
        self.box.returnPressed.connect(self._first)
        self.button = TransparentToolButton(FIF.SEARCH, self)
        self.button.setToolTip("Find a setting (Ctrl+F)")
        self.button.setFixedSize(40, 36)
        self.button.clicked.connect(self.open)
        self._fit()

    def setCompacted(self, isCompacted: bool) -> None:  # noqa: N802, N803 (Qt's names)
        super().setCompacted(isCompacted)
        self._fit()

    def _fit(self) -> None:
        self.box.setGeometry(4, 1, max(self.width() - 8, 0), 33)
        self.box.setVisible(not self.isCompacted)
        self.button.setVisible(self.isCompacted)

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        super().resizeEvent(event)
        self._fit()

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        pass  # (the box draws itself)

    def open(self) -> None:
        if self.isCompacted:
            self.window_._dock_side_bar()
        self.box.setFocus()
        self.box.selectAll()

    def search(self, text: str) -> None:
        """List the settings that hold every word of ``text``: in their title first, then in their explanation."""
        words = text.lower().split()
        ranked = []
        for title, place, more, card in self.window_.settings_index() if words else ():
            name = title.lower()
            if all(w in name for w in words):
                rank = 0 if name.startswith(words[0]) else 1
            elif all(w in f"{name} {more}" for w in words):
                rank = 2
            else:
                continue
            ranked.append((rank, len(ranked), f"{title}  ·  {place}", card))
        self.found = {}
        for _rank, _n, label, card in sorted(ranked, key=lambda r: r[:2]):
            if len(self.found) < self.MOST:
                self.found.setdefault(label, card)
        self.model.setStringList(list(self.found) or ([tr("No setting found")] if words else []))
        # Pages not opened yet: made one by one, their settings listed as they come.
        self.looking = bool(words) and self.window_.make_next(self._again)

    def _again(self) -> None:
        if not self.box.text() or not self.box.isVisible():
            self.looking = self.entered = False
            return
        self.search(self.box.text())
        if self.entered:  # (Enter was pressed before anything was found)
            self._first()
        else:
            self.box._showCompleterMenu()

    def _first(self) -> None:
        if not self.found and not self.looking:
            self.search(self.box.text())
        self.entered = bool(self.box.text()) and not self.found and self.looking
        if self.found:
            self._picked(next(iter(self.found)))

    def _picked(self, label: str) -> None:
        card = self.found.get(label)
        QTimer.singleShot(0, self.box, self.box.clear)  # (after the list has put its text in the box)
        if card is not None:
            self.window_.go_to_card(card)
