"""The pages: scrolled, tabbed, made in pieces, with their notes and badges."""

from __future__ import annotations

from typing import Any, Callable, Iterator

from PySide6.QtCore import QAbstractAnimation, QEvent, QObject, QPoint, QRect, QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QFont, QPainter
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QStackedWidget, QVBoxLayout, QWidget
from qfluentwidgets import (BodyLabel, FluentIcon as FIF, IconWidget, InfoBadge, isDarkTheme, SegmentedWidget,
                            SettingCard, SettingCardGroup, SimpleCardWidget, Slider, SmoothScrollArea, TitleLabel)

from farmbot import fluent, look, motion
from farmbot.guiparts.looks import _subtitle, tint
from farmbot.look import INK, MUTED, SUBTLE, WARN
from farmbot.slide import Cut, Slide


class _ResizeWatch(QObject):
    def __init__(self, widget: QWidget, then: Callable[[], None]):
        super().__init__(widget)
        self.then = then
        widget.installEventFilter(self)

    def eventFilter(self, _obj, event) -> bool:  # noqa: N802 (Qt's name)
        if event.type() == QEvent.Resize:
            self.then()
        return False


def _on_resize(widget: QWidget, then: Callable[[], None]) -> None:
    """``then()`` each time ``widget`` changes size."""
    _ResizeWatch(widget, then)


class PageFrame(QWidget):
    """The pages' background and its rounded edge, in place of the style
    sheet Fluent puts on the widget round them all: that one styled only
    this, but every widget on every page was gone through for it, at each
    change of theme (over a second) and as each was made."""

    def __init__(self, around: QWidget):
        super().__init__(around)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        fluent.without_sheet(around)
        _on_resize(around, lambda: self.resize(around.size()))
        self.resize(around.size())
        self.lower()

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        dark = isDarkTheme()
        painter.setPen(look.EDGE.of(dark))
        painter.setBrush(look.PAGE.of(dark))
        # (rounded at its top left only: the other corners are past the window's edge)
        painter.drawRoundedRect(QRectF(0.5, 0.5, self.width() + 20, self.height() + 20),
                                look.PAGE_RADIUS, look.PAGE_RADIUS)


class Group(SettingCardGroup):
    """A titled group of settings, joined in one panel with a line between
    each two: what's in the panel belongs together. The panel is the
    group's to draw, the cards in it only show what's on them. Without the
    library's style sheet: it only coloured the title, at the price of
    going through every card in it."""

    is_panel = True  # (farmbot/look.py: what's in it draws no box of its own)

    def __init__(self, title: str):
        super().__init__(title)
        fluent.without_sheet(self)
        self.cardLayout.setSpacing(0)
        font = self.titleLabel.font()
        font.setPixelSize(look.HEADING_PX)
        font.setWeight(QFont.DemiBold)
        self.titleLabel.setFont(font)
        tint(self.titleLabel, INK)

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        cards = look.settings_in(self)
        if not cards:
            return
        painter, dark = QPainter(self), isDarkTheme()
        top = min(c.y() for c in cards)
        look.panel(painter, QRect(0, top, self.width(), max(c.geometry().bottom() for c in cards) + 1 - top), dark)
        look.rows(painter, cards, dark)

    def event(self, event) -> bool:
        if event.type() == QEvent.LayoutRequest:  # (a card came, went or grew: the lines move)
            self.update()
        return super().event(event)

    def addSettingCard(self, card: QWidget) -> None:  # noqa: N802 (the library's name)
        hidden = card.isHidden() and card.testAttribute(Qt.WA_WState_ExplicitShowHide)
        super().addSettingCard(card)
        if not hidden:  # (a group already showing doesn't show what's added to it)
            card.show()


class TabBadge(QObject):
    """Keeps a mistake's badge on a tab's top right corner. It's the page's
    child: on the row of tabs itself, whose edge it's over, its top was cut off."""

    def __init__(self, page: TabbedPage, tab: QWidget):
        self.badge = InfoBadge.error("!", page)
        super().__init__(self.badge)
        self.page, self.tab = page, tab
        for w in (tab, page.tabs):
            w.installEventFilter(self)
        self._place()
        self.badge.show()

    def _place(self) -> None:
        corner = self.tab.mapTo(self.page, QPoint(self.tab.width(), 0))
        self.badge.adjustSize()
        self.badge.move(corner.x() - self.badge.width() + 2, corner.y() - self.badge.height() // 2)

    def eventFilter(self, obj, event) -> bool:
        if event.type() in (QEvent.Move, QEvent.Resize):
            self._place()
        return False


class LockBanner(SimpleCardWidget):
    """At the top of a page or tab: what this account's Town Hall hasn't
    unlocked there yet. Hidden while there's nothing to say."""

    def __init__(self):
        super().__init__()
        line = QHBoxLayout(self)
        line.setContentsMargins(16, 12, 16, 12)
        line.setSpacing(12)
        icon = IconWidget(FIF.INFO)
        icon.setFixedSize(20, 20)
        line.addWidget(icon, 0, Qt.AlignTop)
        self.label = BodyLabel("")
        self.label.setWordWrap(True)
        tint(self.label, WARN)
        line.addWidget(self.label, 1)
        self.hide()

    def show_text(self, text: str) -> None:
        self.label.setText(text)
        self.setVisible(bool(text))


def badged(group: SettingCardGroup, badge: str = "Beta") -> SettingCardGroup:
    """``group`` with ``badge`` in a pill after its title (as a page's)."""
    head = QHBoxLayout()
    head.setSpacing(10)
    group.vBoxLayout.removeWidget(group.titleLabel)
    head.addWidget(group.titleLabel)
    group.badge = QLabel(badge, group)
    tint(group.badge, MUTED, lambda: f"background: {SUBTLE}; border-radius: 8px; padding: 1px 10px; "
                                         "font-size: 12px; font-weight: 600;")
    head.addWidget(group.badge, 0, Qt.AlignVCenter)
    head.addStretch(1)
    group.vBoxLayout.insertLayout(0, head)
    return group


WHEEL_LINE_PX = 33  # one of Windows' "lines to scroll" per wheel notch (3 by default: about 100 px)


class WheelScroll(QObject):
    """How a page follows the mouse wheel and touchpad, the same in every
    scrolling part of the window (pages, the tour, What's new). Fluent's own
    glided 120 px over half a second a notch, and went on from where it last
    aimed, not where the page was: after the window moved a page itself (a
    card scrolled into view, Tab, the battle view), the next notch jumped
    back. Here a notch goes Windows' lines-per-notch from where the page is,
    and settles quickly; a touchpad's small steps are followed as they come."""

    def __init__(self, area):
        super().__init__(area)
        self.area = area
        self.bar = area.verticalScrollBar()
        self.target = 0
        self.placed = None  # the value the glide last set (anything else: the page was moved meanwhile)
        self.glide = QVariantAnimation(self)
        self.glide.setEasingCurve(motion.EASE)
        self.glide.valueChanged.connect(self._place)
        area.viewport().installEventFilter(self)  # (after Fluent's own: this one sees the wheel first)

    def _place(self, value) -> None:
        self.placed = round(value)
        self.bar.setValue(self.placed)

    @staticmethod
    def notch(page_step: int) -> float:
        """How far one notch scrolls: Windows' "lines to scroll at a time", or a
        screenful when it's set to "one screen at a time"."""
        lines = QApplication.wheelScrollLines()
        return page_step if lines <= 0 or lines >= 100 else lines * WHEEL_LINE_PX

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt's name)
        if event.type() != QEvent.Wheel or event.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier):
            return False
        turned, pixels = event.angleDelta().y(), event.pixelDelta().y()
        if not turned and not pixels:
            return False  # (sideways)
        bar = self.bar
        if ((turned or pixels) < 0 and bar.value() >= bar.maximum()) or \
                ((turned or pixels) > 0 and bar.value() <= bar.minimum()):
            return False  # at its end: what's around it scrolls instead
        if isinstance(self.area, Page):
            self.area.stop_following()  # (the wheel has the last word)
        gliding = self.glide.state() == QAbstractAnimation.Running and bar.value() == self.placed
        if pixels or turned % 120:  # a touchpad (or a free-spinning wheel): followed step by step
            self.glide.stop()
            bar.setValue(bar.value() - (pixels or round(turned / 120 * self.notch(bar.pageStep()))))
        else:
            start = self.target if gliding else bar.value()
            self.target = max(bar.minimum(), min(bar.maximum(), round(start - turned / 120 * self.notch(bar.pageStep()))))
            self.glide.stop()
            self.glide.setDuration(motion.SWAP)  # (done well before the next turn of the wheel)
            self.glide.setStartValue(bar.value())
            self.glide.setEndValue(self.target)
            if motion.enabled():
                self.glide.start()
            else:
                self._place(self.target)
        event.accept()
        return True


class SettingSlider(Slider):
    """A setting's slider: dragged, clicked or moved with the arrow keys. The
    mouse wheel only scrolls the page: a slider that came under the pointer
    on the way would change its setting unnoticed."""

    def wheelEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        event.ignore()  # (what's around it gets it: the page)


class Page(SmoothScrollArea):
    """A scrolling page of setting groups. Without a title it's the body of
    a tab (the tabbed page above it shows the title)."""

    def __init__(self, name: str, title: str = "", subtitle: str = "", badge: str = ""):
        super().__init__()
        WheelScroll(self)
        self.setObjectName(name)
        self.setWidgetResizable(True)
        self.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        body = QWidget()
        body.setStyleSheet("background: transparent;")
        self.layout_ = QVBoxLayout(body)
        # (less room above and between than Fluent's usual, a tab's body least: pages fit without scrolling)
        side = look.SIDE
        self.layout_.setContentsMargins(*((side, 20, side, 28) if title else (side, 0, side, 2)))
        self.layout_.setSpacing(look.PART_GAP if title else look.GROUP_GAP)
        self.bottom = self.layout_.contentsMargins().bottom()  # (when it all fits)
        self.verticalScrollBar().rangeChanged.connect(self._room_at_end)
        self._opening: tuple[list[QWidget], int, float] | None = None  # what's followed, from where, how far it's come
        self._followed = QTimer(self, singleShot=True, interval=150, timeout=self.stop_following)
        self.verticalScrollBar().rangeChanged.connect(lambda *_: self._keep_following())
        self.layout_.setAlignment(Qt.AlignTop)
        about = QVBoxLayout()  # the title, and what the page is for close under it
        about.setSpacing(4)
        if title and badge:  # e.g. "Beta", in a pill after the title
            head = QHBoxLayout()
            head.setSpacing(12)
            head.addWidget(TitleLabel(title))
            self.badge = QLabel(badge)
            tint(self.badge, MUTED, lambda: f"background: {SUBTLE}; border-radius: 9px; padding: 2px 12px; "
                                            "font-size: 14px; font-weight: 600;")
            head.addWidget(self.badge, 0, Qt.AlignVCenter)
            head.addStretch(1)
            about.addLayout(head)
        elif title:
            about.addWidget(TitleLabel(title))
        if subtitle:
            about.addWidget(_subtitle(subtitle))
        if about.count():
            self.layout_.addLayout(about)
        self._head = self.layout_.count()  # the title and subtitle: the notice goes after them
        self.banner: LockBanner | None = None
        self.setWidget(body)

    def add(self, widget: QWidget) -> QWidget:
        # A group of settings (a card, a line of text) keeps its own height: on a page that fits,
        # the room left over goes under the last one, not into uneven gaps between them.
        own = isinstance(widget, (SettingCardGroup, SettingCard, SimpleCardWidget, QLabel))
        self.layout_.addWidget(widget, 0, Qt.AlignTop if own else Qt.Alignment())
        return widget

    def show_lock(self, text: str, whole: bool = False) -> None:
        """``text`` in a notice at the top ("" hides it); ``whole``: everything
        below it greyed out too."""
        if self.banner is None:
            if not text:
                return
            self.banner = LockBanner()
            self.layout_.insertWidget(self._head, self.banner)
        self.banner.show_text(text)
        for i in range(self._head, self.layout_.count()):
            w = self.layout_.itemAt(i).widget()
            if w is not None and w is not self.banner:
                w.setEnabled(not (whole and text))

    def fit_now(self) -> None:
        """Its new length, at once. Qt gives it a frame later: scrolled down,
        what's below a closing section went up with it, then was pushed back
        down as the page got shorter, at every frame."""
        body, view = self.widget(), self.viewport().size()
        for _ in range(2):  # (its room at the end goes by its length: see _room_at_end)
            body.layout().activate()
            least = max(body.minimumSizeHint().height(), body.heightForWidth(view.width()))
            body.resize(view.width(), max(view.height(), least))

    # ---- what opens on it is scrolled into view
    FOLLOW_ROOM = 16  # px left around what's scrolled into view

    def follow(self, *widgets: QWidget) -> None:
        """``widgets`` are about to open: from now on :meth:`follow_to`
        scrolls the page down along with them, until they're in the middle of
        the window (too tall for that: until all of them show, or from their
        top on). It never scrolls up: what was clicked stays in view."""
        self._followed.stop()
        self._opening = (list(widgets), self.verticalScrollBar().value(), 0.0)

    def follow_to(self, x: float) -> None:
        """``x``: how far they've opened, 0 to 1."""
        if self._opening is None:
            return
        widgets, start, _ = self._opening
        self._opening = (widgets, start, x)
        body = self.widget()
        tops = [w.mapTo(body, QPoint(0, 0)).y() for w in widgets if body.isAncestorOf(w)]
        ends = [w.mapTo(body, QPoint(0, w.height())).y() for w in widgets if body.isAncestorOf(w)]
        if not tops:
            return
        to = round(start + (self._middle_of(min(tops), max(ends)) - start) * x)
        if to > self.verticalScrollBar().value():
            self.verticalScrollBar().setValue(to)

    def _middle_of(self, top: int, end: int) -> int:
        """How far to scroll for what's between them on the page to be in the middle (too tall: from its top)."""
        view = self.viewport().height()
        if end - top + 2 * self.FOLLOW_ROOM <= view:
            return (top + end - view) // 2
        return min(end + self.FOLLOW_ROOM - view, top - self.FOLLOW_ROOM)

    # ---- while something on it opens or closes, it's drawn from a picture
    slide: Slide | None = None

    def picture(self, cuts: list[Cut], live: list[QWidget], shows: int, top: int | None = None) -> None:
        """Cover it with a picture of itself, all of ``cuts`` showing, until
        they've moved (:class:`~farmbot.slide.Slide`), ``shows`` px of them
        left in the end. ``top``: where what's scrolled to the middle starts."""
        if self.slide is not None:
            self.slide.end()
        bar = self.verticalScrollBar()
        ends_at = bar.value()
        if top is not None and cuts:
            ends_at = max(ends_at, min(self._middle_of(top, max(c.top + c.height for c in cuts)), bar.maximum()))
        self.slide = Slide(self, cuts, live, ends_at)
        self.slide.aim(shows)

    def slide_on(self) -> None:
        """What moves has its place for this frame."""
        if self.slide is not None:
            self.slide.step()
            if self.slide is not None and self.slide.isHidden():
                self.slide.raise_()
                self.slide.show()

    def slide_end(self) -> None:
        if self.slide is not None:
            self.slide.end()

    def follow_end(self) -> None:
        """They're open. The page learns its new length a moment later: followed until then."""
        if self._opening is not None:
            self.follow_to(1.0)
            self._followed.start()

    def stop_following(self) -> None:
        self._opening = None

    def _keep_following(self) -> None:
        if self._opening is not None:
            self.follow_to(self._opening[2])

    def bring_in(self, *widgets: QWidget) -> None:
        """Scroll down to ``widgets``, which have just come in."""
        self.follow(*widgets)
        motion.run(self.follow_to, motion.MOVE, self.follow_end, self, motion.GLIDE)

    END_ROOM = 40  # px under the last card of a page that scrolls: its end doesn't sit on the window's edge

    def _spare(self, overflow: int) -> int:
        return max(0, min(overflow, self.END_ROOM - self.bottom))

    def overflow(self) -> int:
        """How far down it would scroll without the room at its end."""
        return self.verticalScrollBar().maximum() - (self.layout_.contentsMargins().bottom() - self.bottom)

    def reach_from(self, overflow: int, less: int) -> int:
        """How far down it scrolls with that :meth:`overflow` once its settings are ``less`` px shorter."""
        overflow -= less
        return max(0, overflow + self._spare(overflow))

    def _room_at_end(self, _low: int = 0, high: int = 0) -> None:
        """Room under the end of a page that scrolls, none added to one that
        fits (it would only make it scroll), and in between no more than it
        scrolls: all of it coming or going at once was a jolt. Decided on how
        far it would scroll without the room, so adding it changes nothing."""
        margins = self.layout_.contentsMargins()
        overflow = high - (margins.bottom() - self.bottom)
        want = self.bottom + self._spare(overflow)
        if margins.bottom() != want:
            margins.setBottom(want)
            self.layout_.setContentsMargins(margins)


class TabbedPage(QWidget):
    """A page whose settings are split over tabs, each a scrolling page."""

    def __init__(self, name: str, title: str, subtitle: str):
        super().__init__()
        self.setObjectName(name)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 20, 0, 0)  # (tighter than a plain page's: the tabs fit more)
        outer.setSpacing(18)
        head = QVBoxLayout()
        head.setContentsMargins(look.SIDE, 0, look.SIDE, 0)
        head.setSpacing(4)
        head.addWidget(TitleLabel(title))
        head.addWidget(_subtitle(subtitle))
        self.banner = LockBanner()
        head.addWidget(self.banner)
        self.tabs = SegmentedWidget()
        head.addSpacing(6)
        head.addWidget(self.tabs, 0, Qt.AlignLeft)
        outer.addLayout(head)
        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)
        self.tab_pages: dict[str, Page] = {}
        self.on_show: dict[str, Callable[[], None]] = {}  # a tab's: run each time it's shown
        # Tabs whose settings are made when first opened (or while nobody uses COCFARM): a page
        # with all its tabs made at once held the window up for seconds. The window makes them:
        # ``builder`` at once, ``builder_soon`` in pieces, a preview of the tab over it meanwhile.
        self.unbuilt: dict[str, Callable[[Page], Any]] = {}
        self.current = ""
        self.builder: Callable[[TabbedPage, str], None] = lambda page, key: None
        self.builder_soon: Callable[[TabbedPage, str], None] = lambda page, key: self.build_tab(key)

    def tab(self, key: str, label: str, intro: str = "", build: Callable[[Page], Any] | None = None) -> Page:
        """A tab; its settings made by ``build`` when it's first shown."""
        page = Page(f"{self.objectName()}-{key}", "", intro)
        self.tab_pages[key] = page
        self.stack.addWidget(page)
        # ("&&": a lone & would mark a shortcut key and not show)
        self.tabs.addItem(key, label.replace("&", "&&"),
                          onClick=lambda _=False, k=key: self.show_tab(k, soon=self.isVisible()))
        if build is not None:
            self.unbuilt[key] = build
        if len(self.tab_pages) == 1:
            self.current = key
            self.tabs.setCurrentItem(key)
        return page

    def build_tab(self, key: str) -> None:
        """The tab's settings, all there when this returns."""
        if key in self.unbuilt:
            self.builder(self, key)

    def show_tab(self, key: str, soon: bool = False) -> None:
        """Show the tab, its settings made first (``soon``: made in pieces once it shows)."""
        if key in self.unbuilt and not soon:
            self.build_tab(key)
        self.current = key
        self.tabs.setCurrentItem(key)
        self.stack.setCurrentWidget(self.tab_pages[key])
        if key in self.unbuilt:
            self.builder_soon(self, key)
        else:
            self.shown(key)

    def shown(self, key: str) -> None:
        """``key``'s settings are there, and in view if it's the tab picked."""
        if key == self.current and key in self.on_show:
            self.on_show[key]()

    def show_lock(self, text: str) -> None:
        """``text`` in a notice above the tabs, and every tab greyed out ("":
        neither). The tabs can still be looked through."""
        self.banner.show_text(text)
        self.stack.setEnabled(not text)


PIECE_S = 0.008  # s: long work on the window is done in pieces of this, with a frame drawn and clicks taken in between
Pieces = Iterator[None]  # what makes a tab: it stops (``yield``) between pieces, for a frame to be drawn


def _in_pieces(made: Any) -> Pieces:
    """What a builder gave back, gone through a piece at a time: nothing, if it made it all at once."""
    if isinstance(made, Iterator):
        yield from made


def _all(*builds: Callable[[Page], Any]) -> Callable[[Page], Pieces]:
    """One tab's settings made by several builders, one after the other."""
    def build(page: Page) -> Pieces:
        for make in builds:
            yield from _in_pieces(make(page))
            yield
    return build
