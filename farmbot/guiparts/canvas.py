"""Pictures worked on in the window: a crop picked, a part blacked out."""

from __future__ import annotations

from typing import Callable

import numpy as np
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from farmbot.geometry import Rect
from farmbot.guiparts.looks import to_pixmap
from farmbot.i18n import tr
from farmbot.look import ACCENT, MUTED


class CropCanvas(QWidget):
    """Shows a screenshot scaled to fit; drag to select a box on it."""

    def __init__(self):
        super().__init__()
        self.image: np.ndarray | None = None
        self._pixmap: QPixmap | None = None
        self._start: QPoint | None = None
        self._box: QRect | None = None  # in image pixels
        self.on_change: Callable[[], None] = lambda: None
        self.setMinimumHeight(360)
        self.setCursor(Qt.CrossCursor)

    def set_image(self, image: np.ndarray) -> None:
        self.image, self._pixmap, self._box = image, to_pixmap(image), None
        self.on_change()
        self.update()

    def selection(self) -> Rect | None:
        if self._box is None or self._box.width() < 4 or self._box.height() < 4:
            return None
        b = self._box
        return Rect(b.x(), b.y(), b.width(), b.height())

    def crop(self) -> np.ndarray | None:
        r = self.selection()
        if self.image is None or r is None:
            return None
        return self.image[r.y:r.y + r.h, r.x:r.x + r.w].copy()

    def select(self, rect: Rect | None) -> None:
        self._box = QRect(rect.x, rect.y, rect.w, rect.h) if rect else None
        self.on_change()
        self.update()

    def _frame(self) -> tuple[QRect, float]:
        """Where the image is drawn, and widget pixels per image pixel."""
        iw, ih = self._pixmap.width(), self._pixmap.height()
        scale = min(self.width() / iw, self.height() / ih)
        w, h = round(iw * scale), round(ih * scale)
        return QRect((self.width() - w) // 2, (self.height() - h) // 2, w, h), scale

    def _to_image(self, pos: QPoint) -> QPoint:
        frame, scale = self._frame()
        x = min(max(round((pos.x() - frame.x()) / scale), 0), self._pixmap.width())
        y = min(max(round((pos.y() - frame.y()) / scale), 0), self._pixmap.height())
        return QPoint(x, y)

    def mousePressEvent(self, event) -> None:
        if self._pixmap is not None and event.button() == Qt.LeftButton:
            self._start = self._to_image(event.position().toPoint())
            self._box = QRect(self._start, self._start)
            self.update()

    def mouseMoveEvent(self, event) -> None:
        if self._start is not None:
            self._box = QRect(self._start, self._to_image(event.position().toPoint())).normalized()
            self.update()

    def mouseReleaseEvent(self, event) -> None:
        if self._start is not None:
            self._start = None
            self.on_change()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(255, 255, 255, 10))
        if self._pixmap is None:
            painter.setPen(QColor(str(MUTED)))
            painter.drawText(self.rect(), Qt.AlignCenter,
                             tr("Take a screenshot or open one, then drag a box around the button."))
            return
        frame, scale = self._frame()
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.drawPixmap(frame, self._pixmap)
        if self._box is not None:
            b = self._box
            shown = QRect(frame.x() + round(b.x() * scale), frame.y() + round(b.y() * scale),
                          round(b.width() * scale), round(b.height() * scale))
            painter.fillRect(shown, QColor(76, 154, 255, 50))
            painter.setPen(QPen(QColor(str(ACCENT)), 2))
            painter.drawRect(shown)


class RedactEditor(QWidget):
    """A screenshot to share, with a box over each thing blocked out (the
    ones COCFARM put there and the user's own): drag on the picture to add
    one, drag a box to move it, its edges or corners to resize it; a
    right-click, or Delete on the picked one, takes it off."""

    HANDLE = 6  # widget px either side of an edge or corner that grab it
    SMALLEST = 6  # image px: a box drawn smaller isn't kept
    _CURSORS = {"move": Qt.SizeAllCursor, "tl": Qt.SizeFDiagCursor, "br": Qt.SizeFDiagCursor,
                "tr": Qt.SizeBDiagCursor, "bl": Qt.SizeBDiagCursor, "l": Qt.SizeHorCursor, "r": Qt.SizeHorCursor,
                "t": Qt.SizeVerCursor, "b": Qt.SizeVerCursor}

    def __init__(self, empty: str = "No error screenshot picked."):
        super().__init__()
        self.image: np.ndarray | None = None  # the screenshot as saved
        self.areas: list[tuple[str, Rect]] = []  # (what it covers, where), drawn in this order
        self.selected: int | None = None
        self.on_change: Callable[[], None] = lambda: None
        self._empty = empty
        self._view: np.ndarray | None = None  # the screenshot with the boxes blocked out
        self._pixmap: QPixmap | None = None
        self._drag: tuple[str, QPoint, Rect, bool] | None = None  # (edge or "move", start, box before, a new box)
        self._history: list[tuple[list[tuple[str, Rect]], int | None]] = []
        self.setMinimumHeight(300)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)

    # ---- what's shown
    def set_image(self, image: np.ndarray, areas: list[tuple[str, Rect]]) -> None:
        self.image, self.areas, self.selected, self._history = image, list(areas), None, []
        self._render()

    def clear(self) -> None:
        self.image, self.areas, self.selected, self._history = None, [], None, []
        self._view, self._pixmap = None, None
        self.update()

    def view(self) -> np.ndarray | None:
        """The picture as it will be shared."""
        return self._view

    def _render(self) -> None:
        from farmbot import redact

        if self.image is not None:
            self._view = redact.cover(self.image.copy(), self.areas)
            self._pixmap = to_pixmap(self._view)
        self.update()

    def _changed(self) -> None:
        self._render()
        self.on_change()

    # ---- changes (each can be undone)
    def _remember(self) -> None:
        self._history.append((list(self.areas), self.selected))
        del self._history[:-100]

    def can_undo(self) -> bool:
        return bool(self._history)

    def undo(self) -> None:
        if self._history:
            self.areas, self.selected = self._history.pop()
            self._changed()

    def add(self, what: str, rect: Rect) -> None:
        self._remember()
        self.areas.append((what, rect))
        self.selected = len(self.areas) - 1
        self._changed()

    def remove_selected(self) -> None:
        if self.selected is not None:
            self._remember()
            del self.areas[self.selected]
            self.selected = None
            self._changed()

    def reset(self, areas: list[tuple[str, Rect]]) -> None:
        self._remember()
        self.areas, self.selected = list(areas), None
        self._changed()

    # ---- where things are
    def _frame(self) -> tuple[QRect, float]:
        iw, ih = self._pixmap.width(), self._pixmap.height()
        scale = min(self.width() / iw, self.height() / ih)
        w, h = round(iw * scale), round(ih * scale)
        return QRect((self.width() - w) // 2, (self.height() - h) // 2, w, h), scale

    def _to_image(self, pos: QPoint) -> QPoint:
        frame, scale = self._frame()
        x = min(max(round((pos.x() - frame.x()) / scale), 0), self._pixmap.width())
        y = min(max(round((pos.y() - frame.y()) / scale), 0), self._pixmap.height())
        return QPoint(x, y)

    def shown(self, r: Rect) -> QRect:
        """Where box ``r`` (in image pixels) is drawn on the widget."""
        frame, scale = self._frame()
        return QRect(frame.x() + round(r.x * scale), frame.y() + round(r.y * scale),
                     max(round(r.w * scale), 1), max(round(r.h * scale), 1))

    def hit(self, pos: QPoint) -> tuple[int | None, str | None]:
        """The box at ``pos`` and what of it: an edge or corner ("t", "br"…)
        or "move" (inside). The picked box first, then the top one."""
        if self._pixmap is None:
            return None, None
        order = list(range(len(self.areas) - 1, -1, -1))
        if self.selected is not None:
            order.remove(self.selected)
            order.insert(0, self.selected)
        h = self.HANDLE
        for i in order:
            r = self.shown(self.areas[i][1])
            if not r.adjusted(-h, -h, h, h).contains(pos):
                continue
            x, y = pos.x(), pos.y()
            edge = (("t" if abs(y - r.top()) <= h else "b" if abs(y - r.bottom()) <= h else "")
                    + ("l" if abs(x - r.left()) <= h else "r" if abs(x - r.right()) <= h else ""))
            if edge or r.contains(pos):
                return i, edge or "move"
        return None, None

    # ---- the mouse and keys
    def mousePressEvent(self, event) -> None:
        if self._pixmap is None:
            return
        self.setFocus()
        pos = event.position().toPoint()
        i, part = self.hit(pos)
        if event.button() == Qt.RightButton:
            if i is not None:
                self.selected = i
                self.remove_selected()
            return
        if event.button() != Qt.LeftButton:
            return
        start = self._to_image(pos)
        self._remember()
        if i is None:  # a new box, from here
            self.areas.append(("by hand", Rect(start.x(), start.y(), 0, 0)))
            self.selected, part = len(self.areas) - 1, "br"
        else:
            self.selected = i
        self._drag = (part, start, self.areas[self.selected][1], i is None)
        self._changed()

    def mouseMoveEvent(self, event) -> None:
        pos = event.position().toPoint()
        if self._drag is None:
            _, part = self.hit(pos)
            self.setCursor(self._CURSORS.get(part, Qt.CrossCursor))
            return
        part, start, b, _new = self._drag
        at = self._to_image(pos)
        dx, dy = at.x() - start.x(), at.y() - start.y()
        width, height = self._pixmap.width(), self._pixmap.height()
        if part == "move":
            x = min(max(b.x + dx, 0), max(width - b.w, 0))
            y = min(max(b.y + dy, 0), max(height - b.h, 0))
            r = Rect(x, y, b.w, b.h)
        else:
            x0, y0, x1, y1 = b.x, b.y, b.x + b.w, b.y + b.h
            if "l" in part:
                x0 += dx
            if "r" in part:
                x1 += dx
            if "t" in part:
                y0 += dy
            if "b" in part:
                y1 += dy
            x0, x1 = sorted((min(max(x0, 0), width), min(max(x1, 0), width)))
            y0, y1 = sorted((min(max(y0, 0), height), min(max(y1, 0), height)))
            r = Rect(x0, y0, x1 - x0, y1 - y0)
        what, _ = self.areas[self.selected]
        self.areas[self.selected] = (what, r)
        self._render()

    def mouseReleaseEvent(self, event) -> None:
        if self._drag is None:
            return
        _part, _start, before, new = self._drag
        self._drag = None
        r = self.areas[self.selected][1]
        if new and (r.w < self.SMALLEST or r.h < self.SMALLEST):  # a click, not a box: just picks nothing
            self.areas.pop()
            self.selected = None
            self._history.pop()
        elif r == before:  # a click on a box: picked, nothing changed
            self._history.pop()
        self._changed()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            self.remove_selected()
        elif event.key() == Qt.Key_Z and event.modifiers() & Qt.ControlModifier:
            self.undo()
        elif event.key() == Qt.Key_Escape and self.selected is not None:
            self.selected = None
            self._changed()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event) -> None:
        from farmbot import redact

        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(255, 255, 255, 10))
        if self._pixmap is None:
            painter.setPen(QColor(str(MUTED)))
            painter.drawText(self.rect(), Qt.AlignCenter, tr(self._empty))
            return
        frame, _ = self._frame()
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.drawPixmap(frame, self._pixmap)
        accent = QColor(str(ACCENT))
        font = painter.font()
        font.setPixelSize(11)
        font.setBold(True)
        painter.setFont(font)
        for i, (what, r) in enumerate(self.areas):
            box = self.shown(r)
            picked = i == self.selected
            pen = QPen(accent if picked or what == "by hand" else QColor(255, 255, 255, 200), 2 if picked else 1)
            if what != "by hand" and not picked:
                pen.setStyle(Qt.DashLine)  # COCFARM's own boxes: dashed
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(box)
            label = redact.LABELS.get(what, what)
            tag_w = painter.fontMetrics().horizontalAdvance(label) + 10
            if box.width() > tag_w and box.height() > 18:
                tag = QRect(box.x() + 1, box.y() + 1, tag_w, 16)
                painter.fillRect(tag, accent if picked or what == "by hand" else QColor(0, 0, 0, 150))
                painter.setPen(QColor(255, 255, 255))
                painter.drawText(tag, Qt.AlignCenter, label)
            if picked:
                painter.setPen(QPen(accent, 1))
                painter.setBrush(QColor(255, 255, 255))
                for hx in (box.left(), box.center().x(), box.right()):
                    for hy in (box.top(), box.center().y(), box.bottom()):
                        if (hx, hy) != (box.center().x(), box.center().y()):
                            painter.drawRect(QRect(hx - 4, hy - 4, 8, 8))
                painter.setBrush(Qt.NoBrush)
