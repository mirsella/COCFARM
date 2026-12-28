"""The pages made while the window runs: a tab at a time, a piece at a time."""

from __future__ import annotations

import contextlib
import logging
import time
from typing import Any, Callable

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget
from qfluentwidgets import (BodyLabel, FluentIcon as FIF, isDarkTheme, NavigationItemPosition, PushButton,
                            StrongBodyLabel)

from farmbot import skeleton
from farmbot.guiparts.cards import FitCard, FoldCard, Making
from farmbot.guiparts.looks import _muted, _wrapping
from farmbot.guiparts.pages import _in_pieces, Page, PIECE_S, Pieces, TabbedPage

log = logging.getLogger("farmbot.gui")  # (its lines keep the name they had in gui.py)


class MakingMixin:
    """Making the pages (a part of :class:`farmbot.gui.FarmbotWindow`)."""

    def _build_tick(self) -> None:
        """While View waits for this window, or a page is built: the loading logo's next frame."""
        overlay = getattr(self.hub or self, "_build_overlay", None)
        if overlay is not None:
            overlay.tick()

    def _lazy_page(self, build: Callable[[], QWidget], route: str, icon, text: str,
                   position=NavigationItemPosition.TOP) -> None:
        """A page in the side bar, built (by ``build``) when first opened."""
        shell = QWidget()
        shell.setObjectName(route)  # the page's own name: the side bar finds it by that
        layout = QVBoxLayout(shell)
        layout.setContentsMargins(0, 0, 0, 0)
        self._lazy[text] = build
        self._shells[text] = shell
        self._page_order.append(text)
        self.addSubInterface(shell, icon, text, position)

    def _page_frame(self, name: str) -> None:
        """The page ``name``, if it isn't there yet: its title and tabs, none of its settings."""
        build = self._lazy.get(name)
        if build is None:
            return
        with self._building():
            page = build()
        self._lazy.pop(name, None)  # (only once built: a build that failed is tried again)
        self._shells[name].layout().addWidget(page)
        self.pages[name] = page
        # In the side bar's order, as if it had been built with the window.
        self.pages = dict(sorted(self.pages.items(), key=lambda kv: self._page_order.index(kv[0])))
        self._tabs_built_later(page)

    def build_page(self, name: str) -> None:
        """The page ``name`` with the settings of the tab it opens on, all there when this returns."""
        self._page_frame(name)
        page = self.pages.get(name)
        if isinstance(page, TabbedPage):
            page.build_tab(page.current)

    # ---- made a piece at a time
    def is_making(self) -> bool:
        """Is something someone's waiting for being made (or about to be)?"""
        return self._opening > 0 or any(m.wanted for m in self._making)

    def _open_next(self, then: Callable[[], None]) -> None:
        """Go on with ``then`` once what the click changed is drawn."""
        def go() -> None:
            self._opening -= 1
            if not self._closing:
                then()

        self._opening += 1
        QTimer.singleShot(0, self, go)

    def _tab_steps(self, page: TabbedPage, key: str, kept: dict[str, Any]) -> Pieces:
        """Makes a tab's settings, then gives them the values kept for them:
        followed (and saved) from then on. Until then saving takes the kept ones."""
        yield from _in_pieces(page.unbuilt[key](page.tab_pages[key]))
        yield  # (so the last piece's settings are among those added)
        making = next(m for m in self._making if m.what is page.tab_pages[key])
        for path in making.added["bindings"]:
            if path in self._pending:
                self.bindings[path].set(self._pending[path])
                kept[path] = self._pending.pop(path)
            self.bindings[path].connect(lambda *_: self._changed())
            yield

    _REGISTERS = ("shown", "dependents", "shares", "fill_later", "fight_choices")
    _BY_PATH = ("bindings", "cards", "fold_cards", "mirrors", "mirror_cards", "__dict__")

    def _making_tab(self, page: TabbedPage, key: str) -> Making:
        """The making of a tab: the one going on, or a new one."""
        body = page.tab_pages[key]
        going = next((m for m in self._making if m.what is body), None)
        if going is not None:
            return going
        kept: dict[str, Any] = {}  # the values given to its settings so far
        there = body.layout_.count()

        def made() -> None:
            page.unbuilt.pop(key, None)
            self._changed(save=False)  # its mistakes, greyed-out parts and the rest, as on every other page
            self._uncover(body)
            page.shown(key)

        def failed(exc: Exception) -> None:
            now = {path: self.bindings[path].get() for path in kept if path in self.bindings}  # (changed since, perhaps)
            self._undo_tab(body, there, making.added)
            self._pending.update({**kept, **now})
            if (cover := getattr(body, "cover", None)) is not None:
                cover.fail(self._try_again(page, key, exc))

        making = Making(body, self._tab_steps(page, key, kept), made, failed)
        making.added = {name: [] for name in (*self._BY_PATH, *self._REGISTERS)}
        self._making.append(making)
        return making

    def _undo_tab(self, body: Page, there: int, added: dict[str, list]) -> None:
        """A tab that couldn't be made: nothing of it left, so it can be tried again."""
        for name in self._BY_PATH:
            for key in added[name]:
                getattr(self, name).pop(key, None)
        for name in self._REGISTERS:
            getattr(self, name)[:] = [x for x in getattr(self, name) if not any(x is a for a in added[name])]

        def clear(item) -> None:
            if (w := item.widget()) is not None:
                w.hide()
                w.deleteLater()
            elif (inner := item.layout()) is not None:
                while inner.count():
                    clear(inner.takeAt(0))

        while body.layout_.count() > there:
            clear(body.layout_.takeAt(body.layout_.count() - 1))

    def _try_again(self, page: TabbedPage, key: str, exc: Exception) -> QWidget:
        card = FitCard()
        column = QVBoxLayout(card)
        column.setContentsMargins(20, 16, 20, 18)
        column.setSpacing(8)
        column.addWidget(StrongBodyLabel("This page couldn't be opened"))
        column.addWidget(_muted(_wrapping(BodyLabel("Your settings are safe. Try again; if it keeps happening, "
                                                    "restart COCFARM."))))
        again = PushButton(FIF.SYNC, "Try again")
        again.setToolTip(str(exc))

        def retry() -> None:
            self._broken.discard(id(page.tab_pages[key]))
            self._uncover(page.tab_pages[key])
            page.show_tab(key, soon=True)

        again.clicked.connect(retry)
        column.addWidget(again, 0, Qt.AlignLeft)
        return card

    def _cover(self, body: Page) -> None:
        """The preview of a tab over it, while it's made."""
        if getattr(body, "cover", None) is not None:
            return
        form = self.collect()
        body.widget().layout().activate()
        head = [body.layout_.itemAt(i).geometry().bottom() + body.layout_.spacing() + 1 for i in range(body._head)]
        rows = skeleton.rows_for(body.objectName(), lambda path, value: self._holds(form, path, value))
        body.cover = skeleton.Skeleton(body, rows, isDarkTheme(), max(head, default=0))

    def _uncover(self, body: Page) -> None:
        cover, body.cover = getattr(body, "cover", None), None
        if cover is not None:
            cover.leave()

    def _build_tab(self, page: TabbedPage, key: str) -> None:
        self._make_all(self._making_tab(page, key))

    def _build_tab_soon(self, page: TabbedPage, key: str) -> None:
        self._want(self._making_tab(page, key))
        self._cover(page.tab_pages[key])

    def _fill_soon(self, card: FoldCard, then: Callable[[], None]) -> None:
        self._want(self._filling(card, then))

    def _filling(self, card: FoldCard, then: Callable[[], None] = lambda: None) -> Making:
        going = next((m for m in self._making if m.what is card), None)
        if going is None:
            going = Making(card, card.filling(), then, lambda exc: None)
            self._making.append(going)
        going.made = then
        return going

    def _want(self, making: Making) -> None:
        """Someone's waiting for ``making``: it goes first."""
        making.wanted = True
        self._making.remove(making)
        self._making.insert(0, making)
        self._maker.start(0)

    @contextlib.contextmanager
    def _half_made(self):
        """While pieces are made: nothing's saved, and the filter of every event is off."""
        was, self._loading = self._loading, True
        try:
            with self._building():
                yield
        finally:
            self._loading = was

    def _step(self, making: Making) -> None:
        """One piece of it made, and what that put on the window noted."""
        keys = {name: set(getattr(self, name)) for name in self._BY_PATH if name in making.added}
        ends = {name: len(getattr(self, name)) for name in self._REGISTERS if name in making.added}
        try:
            next(making.steps)
        finally:
            for name, before in keys.items():
                making.added[name] += [k for k in getattr(self, name) if k not in before]
            for name, end in ends.items():
                making.added[name] += getattr(self, name)[end:]

    def _make_all(self, making: Making) -> None:
        """All of ``making`` at once: what asked for it needs it now."""
        busy = not (self.hub or self).building_unseen  # (made while nobody waits for it: the mouse keeps its arrow)
        if busy:
            QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            with self._half_made(), contextlib.suppress(StopIteration):
                while True:
                    self._step(making)
        except Exception as exc:
            self._making.remove(making)
            making.failed(exc)
            raise
        finally:
            if busy:
                QApplication.restoreOverrideCursor()
        self._made(making)

    def _made(self, making: Making) -> None:
        self._making.remove(making)
        making.made()
        if making.then is not None:
            making.then()

    def _make_piece(self) -> None:
        """The next piece of what's being made, then a break for the window:
        a frame drawn, clicks taken."""
        if self._closing or not self._making:
            return
        making = self._making[0]
        hub = self.hub or self
        if not making.wanted and time.monotonic() - hub.last_input < self.PAUSE_FOR:
            self._maker.start(200)  # (made ahead: not while the window's being used)
            return
        until = time.perf_counter() + PIECE_S
        try:
            with self._half_made():
                while time.perf_counter() < until:
                    self._step(making)
        except StopIteration:
            self._made(making)
        except Exception as exc:
            log.exception("Couldn't make a page's settings")
            self._making.remove(making)
            self._broken.add(id(making.what))
            making.failed(exc)
        if self._making:
            self._maker.start(1 if self._making[0].wanted else self.AHEAD_BREAK)

    PAUSE_FOR = 0.5  # s: nothing's made ahead this soon after the mouse or keyboard was used
    AHEAD_BREAK = 15  # ms between two pieces made ahead

    def _tabs_built_later(self, page: QWidget) -> None:
        if isinstance(page, TabbedPage):
            page.builder, page.builder_soon = self._build_tab, self._build_tab_soon

    building_unseen = False  # (the hub's) making a page, tab or window nobody asked for yet

    @contextlib.contextmanager
    def _unseen(self):
        """While something is made ahead, unasked (the idle builders): no
        busy cursor, which would flicker every few hundred ms over the window."""
        was, self.building_unseen = self.building_unseen, True
        try:
            yield
        finally:
            self.building_unseen = was

    def _unbuilt_tabs(self) -> list[tuple[TabbedPage, str]]:
        return [(page, key) for page in self.pages.values() if isinstance(page, TabbedPage) for key in page.unbuilt]

    @contextlib.contextmanager
    def _building(self):
        """While widgets are made: the hub's filter of every event is off
        (building sends tens of thousands, a fifth of the time)."""
        hub = self.hub or self
        quiet = hub._app_filter
        if quiet:
            QApplication.instance().removeEventFilter(hub)
            hub._app_filter = False
        try:
            yield
        finally:
            if quiet:
                QApplication.instance().installEventFilter(hub)
                hub._app_filter = True

    def build_all_pages(self) -> None:
        for name in list(self._lazy):
            self._page_frame(name)
        for page, key in self._unbuilt_tabs():
            page.build_tab(key)
        for card in self._unfilled():
            card.fill_now()

    def _unfilled(self) -> list[FoldCard]:
        """Cards whose insides are made when first opened, not opened yet."""
        self.fill_later = [c for c in self.fill_later if c.fill is not None]
        return self.fill_later

    def _idle_build(self) -> Callable[[], None] | None:
        """The next thing to make while nobody uses COCFARM: the tab in view's
        folds, a page's frame, a tab, then the other cards' insides. It's
        started by what this gives back, and made in pieces."""
        def ahead(making: Making) -> None:
            if not self._maker.isActive():
                self._maker.start(0)

        body = self._body_in_view()
        cards = [c for c in self._unfilled() if id(c) not in self._broken]
        near = [c for c in cards if body is not None and body.isAncestorOf(c)]
        if near:
            return lambda: ahead(self._filling(near[0]))
        if self._lazy:
            return lambda: self._page_frame(next(iter(self._lazy)))
        tabs = [(p, k) for p, k in self._unbuilt_tabs() if id(p.tab_pages[k]) not in self._broken]
        if tabs:
            return lambda: ahead(self._making_tab(*tabs[0]))
        return (lambda: ahead(self._filling(cards[0]))) if cards else None

    def _body_in_view(self) -> QWidget | None:
        page = self.pages.get(self.current_page())
        return page.tab_pages[page.current] if isinstance(page, TabbedPage) else page

    LAZY_PAGES = True  # False: every page built with the window (tests that look through them all)
    IDLE_BEFORE_PAGES = 1.0  # s without the mouse or keyboard

    def _build_pages_idle(self) -> None:
        """Make the pages not opened yet ahead, a piece at a time, while nobody uses COCFARM."""
        if self._closing or (not self._making and self._idle_build() is None):
            return
        hub = self.hub or self
        idle = time.monotonic() - hub.last_input
        if self.hub is not None and not self.isVisible():
            wait = 5000  # another farm's window, hidden: its pages are made when it's shown (some 75 MB a farm)
        elif self._making:
            wait = 60  # (one at a time)
        elif idle >= self.IDLE_BEFORE_PAGES and hub._build_overlay is None:
            with hub._unseen():
                self._idle_build()()
            wait = 30
        else:
            wait = int(max(self.IDLE_BEFORE_PAGES - idle, 0) * 1000) + 100
        QTimer.singleShot(min(wait, 60_000), self, self._build_pages_idle)  # (looked at again within a minute: Qt's int)
