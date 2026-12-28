"""What the Fluent widgets library does over and over, done once: its icons
drawn from their SVG file on every paint, and its style sheets read and
filled in again for every widget. They're read with COCFARM's own look put
in (farmbot/look.py). The library itself isn't changed: its
quicker ones are put in its functions' place, as COCFARM starts (:func:`speed_up`)."""

from __future__ import annotations

import math
import sys
from collections import OrderedDict
from functools import lru_cache

from PySide6.QtCore import QPointF, QPropertyAnimation, QRectF, Qt
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from qfluentwidgets.common import icon as _icon
from qfluentwidgets.common import style_sheet as _sheets
from qfluentwidgets.common.config import qconfig

from farmbot import look, motion

MOST_ICONS = 600  # drawn icons kept (some 25 px square each: a few MB)
BIGGEST = 128  # px: anything larger isn't an icon, and is drawn each time

_drawn: OrderedDict[tuple, QPixmap] = OrderedDict()


def draw_svg(icon, painter: QPainter, rect) -> None:
    """``icon`` (an SVG's path or its text) in ``rect``, from the picture kept
    of it at this size, place between two pixels and screen scale. Its colour
    is part of its text or file, so a theme's icons are kept apart."""
    rect = QRectF(rect)
    seen = painter.deviceTransform()
    scale = seen.m11()
    plain = not seen.m12() and not seen.m21() and 0 < scale == seen.m22()
    if not plain or rect.isEmpty() or max(rect.width(), rect.height()) * scale > BIGGEST:
        QSvgRenderer(icon).render(painter, rect)  # (turned, as a fold's arrow is on its way)
        return
    at = seen.map(rect.topLeft())
    off_x, off_y = round(at.x() - math.floor(at.x()), 3), round(at.y() - math.floor(at.y()), 3)
    source = icon if isinstance(icon, (str, bytes)) else bytes(icon)
    key = (source, rect.width(), rect.height(), scale, off_x, off_y)
    pixmap = _drawn.get(key)
    if pixmap is None:
        pixmap = QPixmap(math.ceil(rect.width() * scale + off_x), math.ceil(rect.height() * scale + off_y))
        pixmap.fill(Qt.GlobalColor.transparent)
        inner = QPainter(pixmap)
        inner.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        QSvgRenderer(icon).render(inner, QRectF(off_x, off_y, rect.width() * scale, rect.height() * scale))
        inner.end()
        pixmap.setDevicePixelRatio(scale)
        _drawn[key] = pixmap
        if len(_drawn) > MOST_ICONS:
            _drawn.popitem(last=False)
    else:
        _drawn.move_to_end(key)
    painter.drawPixmap(rect.topLeft() - QPointF(off_x / scale, off_y / scale), pixmap)


def speed_up() -> None:
    """Put the quicker ones in the library's place (once)."""
    if _icon.drawSvgIcon is draw_svg:
        return
    _icon.drawSvgIcon = draw_svg
    read, fill = _sheets.getStyleSheetFromFile, _sheets.renderQss
    # (its sheets are built into it, so they never change; a file's own path is a str too)
    _sheets.getStyleSheetFromFile = lru_cache(maxsize=256)(
        lambda file: look.sheet(read(file), dark="/light/" not in str(file).replace("\\", "/")))

    @lru_cache(maxsize=512)
    def filled(qss: str, _look: tuple) -> str:
        return fill(qss)

    def render(qss: str) -> str:
        now = (qconfig.theme, qconfig.get(qconfig.themeColor).rgba(), tuple(qconfig.get(qconfig.fontFamilies)))
        return filled(qss, now)

    _sheets.renderQss = render
    look.dress()
    _follow_windows()


class _Animation(QPropertyAnimation):
    """The library's own animations (a switch's knob, the side bar's mark,
    menus): over at once with animations off."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._ms = self.duration()

    def setDuration(self, ms: int) -> None:  # noqa: N802 (Qt's name)
        self._ms = ms
        super().setDuration(ms)

    def start(self, *args) -> None:
        # (1 ms, not none: some of the library waits for an animation's end only after starting it)
        super().setDuration(self._ms if motion.enabled() else min(self._ms, 1))
        super().start(*args)


def _follow_windows() -> None:
    for name, module in list(sys.modules.items()):
        if name.startswith("qfluentwidgets.") and getattr(module, "QPropertyAnimation", None) is QPropertyAnimation:
            module.QPropertyAnimation = _Animation


def left_to_restyle() -> list:
    """After a quick change of theme: the widgets not in view, still to be
    given the new one (each is when it's first drawn, if not before)."""
    out = []
    for widget in list(_sheets.styleSheetManager.widgets):
        try:
            if widget.property("dirty-qss"):
                out.append(widget)
        except RuntimeError:  # deleted
            pass
    return out


def restyle(widget) -> None:
    """Give ``widget`` the theme it missed (:func:`left_to_restyle`)."""
    try:
        if widget.property("dirty-qss"):
            widget.setProperty("dirty-qss", False)
            _sheets.setStyleSheet(widget, _sheets.styleSheetManager.source(widget), qconfig.theme, register=False)
    except RuntimeError:
        pass


def without_sheet(widget) -> None:
    """Take the library's style sheet off ``widget``, for one that has many
    others inside: each of them is gone through when it's set."""
    _sheets.styleSheetManager.deregister(widget)
    widget.setStyleSheet("")
