"""A setting tied to a widget: read into it, written back, and told when it changes."""

from __future__ import annotations

import time
from datetime import datetime
from typing import Any, Callable

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget
from qfluentwidgets import ComboBox, EditableComboBox, LineEdit, SegmentedWidget, SwitchButton, TogglePushButton

from farmbot import motion, upgradable
from farmbot.i18n import tr


# ====================================================================== bindings
class Binding:
    """Connects one config path to a widget: read, write, and change signal."""

    def __init__(self, get: Callable[[], Any], set_: Callable[[Any], None], connect: Callable[[Callable], None],
                 widgets: list[QWidget], enable: Callable[[bool], None] | None = None):
        self.get, self.connect, self.widgets = get, connect, widgets
        self._set = set_
        self._enable = enable
        self._after_set: list[Callable[[], None]] = []

    def set(self, value: Any) -> None:
        """Shows ``value``, then runs what was asked for after a set
        (:meth:`after_set`): a summary or what shows, kept up to date when
        a value is put in by the program (no change signal then)."""
        self._set(value)
        for after in self._after_set:
            after()

    def after_set(self, after: Callable[[], None]) -> None:
        self._after_set.append(after)

    def enable(self, on: bool) -> None:
        if self._enable is not None:
            self._enable(on)
            return
        for w in self.widgets:
            w.setEnabled(on)


def _shown_value(binding: Binding) -> str:
    """A setting's value in the window's words ("" for one that isn't a word or a number)."""
    w = binding.widgets[0] if binding.widgets else None
    if isinstance(w, (SwitchButton, TogglePushButton)):
        return tr("On") if w.isChecked() else tr("Off")
    if isinstance(w, LineEdit):
        return w.text()
    if isinstance(w, ComboBox):
        return w.currentText()
    if isinstance(w, SegmentedWidget) and w.currentRouteKey() in w.items:
        return w.items[w.currentRouteKey()].text()
    return ""


def bind_switch(w: SwitchButton) -> Binding:
    w.setOnText("On")
    w.setOffText("Off")
    return Binding(w.isChecked, lambda v: w.setChecked(bool(v)), w.checkedChanged.connect, [w])


def bind_line(w: LineEdit) -> Binding:
    def show_start() -> None:
        # A text longer than its box (a link, a token) shows its start, not its end; not while it's typed in.
        if not w.hasFocus():
            w.setCursorPosition(0)

    def set_(value: Any) -> None:
        w.setText(str(value))
        show_start()

    w.editingFinished.connect(show_start)  # (left after typing or pasting one)
    return Binding(w.text, set_, w.textChanged.connect, [w])


def with_commas(w: LineEdit) -> LineEdit:
    """Group a plain number's digits as it's typed (10000000 → 10,000,000),
    the cursor staying by the same digit, so an extra zero shows. Shorthand
    like 1.5m or 500k is left as typed."""

    def regroup(text: str) -> None:
        plain = text.replace(",", "")
        # A leading 0 (the first digit just deleted, to type another) is left as it is.
        if not plain.isdigit() or plain[0] == "0" and len(plain) > 1 or (grouped := f"{int(plain):,}") == text:
            return
        after = sum(c.isdigit() for c in text[w.cursorPosition():])  # digits right of the cursor
        w.setText(grouped)
        pos = len(grouped)
        while after:
            pos -= 1
            after -= grouped[pos].isdigit()
        w.setCursorPosition(pos)

    w.textEdited.connect(regroup)
    return w


def bind_combo(w: EditableComboBox) -> Binding:
    return Binding(w.currentText, lambda v: w.setText(str(v)), w.currentTextChanged.connect, [w])


def bind_choice(w: ComboBox, labels: dict[str, str]) -> Binding:
    """A fixed dropdown ↔ a value; ``labels`` maps values to the text shown."""
    values = list(labels)
    for value in values:
        w.addItem(labels[value])

    def set_(value: Any) -> None:
        key = str(value)
        if key in values:
            w.setCurrentIndex(values.index(key))

    binding = Binding(lambda: values[max(w.currentIndex(), 0)], set_, w.currentIndexChanged.connect, [w])
    binding.choices = dict(labels)  # (what a sentence may set it to: farmbot/aicommand.py)
    return binding


FIGHT_FIXED = {"off": "This mode", "auto": "Built-in for your Town Hall"}


def bind_setup_choice(w: ComboBox) -> Binding:
    """A dropdown of what war or ranked battles are fought with ↔ its value:
    "off", "auto" or an attack setup's name. ``binding.refill(names)`` puts
    the setups in it, the value kept (one no longer saved stays listed)."""
    values: list[str] = []

    def fill(names: list[str], keep: str) -> None:
        values[:] = list(FIGHT_FIXED) + [n for n in names if n not in FIGHT_FIXED]
        if keep not in values:
            values.append(keep)
        w.blockSignals(True)
        w.clear()
        for value in values:
            w.addItem(FIGHT_FIXED.get(value, value))
        w.setCurrentIndex(values.index(keep))
        w.blockSignals(False)

    def set_(value: Any) -> None:
        key = str(value) or "off"
        if key not in values:
            fill(values[len(FIGHT_FIXED):], key)
        w.setCurrentIndex(values.index(key))

    binding = Binding(lambda: values[max(w.currentIndex(), 0)] if values else "off", set_,
                      w.currentIndexChanged.connect, [w])
    binding.refill = lambda names: fill(names, binding.get())
    fill([], "off")
    return binding


def _fade(w: QWidget, on: bool) -> None:
    if on and not isinstance(w.graphicsEffect(), QGraphicsOpacityEffect):
        effect = QGraphicsOpacityEffect(w)
        effect.setOpacity(0.35)
        w.setGraphicsEffect(effect)
    elif not on and w.graphicsEffect() is not None:
        w.setGraphicsEffect(None)


def _fade_in(w: QWidget, ms: int = motion.SWAP, start: float = 0.0) -> None:
    """Fade ``w`` in over ``ms`` (a new bot state): small things only, an
    opacity effect redraws all of ``w`` each frame. It's dropped after."""
    if not w.isVisible() or w.graphicsEffect() is not None or not motion.enabled():
        return
    effect = QGraphicsOpacityEffect(w)
    effect.setOpacity(start)
    w.setGraphicsEffect(effect)
    motion.run(lambda x: effect.setOpacity(start + (1 - start) * x), ms,
               lambda: w.graphicsEffect() is effect and w.setGraphicsEffect(None), effect)


class _OffFader(QObject):
    """Fluent's slider looks the same switched off: fade a control (and
    what's shown beside it) while it's off."""

    def __init__(self, *widgets: QWidget):
        super().__init__(widgets[0])
        for w in widgets:
            w.installEventFilter(self)

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.EnabledChange:
            _fade(obj, not obj.isEnabled())
        return False


class _SegmentFader(QObject):
    """Fluent's segments look the same switched off: fade the whole control
    when it's off (or what it's on is), or just the choices that are."""

    def __init__(self, w: SegmentedWidget):
        super().__init__(w)
        self.w = w
        for item in (w, *w.items.values()):
            item.installEventFilter(self)

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.EnabledChange:
            self.refresh()
        return False

    def refresh(self) -> None:
        on = self.w.isEnabled()
        _fade(self.w, not on)
        for item in self.w.items.values():
            _fade(item, on and not item.isEnabled())


def bind_segments(w: SegmentedWidget, keys: list[str] | dict[str, str]) -> Binding:
    """Segments ↔ a value; ``keys`` maps values to labels (or is a list of both)."""
    labels = keys if isinstance(keys, dict) else {k: k for k in keys}
    state = {"value": next(iter(labels))}
    callbacks: list[Callable] = []

    def chosen(key: str) -> None:
        state["value"] = key
        for cb in callbacks:
            cb()

    for key, label in labels.items():
        w.addItem(key, label, onClick=lambda _=False, k=key: chosen(k))
    w.fader = _SegmentFader(w)

    def set_(value: Any) -> None:
        key = str(value)
        state["value"] = key
        if key in labels:
            w.setCurrentItem(key)

    binding = Binding(lambda: state["value"], set_, callbacks.append, [w])
    binding.choices = dict(labels)  # (what a sentence may set it to: farmbot/aicommand.py)
    return binding


def _busy_notes(village, which: str, choices: tuple[str, ...]) -> dict[str, tuple[str, str]]:
    """What's being upgraded of ``choices``, by the village data: name ->
    (a note for its row in the order, a longer one for its tooltip)."""
    now = time.time()
    out = {}
    doing = "researching" if which == "research" else "upgrading"
    for name, (n, total, end) in upgradable.busy(village, which, choices, now).items():
        part = f"{n}/{total}, " if total > 1 else ""
        if end is None:
            short, long = f"{part}done by now", f"Done by now: {doing} when the village data was read"
        else:
            at = datetime.fromtimestamp(end)
            short = f"{part}{upgradable.time_left(end - now)} left"
            what = f"{n} of {total} {doing}" if total > 1 else doing.capitalize()
            long = f"{what}: the first done {at:%a %H:%M} (by the village data, read once a day)"
        out[name] = (short, long)
    return out


def _summarised(binding: Binding, header, empty: str = "None picked",
                summary: Callable[[list[str]], str] | None = None) -> Binding:
    """``binding`` with what's picked shown on a closed list's header
    (``empty`` says what happens when nothing is; ``summary``, if given,
    says it all)."""
    def show(*_):
        names = binding.get()
        header.setContent(summary(names) if summary else ", ".join(names) if names else empty)

    def set_(value) -> None:
        binding.set(value)
        show()

    binding.connect(show)
    show()
    return Binding(binding.get, set_, binding.connect, binding.widgets, binding._enable)


def bind_presets(edits: dict[str, LineEdit]) -> Binding:
    """One line per Clan Castle level ↔ ``{level: "2 Valkyrie, 1 Wizard"}``."""
    def set_(value) -> None:
        for level, edit in edits.items():
            edit.setText(str(value.get(level, "")))

    return Binding(lambda: {level: edit.text() for level, edit in edits.items()}, set_,
                   lambda cb: [edit.textChanged.connect(cb) for edit in edits.values()], list(edits.values()))


def bind_toggles(buttons: dict[Any, TogglePushButton]) -> Binding:
    """A set of toggle buttons ↔ a list of the keys that are on."""
    return Binding(
        lambda: [k for k, b in buttons.items() if b.isChecked()],
        lambda values: [b.setChecked(k in values) for k, b in buttons.items()],
        lambda cb: [b.toggled.connect(cb) for b in buttons.values()],
        list(buttons.values()),
    )
