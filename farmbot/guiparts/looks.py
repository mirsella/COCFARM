"""The window's colours, labels and small pictures: what its cards, pickers and pages are coloured with."""

from __future__ import annotations

from typing import Any

import numpy as np
from PySide6.QtCore import QFileInfo, QRect, QSize, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QFileIconProvider, QLabel, QWidget
from qfluentwidgets import BodyLabel, FluentIcon as FIF, StrongBodyLabel
from shiboken6 import isValid

from farmbot import instances, look
from farmbot.look import BAD, GOOD, MUTED, Tone, WARN

ICON_TOOLS = getattr(FIF, "DEVELOPER_TOOLS", FIF.SETTING)
ICON_SCREEN = getattr(FIF, "FIT_PAGE", FIF.ZOOM)


PICTURE_MARKS = {"✓": GOOD, "✗": BAD, "!": WARN, "○": MUTED}  # there, needed, worth adding, or fine without
RESOURCE_COLOURS = {"gold": Tone("#f5c542", "#8a6100"), "elixir": Tone("#d58cff", "#8b3fbf"),
                    "dark": Tone("#b4b4e6", "#4a4a8c")}
RESOURCES = (("gold", "Gold"), ("elixir", "Elixir"), ("dark", "Dark elixir"))
STATES = {  # chip text colour, chip background: the same in both themes, but for the quiet ones
    "ready": (MUTED, "transparent"),  # (nothing going on: quiet, on the window's own colour)
    "running": ("#ffffff", "#1f6feb"),
    "attacking": ("#ffffff", "#c2410c"),
    "paused": ("#1b1b1b", "#e3b341"),
    "waiting": ("#10233b", "#8cc8ff"),
    "stopped": (MUTED, "transparent"),
    "problem": ("#ffffff", "#c42b1c"),
}

# Every coloured widget, to recolour on a theme change: by its id (it's kept here, so no other gets the same).
_TINTED: dict[int, tuple[QWidget, Any, Any]] = {}
TINTED_SWEEP = 1000  # the deleted widgets' entries are looked for each time this many more are in


def tint(widget: QWidget, tone: Any, extra: str = "") -> QWidget:
    """Colour ``widget``'s text (``None``: the theme's own) plus any extra
    style, and do it again whenever the theme changes."""
    if id(widget) not in _TINTED and len(_TINTED) % TINTED_SWEEP == TINTED_SWEEP - 1:
        _let_go()
    _TINTED[id(widget)] = (widget, tone, extra)
    _restyle(widget, tone, extra)
    return widget


def _let_go() -> None:
    """Drops the deleted widgets: the Builders card makes its rows again each
    minute, and they were kept till the next theme change (100 MB a day)."""
    for key in [key for key, (widget, _, _) in _TINTED.items() if not isValid(widget)]:
        del _TINTED[key]


def _restyle(widget: QWidget, tone: Any, extra: Any) -> None:
    style = (f"color: {tone}; " if tone is not None else "") + (extra() if callable(extra) else extra)
    if widget.styleSheet() != style:  # (the same again costs as much as a new one: cards say theirs at every change)
        widget.setStyleSheet(style)


def retint() -> None:
    for key, (widget, tone, extra) in list(_TINTED.items()):
        try:
            _restyle(widget, tone, extra)
        except RuntimeError:  # deleted with its window
            del _TINTED[key]


def tabular(label: QLabel) -> QLabel:
    """Digits all one width (Segoe UI's own differ: a 1 is narrower), so
    a number counting up doesn't shuffle sideways."""
    font = label.font()
    font.setFeature(QFont.Tag("tnum"), 1)
    label.setFont(font)
    return label


def _wrapping(label: QLabel) -> QLabel:
    label.setWordWrap(True)
    return label


def _heading(text: str) -> StrongBodyLabel:
    """The heading of a part of a page, as big as a group's."""
    label = StrongBodyLabel(text)
    font = label.font()
    font.setPixelSize(look.HEADING_PX)
    label.setFont(font)
    return label


def _subtitle(text: str) -> BodyLabel:
    sub = BodyLabel(text)
    sub.setWordWrap(True)  # never wider than the window, however small
    sub.setTextColor(QColor(MUTED.light), QColor(MUTED.dark))
    return sub


def to_pixmap(image: np.ndarray) -> QPixmap:
    """A BGR OpenCV image as a QPixmap."""
    rgb = np.ascontiguousarray(image[:, :, ::-1])
    h, w = rgb.shape[:2]
    return QPixmap.fromImage(QImage(rgb.data, w, h, 3 * w, QImage.Format_RGB888).copy())


def _muted(label: QLabel) -> QLabel:
    tint(label, MUTED)
    return label
AVATARS = ("#2f6fdf", "#0f8a5f", "#b5530f", "#8b3fbf", "#c42b6a", "#00838f", "#5b5fc7")  # white text reads on each


GOOD_FILL, BAD_FILL = "rgba(16,124,16,0.10)", "rgba(196,43,28,0.10)"  # behind a green or a red pill


def here_colours(here: bool) -> tuple[Tone, str]:
    """A pill's colours on the Farms page: green for the farm (or the account
    of the farm) this window shows, red for the others."""
    return (GOOD, GOOD_FILL) if here else (BAD, BAD_FILL)


OPEN_FILL = "rgba(76,154,255,0.18)"  # behind an "Emulator open" pill
OPEN_TEXT = Tone("#8cc0ff", "#0067c0")  # on it (the dark theme's accent reads under 4.5:1 there)


def open_pill(tip: str) -> QLabel:
    """"Emulator open": this farm's (or account's) emulator instance is open on this PC."""
    label = pill("Emulator open", OPEN_TEXT, OPEN_FILL)
    label.setObjectName("emulator_open")
    label.setToolTip(tip)
    return label


def pill(text: str, tone: Tone, background: Tone | str) -> QLabel:
    """A small rounded label: what an account is (in use, the default).
    The fill is worked out again on a theme change (it may be a Tone)."""
    label = QLabel(text)
    tint(label, tone, lambda: f"background: {background}; border-radius: 9px; padding: 1px 8px; font-size: 12px; "
                              "font-weight: 600;")
    return label


# The resources' colours, for the tags saying what an upgrade may spend.
RESOURCE_TAGS = {"gold": ("Gold", Tone("#f5c542", "#8a6100"), "rgba(245,197,66,0.18)"),
                 "elixir": ("Elixir", Tone("#d68cff", "#8b3fbf"), "rgba(184,90,230,0.18)"),
                 "dark": ("Dark elixir", Tone("#b9b2d6", "#3d3654"), "rgba(90,80,130,0.22)"),
                 "ore": ("Ore", Tone("#7fd3ff", "#1f6a94"), "rgba(80,170,230,0.18)")}


def avatar(name: str, size: int = 40) -> QLabel:
    """A coloured circle with the name's first letter; the same name always
    gets the same colour."""
    label = QLabel(name[:1].upper() or "?")
    label.setFixedSize(size, size)
    label.setAlignment(Qt.AlignCenter)
    colour = AVATARS[sum(map(ord, name)) % len(AVATARS)]
    label.setStyleSheet(f"background: {colour}; color: white; border-radius: {size // 2}px; "
                        f"font-size: {size * 2 // 5}px; font-weight: 600;")
    return label


EMULATOR_LOOK = {"ldplayer": ("LD", "#d9822b"), "mumu": ("MU", "#1f9d55"), "bluestacks": ("BS", "#2f6fdf")}
_EMULATOR_PICTURES: dict[tuple[str, str, int, float], QPixmap] = {}


def emulator_picture(mode: str, install: str = "", size: int = 40) -> QLabel:
    """An emulator instance's picture: the emulator's own icon (from its
    program on this PC; else its initials on its colour), with its version
    number on it (LDPlayer 9, LDPlayer 14, BlueStacks 5...)."""
    ratio = QApplication.instance().devicePixelRatio() if QApplication.instance() else 1.0
    key = (mode, install, size, ratio)
    pixmap = _EMULATOR_PICTURES.get(key)
    if pixmap is None:
        program, version = instances.emulator_badge(mode, install)
        pixmap = QPixmap(round(size * ratio), round(size * ratio))
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        inner = size - 4
        icon = QFileIconProvider().icon(QFileInfo(str(program))) if program is not None else QIcon()
        if not icon.isNull():
            painter.drawPixmap(QRect(0, 0, inner, inner), icon.pixmap(QSize(inner, inner) * 2))
        else:
            letters, colour = EMULATOR_LOOK.get(mode, ("?", AVATARS[0]))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(colour))
            painter.drawRoundedRect(QRect(0, 0, inner, inner), 8, 8)
            font = painter.font()
            font.setPixelSize(inner * 2 // 5)
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(QColor("white"))
            painter.drawText(QRect(0, 0, inner, inner), Qt.AlignCenter, letters)
        if version:
            font = painter.font()
            font.setPixelSize(max(9, size // 4))
            font.setBold(True)
            painter.setFont(font)
            width = painter.fontMetrics().horizontalAdvance(version) + 8
            height = max(14, size * 2 // 5)
            tag = QRect(size - width, size - height, width, height)
            painter.setPen(QPen(QColor("white"), 1.5))
            painter.setBrush(QColor("#202020"))
            painter.drawRoundedRect(tag.adjusted(1, 1, -1, -1), height / 2 - 1, height / 2 - 1)
            painter.setPen(QColor("white"))
            painter.drawText(tag, Qt.AlignCenter, version)
        painter.end()
        _EMULATOR_PICTURES[key] = pixmap
    label = QLabel()
    label.setFixedSize(size, size)
    label.setPixmap(pixmap)
    name = install or instances.EMULATOR_NAMES.get(mode, mode)
    version = instances.emulator_badge(mode, install)[1]
    label.setToolTip(name if mode == "ldplayer" or not version else f"{name} {version}")
    return label


def _short(value: int) -> str:
    sign, size = ("-" if value < 0 else ""), abs(value)
    if size >= 1_000_000_000:
        return f"{sign}{size / 1_000_000_000:.2f}B"
    if size >= 1_000_000:
        return f"{sign}{size / 1_000_000:.1f}M"
    if size >= 1_000:
        return f"{sign}{size / 1_000:.0f}k"
    return f"{sign}{size}"
