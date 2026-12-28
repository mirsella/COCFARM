"""What opens and closes on a page, drawn from a picture while it moves.

Drawing a page's settings takes up to 20 ms in a big window, too long for
every frame of a movement: a section opened in a dozen jerks. So the page is
pictured once, with all of what moves showing, and each frame only puts the
parts of that picture where they are by then: what's above, what shows of
the section so far, and what's below it. The settings themselves move
underneath as ever; this only covers them meanwhile (clicks go through), and
is gone once they're still.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPixmap, QRegion
from PySide6.QtWidgets import QScrollArea, QWidget

EDGE = 14  # px at a section's end that travel with what's below: the lower edge of its box
FADE = 60  # px over which a section's box comes and goes (as FoldCard.paint_open)
SIDE = 2  # px left uncovered at either side: the window's own line runs there
SPARE = 48  # px pictured beyond what should show (the room at a page's end comes and goes)


@dataclass
class Cut:
    """A part of the page that opens or closes, in the picture's place for it."""

    widgets: list[QWidget]  # what grows or shrinks, one under the other
    header: int  # px of the first that always show (a section's title row)
    top: int
    height: int  # with all of it showing
    left: int = 0
    width: int = 0
    edge: int = 0
    behind: QColor | None = None  # a section's: what it fades into

    def showing(self) -> int:
        """How much of it shows now."""
        return min(max(sum(w.height() for w in self.widgets) - self.header, 0), self.height)


class Slide(QWidget):
    """Covers ``page``'s view while ``cuts`` move. ``live``: the few things
    drawn anew at each frame (a title row with its arrow, a switch turning)."""

    def __init__(self, page: QScrollArea, cuts: list[Cut], live: list[QWidget], ends_at: int):
        """Made while all of the cuts show. ``ends_at``: how far down the page will have scrolled."""
        super().__init__(page.viewport())
        self.page, self.cuts = page, sorted(cuts, key=lambda cut: cut.top)
        body, view = page.widget(), page.viewport()
        moving = [w for cut in cuts for w in cut.widgets]
        self.live = [w for w in live if body.isAncestorOf(w) and w not in moving]
        self.under: list[QPixmap | None] = []  # what's behind each of those
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_OpaquePaintEvent)  # (so nothing under it is drawn)
        self.parts: list[tuple[int, int, QPixmap]] = []  # from, to (on the page), its picture
        self.back = _behind(page)
        if self.back.alpha() == 255:
            self._picture(body, view.height(), page.verticalScrollBar().value(), ends_at)
        self.moving = sum(cut.height for cut in self.cuts)
        self.ends_at, self.reach_full = ends_at, page.overflow()  # (with all of it showing)
        self._bar = page.delegate.vScrollBar
        self._thumb: tuple[int, float, float, int, float, float] | None = None  # see aim
        self._aim: int | None = None
        view.installEventFilter(self)
        self.setGeometry(view.rect().adjusted(SIDE, 0, -SIDE, 0))

    def _picture(self, body: QWidget, view: int, now: int, ends_at: int) -> None:
        moving = sum(cut.height for cut in self.cuts)
        last = self.cuts[-1]
        end = last.top + last.height
        # Closed, the page may be too short to stay scrolled this far: it goes up.
        first = max(min(now, ends_at, body.height() - moving - view) - SPARE, 0)
        far = max(now, ends_at) + view
        until = min(max(now + moving, ends_at) + view + SPARE, body.height())
        for w in self.live:
            w.setMask(QRegion(0, 0, 1, 1))  # (only what's behind it is pictured: it's drawn over that)
        try:
            if far >= end - last.edge:
                spans = [(first, until)]
            else:  # (taller than the window: its middle never shows)
                spans = [(first, far), (end - last.edge, until)]
            for a, b in spans:
                a -= a % 4  # (a whole pixel of the screen at 125, 150 and 175% too)
                if b > a:
                    self.parts.append((a, b, self._grab(body, a, b)))
        finally:
            for w in self.live:
                w.clearMask()
        self.under = [self._part(QRect(w.mapTo(body, QPoint(0, 0)), w.size())) for w in self.live]
        for cut in self.cuts:
            if cut.edge:
                cut.behind = self._colour_at(cut.left + cut.width // 2, cut.top - cut.header // 2)

    def _grab(self, body: QWidget, top: int, end: int) -> QPixmap:
        ratio = self.devicePixelRatioF()
        picture = QPixmap(round(body.width() * ratio), round((end - top) * ratio))
        picture.setDevicePixelRatio(ratio)
        picture.fill(self.back)
        body.render(picture, QPoint(0, 0), QRegion(0, top, body.width(), end - top), QWidget.RenderFlag.DrawChildren)
        return picture

    def _part(self, on: QRect) -> QPixmap | None:
        """What the picture shows ``on`` the page (None: it isn't in it)."""
        for a, b, picture in self.parts:
            if a <= on.top() and on.bottom() < b:
                ratio = picture.devicePixelRatio()
                return picture.copy(round(on.x() * ratio), round((on.y() - a) * ratio),
                                    round(on.width() * ratio), round(on.height() * ratio))
        return None

    def _colour_at(self, x: int, y: int) -> QColor | None:
        part = self._part(QRect(x, y, 1, 1))
        return part.toImage().pixelColor(0, 0) if part is not None else None

    def _strips(self) -> list[tuple[int, int, int]]:
        """The picture's strips to draw now: from, to, and where on the page."""
        strips, at, done = [], 0, 0
        for cut in self.cuts:
            shows = cut.showing()
            edge = min(cut.edge, shows)
            strips.append((done, cut.top + shows - edge, at))
            at += cut.top + shows - edge - done
            done = cut.top + cut.height - edge
        strips.append((done, self.page.widget().height() + sum(c.height for c in self.cuts), at))
        return strips

    def covers(self) -> bool:
        """Whether everything in view now is in the picture (scrolled away meanwhile, it may not be)."""
        if not self.parts:
            return False
        top = self.page.verticalScrollBar().value()
        end = min(top + self.height(), self.page.widget().height())
        for a, b, at in self._strips():
            y, stop = max(at, top), min(at + b - a, end)
            while y < stop:  # (in one part, or in several that meet)
                part = next((p for p in self.parts if p[0] <= y - at + a < p[1]), None)
                if part is None:
                    # Past the last of the page there's nothing but its background.
                    if y - at + a >= self.parts[-1][1] and a >= self.cuts[-1].top:
                        return self.parts[-1][1] >= self._length()
                    return False
                y = part[1] - a + at
        return True

    def _length(self) -> int:
        """Where the page's settings end in the picture."""
        body = self.page.widget()
        hidden = sum(cut.height - cut.showing() for cut in self.cuts)
        return body.childrenRect().bottom() + 1 + hidden

    # ---- the scroll bar's thumb
    def aim(self, shows: int) -> None:
        """What moves now ends with ``shows`` px of it showing. The thumb
        goes straight from where it is to where it will be: following the
        page's length and how far it's scrolled, it went up, then down."""
        self._aim = shows

    def _aimed(self, shows: int) -> tuple[int, float, float, int, float, float]:
        """From: how much showed, the thumb's top and end; to: the same."""
        bar, handle = self._bar, self._bar.handle
        reach = self.page.reach_from(self.reach_full, self.moving - shows)
        value = min(self.ends_at if shows > self._shown() else self.page.verticalScrollBar().value(), reach)
        room, view = bar._grooveLength(), self.page.height()
        size = max(30, int(room * view / max(reach + view, 1)))
        top = bar._padding + int(value / max(reach, 1) * (room - size))
        return self._shown(), handle.y(), handle.y() + handle.height(), shows, top, top + size

    def _shown(self) -> int:
        return sum(cut.showing() for cut in self.cuts)

    def _move_thumb(self) -> None:
        if self._aim is not None:
            self._thumb, self._aim = self._aimed(self._aim), None
        if self._thumb is None:
            return
        was, top, end, will, to_top, to_end = self._thumb
        x = (self._shown() - was) / (will - was) if will != was else 1.0
        y, stop = round(top + (to_top - top) * x), round(end + (to_end - end) * x)
        self._bar.handle.setFixedHeight(max(stop - y, 1))
        self._bar.handle.move(self._bar.handle.x(), y)

    def step(self, *_) -> None:
        """What moves has moved on."""
        self._move_thumb()
        if self.covers():
            self.update()
        else:
            self.end()

    def end(self) -> None:
        """Back to the settings themselves."""
        if self.page is None:
            return
        page, self.page = self.page, None
        page.viewport().removeEventFilter(self)
        self._bar._adjustHandleSize()
        self._bar._adjustHandlePos()
        if getattr(page, "slide", None) is self:
            page.slide = None
        self.hide()
        self.deleteLater()

    def eventFilter(self, _obj, event) -> bool:  # noqa: N802 (Qt's name)
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Hide):
            self.end()
        elif event.type() == QEvent.Type.Wheel:  # (scrolled meanwhile: it follows the page again)
            self._thumb = self._aim = None
        return False

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt's name)
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.back)
        if self.page is None:
            return
        painter.translate(-SIDE, 0)
        wide = self.width() + 2 * SIDE
        scrolled = self.page.verticalScrollBar().value()
        top = self.mapTo(self.window(), QPoint(0, 0)).y()
        for a, b, at in self._strips():
            for start, stop, picture in self.parts:
                y0, y1 = max(a, start), min(b, stop)
                place = at + y0 - a - scrolled
                y1 = min(y1, y0 + self.height() - place)
                if y1 <= y0 or place + y1 - y0 <= 0:
                    continue
                ratio = picture.devicePixelRatio()
                # In whole pixels of the screen, both: half of one off, its texts would look different.
                on, end = round((place + top) * ratio), round((place + top + y1 - y0) * ratio)
                painter.drawPixmap(QRectF(0, on / ratio - top, wide, (end - on) / ratio), picture,
                                   QRectF(0, round((y0 - start) * ratio), wide * ratio, end - on))
        gone = 0  # (px of the cuts above that don't show)
        for cut in self.cuts:
            shows = cut.showing()
            if cut.behind is not None and 0 < shows < FADE:
                faint = QColor(cut.behind)
                faint.setAlphaF(1 - shows / FADE)
                painter.fillRect(QRect(cut.left, cut.top - gone - scrolled, cut.width, shows), faint)
            gone += cut.height - shows
        for w, under in zip(self.live, self.under):
            at = w.mapTo(self.parentWidget(), QPoint(0, 0))
            if under is not None and at.y() < self.height() and at.y() + w.height() > 0:
                row = under.copy()  # (on a picture of its own: Qt loses its place in one that's being drawn on)
                w.render(row, QPoint(0, 0), QRegion(), QWidget.RenderFlag.DrawChildren)
                painter.drawPixmap(at, row)


def _behind(page: QScrollArea) -> QColor:
    """The colour behind a page's settings: what the window draws in the page's empty left margin."""
    window, view = page.window(), page.viewport()
    at = view.mapTo(window, QPoint(2, view.height() // 2))
    return window.grab(QRect(at, at)).toImage().pixelColor(0, 0)


def cut_for_section(fold: QWidget, body: QWidget) -> Cut:
    """A section's, while all of it shows."""
    at, header = fold.mapTo(body, QPoint(0, 0)), fold.card.height()
    return Cut([fold], header, at.y() + header, fold.height() - header, at.x(), fold.width(), EDGE)


def cuts_for_settings(cards: list[QWidget], body: QWidget) -> list[Cut]:
    """Those for settings that come in or go, while they all show: ones
    right under each other open as one."""
    cuts: list[Cut] = []
    for card in sorted(cards, key=lambda c: c.mapTo(body, QPoint(0, 0)).y()):
        at = card.mapTo(body, QPoint(0, 0))
        if cuts and cuts[-1].top + cuts[-1].height == at.y() and cuts[-1].left == at.x():
            cuts[-1].widgets.append(card)
            cuts[-1].height += card.height()
        else:
            cuts.append(Cut([card], 0, at.y(), card.height(), at.x(), card.width()))
    return cuts
