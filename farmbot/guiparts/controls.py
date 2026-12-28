"""The settings' cards made from their paths: switches, amounts, choices, orders."""

from __future__ import annotations

from typing import Any, Iterator

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QWidget
from qfluentwidgets import (BodyLabel, CaptionLabel, FluentIcon as FIF, LineEdit, PushButton, SegmentedWidget,
                            SettingCardGroup, StrongBodyLabel, SwitchButton)

from farmbot import catalog
from farmbot.form import BY_PATH, parse_amount
from farmbot.guiparts.bindings import _OffFader, bind_line, bind_segments, bind_switch, Binding, with_commas
from farmbot.guiparts.cards import _page_of, Card, ListCard, Roll
from farmbot.guiparts.looks import _muted
from farmbot.guiparts.pages import Page, SettingSlider
from farmbot.guiparts.pickers import PriorityList, toggle_button
from farmbot.vision import TemplateLibrary


class ControlsMixin:
    """The settings' controls (a part of :class:`farmbot.gui.FarmbotWindow`)."""

    def _value(self, path: str) -> Any:
        """A setting as the window shows it (kept, if its page isn't built yet, or only half)."""
        return self._pending[path] if path in self._pending else (
            self.bindings[path].get() if path in self.bindings else None)

    def _set_value(self, path: str, value: Any) -> None:
        """Show ``value`` for the setting ``path`` (kept for its page, if that isn't built yet, or only half)."""
        if path in self.bindings:
            self.bindings[path].set(value)
        if path in self._pending:
            self._pending[path] = value
            if self._wired:  # (as a box's change would be: not while the window is still being made)
                self._changed()

    # ------------------------------------------------------------ helpers
    def _bind(self, path: str, binding: Binding) -> Binding:
        self.bindings[path] = binding
        return binding

    def _card(self, group: SettingCardGroup, path: str | None, icon, title: str, help_text: str,
              control: QWidget | None = None, *extra: QWidget) -> Card:
        self._build_tick()
        card = Card(icon, title, help_text, control, *extra)
        group.addSettingCard(card)
        if path:
            self.cards[path] = card
        return card

    def _explain(self, path: str, text: str) -> None:
        """The whole story of a setting whose card says it in one line: its tooltip."""
        self._card_of(path).setToolTip(text)

    def switch(self, group, path: str, icon, title: str, help_text: str = "") -> Card:
        w = SwitchButton()
        self._bind(path, bind_switch(w))
        return self._card(group, path, icon, title, help_text, w)

    def amount(self, group, path: str, icon, title: str, help_text: str = "") -> Card:
        w = LineEdit()
        w.setFixedWidth(170)
        w.setAlignment(Qt.AlignRight)
        w.setPlaceholderText("e.g. 1.5m")
        self._bind(path, bind_line(with_commas(w)))
        return self._card(group, path, icon, title, help_text, w)

    def number(self, group, path: str, icon, title: str, help_text: str = "", suffix: str = "") -> Card:
        # A text field rather than a spin box: Fluent's SpinBox draws an
        # empty box with current PySide6 releases. The range is checked by
        # the form, and shown as a placeholder.
        field = BY_PATH[path]
        w = LineEdit()
        w.setFixedWidth(110)
        w.setAlignment(Qt.AlignRight)
        w.setPlaceholderText(f"{field.low:g}–{field.high:g}")
        self._bind(path, bind_line(w))
        extra = [_muted(BodyLabel(suffix))] if suffix else []
        return self._card(group, path, icon, title, help_text, w, *extra)

    def number_range(self, group, low: str, high: str, icon, title: str, help_text: str = "",
                     suffix: str = "", joiner: str = "to") -> Card:
        """Two numbers on one row: ``title [low] to [high] suffix``."""
        edits = []
        for path in (low, high):
            field = BY_PATH[path]
            w = LineEdit()
            w.setFixedWidth(70)
            w.setAlignment(Qt.AlignRight)
            w.setPlaceholderText(f"{field.low:g}–{field.high:g}")
            self._bind(path, bind_line(w))
            edits.append(w)
        extra = [_muted(BodyLabel(joiner)), edits[1]] + ([_muted(BodyLabel(suffix))] if suffix else [])
        card = self._card(group, low, icon, title, help_text, edits[0], *extra)
        self.cards[high] = card
        return card

    def text(self, group, path: str, icon, title: str, help_text: str = "", width: int = 240) -> Card:
        w = LineEdit()
        w.setFixedWidth(width)
        self._bind(path, bind_line(w))
        return self._card(group, path, icon, title, help_text, w)

    def speed(self, group, path: str, icon, title: str, help_text: str) -> Card:
        slider = SettingSlider(Qt.Horizontal)
        slider.setRange(1, 9)
        slider.setFixedWidth(220)
        value = StrongBodyLabel(str(slider.value()))  # setting it to 1 (its least) changes nothing, so no signal
        value.setFixedWidth(20)
        slider.valueChanged.connect(lambda v: value.setText(str(v)))
        slow, fast = _muted(CaptionLabel("Slow")), _muted(CaptionLabel("Fast"))
        _OffFader(slider, value, slow, fast)  # greyed out while what it depends on is off
        self._bind(path, Binding(slider.value, lambda v: slider.setValue(int(v)), slider.valueChanged.connect,
                                 [slider, value, slow, fast]))
        # The slider runs left to right in every language (Fluent's draws it so): its
        # words stay at their ends when the window is mirrored (Arabic, Persian).
        ends = QWidget()
        ends.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        row = QHBoxLayout(ends)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        for w in (slow, slider, fast):
            row.addWidget(w)
        return self._card(group, path, icon, title, help_text, ends, value)

    def stars(self, group, path: str, icon, title: str, help_text: str) -> Card:
        """A 0-3 slider for a number of stars, with the number beside it."""
        slider = SettingSlider(Qt.Horizontal)
        slider.setRange(0, 3)
        slider.setPageStep(1)
        slider.setFixedWidth(140)
        value = StrongBodyLabel("0 stars")  # (set to 0, its least, changes nothing: no signal)
        value.setFixedWidth(56)
        slider.valueChanged.connect(lambda v: value.setText("1 star" if v == 1 else f"{v} stars"))
        _OffFader(slider, value)  # greyed out while what it depends on is off
        self._bind(path, Binding(slider.value, lambda v: slider.setValue(int(v)), slider.valueChanged.connect,
                                 [slider, value]))
        return self._card(group, path, icon, title, help_text, slider, value)

    def count(self, group, path: str, icon, title: str, help_text: str, none: str) -> Card:
        """A slider for a small number, with the number beside it (``none``:
        what's said at 0)."""
        slider = SettingSlider(Qt.Horizontal)
        slider.setRange(int(BY_PATH[path].low), int(BY_PATH[path].high))
        slider.setPageStep(1)
        slider.setFixedWidth(180)
        value = StrongBodyLabel(none)  # (set to 0, its least, changes nothing: no signal)
        value.setFixedWidth(130)
        slider.valueChanged.connect(lambda v: value.setText(str(v) if v else none))
        _OffFader(slider, value)  # greyed out while what it depends on is off
        self._bind(path, Binding(slider.value, lambda v: slider.setValue(int(v)), slider.valueChanged.connect,
                                 [slider, value]))
        return self._card(group, path, icon, title, help_text, slider, value)

    def share(self, group, path: str, icon, title: str, help_text: str, storage: str, noun: str) -> Card:
        """A 0-100% slider for a share of what a storage holds, with that
        amount beside it (``storage``: the path of the storage's size)."""
        slider = SettingSlider(Qt.Horizontal)
        slider.setRange(0, 100)
        slider.setFixedWidth(160)
        amount = StrongBodyLabel("")
        amount.setFixedWidth(236)  # "70%  ·  14,700,000 elixir" (and Portuguese: "100%  ·  tamanho ainda desconhecido")
        _OffFader(slider, amount)  # greyed out while what it depends on is off
        self._bind(path, Binding(lambda: str(slider.value()), lambda v: slider.setValue(round(float(v))),
                                 slider.valueChanged.connect, [slider, amount]))
        self.shares.append((path, storage, amount, noun))
        return self._card(group, path, icon, title, help_text, slider, amount)

    def _show_shares(self, form: dict[str, Any]) -> None:
        for path, storage, label, noun in self.shares:
            share = int(form.get(path) or 0)
            try:
                most = parse_amount(form.get(storage, ""))
            except ValueError:
                most = 0
            label.setText(f"{share}%  ·  {round(share / 100 * most):,} {noun}" if most else
                          f"{share}%  ·  size not known yet")

    def segments(self, group, path: str, icon, title: str, help_text: str, keys: list[str] | dict[str, str],
                 width: int = 60) -> Card:
        w = SegmentedWidget()
        w.setFixedWidth(width * len(keys))
        self._bind(path, bind_segments(w, keys))
        return self._card(group, path, icon, title, help_text, w)

    def toggle_row(self, group, icon, title: str, help_text: str, paths: dict[str, str]) -> Card:
        """On/off settings side by side on one card: a toggle button each."""
        buttons = []
        for path, label in paths.items():
            b = toggle_button(label)
            b.setMinimumWidth(80)
            self._bind(path, Binding(b.isChecked, lambda v, b=b: b.setChecked(bool(v)), b.toggled.connect, [b]))
            buttons.append(b)
        card = self._card(group, None, icon, title, help_text, *buttons)
        for path in paths:
            self.cards[path] = card
        return card

    def priority(self, group, path: str, title: str, hint: str,
                 rows: dict[str, tuple[str, Any, str, tuple[str, ...]]],
                 elsewhere: tuple[str, ...] = ()) -> Iterator[None]:
        """An ordered list (``path``) of things to switch on and off, each
        row: key -> (its switch's path, icon, title, resources it spends).
        ``elsewhere``: rows whose switch is a setting with its own card on
        the page (the walls'): here only their place in the order. Gives back
        the list (``yield from``: a row at a time)."""
        box = ListCard(title, hint)
        listing = PriorityList()
        box.column.addWidget(listing)
        group.addSettingCard(box)
        for key, (_, icon, name, spends) in rows.items():
            listing.add_row(key, icon, name, spends)
            yield
        listing.set_order(list(rows))
        self._bind(path, listing.binding())
        self.cards[path] = box
        for key, (switch_path, *_rest) in rows.items():
            if key in elsewhere:
                listing.switch_elsewhere(key)
                continue
            self._bind(switch_path, bind_switch(listing.switches[key]))
            self.cards[switch_path] = box
        return listing

    def shown_when(self, controller: str | tuple[str, ...], *things: str | QWidget, when: Any = True) -> None:
        """Show ``things`` (settings' paths, or cards and folds) only while
        ``controller`` is on (or, with ``when``, equals that value, or is one
        of a tuple of them; False: while it's off; several controllers: any
        of them). For settings that mean nothing otherwise: hidden, the page
        is shorter than with them greyed out."""
        self.shown.append((controller, list(things), when))

    def _roll(self, changes: list[tuple[QWidget, bool]]) -> None:
        """Open and close the settings a switch just brought in or took away
        (:class:`Roll`), those of each page together, their switch kept in view."""
        pages: dict[Page | None, list[tuple[QWidget, bool]]] = {}
        for card, on in changes:
            if on == (not card.hidden_for):  # (else hidden for another reason since)
                pages.setdefault(_page_of(card), []).append((card, on))
        for page, there in pages.items():
            moving = {id(card) for card, _on in there}
            switches = []
            for controller, things, _when in self.shown:
                if any(id(self._thing(t)) in moving for t in things):
                    switches += [self._card_of(c) for c in ((controller,) if isinstance(controller, str)
                                                            else controller)]
            Roll(there, [w for w in switches if w is not None and _page_of(w) is page])

    def _thing(self, thing: str | QWidget) -> QWidget | None:
        """What :meth:`shown_when` shows and hides: the card itself, or a path's."""
        return self._card_of(thing) if isinstance(thing, str) else thing

    @staticmethod
    def _holds(form: dict[str, Any], controller: str | tuple[str, ...], when: Any) -> bool:
        """Whether ``controller`` is what :meth:`shown_when` and :meth:`depends` ask for."""
        def one(value: Any) -> bool:
            return (bool(value) if when is True else not value if when is False
                    else value in when if isinstance(when, tuple) else value == when)

        return any(one(form.get(c)) for c in ((controller,) if isinstance(controller, str) else controller))

    def depends(self, controller: str, *paths: str, when: Any = True) -> None:
        """Enable the controls of ``paths`` only while ``controller`` is on
        (or, with ``when``, equals that value)."""
        self.dependents.append((controller, [self.bindings[p] for p in paths], when))

    def _missing_pictures(self, page: Page, *features: str) -> None:
        """How many pictures what's on ``page`` still needs, with the way to
        add them (nothing if none; which ones: when pointed at). One card a
        page, at its end, however many of its groups need some."""
        library = self.library()
        missing = [p.title for p in catalog.PICTURES if p.feature in features and not catalog.present(library, p)]
        if not missing:
            return
        card = getattr(page, "missing_card", None)
        if card is None:
            button = PushButton(FIF.ADD, "Add pictures")
            button.clicked.connect(lambda: self.show_page("Settings", "pictures"))
            card = page.missing_card = Card(FIF.PHOTO, " ", "Without them, COCFARM can't find everything this page "
                                            "needs in the game.", button)
            card.missing = []
        card.missing += [title for title in missing if title not in card.missing]
        count = len(card.missing)
        card.titleLabel.setText(f"{count} picture{'s' * (count != 1)} missing")
        card.setToolTip("\n".join(card.missing))
        page.layout_.removeWidget(card)
        page.add(card)

    def library(self) -> TemplateLibrary:
        return TemplateLibrary(self.config.bot.templates)
