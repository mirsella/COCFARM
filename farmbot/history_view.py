"""What the History page draws itself: each resource's bars over time, and
the rows of the attack list."""

from __future__ import annotations

from math import cos, pi, sin

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QToolTip, QWidget
from qfluentwidgets import TableItemDelegate, TableWidget, getFont, isDarkTheme

from farmbot import look, motion

LOOT = Qt.UserRole + 1  # an item's (gained, offered, the longest offered of the column), as short texts
DAY = Qt.UserRole + 2  # a day's heading: (the day, what it earned)
STARS = Qt.UserRole + 3  # how many stars (0-3)
STAR = look.Tone("#f5c542", "#8a6100")

BAR_MAX = 24  # px: a few days don't make walls of them
BAR_GAP = 2
BARS_HEIGHT = 84
LABEL_HEIGHT = 20


def _sides(mirrored: bool) -> tuple[Qt.AlignmentFlag, Qt.AlignmentFlag]:
    """Where a line of text starts and ends. (Absolute: a painter in a
    mirrored window would swap left and right once more.)"""
    left, right = Qt.AlignLeft | Qt.AlignAbsolute, Qt.AlignRight | Qt.AlignAbsolute
    return (right, left) if mirrored else (left, right)


class LootBars(QWidget):
    """One resource's gains, a bar for each day (or hour, week, month...), the
    first and the last named under them. Pointing at one says its amount."""

    pointed = Signal(int)  # the bar under the mouse (-1: none), so the other resources' light up with it

    def __init__(self, colour: look.Tone):
        super().__init__()
        self.colour = colour
        self.values: list[int] = []
        self.names: list[str] = []
        self.tips: list[str] = []
        self.at = -1
        self.grown = 1.0  # how far the bars have come up
        self._growing = None
        self.setFixedHeight(BARS_HEIGHT + LABEL_HEIGHT)
        self.setMouseTracking(True)

    def show_values(self, values: list[int], names: list[str], tips: list[str]) -> None:
        self.values, self.names, self.tips, self.at = values, names, tips, -1
        self.update()

    def grow(self) -> None:
        """The bars come up from their line: another stretch of time's."""
        if self._growing is not None:
            self._growing.stop()
            self._growing = None
        if not self.isVisible():
            return

        def step(x: float) -> None:
            self.grown = x
            self.update()

        def done() -> None:
            self._growing = None

        self.grown = 0.0
        self._growing = motion.run(step, motion.travel(BARS_HEIGHT * 5), done, self, motion.GLIDE)

    def point_at(self, index: int) -> None:
        if index != self.at:
            self.at = index
            self.update()

    def _slot(self) -> float:
        return self.width() / max(len(self.values), 1)

    def index_at(self, x: float) -> int:
        """The bar whose column holds ``x`` (the whole height counts), or -1."""
        if self.isRightToLeft():
            x = self.width() - x
        index = int(x // self._slot()) if self.values and x >= 0 else -1
        return index if index < len(self.values) else -1

    def bar(self, index: int) -> QRectF:
        slot, value = self._slot(), max(self.values[index], 0)
        peak = max(max(self.values), 1)
        width = min(max(slot - BAR_GAP, 1), BAR_MAX)
        height = max(value / peak * (BARS_HEIGHT - 2), 2) * self.grown if value else 0
        x = index * slot + (slot - width) / 2
        if self.isRightToLeft():
            x = self.width() - x - width
        return QRectF(x, BARS_HEIGHT - height, width, height)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        index = self.index_at(event.position().x())
        if index != self.at:
            self.point_at(index)
            self.pointed.emit(index)
        if index >= 0:
            QToolTip.showText(event.globalPosition().toPoint(), self.tips[index], self)
        else:
            QToolTip.hideText()

    def leaveEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        self.point_at(-1)
        self.pointed.emit(-1)
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt's name)
        if not self.values:
            return
        dark = isDarkTheme()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        for i in range(len(self.values)):
            box = self.bar(i)
            if not box.height():
                continue
            fill = self.colour.of(dark)
            if self.at >= 0 and i != self.at:
                fill.setAlphaF(0.4)
            radius = min(4.0, box.width() / 2, box.height())
            path = QPainterPath()  # round at the top only: it stands on the line
            path.moveTo(box.bottomLeft())
            path.lineTo(box.left(), box.top() + radius)
            path.quadTo(box.topLeft(), QPointF(box.left() + radius, box.top()))
            path.lineTo(box.right() - radius, box.top())
            path.quadTo(box.topRight(), QPointF(box.right(), box.top() + radius))
            path.lineTo(box.bottomRight())
            painter.fillPath(path, fill)
        painter.setPen(QPen(look.DIVIDER.of(dark), 1))
        painter.drawLine(QPointF(0, BARS_HEIGHT + 0.5), QPointF(self.width(), BARS_HEIGHT + 0.5))
        painter.setPen(look.MUTED.of(dark))
        painter.setFont(getFont(look.HELP_PX))
        metrics = painter.fontMetrics()
        first, last = self.names[0], self.names[-1]
        under = QRect(0, BARS_HEIGHT + 3, self.width(), LABEL_HEIGHT - 3)
        start, end = _sides(self.isRightToLeft())
        if len(self.values) == 1:
            painter.drawText(under, Qt.AlignCenter, first)
        elif metrics.horizontalAdvance(first) + metrics.horizontalAdvance(last) + 12 <= self.width():
            painter.drawText(under, start | Qt.AlignVCenter, first)
            painter.drawText(under, end | Qt.AlignVCenter, last)
        else:  # (weeks' names in a narrow window: when it starts is enough)
            painter.drawText(under, start | Qt.AlignVCenter, metrics.elidedText(first, Qt.ElideRight, self.width()))


class Veil(QWidget):
    """What a part of the window looked like, over what it shows now: it
    fades off, so one thing turns into the other. A picture, so it costs the
    same however much is in it."""

    def __init__(self, view: QWidget, top: int):
        """Everything of ``view`` from ``top`` down."""
        super().__init__(view)
        self.strength = 1.0
        self.picture = None
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        rect = view.rect().adjusted(0, top, 0, 0)
        if view.isVisible() and motion.enabled() and rect.height() > 0:
            self.picture = view.grab(rect)
            self.setGeometry(rect)
            self.show()

    def leave(self) -> None:
        if self.picture is None:
            self.deleteLater()
            return

        def step(x: float) -> None:
            self.strength = 1.0 - x
            self.update()

        self.raise_()
        motion.run(step, motion.SWAP, self.deleteLater, self)

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt's name)
        painter = QPainter(self)
        painter.setOpacity(self.strength)
        painter.drawPixmap(0, 0, self.picture)


STAR_PX = 14
STAR_GAP = 3


def _star(x: float, y: float) -> QPolygonF:
    """A star STAR_PX wide whose box starts at ``x``, ``y``."""
    r = STAR_PX / 2
    return QPolygonF([QPointF(x + r + k * r * sin(i * pi / 5), y + r - k * r * cos(i * pi / 5))
                      for i, k in enumerate([1, 0.45] * 5)])


class AttackRows(TableItemDelegate):
    """The cells of the History page's tables: what was gained, with what the
    base offered quieter beside it; stars as stars; each day's heading; plain
    texts."""

    SIDE = 12  # px: the headings have it too, so they stand over what's under them
    FONT = 14

    def initStyleOption(self, option, index) -> None:  # noqa: N802 (Qt's name)
        super().initStyleOption(option, index)
        option.text = ""  # (drawn below; the item keeps its text for screen readers)

    def paint(self, painter, option, index) -> None:
        day, loot, stars = index.data(DAY), index.data(LOOT), index.data(STARS)
        rect = QRect(option.rect)
        if day is None:
            super().paint(painter, option, index)
        elif index.row():  # a line over each day but the first
            painter.setPen(look.DIVIDER.of(isDarkTheme()))
            painter.drawLine(rect.left() + self.SIDE, rect.top() + 6, rect.right() - self.SIDE, rect.top() + 6)
        dark = isDarkTheme()
        mirrored = option.direction == Qt.RightToLeft
        start, end = _sides(mirrored)
        inner = rect.adjusted(self.SIDE, 0, -self.SIDE, 0)
        painter.save()
        if day is not None:
            inner.setTop(inner.top() + (12 if index.row() else 0))
            painter.setFont(getFont(self.FONT, QFont.DemiBold))
            painter.setPen(look.INK.of(dark))
            painter.drawText(inner, start | Qt.AlignVCenter, day[0])
            taken = painter.fontMetrics().horizontalAdvance(day[0]) + 16
            painter.setFont(getFont(look.HELP_PX))
            painter.setPen(look.MUTED.of(dark))
            rest = inner.adjusted(0, 0, -taken, 0) if mirrored else inner.adjusted(taken, 0, 0, 0)
            painter.drawText(rest, end | Qt.AlignVCenter,
                             painter.fontMetrics().elidedText(day[1], Qt.ElideRight, rest.width()))
        elif loot is not None:
            gained, offered, widest = loot
            painter.setFont(getFont(look.HELP_PX))
            aside = max(painter.fontMetrics().horizontalAdvance(text) for text in (offered, widest))
            painter.setPen(look.MUTED.of(dark))
            painter.drawText(inner, end | Qt.AlignVCenter, offered)
            painter.setFont(getFont(self.FONT, QFont.DemiBold))
            painter.setPen(look.INK.of(dark))
            room = inner.adjusted(aside + 8, 0, 0, 0) if mirrored else inner.adjusted(0, 0, -aside - 8, 0)
            painter.drawText(room, end | Qt.AlignVCenter, gained)
        elif stars is not None:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            step = STAR_PX + STAR_GAP
            left = inner.left() if mirrored else inner.right() + 1 - 3 * step + STAR_GAP
            for i in range(3):
                painter.setBrush((STAR if i < stars else look.DIVIDER).of(dark))
                place = 2 - i if mirrored else i
                painter.drawPolygon(_star(left + place * step, inner.center().y() - STAR_PX / 2 + 1))
        else:
            painter.setFont(getFont(self.FONT))
            painter.setPen(look.INK.of(dark))
            side = end if (index.data(Qt.TextAlignmentRole) or 0) & int(Qt.AlignRight) else start
            painter.drawText(inner, side | Qt.AlignVCenter, index.data() or "")
        painter.restore()


class FlatTable(TableWidget):
    """A table as tall as its rows, part of its panel: the mouse wheel over
    it turns the page (Fluent's own scrolling kept it for the table)."""

    def __init__(self):
        super().__init__()
        self.viewport().removeEventFilter(self.scrollDelagate)
        self.delegate = AttackRows(self)
        self.setItemDelegate(self.delegate)

    def wheelEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        event.ignore()


def fit_column(table, column: int, least: int = 0) -> None:
    """``column`` as wide as its heading or its longest text needs (``least``: what it draws)."""
    side = 2 * AttackRows.SIDE + 2
    small = QFontMetrics(getFont(look.HELP_PX))
    heading = max(small.horizontalAdvance(line) for line in table.horizontalHeaderItem(column).text().split("\n"))
    plain = QFontMetrics(getFont(AttackRows.FONT))
    texts = [table.item(r, column) for r in range(table.rowCount())]
    longest = max((plain.horizontalAdvance(i.text()) for i in texts if i is not None and i.data(DAY) is None),
                  default=0)
    table.setColumnWidth(column, max(heading, longest, least) + side)


STARS_WIDTH = 3 * STAR_PX + 2 * STAR_GAP
