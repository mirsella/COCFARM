"""How COCFARM looks: its colours, its spacing, and the panels its settings
sit in. Everything the window, its page previews and its loading screen draw
takes them from here, so a change here shows everywhere. Only Qt is imported,
the loading screen being up before the rest of COCFARM loads."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath


class Tone:
    """A colour with a twin for the light theme; formats as whichever theme
    is showing. Every pair used for text keeps it at WCAG AA contrast (4.5:1)
    on its theme's panels and pages."""

    def __init__(self, dark: str, light: str):
        self.dark, self.light = dark, light

    def __str__(self) -> str:
        from qfluentwidgets import isDarkTheme

        return self.dark if isDarkTheme() else self.light

    def __format__(self, spec: str) -> str:
        return format(str(self), spec)

    def of(self, dark: bool) -> QColor:
        return QColor(self.dark if dark else self.light)


# What's behind: the window (title bar, side bar), a page on it, a panel on that.
WINDOW = Tone("#1e1f21", "#eceef1")
PAGE = Tone("#26272a", "#f7f8fa")
PANEL = Tone("#303236", "#ffffff")
EDGE = Tone("#383a3f", "#e2e5ea")  # around a panel, and the page
DIVIDER = Tone("#3f4146", "#e9ebef")  # between two settings of a panel

WELL = Tone("#292b2e", "#f6f8fa")  # inside an open section: a step down from its panel
# An open section's own colour, by its place on the page: whatever is next to
# it has another, told apart by the colour-blind too. No red: that's a problem.
SECTIONS = (Tone("#3f8fe8", "#0a62b8"), Tone("#cf7a35", "#b45a14"), Tone("#9a72ea", "#7a45d0"),
            Tone("#1fa58f", "#0b8a76"))

# Buttons and the like: white text on the light theme's accent reads 6:1; the dark theme's carry dark text.
ACCENT = Tone("#62a8f5", "#0a62b8")
ON_ACCENT = Tone("#0b1a2e", "#ffffff")  # text on an ACCENT background
GOOD = Tone("#6ccb5f", "#0f7b0f")
PET = Tone("#5fd3c0", "#0b7a68")  # the Pet House's column on the Builders card
BAD = Tone("#ff99a4", "#c42b1c")
WARN = Tone("#f2cc5c", "#8a5a00")
INK = Tone("#ffffff", "#000000")  # titles
MUTED = Tone("#a9b0bb", "#59606b")
TEXT = Tone("#d6dae0", "#1b1b1b")
SUBTLE = Tone("rgba(255,255,255,0.08)", "rgba(0,0,0,0.05)")  # a faint chip background
LINE = Tone("rgba(255,255,255,0.08)", "rgba(0,0,0,0.08)")  # dividers inside a card

# px
RADIUS = 8  # a panel's corners
INNER_RADIUS = 6  # a box's inside a panel
PAGE_RADIUS = 10  # the page's
SIDE = 36  # a page's sides
GROUP_GAP = 26  # between two groups: well over what's between a heading and its own panel
HEADING_GAP = 12  # (the library's) from a heading to its panel
PART_GAP = 16  # between the parts of a page that isn't settings (the Dashboard's, History's)
HEADING_PX = 16  # a group's heading, or a card's own
HELP_PX = 12  # what a setting does, under its name
AFTER_ICON = 48  # where a setting's text starts: dividers do too
DIVIDER_END = 16
SECTION_IN = 6  # an open section's box, in from its panel's sides
SECTION_BAR = 3  # the line down its side


def panel(painter: QPainter, rect: QRect | QRectF, dark: bool, radius: float = RADIUS) -> None:
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(EDGE.of(dark))
    painter.setBrush(PANEL.of(dark))
    painter.drawRoundedRect(QRectF(rect).adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)


def divider(painter: QPainter, left: float, right: float, y: float, dark: bool, mirrored: bool = False) -> None:
    """A line across a panel from ``left`` to ``right``, ``y`` its top: from
    where the settings' text starts (``mirrored``: on the right, as in Arabic)."""
    start, end = (DIVIDER_END, AFTER_ICON) if mirrored else (AFTER_ICON, DIVIDER_END)
    painter.setPen(DIVIDER.of(dark))
    painter.drawLine(QPointF(left + start, y + 0.5), QPointF(right - end, y + 0.5))


def rows(painter: QPainter, cards: list, dark: bool) -> None:
    """The lines between ``cards`` (widgets, in any order), each under the one above it."""
    shown = sorted((c.geometry() for c in cards), key=QRect.top)
    for above in shown[:-1]:
        divider(painter, above.left(), above.right(), above.bottom(), dark, cards[0].isRightToLeft())


def _mix(over: QColor, under: QColor, share: float) -> QColor:
    return QColor(*(round(a * share + b * (1 - share)) for a, b in
                    zip(over.getRgb()[:3], under.getRgb()[:3], strict=True)))


def section_title(colour: int, inner: bool, dark: bool) -> QColor:
    """What's behind an open section's title: its colour, faintly (help text on it still reads 4.5:1)."""
    return _mix(SECTIONS[colour % len(SECTIONS)].of(dark), PANEL.of(dark),
                (0.08 if inner else 0.18) if dark else (0.04 if inner else 0.11))


def section(painter: QPainter, width: float, top: float, bottom: float, header: bool, dark: bool, colour: int,
            inner: bool, mirrored: bool = False) -> None:
    """An open section: one box round its title and what's in it, in its own
    colour, drawn in two parts (``header``, or what's below it; the other
    one's side lies outside what is painted). A section ``inner`` to another
    is a raised box outlined all round, where an outer one is sunk, its title
    tinted, with a line down its side."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    own, on = SECTIONS[colour % len(SECTIONS)].of(dark), PANEL.of(dark)
    side = 0 if inner else SECTION_IN
    box = QPainterPath()
    box.addRoundedRect(QRectF(side + 0.5, top + 0.5, width - 2 * side - 1, bottom - top - 1), RADIUS, RADIUS)
    painter.setPen(own if inner else _mix(own, on, 0.45))
    if header:
        painter.setBrush(section_title(colour, inner, dark))
    else:
        painter.setBrush(on if inner else WELL.of(dark))
    painter.drawPath(box)
    if not header and not inner:
        painter.setClipPath(box, Qt.ClipOperation.IntersectClip)
        painter.fillRect(QRectF(width - side - SECTION_BAR if mirrored else side, top, SECTION_BAR, bottom - top), own)
    painter.restore()


def settings_in(holder) -> list:
    """The settings (cards, folds, lists) showing directly in ``holder``."""
    from qfluentwidgets import ExpandSettingCard, SettingCard, SimpleCardWidget

    return [w for w in holder.children()
            if isinstance(w, (SettingCard, ExpandSettingCard, SimpleCardWidget)) and not w.isHidden()]


def _in_panel(card) -> bool:
    """Whether what ``card`` is in has drawn the panel behind it (a group, or a fold)."""
    return getattr(card.parentWidget(), "is_panel", False)


def _inside_a_card(card) -> bool:
    from qfluentwidgets import SimpleCardWidget

    above = card.parentWidget()
    while above is not None and not above.isWindow():
        if getattr(above, "is_panel", False) or isinstance(above, SimpleCardWidget):
            return True
        above = above.parentWidget()
    return False


def _paint_setting(self, _event) -> None:
    from qfluentwidgets import isDarkTheme

    if not _in_panel(self):
        panel(QPainter(self), self.rect(), isDarkTheme())


def _paint_fold_header(self, _event) -> None:
    from qfluentwidgets import isDarkTheme

    fold = self.parentWidget()
    if _in_panel(fold):
        if hasattr(fold, "paint_open"):
            fold.paint_open(QPainter(self), self.rect(), header=True)
        return
    painter = QPainter(self)
    below = 2 * RADIUS if getattr(fold, "isExpand", False) else 0  # (open: no lower corners)
    painter.setClipRect(self.rect())
    panel(painter, self.rect().adjusted(0, 0, 0, below), isDarkTheme())


def _paint_box(self, _event) -> None:
    from qfluentwidgets import isDarkTheme

    if _in_panel(self):
        return
    painter, dark = QPainter(self), isDarkTheme()
    if not _inside_a_card(self):
        panel(painter, self.rect(), dark)
        return
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)  # a box in a panel: an outline is enough
    painter.setPen(DIVIDER.of(dark))
    painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), INNER_RADIUS, INNER_RADIUS)


def sheet(text: str, dark: bool) -> str:
    """One of the library's style sheets, with help text big enough to read
    and what's switched on tinted: a dozen solid accent blocks shouted
    louder than Start."""
    text = text.replace("font: 11px", f"font: {HELP_PX}px")
    if "ToggleButton:checked" in text:
        accent = ACCENT.of(dark)
        red, green, blue = accent.red(), accent.green(), accent.blue()
        for state, strength in (("", 0.20), (":hover", 0.28), (":pressed", 0.14)):
            fill = f"rgba({red}, {green}, {blue}, {strength if dark else strength * 0.6:.2f})"
            text += (f"\nToggleButton:checked{state}, ToggleToolButton:checked{state} {{ "
                     f"color: {'white' if dark else 'black'}; background-color: {fill}; "
                     f"border: 1px solid {accent.name()}; }}\n")
    return text


def dress() -> None:
    """Put this look in the library's place (once): its settings, folds and
    cards draw nothing of their own on a panel, and its accent is ACCENT as
    given (it would lighten it)."""
    from qfluentwidgets import isDarkTheme
    from qfluentwidgets.common import style_sheet
    from qfluentwidgets.components.settings import expand_setting_card, setting_card
    from qfluentwidgets.components.widgets import button, card_widget

    setting_card.SettingCard.paintEvent = _paint_setting
    expand_setting_card.HeaderSettingCard.paintEvent = _paint_fold_header
    expand_setting_card.ExpandBorderWidget.paintEvent = lambda self, _event: None
    card_widget.SimpleCardWidget.paintEvent = _paint_box
    button.ToggleButton._drawIcon = button.PushButton._drawIcon  # (its icon was drawn for a solid accent behind it)
    button.ToggleToolButton._drawIcon = button.ToolButton._drawIcon

    def colour(self) -> QColor:
        base = ACCENT.of(isDarkTheme())
        return {"ThemeColorLight1": base.lighter(108), "ThemeColorDark1": base.darker(112),
                "ThemeColorDark2": base.darker(125)}.get(self.value, base)

    style_sheet.ThemeColor.color = colour
