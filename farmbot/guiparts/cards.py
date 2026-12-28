"""The settings cards: plain, folding, with what opens and closes on them."""

from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import (QAbstractAnimation, QEvent, QObject, QPoint, QRect, QSignalBlocker, Qt, QTimer,
                            QVariantAnimation)
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import (CaptionLabel, ExpandSettingCard, FlowLayout, isDarkTheme, LineEdit, SettingCard,
                            SettingCardGroup, SimpleCardWidget, StrongBodyLabel, SwitchButton)

from farmbot import fluent, look, motion
from farmbot.guiparts.looks import _muted, _wrapping, tint
from farmbot.guiparts.pages import _in_pieces, Page, Pieces
from farmbot.look import ACCENT, BAD, MUTED, WARN
from farmbot.slide import cut_for_section, cuts_for_settings


def card_title(card) -> str:
    """A setting card's title, whichever kind of card it is ("" without one)."""
    if card is None:
        return ""
    for holder in (card, getattr(card, "card", None)):
        label = getattr(holder, "titleLabel", None)
        if label is not None:
            return label.text()
    label = card.findChild(StrongBodyLabel)
    return label.text() if label is not None else ""


CARD_HEIGHT = 70  # a setting card's usual height
LEAST_TEXT = 190  # px of text beside a setting's controls: with less, they go under it


def _relayout_group(group: "SettingCardGroup") -> None:
    """Re-place a group's cards after one changed height, and resize the group."""
    group._relayout_due = False
    cards = group.cardLayout
    cards.setGeometry(cards.geometry())  # moves every card under the one above it
    height = group.layout().totalHeightForWidth(group.width()) if group.layout().hasHeightForWidth() else 0
    if height and (height != group.height() or height != group.minimumHeight()):
        group.setMinimumHeight(height)
        group.resize(group.width(), height)
    group.updateGeometry()
    page = _page_of(group)
    if page is not None and page.isVisible():
        page.fit_now()


def _refit(card: QWidget) -> None:
    """Measure again what holds ``card``, now it's shown, hidden or another
    height: every fold it's in, then the group they're in."""
    parent = card.parentWidget()
    while parent is not None:
        if isinstance(parent, FoldCard):
            parent._adjustViewSize()
        elif isinstance(parent, SettingCardGroup):
            _relayout_group(parent)
            return
        parent = parent.parentWidget()


def _refit_soon(card: QWidget) -> None:
    """:func:`_refit` once Qt is done with what it's doing (once, however often it's asked)."""
    if not getattr(card, "_refit_due", False):
        card._refit_due = True

        def refit() -> None:
            card._refit_due = False
            _refit(card)

        QTimer.singleShot(0, card, refit)  # (``card`` gone meanwhile: nothing to do)


def _page_of(w: QWidget) -> "Page | None":
    """The page (or tab) ``w`` is on."""
    while w is not None and not isinstance(w, Page):
        w = w.parentWidget()
    return w


def _show_card(card: QWidget, on: bool, why: str = "", rolled: "list[tuple[QWidget, bool]] | None" = None) -> None:
    """Show or hide a card (or a fold). It can be hidden for several reasons
    (``why``) at once, and shows again only when none of them is left.
    ``rolled``: one in view isn't changed yet but added there, for a
    :class:`Roll` to open or close."""
    reasons = card.__dict__.setdefault("hidden_for", set())
    was = bool(reasons)
    (reasons.discard if on else reasons.add)(why)
    if was == bool(reasons):
        return
    if rolled is not None and card.parentWidget().isVisible() and not _folded_in(card):
        rolled.append((card, not reasons))
        return
    if (roll := getattr(card, "roll", None)) is not None:
        roll.drop(card)
    if reasons and isinstance(card, FoldCard) and card.isExpand:
        card.setExpand(False)
    card.setVisible(not reasons)
    _refit_soon(card)


class Roll(QObject):
    """Settings a switch brings in or takes away, unrolled from under the
    one above them (or rolled up), what's below making room meanwhile. Only
    their height moves: what's on them stays where it will be. Switched back
    part-way, they turn round from there."""

    def __init__(self, changes: list[tuple[QWidget, bool]], beside: list[QWidget] | None = None):
        """``changes``: each with whether it comes in; ``beside``: their
        switch, kept in view with those that do."""
        super().__init__(changes[0][0].window())
        self.cards: dict[QWidget, tuple[int, int, bool]] = {}  # -> its height at first, at the end, whether it stays
        at = {}
        for card, on in changes:
            before = getattr(card, "roll", None)
            at[card] = card.height() if before is not None or not on else 0
            if before is not None:
                before.drop(card)
            if on:
                card.setVisible(True)
        self.holders = {card.parentWidget(): card for card, _ in changes}
        self._place()  # (those coming in get their width, and with it their height)
        for card, on in changes:
            self.cards[card] = (at[card], self._full(card) if on else 0, on)
        for card in self.cards:
            card.roll = self
            card.roll_bounds = (card.minimumHeight(), card.maximumHeight())
            if card.layout() is not None:
                card.layout().setEnabled(False)
            if isinstance(card, FoldCard):
                card.expandAni.stop()
        coming = [card for card, on in changes if on]
        self.page = _page_of(changes[0][0]) if coming else None
        if self.page is not None:
            self.page.follow(*coming, *(w for w in beside or [] if w.isVisible()))
        self.on = _page_of(changes[0][0])  # (the page they're on; ``page``: only while it scrolls along)
        self._picture([w for w in beside or [] if w.isVisible()])
        self.step(0.0)
        far = sum(abs(end - start) for start, end, _ in self.cards.values())
        self.moving = motion.run(self.step, motion.travel(far), self.done, self, motion.GLIDE)

    @staticmethod
    def _full(card: QWidget) -> int:
        """How tall ``card`` is with all of it showing."""
        layout = card.layout()
        for fit in ("_fit_height", "_fit"):
            if hasattr(card, fit):
                for _ in range(2):  # (never shown before: its texts get their width first, then it's measured by them)
                    layout.activate()
                    getattr(card, fit)()
                return card.height()
        if isinstance(card, FoldCard) or layout is None or card.minimumHeight() == card.maximumHeight():
            return card.height()
        return (layout.totalHeightForWidth(card.width()) if layout.hasHeightForWidth() and card.width() > 0
                else layout.sizeHint().height())

    def _place(self) -> None:
        for holder, card in self.holders.items():
            if holder.layout() is not None:
                holder.layout().activate()
            _refit(card)

    def _picture(self, beside: list[QWidget]) -> None:
        """Picture the page with all of them showing (:class:`~farmbot.slide.Slide`)."""
        if self.on is None or not self.on.isVisible() or not motion.enabled():
            return
        body = self.on.widget()
        for card, (start, end, _) in self.cards.items():
            card.setFixedHeight(max(start, end))
        for card in self.holders.values():
            _refit(card)
        cuts = cuts_for_settings([card for card in self.cards if card.height() > 0], body)
        if cuts:
            tops = [w.mapTo(body, QPoint(0, 0)).y() for w in beside] + [cuts[0].top]
            shows = sum(end for _, end, _ in self.cards.values())
            self.on.picture(cuts, beside, shows, min(tops) if self.page is not None else None)

    def step(self, x: float) -> None:
        for card, (start, end, _) in self.cards.items():
            card.setFixedHeight(round(start + (end - start) * x))
        for card in self.holders.values():
            _refit(card)
        if self.page is not None:
            self.page.follow_to(x)
        if self.on is not None:
            self.on.slide_on()

    def drop(self, card: QWidget) -> None:
        """Let ``card`` go: it has its own height again."""
        _, full, on = self.cards.pop(card)
        card.roll = None
        least, most = card.roll_bounds
        card.setMinimumHeight(least)
        card.setMaximumHeight(most)
        if on and least != most:
            card.resize(card.width(), full)
        if card.layout() is not None:
            card.layout().setEnabled(True)
            card.layout().activate()
        if hasattr(card, "_fit_soon"):
            card._fit_soon()
        if not self.cards and getattr(self, "moving", None) is not None:
            self.moving.stop()
            self.moving = None
            if self.on is not None:
                self.on.slide_end()

    def done(self) -> None:
        self.moving = None  # (it's at its end)
        for card, (_, _, on) in list(self.cards.items()):
            if not on:
                card.setVisible(False)
            self.drop(card)
            if not on and isinstance(card, FoldCard):
                card.setExpand(False)
        for card in self.holders.values():
            _refit(card)
        if self.page is not None:
            self.page.follow_end()
        if self.on is not None:
            self.on.slide_end()
        self.deleteLater()


class Making:
    """Something being made a piece at a time (a tab's settings, a card's
    insides), so the window goes on answering: its ``steps``, and what
    happens once it's ``made`` or has ``failed``."""

    def __init__(self, what: Any, steps: Pieces, made: Callable[[], None], failed: Callable[[Exception], None]):
        self.what, self.steps, self.made, self.failed = what, steps, made, failed
        self.then: Callable[[], None] | None = None  # (after ``made``: the settings search looks again)
        self.wanted = False  # someone's waiting for it (else it's made ahead, while nobody uses the window)
        # What it has put on the window so far (its settings, cards, and so on), to take off again if it fails.
        self.added: dict[str, list] = {}


def _add_expanding(group: "SettingCardGroup | MoreCard", card: ExpandSettingCard) -> None:
    """Add a card that opens and closes to ``group``, which is measured
    again as it moves: held at the height it had with the card open, it
    would leave a gap when it closes."""
    group.addSettingCard(card)

    def moved(*_) -> None:  # (what it's in grows and shrinks along with it)
        _refit(card)
        if (page := _page_of(card)) is not None:
            page.slide_on()

    def still() -> None:
        _refit(card)
        if (page := _page_of(card)) is not None:
            page.slide_end()

    card.expandAni.valueChanged.connect(moved)
    card.expandAni.finished.connect(still)


def _mirror_margins(line: QHBoxLayout | QVBoxLayout) -> None:
    """The library's room before a setting's icon, on the right in Arabic and Persian: Qt mirrors all but margins."""
    if QApplication.isRightToLeft():
        margins = line.contentsMargins()
        line.setContentsMargins(margins.right(), margins.top(), margins.left(), margins.bottom())


def _mirror_text_margins(box: LineEdit) -> None:
    """The same for the room a text box keeps for the icon in it."""
    if QApplication.isRightToLeft():
        margins = box.textMargins()
        box.setTextMargins(margins.right(), margins.top(), margins.left(), margins.bottom())


class Wrapping(FlowLayout):
    """Controls side by side, going on in the next row when they run out of
    room; from the right in Arabic and Persian (the library's never does)."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent, needAni=False)

    def _doLayout(self, rect: QRect, move: bool) -> int:  # noqa: N802 (the library's name)
        height = super()._doLayout(rect, move)
        if move and QApplication.isRightToLeft():
            for n in range(self.count()):
                item = self.itemAt(n)
                at = item.geometry()
                at.moveLeft(rect.left() + rect.right() - at.right())
                item.setGeometry(at)
        return height


class FoldCard(ExpandSettingCard):
    """An :class:`ExpandSettingCard` that measures what's inside at its real
    width. The stock card asks for the inside's preferred height, which is
    wrong for text that wraps, so a closed card stayed taller than its
    header (a gap under it) and the cards below jumped at the end. And what's
    inside stays where it will be, uncovered from the top down (the stock
    card slides all of it past, its end first), the page following it."""

    def __init__(self, *args, **kwargs):
        self._inside = 0  # the inside's height, as last measured
        super().__init__(*args, **kwargs)
        # Without the library's style sheet, which only coloured the inside's background (drawn
        # below), but had every widget inside gone through for it.
        fluent.without_sheet(self)
        _mirror_margins(self.card.hBoxLayout)
        self.view.is_panel = True  # (drawn below, or by the group it's in)
        self.setFrameShape(QFrame.NoFrame)
        self.viewport().setAutoFillBackground(False)
        self.scrollWidget.setAutoFillBackground(False)
        self.expandAni.deleteLater()  # (it moved the inside; this one goes over how much of it is still covered)
        self.expandAni = QVariantAnimation(self)
        self.expandAni.setEasingCurve(motion.GLIDE)
        self.expandAni.valueChanged.connect(self._onExpandValueChanged)
        self.expandAni.finished.connect(self._settle)
        self.spaceWidget.setFixedHeight(0)
        self.page: Page | None = None  # the page scrolling along as it opens
        self.fill: Callable[[], Any] | None = None  # makes what's inside, when first opened (in pieces, if it yields)
        self._filling: Pieces | None = None
        self.fill_soon: Callable[[FoldCard, Callable[[], None]], None] | None = None  # the window's: fills it in pieces
        self._opening = False  # clicked, and opens once it's filled
        self.colour, self.inner = 0, False  # how it's drawn open (see _take_colour)

    def _take_colour(self) -> None:
        """Its colour while open, by its place among the sections beside it
        (so they all differ, and each keeps its own); one inside another
        section is drawn as such, and has another colour than that one."""
        outer, page = _outer_fold(self), _page_of(self)
        beside = [f for f in page.findChildren(FoldCard) if _outer_fold(f) is outer] if page is not None else []
        self.inner = outer is not None
        self.colour = (beside.index(self) if self in beside else 0) + (outer.colour + 1 if outer is not None else 0)

    def paint_open(self, painter: QPainter, on: QRect, header: bool) -> None:
        """Its box, while any of it is open: on its title row (``header``), or on what's below."""
        inside = self.height() - self.card.height()
        if inside <= 0:
            return
        reach = 4 * look.RADIUS  # (past the edge where the two parts meet: no corners there)
        painter.save()
        painter.setClipRect(on)
        painter.setOpacity(min(1.0, inside / 60))  # (comes and goes with it)
        top, bottom = (4, on.height() + reach) if header else (-reach, on.height() - 6)
        look.section(painter, on.width(), top, bottom, header, isDarkTheme(), self.colour, self.inner,
                     self.isRightToLeft())
        painter.restore()

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        painter, dark = QPainter(self.viewport()), isDarkTheme()
        width = self.viewport().width()
        if not getattr(self.parentWidget(), "is_panel", False):
            look.panel(painter, QRect(0, -20, width, self.viewport().height() + 20), dark)
        self.paint_open(painter, self.viewport().rect(), header=False)
        self._paint_rows(painter, dark)

    def _paint_rows(self, painter: QPainter, dark: bool) -> None:
        """What's between the things inside (:class:`MoreCard`'s settings)."""

    def filling(self) -> Pieces:
        """Makes what's inside, from wherever that had got to."""
        if self._filling is None:
            self._filling = _in_pieces(self.fill())
        yield from self._filling
        self.fill = self._filling = None

    def fill_now(self) -> None:
        if self.fill is not None:
            for _ in self.filling():
                pass

    def toggleExpand(self) -> None:  # noqa: N802 (the library's name)
        """A click on it. Not filled yet: its arrow turns at once, and it opens as soon as it is."""
        if self.fill is None or self.isExpand or self.fill_soon is None:
            self._follow(not self.isExpand)
            self.setExpand(not self.isExpand)
            return
        self._opening = not self._opening
        self._turn_arrow(self._opening, motion.length(motion.MOVE))
        if self._opening:
            self.fill_soon(self, self._filled)

    def _filled(self) -> None:
        if self._opening:
            self._follow(True)
            self.setExpand(True)

    def _follow(self, opening: bool) -> None:
        """Opened by a click: the page scrolls until all of it shows. Closed: it stays put."""
        page = _page_of(self)
        if page is not None:
            page.follow(self) if opening else page.stop_following()
        self.page = page if opening else None

    def _turn_arrow(self, isExpand: bool, ms: int) -> None:
        arrow = self.card.expandButton
        arrow.setExpand(isExpand)
        arrow.rotateAni.stop()
        arrow.rotateAni.setDuration(ms)
        arrow.rotateAni.setEasingCurve(motion.EASE)
        arrow.rotateAni.start()

    def setExpand(self, isExpand: bool) -> None:  # noqa: N802, N803 (Qt's names)
        """Open or close, from wherever it is: clicked again on its way, it
        turns back from there. (The library's own gives every widget inside
        its style again first, tens of ms, though no style depends on it, and
        measures the inside at every frame.)"""
        self._opening = False
        if isExpand:
            self.fill_now()
        if isExpand == self.isExpand:
            return
        moving = self._moving()
        at = self.expandAni.currentValue() if moving else None
        self.expandAni.stop()
        self._measure()
        self.isExpand = isExpand
        self.setProperty("isExpand", isExpand)
        if isExpand:
            self._take_colour()
        self.card.update()  # (its lower corners: square while open)
        self.verticalScrollBar().setValue(0)
        if at is None:
            at = self._inside if isExpand else 0
        end = 0 if isExpand else self._inside
        ms = motion.length(motion.travel(end - at))  # (turned back early, it has less far to go)
        with QSignalBlocker(self.expandAni):  # (it tells its end as it's set, before it starts: the page jumped there)
            self.expandAni.setStartValue(at)
            self.expandAni.setEndValue(end)
            self.expandAni.setDuration(ms)
        self._turn_arrow(isExpand, ms)
        self._picture(at)
        self.expandAni.start()

    def _picture(self, covered: int) -> None:
        """Picture the page with all of it showing, for its way there (or
        back: turned round, the picture's still good)."""
        page = _page_of(self)
        if page is None or not self.isVisible() or not motion.enabled() or self._inside <= 0:
            return
        shows = self._inside if self.isExpand else 0
        if page.slide is not None and page.slide.cuts[0].widgets == [self]:
            page.slide.aim(shows)
            return
        self.setFixedHeight(self.card.height() + self._inside)
        self._place_inside()
        _refit(self)
        page.picture([cut_for_section(self, page.widget())], [self.card], shows,
                     self.mapTo(page.widget(), QPoint(0, 0)).y() if self.isExpand else None)
        self.setFixedHeight(self.card.height() + self._inside - round(covered))
        _refit(self)
        page.slide_on()

    def _moving(self) -> bool:
        return self.expandAni.state() == QAbstractAnimation.Running

    def _view_height(self) -> int:
        layout = self.viewLayout
        width = self.view.width() or self.width()
        if layout.hasHeightForWidth() and width > 0:
            return layout.totalHeightForWidth(width)
        return layout.sizeHint().height()

    def _measure(self) -> int:
        """The inside's height: measured once a move, not at each of its frames."""
        h = self._view_height()
        self._inside = h
        return h

    def _onExpandValueChanged(self, *_):  # noqa: N802 (the library's name)
        top = self.viewportMargins().top()
        covered = self.expandAni.currentValue() or 0
        self.setFixedHeight(max(top + self._inside - round(covered), top))
        self.card.update()  # (its title row's tint)
        if self.page is not None:
            self.page.follow_to(1 - covered / max(self._inside, 1))

    def _adjustViewSize(self):
        h = self._measure()
        if getattr(self, "roll", None) is not None:
            return
        if self.isExpand and not self._moving():
            self.setFixedHeight(self.card.height() + h)
        if self.isExpand or self._moving():
            self._place_inside()

    def _place_inside(self) -> None:
        """What's inside, placed by its new height at once. Qt does it a
        frame or two later, and until then spreads the settings over the old
        one: they jumped about while a section among them opened or closed."""
        self.view.updateGeometry()
        self.scrollWidget.resize(self.viewport().width(), max(self._inside, self.viewport().height()))
        self.scrollLayout.activate()
        self.viewLayout.activate()

    def _settle(self) -> None:
        """Once it's done moving: exactly its header, or header and inside."""
        top = self.viewportMargins().top()
        if getattr(self, "roll", None) is None:
            self.setFixedHeight(top + self._measure() if self.isExpand else top)
        self.card.update()
        if self.page is not None:
            self.page.follow_end()
            self.page = None


class MoreCard(FoldCard):
    """A group's less-used settings, folded under one row: their defaults
    suit most players, so the page reads shorter. Cards go in with
    ``addSettingCard``, as into a group."""

    def __init__(self, icon, title: str, content: str):
        super().__init__(icon, title, content)
        self.help_text = content
        self.viewLayout.setContentsMargins(24, 1, 18, 14)
        _mirror_margins(self.viewLayout)
        self.viewLayout.setSpacing(0)
        # A card inside may grow taller once it has the open view's width.
        self.expandAni.finished.connect(self._adjustViewSize)

    def addSettingCard(self, card: QWidget) -> None:
        self.viewLayout.addWidget(card)
        self._adjustViewSize()

    def _paint_rows(self, painter: QPainter, dark: bool) -> None:
        painter.translate(self.view.mapTo(self.viewport(), QPoint(0, 0)))
        look.rows(painter, look.settings_in(self.view), dark)


def _outer_fold(fold: QWidget) -> FoldCard | None:
    """The section ``fold`` is inside, if any."""
    parent = fold.parentWidget()
    while parent is not None and not isinstance(parent, (FoldCard, Page)):
        parent = parent.parentWidget()
    return parent if isinstance(parent, FoldCard) else None


def _folded_in(card: QWidget) -> list[FoldCard]:
    """The closed folds hiding ``card``, the outermost first."""
    closed, parent = [], card.parentWidget()
    while parent is not None:
        if isinstance(parent, FoldCard) and not parent.isExpand:
            closed.insert(0, parent)
        parent = parent.parentWidget()
    return closed


def _fold_of(card: QWidget) -> MoreCard | None:
    """The :class:`MoreCard` ``card`` is folded under (open or closed), if any."""
    parent = card.parentWidget()
    while parent is not None and not isinstance(parent, MoreCard):
        parent = parent.parentWidget()
    return parent


def _hide_locked_folds(folds: dict[MoreCard | None, list[bool]]) -> None:
    """A fold whose settings are all locked (``folds``: fold -> each of its
    settings locked?) is hidden: there's nothing in it to set yet."""
    for fold, offs in folds.items():
        if fold is None:
            continue
        hide = all(offs) and len(offs) >= fold.viewLayout.count()
        _show_card(fold, not hide, "locked")


HELP_WIDTH = 560  # px: a card's explanation wraps here rather than running across a wide window


class Card(SettingCard):
    """A setting card whose description doubles as its error line."""

    def __init__(self, icon, title: str, help_text: str, control: QWidget | None = None, *extra: QWidget):
        self._said: tuple[str, str] | None = None  # the explanation line: as last set
        super().__init__(icon, title, help_text or " ")
        self.help_text = help_text
        self.contentLabel.setMaximumWidth(HELP_WIDTH)
        self.controls = ([control] if control else []) + list(extra)
        self._under: QHBoxLayout | None = None  # the row under the text its controls are in, when there's no room beside
        _mirror_margins(self.hBoxLayout)
        self._beside = self.hBoxLayout.count()  # where the controls start
        for w in self.controls:
            self.hBoxLayout.addWidget(w, 0, Qt.AlignRight | Qt.AlignVCenter)
            self.hBoxLayout.addSpacing(8)
        self.hBoxLayout.addSpacing(8)
        # The title and explanation wrap instead of widening the window, and
        # the card grows to fit them (SettingCard is a fixed 70 px otherwise).
        # Their column takes the spare width (the base class gives it to a
        # stretch after it, and pins the labels to their one-line width).
        for label in (self.titleLabel, self.contentLabel):
            label.setWordWrap(True)
            self.vBoxLayout.setAlignment(label, Qt.Alignment())
        # Centre the text with stretches: the layouts' own centring goes by a
        # wrapping label's preferred size, which Qt makes narrow and tall.
        self.hBoxLayout.setAlignment(Qt.Alignment())
        self.vBoxLayout.setAlignment(Qt.Alignment())
        self.vBoxLayout.insertStretch(0, 1)
        self.vBoxLayout.addStretch(1)
        self.hBoxLayout.setStretch(2, 1)  # the title/explanation column
        self.hBoxLayout.setStretch(4, 0)  # the base class's stretch
        # Measure once the labels have their new width (the card's own resize
        # comes before its layout moves them).
        self.titleLabel.installEventFilter(self)
        for w in self.controls:
            if isinstance(w, QLabel) and w.wordWrap():
                w.installEventFilter(self)

    def _place_controls(self) -> None:
        """The controls go under the text when they'd leave it no room beside
        them (a small window, a language with long words): it became a column
        a word wide."""
        if any(isinstance(w, QLabel) and w.wordWrap() for w in self.controls):
            return
        wide = sum(max(w.minimumWidth(), min(w.sizeHint().width(), w.maximumWidth())) + 8
                   for w in self.controls if not w.isHidden())
        under = wide > 0 and self.width() - look.AFTER_ICON - 24 - wide < LEAST_TEXT
        if under == (self._under is not None):
            return
        for w in self.controls:
            (self._under or self.hBoxLayout).removeWidget(w)
        if under:
            self._under = QHBoxLayout()
            self._under.setContentsMargins(0, 8, 0, 0)
            self._under.setSpacing(8)
            for w in self.controls:
                self._under.addWidget(w, 0, Qt.AlignVCenter)
            self._under.addStretch(1)
            self.vBoxLayout.insertLayout(self.vBoxLayout.count() - 1, self._under)
        else:
            self.vBoxLayout.removeItem(self._under)
            self._under = None
            for n, w in enumerate(self.controls):
                self.hBoxLayout.insertWidget(self._beside + 2 * n, w, 0, Qt.AlignRight | Qt.AlignVCenter)
        self.hBoxLayout.activate()

    def _only_switch(self) -> SwitchButton | None:
        """Its switch, if that's all there is to press on it: the whole row turns it."""
        pressed = [w for w in self.controls if not isinstance(w, QLabel)]
        return pressed[0] if len(pressed) == 1 and isinstance(pressed[0], SwitchButton) else None

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        switch = self._only_switch()
        if (switch is not None and switch.isEnabled() and event.button() == Qt.LeftButton
                and self.rect().contains(event.position().toPoint())):
            switch.setChecked(not switch.isChecked())
        super().mouseReleaseEvent(event)

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Resize:
            self._fit_soon()
        return super().eventFilter(obj, event)

    def resizeEvent(self, event) -> None:
        if event.size().width() != event.oldSize().width():
            self._place_controls()
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width() and self.titleLabel.width() > 0:
            # Its layout has already given the labels their new width: fit
            # now, so the group places the cards below by the new height in
            # this same pass (later, every card would jump a frame after).
            self._fit_height()
        else:
            self._fit_soon()

    def setContent(self, content: str) -> None:
        if (content, self.contentLabel.text()) == self._said:  # (every card is told at every change)
            return
        super().setContent(content)
        self._said = (content, self.contentLabel.text())  # (as given, and as shown: in the window's language)
        self._fit_soon()

    def _fit_soon(self) -> None:
        # Not in the middle of a layout pass: a height set there isn't laid out.
        if not getattr(self, "_fit_due", False):
            self._fit_due = True
            QTimer.singleShot(0, self, self._fit_height)

    def _fit_height(self) -> None:
        self._fit_due = False
        width = self.titleLabel.width()
        if width <= 0 or getattr(self, "roll", None) is not None:  # (opening or closing: fitted after)
            return
        text = (self.contentLabel.heightForWidth(min(width, HELP_WIDTH)) if self.contentLabel.text().strip()
                else 0)
        needed = max(CARD_HEIGHT, self.titleLabel.heightForWidth(width) + text + 26)
        for w in self.controls:  # a wrapping label used as the control (e.g. what was found)
            if isinstance(w, QLabel) and w.wordWrap() and w.width() > 0:
                needed = max(needed, w.heightForWidth(w.width()) + 24)
            needed = max(needed, w.minimumHeight() + 24)  # a control that may not be squeezed (Deploy from)
        if self._under is not None:
            needed = max(CARD_HEIGHT, self.titleLabel.heightForWidth(width) + text + 26 + self._under.sizeHint().height())
        if needed != self.height():
            self.setFixedHeight(needed)
            self.hBoxLayout.setGeometry(self.rect())
            # The group's layout only follows a card's height when its width
            # didn't change too: have it place its cards and measure again.
            group = self.parentWidget()
            if isinstance(group, SettingCardGroup) and not getattr(group, "_relayout_due", False):
                group._relayout_due = True
                QTimer.singleShot(0, lambda: _relayout_group(group))
            elif _fold_of(self) is not None:
                _refit_soon(self)

    def show_error(self, message: str | None) -> None:
        if message:
            self.setContent(f"⚠  {message}")
            tint(self.contentLabel, BAD)
        else:
            self.setContent(self.help_text or " ")
            tint(self.contentLabel, None)

    def show_warning(self, message: str) -> None:
        self.setContent(f"⚠  {message}")
        tint(self.contentLabel, WARN)


def _point_at(card: QWidget, seconds: float = 2.5) -> None:
    """An accent outline round ``card`` for a moment: the setting a log link opened."""
    ring = QFrame(card)
    ring.setAttribute(Qt.WA_TransparentForMouseEvents)
    ring.setStyleSheet(f"QFrame {{ border: 2px solid {ACCENT}; border-radius: 6px; background: transparent; }}")
    ring.setGeometry(card.rect())
    ring.show()
    ring.raise_()
    QTimer.singleShot(int(seconds * 1000), ring.deleteLater)


class FitCard(SimpleCardWidget):
    """A card as tall as what's in it at its width (wrapped text included):
    the settings groups lay their cards out by the cards' own height."""

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_soon()

    def event(self, event) -> bool:
        handled = super().event(event)
        # What's in it changed size (rows restyled, text set) at the same
        # width: fit again, or the last of it spills out of the card.
        if event.type() == QEvent.LayoutRequest:
            self._fit_soon()
        return handled

    def _fit_soon(self) -> None:
        # Not in the middle of a layout pass: a height set there isn't laid out.
        if not getattr(self, "_fit_due", False):
            self._fit_due = True
            QTimer.singleShot(0, self, self._fit)

    def _fit(self) -> None:
        self._fit_due = False
        if getattr(self, "roll", None) is not None:  # (opening or closing: fitted after)
            return
        layout = self.layout()
        height = layout.heightForWidth(self.width()) if layout is not None and layout.hasHeightForWidth() else -1
        if height <= 0 and layout is not None:
            height = layout.sizeHint().height()
        if height > 0 and height != self.height():
            self.setFixedHeight(height)
            # The group's layout only follows a card's height when its width
            # didn't change too (as on :class:`Card`): have it place its cards again.
            group = self.parentWidget()
            if isinstance(group, SettingCardGroup) and not getattr(group, "_relayout_due", False):
                group._relayout_due = True
                QTimer.singleShot(0, lambda: _relayout_group(group))


class ListCard(FitCard):
    """A card with a title and an explanation over a list; the explanation
    doubles as its error line, as on :class:`Card`."""

    def __init__(self, title: str, help_text: str):
        super().__init__()
        self.help_text = help_text
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(16, 12, 16, 14)
        self.column.setSpacing(8)
        self.titleLabel = StrongBodyLabel(title)
        self.column.addWidget(self.titleLabel)
        self.hint = _muted(_wrapping(CaptionLabel(help_text)))
        self.column.addWidget(self.hint)

    def show_error(self, message: str | None) -> None:
        self.hint.setText(f"⚠  {message}" if message else self.help_text)
        tint(self.hint, BAD if message else MUTED)

    def show_warning(self, message: str) -> None:
        self.hint.setText(f"⚠  {message}")
        tint(self.hint, WARN)
