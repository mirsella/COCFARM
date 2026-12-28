"""COCFARM (farmbot) control window, built with PySide6 (Qt 6) and Fluent Widgets.

* Pages are grouped by what the player wants to do (Dashboard, each village,
  Wars & raids, How it plays, History, Settings, Farms), most in tabs; a new install gets the onboarding (farmbot/tour.py).
* The Dashboard and the title bar always show what the bot is doing in plain words
  (farmbot/friendly.py), and problems come with a button for the fix.
* Every setting is a Fluent setting card with its explanation underneath,
  and that line turns into the error message if the value is invalid.
* Settings save automatically as soon as they are valid, and a running
  bot picks them up at its next step. Light and dark themes.

Keys: F5 start/resume · Esc pause, then Esc again to stop now · Ctrl+1…8 switch page ·
Tab between controls, Enter presses the focused button.
"""

from __future__ import annotations

import contextlib
import copy
import dataclasses
import html
import io
import json
import logging
import queue
import re
import sys
import threading
import time
from datetime import datetime
from functools import partial
from html import escape
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

import numpy as np
from PySide6.QtCore import (QAbstractAnimation, QEvent, QFileInfo, QObject, QPoint, QRect, QRectF,
                            QSignalBlocker, QSize, QStringListModel, Qt, QTimer, QVariantAnimation)
from PySide6.QtGui import QAction, QColor, QCursor, QFont, QFontMetrics, QIcon, QImage, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (QAbstractButton, QAbstractScrollArea, QApplication, QCompleter, QFileDialog, QFileIconProvider, QGraphicsOpacityEffect, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
                               QFrame, QListWidgetItem, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

# Loading QFluentWidgets prints an ad for its Pro version, which the windowed
# exe would write to farmbot.log: load it with printing switched off.
with contextlib.redirect_stdout(io.StringIO()):
    import qfluentwidgets  # noqa: F401
from shiboken6 import isValid
from qfluentwidgets import (BodyLabel, CaptionLabel, CheckBox, ComboBox, EditableComboBox, ExpandSettingCard,
                            Action, FluentIcon as FIF, FluentWindow, InfoBadge, InfoBadgePosition, InfoBar, InfoBarIcon, InfoBarPosition, LineEdit, ListWidget, MessageBox, MessageBoxBase,
                            NavigationAvatarWidget, NavigationDisplayMode, NavigationItemPosition, NavigationWidget, PlainTextEdit, DropDownPushButton, PrimaryPushButton, ProgressBar, PushButton,
                            FlowLayout, IconWidget, MenuAnimationType, RoundMenu, SegmentedWidget,
                            SettingCard, SettingCardGroup, SimpleCardWidget, Slider, SmoothScrollArea,
                            StrongBodyLabel, SubtitleLabel, SwitchButton, TableWidget, Theme, TitleLabel, TogglePushButton, ToolButton,
                            TransparentPushButton, TransparentToolButton,
                            isDarkTheme, qconfig, setCustomStyleSheet, setTheme, setThemeColor)
from qfluentwidgets.components.widgets.line_edit import CompleterMenu

from farmbot import (__version__, accounts, catalog, diag, fluent, gamedata, history_view, icons, instances, look, motion, onboarding, open_now, skeleton, snapshots, splash, standard,
                     townhall, upgradable, wakeup)
from farmbot.config import EMULATORS, Config, DeviceConfig, ProfilesConfig, ensure_config, load_config, save_config, unreachable_minimums, unreachable_note
from farmbot.form import BY_PATH, apply_form, form_values, parse_amount, plan_facts, plan_summary, plan_warning, validate
from farmbot import gui_lang, i18n
from farmbot.i18n import tr
from farmbot.friendly import Problem, Status, describe_status, explain, in_sentence
from farmbot.geometry import Rect
from farmbot.glyphs import Glyph
from farmbot.human import HABITS
from farmbot.look import ACCENT, BAD, GOOD, INK, LINE, MUTED, ON_ACCENT, PET, SUBTLE, TEXT, WARN, Tone
from farmbot.slide import Cut, Slide, cut_for_section, cuts_for_settings
from farmbot.timings import Timings, cost, duration
from farmbot.vision import TemplateLibrary

log = logging.getLogger(__name__)
fluent.speed_up()

# The window's parts (farmbot/guiparts), after the two lines above have readied the library for them. Every
# name that moved there, and those imported above only for them, still works as farmbot.gui.<name>.
from farmbot.guiparts.bindings import (_busy_notes, _fade, _fade_in, _OffFader, _SegmentFader, _shown_value,
                                       _summarised, bind_choice, bind_combo, bind_line, bind_presets, bind_segments,
                                       bind_setup_choice, bind_switch, bind_toggles, Binding, FIGHT_FIXED, with_commas)
from farmbot.guiparts.army_list import army_about, army_label, ArmyListMixin
from farmbot.guiparts.browser import BrowserMixin
from farmbot.guiparts.builder_base import BuilderBaseMixin
from farmbot.guiparts.canvas import CropCanvas, RedactEditor
from farmbot.guiparts.cards import (_add_expanding, _fold_of, _folded_in, _hide_locked_folds, _mirror_margins,
                                    _mirror_text_margins, _outer_fold, _page_of, _point_at, _refit, _refit_soon,
                                    _relayout_group, _show_card, Card, CARD_HEIGHT, card_title, FitCard, FoldCard,
                                    HELP_WIDTH, LEAST_TEXT, ListCard, Making, MoreCard, Roll, Wrapping)
from farmbot.guiparts.checks import ChecksMixin, NO_VILLAGE
from farmbot.guiparts.controls import ControlsMixin
from farmbot.guiparts.dashboard import DashboardMixin
from farmbot.guiparts.dialogs import (_review_text, ArmyDialog, BelowTitleBar, Confirm, DevicesDialog, HistoryDialog,
                                      NameDialog, review_rows, REVIEW_TEXT_MAX, ReviewDialog, SECTION_TITLES,
                                      ShareDialog, SuggestedDialog, VillageDialog, WhatsNewDialog)
from farmbot.guiparts.form_state import FormStateMixin, MOVED_PAGES, place_now
from farmbot.guiparts.history import _battle_tip, HistoryMixin
from farmbot.guiparts.home_village import (EQUIPMENT_HELP, FIRST_HELP, HomeVillageMixin, NO_BUILDERS, ONLY_HELP,
                                           ORDER_HELP, RESEARCH_HELP, UPGRADE_HELP)
from farmbot.guiparts.how_it_plays import HowItPlaysMixin, timings_phases
from farmbot.guiparts.log_panel import (_LogLinks, _OneLineFormatter, _QueueLogHandler, _Watcher, linked_log_line,
                                        LOG_LINES, LOG_MIN, SETTING_HREF, WATCH_HOLD_MS, WATCH_MARGIN)
from farmbot.guiparts.looks import (_EMULATOR_PICTURES, _heading, _let_go, _muted, _restyle, _short, _subtitle, _TINTED,
                                    _wrapping, avatar, AVATARS, BAD_FILL, EMULATOR_LOOK, emulator_picture, GOOD_FILL,
                                    here_colours, ICON_SCREEN, ICON_TOOLS, OPEN_FILL, open_pill, OPEN_TEXT,
                                    PICTURE_MARKS, pill, RESOURCE_COLOURS, RESOURCE_TAGS, RESOURCES, retint, STATES,
                                    tabular, tint, TINTED_SWEEP, to_pixmap)
from farmbot.guiparts.making import MakingMixin
from farmbot.guiparts.pages import (_all, _in_pieces, _on_resize, _ResizeWatch, badged, Group, LockBanner, Page,
                                    PageFrame, PIECE_S, Pieces, SettingSlider, TabBadge, TabbedPage, WHEEL_LINE_PX,
                                    WheelScroll)
from farmbot.guiparts.pickers import (ARMY_ROWS, bind_picks, bind_unit_picker, CastleArmies, count_row, count_text,
                                      LEVEL_PX, LevelTile, NAME_PX, next_count, NumberButton, ORDER_ROW, ORDER_ROWS,
                                      Picks, PriorityList, TILE_HEIGHT, TILE_PAD, toggle_button, UnitTile, WAR_MOST)
from farmbot.guiparts.pictures import PicturesMixin
from farmbot.guiparts.settings_page import emulator_defaults, SettingsPageMixin, THEMES
from farmbot.guiparts.side_bar import FindSetting, FocusRing, FoundMenu, SideBarMotion
from farmbot.guiparts.status import StatusMixin
from farmbot.guiparts.updates import UpdatesMixin
from farmbot.guiparts.wars_raids import WarsRaidsMixin

APP_NAME = "TwinHalls"
ASSETS = Path(__file__).parent / "assets"
LOGO = ASSETS / "cocfarm.png"


NOTICE_LONG = 60  # characters of title and text past which a bar puts the text under the title
ACCOUNT_POLL = 0.5  # seconds between looks, from the bot's thread, at whether the window has picked the profile
HAND_OFF_POLL = 1.0  # seconds between looks at Stop while the emulator is closed for another farm's turn


def notice(icon: InfoBarIcon, title: str, content: str, duration: int, parent: QWidget,
           button: QWidget | None = None) -> InfoBar:
    """A bar in the window's bottom right corner. A longer one, or one with
    a button, puts its text under the title and the button under that, so
    it stays inside the window; it's shown once the button is in, being
    placed by its full width."""
    orient = Qt.Vertical if button is not None or len(title) + len(content) > NOTICE_LONG else Qt.Horizontal
    bar = InfoBar(icon, title, content, orient, duration=duration, position=InfoBarPosition.BOTTOM_RIGHT,
                  parent=parent)
    if button is not None:
        bar.addWidget(button)
    bar.show()
    return bar


def undo_notice(title: str, undo: Callable[[], None], parent: QWidget) -> InfoBar:
    """Says what was just deleted or cleared, with an Undo that puts it back."""
    button = PushButton(FIF.RETURN, "Undo")
    bar = notice(InfoBarIcon.INFORMATION, title, "", duration=10000, parent=parent, button=button)
    button.clicked.connect(lambda: (bar.close(), undo()))
    return bar


_BRUSHES: dict[int, int] = {}  # colour -> its Windows brush (kept: the window class holds it)


def fill_behind(window: QWidget) -> None:
    """Windows fills the strip a window grows by, while its edge is dragged,
    with the window class's brush (white) until Qt paints there. Make that
    the window's own background colour, so a resize never flashes white."""
    if sys.platform != "win32":
        return
    import ctypes

    colour = window._normalBackgroundColor() if hasattr(window, "_normalBackgroundColor") else window.palette().window().color()
    ref = colour.red() | colour.green() << 8 | colour.blue() << 16  # (a COLORREF: 0x00BBGGRR)
    try:
        user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
        if ref not in _BRUSHES:
            gdi32.CreateSolidBrush.restype = ctypes.c_void_p
            _BRUSHES[ref] = gdi32.CreateSolidBrush(ref)
        user32.SetClassLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        user32.SetClassLongPtrW(int(window.winId()), -10, _BRUSHES[ref])  # GCLP_HBRBACKGROUND
        # Windows 11 fills what isn't painted yet light, unless told the window is dark (as Discord does).
        dark = ctypes.c_int(int(isDarkTheme()))
        ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(int(window.winId())), 20,  # DWMWA_USE_IMMERSIVE_DARK_MODE
                                                   ctypes.byref(dark), ctypes.sizeof(dark))
    except (AttributeError, OSError) as exc:
        log.debug("Couldn't set the window's background brush: %s", exc)


_setting_theme = False  # inside _apply_theme's setTheme, which restyles everything once it's done


def _sync_accent() -> None:
    """Fluent's accent to the theme now showing. Every restyle takes seconds
    (every widget of every window), so there's one only when the accent
    changes and setTheme isn't about to do one anyway."""
    colour = QColor(str(ACCENT))
    if qconfig.get(qconfig.themeColor) == colour:
        return
    if _setting_theme:
        qconfig.set(qconfig.themeColor, colour, save=False)
    else:
        setThemeColor(colour, lazy=True)  # (what's out of view gets it when it's shown)
# Top-level pages, most used first; Ctrl+1... follow this order.
# The modes an account starts with (farmbot/playmodes.py), named here so the languages have them.
MODE_NAMES = ("Farm", "Dark elixir", "War", "Ranked", "Donate only", "Builder only", "Both villages")
MODE_HELP = "A saved way to play: farm, war, ranked or donate. Your changes are kept in it."
PAGES = ("Dashboard", "Home village", "Builder base", "Wars & raids", "How it plays", "History", "Settings", "Farms")


STAR_ON, STAR_OFF = "\u2605", "\u2606"  # the starred profile: new accounts start from its settings
STAR = Tone("#f5c542", "#8a6100")


class AccountsPanel(QWidget):
    """The Farms page's list, by farm: each farm (an emulator instance) with
    the accounts it plays under it: the one in its game now and, with
    "Switch accounts when full" on, the others of its Switch ID list. Then
    "Other accounts" (profiles no farm plays) and "Other emulator instances"
    (instances that aren't farms). An account's row stars its profile (new
    accounts start from its settings), copies its settings to another,
    renames or deletes it."""

    OTHER = "\0accounts"  # the "Other accounts" group's key (no farm's key starts with \0)
    SPARE = "\0spare"  # the "Other emulator instances" group's key

    def __init__(self, hub: FarmbotWindow, page: FarmsPage | None = None):
        super().__init__()
        self.main = hub  # farm 1's window (not self.window: QWidget.window() is taken)
        self.page = page
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.list = QWidget()
        self.rows = QVBoxLayout(self.list)  # a group each
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(12)
        layout.addWidget(self.list)
        self.footer = CaptionLabel()
        self.footer.setWordWrap(True)
        tint(self.footer, MUTED)
        layout.addWidget(self.footer)
        self.folded: set[str | int] = set()  # the groups folded away
        self.groups: dict[str | int, QWidget] = {}  # a farm's by its number
        self._shown: tuple | None = None

    def _farms(self) -> list[int]:
        return list(self.page.rows) if self.page is not None else instances.numbers()

    def _here(self) -> int:
        """The farm the window with this page shows (its pill is green, the others' red)."""
        return self.page.owner.farm if self.page is not None else self.main.farm

    @staticmethod
    def _profile_for(name: str, names: list[str]) -> str | None:
        """The profile for an account of a Switch ID list (named after its village), if there's one."""
        from farmbot.tasks.switch_account import simple

        wanted = simple(name)
        return next((n for n in names if simple(n) == wanted), None)

    def arrangement(self) -> tuple[list[str], dict[int, list[str]], list[str]]:
        """The profiles; each farm's accounts (its profile now first, then the
        others of its emulator's Switch ID list: a profile's name where one
        matches, else the village's name as the list shows it); and the
        profiles no farm has."""
        names = sorted(self.main.profiles.names(), key=str.lower)
        played: dict[int, list[str]] = {}
        for n in self._farms():
            info = self.main.farm_accounts(n)
            found = [info.active] if info.active else []
            for listed in info.switch_list:  # (the emulator's other accounts)
                name = self._profile_for(listed, names) or listed
                if name not in found:
                    found.append(name)
            played[n] = found
        others = [name for name in names if not any(name in found for found in played.values())]
        return names, played, others

    def refresh(self, force: bool = True) -> None:
        names, played, others = self.arrangement()
        running = {n for n in instances.numbers() if self.main.farm_running(n)}
        switching = instances.switching()
        listed = {n: len(self.main.farm_accounts(n).switch_list) for n in played}
        full = {n: self._full_on(n) for n in played}
        spares = [id(spare) for spare in self.page.spares] if self.page is not None else []
        rows = [id(row) for row in self.page.rows.values()] if self.page is not None else []
        shown = (tuple(names), tuple((k, tuple(v)) for k, v in played.items()), tuple(others),
                 switching, tuple(listed.items()), tuple((n, tuple(sorted(f))) for n, f in full.items()),
                 tuple(sorted(running)), self.main.config.profiles.default,
                 tuple(spares), tuple(rows), self._here(), tuple(sorted(self.main.open_farms)))
        if not force and shown == self._shown:
            return
        self._shown = shown
        # The farms' rows go in the new groups: off the old ones before those go.
        moving = [*self.page.rows.values(), *self.page.spares] if self.page is not None else []
        for widget in moving:
            widget.setParent(self.list)
        while self.rows.count():
            widget = self.rows.takeAt(0).widget()
            if widget is not None:
                widget.hide()  # gone now, not when Qt gets round to deleting it
                widget.deleteLater()
        self.groups = {}
        page_rows = self.page.rows if self.page is not None else {}
        users = {name: [n for n in played if self.main.farm_profile(n) == name] for name in names}
        for n, found in played.items():
            if n not in page_rows:
                continue
            now = self.main.farm_profile(n)
            lines: list[QWidget] = [self._can_switch(n, listed[n], switching)]
            for name in found:
                if name in names:
                    lines.append(self._row(name, names, users[name], running, playing=name == now,
                                           farming=n in running, full=name in full[n]))
                else:
                    lines.append(self._unseen(name))
            if not found:
                lines.append(tint(CaptionLabel("Its account shows here once it has played."), MUTED))
            self._add_group(n, page_rows[n], lines, "")
        if others:
            self._add_group(self.OTHER, self._header("…", "Other accounts", len(others), "account",
                                                     "Accounts no farm plays now", tone=MUTED),
                            [self._row(name, names, users[name], running) for name in others], "")
        spare_rows = list(self.page.spares if self.page else [])
        if spare_rows:
            self._add_group(self.SPARE, self._header("+", "Other emulator instances", len(spare_rows), "instance",
                                                     "Instances COCFARM found that aren't farms: switch one on to "
                                                     "farm with it", tone=MUTED),
                            spare_rows, "")
        self.footer.setText(f"{STAR_ON} Star an account and new accounts start from its settings. A running "
                            "farm's account can't be renamed or deleted.")

    def _full_on(self, n: int) -> set[str]:
        """The accounts farm ``n`` found full this run (Switch accounts when full)."""
        window = self.main.farm_window(n, create=False)
        return set(window.full_accounts) if window is not None else set()

    def _can_switch(self, n: int, accounts: int, switching: bool) -> QWidget:
        """Whether a farm's emulator can switch accounts: the accounts its
        game's Switch ID list held when last read."""
        line = QWidget()
        row = QHBoxLayout(line)
        row.setContentsMargins(12, 0, 8, 0)
        row.setSpacing(8)
        icon = IconWidget(FIF.SYNC if accounts >= 2 else FIF.PEOPLE)
        icon.setFixedSize(14, 14)
        row.addWidget(icon)
        if accounts >= 2:
            text = (f"Can switch between {accounts} accounts" if switching
                    else f"Can switch between {accounts} accounts (Switch accounts when full is off)")
        elif accounts == 1:
            text = "One account on this emulator: it can't switch"
        elif switching:
            text = "Its accounts are read the next time it starts"
        else:
            text = "Not known yet if it can switch accounts: turn on Switch accounts when full"
        label = CaptionLabel(text)
        row.addWidget(label if accounts >= 2 and switching else tint(label, MUTED), 1)
        if accounts:  # (an account added to the game since: read again)
            again = TransparentPushButton(FIF.ROTATE, "Read again")
            again.setToolTip("Forget the accounts saved for this emulator: they're read again the next time "
                             "its farm is in its village (an account added to the game shows then)")
            again.clicked.connect(lambda: self.main.read_switch_list_again(n))
            row.addWidget(again)
        return line

    def _unseen(self, name: str) -> QWidget:
        """An account of a farm's Switch ID list the bot hasn't played yet (no profile)."""
        card = SimpleCardWidget()
        card.account = name
        row = QHBoxLayout(card)
        row.setContentsMargins(12, 8, 8, 8)
        row.setSpacing(12)
        row.addWidget(avatar(name, 32))
        about = QVBoxLayout()
        about.setSpacing(2)
        about.addWidget(StrongBodyLabel(name))
        about.addWidget(tint(CaptionLabel("Not played yet: its profile is made when it's first played"), MUTED))
        row.addLayout(about, 1)
        return card

    def _add_group(self, key: str | int, header: QWidget, farms: list[QWidget], empty: str) -> None:
        group = QWidget()
        column = QVBoxLayout(group)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        column.addWidget(header)
        body = QWidget()
        inside = QVBoxLayout(body)
        inside.setContentsMargins(28, 0, 0, 0)  # under the account, set in
        inside.setSpacing(6)
        for row in farms:
            inside.addWidget(row)
            row.show()
        if not farms:
            inside.addWidget(tint(CaptionLabel(empty), MUTED))
        column.addWidget(body)
        folded = key in self.folded
        body.setVisible(not folded)
        fold = header.findChild(TransparentToolButton, "fold")
        if fold is not None:
            fold.setIcon(gui_lang.onward(FIF.CHEVRON_RIGHT_MED) if folded else FIF.CHEVRON_DOWN_MED)
            fold.clicked.connect(lambda _=False, k=key, b=body, f=fold: self._fold(k, b, f))
        group.body = body
        group.accounts = [getattr(w, "account") for w in farms if hasattr(w, "account")]
        self.groups[key] = group
        self.rows.addWidget(group)

    def _fold(self, key: str, body: QWidget, button: QWidget) -> None:
        folded = key not in self.folded
        if self.isVisible():
            Roll([(body, not folded)])
        else:
            body.setVisible(not folded)
        (self.folded.add if folded else self.folded.discard)(key)
        button.setIcon(gui_lang.onward(FIF.CHEVRON_RIGHT_MED) if folded else FIF.CHEVRON_DOWN_MED)
        button.setToolTip("Show its farms" if folded else "Fold its farms away")

    def _fold_button(self) -> TransparentToolButton:
        fold = TransparentToolButton(FIF.CHEVRON_DOWN_MED)
        fold.setObjectName("fold")
        fold.setFixedSize(28, 28)
        fold.setToolTip("Fold its farms away")
        return fold

    def _header(self, letter: str, name: str, count: int, noun: str, about_text: str, tone=None,
                here: bool = False) -> QWidget:
        """A group's header that isn't an account's: Not assigned, Other emulator instances."""
        card = SimpleCardWidget()
        row = QHBoxLayout(card)
        row.setContentsMargins(4, 10, 8, 10)
        card.setMinimumHeight(66)
        row.setSpacing(12)
        row.addWidget(self._fold_button())
        row.addWidget(avatar(letter))
        about = QVBoxLayout()
        about.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(8)
        title = StrongBodyLabel(name)
        title.pixelFontSize = 15  # (a style sheet of its own would take its colour)
        top.addWidget(title)
        if count:
            label = f"{count} {noun}{'s' * (count != 1)}"
            top.addWidget(pill(label, MUTED, "rgba(128,128,128,0.16)") if tone is MUTED
                          else pill(label, *here_colours(here)))
        top.addStretch(1)
        about.addLayout(top)
        about.addWidget(tint(CaptionLabel(about_text), MUTED))
        row.addLayout(about, 1)
        return card

    def _busy(self, name: str, running: set[int] | None = None) -> bool:
        """A running farm plays with this profile's settings."""
        running = running if running is not None else {n for n in instances.numbers() if self.main.farm_running(n)}
        return any(n in running for n in self.main.farms_using(name))

    def _row(self, name: str, names: list[str], users: list[int], running: set[int],
             playing: bool = False, farming: bool = False, full: bool = False) -> QWidget:
        """An account's profile, under the farm that plays it (``playing``: the
        farm's account, in its game now while ``farming``, else the last one
        it played; ``full``: found full this run) or under Other accounts."""
        starred = name == self.main.config.profiles.default
        busy = any(n in running for n in users)
        card = SimpleCardWidget()
        card.account = name
        row = QHBoxLayout(card)
        row.setContentsMargins(12, 8, 8, 8)
        card.setMinimumHeight(58)
        row.setSpacing(12)
        row.addWidget(avatar(name, 32))
        about = QVBoxLayout()
        about.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(8)
        title = StrongBodyLabel(name)
        title.pixelFontSize = 15  # (a style sheet of its own would take its colour)
        top.addWidget(title)
        if playing and farming:
            top.addWidget(pill("Playing now", *here_colours(True)))
        elif playing:
            top.addWidget(pill("Last played", MUTED, "rgba(128,128,128,0.16)"))
        if full:
            top.addWidget(pill("Full", STAR, "rgba(245,197,66,0.18)"))
        if starred:
            top.addWidget(pill(f"{STAR_ON} Default", STAR, "rgba(245,197,66,0.18)"))
        top.addStretch(1)
        about.addLayout(top)
        seen = QHBoxLayout()
        seen.setSpacing(6)
        picture = self._name_picture(name)
        if picture is None:
            seen.addWidget(tint(CaptionLabel("Not seen in the game yet"), MUTED))
        else:
            seen.addWidget(tint(CaptionLabel("In game:"), MUTED))
            seen.addWidget(picture)
        seen.addStretch(1)
        about.addLayout(seen)
        row.addLayout(about, 1)
        star = TransparentPushButton(STAR_ON if starred else STAR_OFF)
        star.setFixedSize(36, 36)
        tint(star, STAR if starred else MUTED, "font-size: 20px; background: transparent; border: none;")
        star.setToolTip("New accounts start from this profile's settings (click to unstar)" if starred
                        else "Star: new accounts start from this profile's settings")
        star.clicked.connect(lambda _=False: self._star("" if starred else name))
        row.addWidget(star)
        more = TransparentToolButton(FIF.MORE)
        more.setToolTip("Copy, rename, delete")
        more.clicked.connect(lambda _=False, b=more: self._more(name, names, b, busy))
        row.addWidget(more)
        return card

    def _name_picture(self, name: str) -> QLabel | None:
        """The player name as the game shows it (the picture the bot matches),
        in the theme's text colour."""
        mask = self.main.profiles.mask(name)
        if mask is None:
            return None
        colour = QColor(str(TEXT))
        rgba = np.zeros((*mask.shape, 4), np.uint8)
        rgba[..., 0], rgba[..., 1], rgba[..., 2] = colour.red(), colour.green(), colour.blue()
        rgba[..., 3] = mask
        image = QImage(rgba.data, mask.shape[1], mask.shape[0], mask.shape[1] * 4, QImage.Format_RGBA8888).copy()
        picture = QLabel()
        picture.setPixmap(QPixmap.fromImage(image).scaledToHeight(16, Qt.SmoothTransformation))
        picture.setToolTip("The name the bot looks for in the game")
        return picture

    def _more(self, name: str, names: list[str], button: QWidget, busy: bool) -> None:
        menu = RoundMenu(parent=self)
        copy_to = RoundMenu(f"Copy {name}'s settings to", self)
        copy_to.setIcon(FIF.COPY)
        others = [n for n in names if n != name]
        for other in others:
            action = Action(FIF.PEOPLE, other)
            action.setEnabled(not self._busy(other))
            action.triggered.connect(lambda _=False, o=other: self._copy(name, o))
            copy_to.addAction(action)
        if others:
            menu.addMenu(copy_to)
        else:
            none = Action(FIF.COPY, "Copy settings to… (no other profile yet)")
            none.setEnabled(False)
            menu.addAction(none)
        rename = Action(FIF.EDIT, "Rename")
        rename.setEnabled(not busy)
        rename.triggered.connect(lambda _=False: self._rename(name))
        menu.addAction(rename)
        menu.addSeparator()
        delete = Action(FIF.DELETE, "Delete")
        delete.setEnabled(not busy)
        delete.triggered.connect(lambda _=False: self._delete(name))
        menu.addAction(delete)
        menu.exec(button.mapToGlobal(button.rect().bottomLeft()))

    def _done(self) -> None:
        self.main.refresh_farm_pages()

    def _star(self, name: str) -> None:
        for n in instances.numbers():  # each farm's file has the star: new accounts there start from it too
            self.main.edit_farm(n, lambda c: setattr(c.profiles, "default", name))
        self._done()

    def _copy(self, source: str, target: str) -> None:
        from farmbot import army

        main = self.main
        for window in main.farm_windows().values():
            window._flush_save()
        try:
            before, after = main.profiles.copied(source, target, load_config(main.config_path))
        except (OSError, ValueError) as exc:
            notice(InfoBarIcon.ERROR, "Couldn't copy", str(exc), duration=6000, parent=main)
            return
        changed = snapshots.changes(before, after)
        wanted = after.attack.army if any(c.path == "attack.army" for c in changed) else []
        box = ReviewDialog(f"Copy {source}'s settings to {target}?",
                           review_rows(changed, getattr(main, "cards", {}), before, after), wanted or None, set(), [],
                           main.library().root, main)
        if not box.exec() or not changed:
            return
        # Read again: a farm on the account can save (its storages, say) while the window is open.
        for window in main.farm_windows().values():
            window._flush_save()
        try:
            before, after = main.profiles.copied(source, target, load_config(main.config_path))
            if snapshots.changes(before, after) != changed:
                raise ValueError(f"{source}'s or {target}'s settings changed meanwhile: copy again to see them.")
            main.profiles.save(target, after)
        except (OSError, ValueError) as exc:
            notice(InfoBarIcon.ERROR, "Couldn't copy", str(exc), duration=6000, parent=main)
            return
        try:
            snapshots.record(snapshots.path_for(main.config_path), target, f"Copied from {source}", changed)
        except OSError:
            log.warning("Settings history not saved", exc_info=True)
            notice(InfoBarIcon.WARNING, "No undo saved", "The settings history couldn't be written, so History "
                   "can't undo this one.", duration=6000, parent=main)
        for n in main.farms_using(target):
            window = main.farm_window(n, create=False)
            if window is not None:
                window._use_profile(target)  # show its new settings
        notice(InfoBarIcon.SUCCESS, "Copied", f"{target} now has {source}'s settings.", duration=4000, parent=main)
        self._done()

    def _rename(self, name: str) -> None:
        box = NameDialog(f"Rename {name}", name, self.main)
        if not box.exec() or box.edit.text().strip() == name:
            return
        main = self.main
        for window in main.farm_windows().values():
            window._flush_save()
        try:
            new = main.profiles.rename(name, box.edit.text())
        except (OSError, ValueError) as exc:
            notice(InfoBarIcon.ERROR, "Couldn't rename", str(exc), duration=6000, parent=main)
            return
        _history_kept(lambda f: snapshots.rename(f, name, new), main.config_path)

        def renamed(config: Config) -> None:
            if config.profiles.active == name:
                config.profiles.active = new
            if config.profiles.default == name:
                config.profiles.default = new

        for n in instances.numbers():
            main.edit_farm(n, renamed)
        self._done()

    def _delete(self, name: str) -> None:
        box = Confirm(f"Delete {name}?", "Its settings go. If the bot sees that account again, it makes a new "
                      "profile for it from the starred profile's settings.", self.main)
        box.yesButton.setText("Delete")
        if not box.exec():
            return
        main = self.main
        for n in main.farms_using(name):
            window = main.farm_window(n, create=False)
            if window is not None:
                window._use_profile("")
            else:
                main.edit_farm(n, lambda c: setattr(c.profiles, "active", ""))
        for n in instances.numbers():
            main.edit_farm(n, lambda c: setattr(c.profiles, "default", "") if c.profiles.default == name else None)
        main.profiles.delete(name)
        _history_kept(lambda f: snapshots.forget(f, name), main.config_path)
        self._done()


class FarmRow(SimpleCardWidget):
    """One farm on the Farms page: its emulator instance and account, what
    it's doing, its on/off switch; show it in this window or one of its own."""

    def __init__(self, page: FarmsPage, n: int):
        super().__init__()
        self.page, self.hub, self.n = page, page.hub, n
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 10, 10, 10)
        row.setSpacing(12)
        self.setMinimumHeight(72)
        try:
            window = self._window()
            device = window.config.device if window is not None else instances.device_of(n)
        except (OSError, ValueError):
            device = DeviceConfig()
        self.picture = emulator_picture(device.mode, device.ldplayer if device.mode == "ldplayer" else "")
        row.addWidget(self.picture)
        about = QVBoxLayout()
        about.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.title = QLabel(f"Farm {n}")  # a pill: green on the farm this window shows, red on the others
        top.addWidget(self.title)
        self.chip = QLabel()
        top.addWidget(self.chip)
        self.open_label = open_pill("This farm's emulator instance is open on this PC now")
        self.open_label.hide()
        top.addWidget(self.open_label)
        top.addStretch(1)
        about.addLayout(top)
        self.what = tint(CaptionLabel(), MUTED)
        about.addWidget(self.what)
        self.doing = CaptionLabel()
        self.doing.setWordWrap(True)
        about.addWidget(self.doing)
        row.addLayout(about, 1)
        self.switch = SwitchButton()
        self.switch.setOnText("")
        self.switch.setOffText("")
        self.switch.setToolTip("Picked: Start farms it")
        self.switch.checkedChanged.connect(self._switched)
        row.addWidget(self.switch)
        # Stop it from here, without showing it in this window first.
        self.stop_button = PushButton(FIF.PAUSE, "Stop")
        self.stop_button.setMinimumWidth(110)
        self.stop_button.clicked.connect(self._stop)
        row.addWidget(self.stop_button)
        self.view_button = PushButton(FIF.VIEW, "View")
        self.view_button.setMinimumWidth(110)
        self.view_button.clicked.connect(lambda: self.hub.view_farm(self.n, self.page.owner))
        row.addWidget(self.view_button)
        self.own_button = TransparentToolButton(FIF.FULL_SCREEN)
        self.own_button.setToolTip("Open in a window of its own (closing that window switches the farm off)")
        self.own_button.clicked.connect(lambda: self.hub.open_separately(self.n))
        row.addWidget(self.own_button)
        self.remove_button = TransparentToolButton(FIF.DELETE)
        self.remove_button.setToolTip("Remove this farm (its attack history is kept)")
        self.remove_button.clicked.connect(self._remove)
        row.addWidget(self.remove_button)
        if n == 1:  # COCFARM's own: never removed (its place kept, so the rows line up)
            policy = self.remove_button.sizePolicy()
            policy.setRetainSizeWhenHidden(True)
            self.remove_button.setSizePolicy(policy)
            self.remove_button.hide()
        self.refresh()

    def _window(self, create: bool = False):
        return self.hub.farm_window(self.n, create=create)

    def refresh(self) -> None:
        window = self._window()
        running = window is not None and window._running()
        account = self.hub.farm_profile(self.n)
        self.title.setText(f"Farm {self.n}")  # its account: the group it's in
        try:
            device = window.config.device if window is not None else instances.device_of(self.n)
            self.what.setText(instances.describe(device) + ("" if account else " · its account is found when it "
                                                                                 "first plays"))
        except (OSError, ValueError) as exc:
            self.what.setText(f"Its settings can't be read: {exc}")
        if window is not None and (running or window.status_now.state == "problem"):
            status = window.status_now
            fg, bg = STATES[status.state]
            word = ("Switching off" if window.switching_off() else
                    "Paused" if running and window.pause_event.is_set() else status.word)
            self.chip.setText(f"{status.symbol}  {word}")
            attacks = window.stats["attacks"]
            self.doing.setText(status.headline + (f" · {attacks} attack{'s' * (attacks != 1)}" if attacks else ""))
        else:
            fg, bg = STATES["stopped"]
            self.chip.setText("Stopped")  # (not "Off": its switch beside says whether Start farms it)
            attacks = window.stats["attacks"] if window is not None else 0
            self.doing.setText(f"{attacks} attack{'s' * (attacks != 1)} this session" if attacks else "")
        self.chip.setStyleSheet(f"color: {fg}; background: {bg}; border-radius: 9px; padding: 1px 10px; "
                                "font-weight: 600;")
        self.doing.setVisible(bool(self.doing.text()))
        self.open_label.setVisible(self.n in self.hub.open_farms)
        stopping = running and window.switching_off()
        if running and not stopping and self.n not in self.page.picked:  # started from its own window
            instances.pick(self.n)
            self.page.picked.append(self.n)
        self.switch.blockSignals(True)
        self.switch.setChecked(self.n in self.page.picked)
        self.switch.blockSignals(False)
        here = self.page.owner.farm == self.n
        tone, fill = here_colours(here)
        tint(self.title, tone, lambda: f"background: {fill}; border-radius: 9px; padding: 1px 10px; font-size: 14px; "
                                       "font-weight: 600;")
        self.title.setToolTip("This window shows this farm" if here else "")
        self.view_button.setText("Showing" if here else "View")
        self.view_button.setEnabled(not here)
        self.view_button.setToolTip("This window shows this farm" if here else "Show this farm in this window")
        separate = window is not None and window.separate and window.isVisible()
        self.own_button.setEnabled(not here and not separate)
        self.remove_button.setEnabled(not running)
        self.stop_button.setVisible(running)
        if stopping:
            self.stop_button.setText("Stop now")
            self.stop_button.setIcon(FIF.CLOSE)
            self.stop_button.setToolTip("Stop straight away, even in the middle of a battle")
        else:
            self.stop_button.setText("Stop")
            self.stop_button.setIcon(FIF.PAUSE)
            self.stop_button.setToolTip("Stop this farm once its current action is done (it stays picked for "
                                        "Start)")

    def _stop(self) -> None:
        """First press: stop after the current action; a second: straight away."""
        window = self._window()
        if window is None or not window._running():
            return
        if window.switching_off():
            window.stop_now()
        else:
            window.stop_soon()
        self.page.refresh()

    def _switched(self, on: bool) -> None:
        """Picks the farm for Start; while farms are farming, it starts or stops this one too."""
        instances.pick(self.n, on)
        self.page.picked = instances.picked()
        if self.page.farming():
            window = self._window()
            if on and not (window is not None and window._running()):
                self.hub.start_farm(self.n)
            elif not on and window is not None and window._running():
                window.stop_soon()
        self.page.refresh()

    def _remove(self) -> None:
        box = Confirm(f"Remove farm {self.n}?", "COCFARM stops using that emulator instance (the instance itself "
                      "stays in the emulator). Its attack history is kept in the instances folder.", self.page.owner)
        box.yesButton.setText("Remove")
        if box.exec():
            self.hub.remove_farm(self.n)


RESTART_WAITS = (10 * 60, 20 * 60, 40 * 60)  # seconds before a stopped farm starts again: 1st, 2nd, 3rd time
RESTART_LATER = 60 * 60  # ...and after those, for as long as it goes on (a night without internet, say)
RESTART_WINDOW = 2 * 3600
NEEDS_YOU = ("another COCFARM window", "was not found", "has no instance", "not found (have:", "is not running. Start it",
             "adb not found", "WinError 740")


def restart_wait(exc: Exception, restarts: list[float], now: float, played: bool = True) -> float | None:
    """How long before a farm stopped by ``exc`` starts again by itself, or
    None to leave it stopped: what restarting can't fix (no login, no game, another
    farm on the account, a maintenance break that never ended). ``restarts``:
    when the earlier ones were; after a few lately, it's once an hour.
    ``played``: a village has shown since Start was pressed."""
    from farmbot import bot, language, screens
    from farmbot.device import GameNotInstalled

    if isinstance(exc, (screens.NotLoggedIn, screens.MaintenanceBreak, bot.SameAccount, GameNotInstalled)):
        return None
    # What needs you: another COCFARM on it, an emulator or instance missing,
    # or one COCFARM may not start (Open the emulator automatically is off).
    if any(words in str(exc) for words in NEEDS_YOU):
        return None
    # A game that isn't in English shows nothing COCFARM knows till you change it. Once a village showed it
    # is in English, whatever Android's language (only a guess), so that's an outage: waited out.
    if not played and language.NOT_ENGLISH in str(exc):
        return None
    recent = [t for t in restarts if now - t < RESTART_WINDOW]
    return RESTART_WAITS[len(recent)] if len(recent) < len(RESTART_WAITS) else RESTART_LATER


class SpareRow(SimpleCardWidget):
    """An emulator instance on this PC that no farm plays yet. Switching it
    on makes it a farm (with the last farm's settings), picked."""

    def __init__(self, page: FarmsPage, choice: instances.Choice, clash: int | None = None):
        super().__init__()
        self.page, self.hub, self.choice = page, page.hub, choice
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 10, 10, 10)
        row.setSpacing(12)
        self.setMinimumHeight(72)
        row.addWidget(emulator_picture(choice.mode, choice.install))
        about = QVBoxLayout()
        about.setSpacing(4)
        self.title = StrongBodyLabel(_instance_name(choice))
        self.title.pixelFontSize = 15  # (a style sheet of its own would take its colour)
        about.addWidget(self.title)
        what = (f"its connection port is farm {clash}'s instance's: the two can't farm at the same time"
                if clash is not None else "not a farm yet: switch it on to farm with it")
        about.addWidget(tint(CaptionLabel(f"{choice.emulator} · {what}"), MUTED))
        row.addLayout(about, 1)
        self.switch = SwitchButton()
        self.switch.setOnText("")
        self.switch.setOffText("")
        self.switch.setToolTip("Make it a farm, picked for Start")
        if clash is not None:  # (a new instance, from New instance, gets a port of its own)
            self.switch.setEnabled(False)
            self.switch.setToolTip(f"Its port is farm {clash}'s: make a new instance instead (New instance)")
        self.switch.checkedChanged.connect(self._switched)
        row.addWidget(self.switch)
        self.delete_button = TransparentToolButton(FIF.DELETE)
        if instances.can_delete(choice):
            self.delete_button.setToolTip("Delete this emulator instance (it asks first)")
            self.delete_button.clicked.connect(lambda: self.hub.delete_instance(self.choice))
        elif choice.mode == "bluestacks":
            self.delete_button.setToolTip("Delete it in BlueStacks' Multi-Instance Manager")
            self.delete_button.clicked.connect(self.hub.open_bluestacks_manager)
        else:  # the emulator's first instance: its own
            self.delete_button.setEnabled(False)
            self.delete_button.setToolTip("The emulator's first instance can't be deleted")
        row.addWidget(self.delete_button)

    def _switched(self, on: bool) -> None:
        if not on:
            return
        farming = self.page.farming()
        n = self.hub.add_farm(self.choice.device(), quiet=True)
        if n is None:
            self.switch.blockSignals(True)
            self.switch.setChecked(False)
            self.switch.blockSignals(False)
        elif farming:  # farms are running: this one joins them
            self.hub.start_farm(n)


class FarmsPage(Page):
    """Several accounts at once (``farmbot/instances.py``): every farm, each
    switched on or off here, and every account's profile. Each farm's window
    has this page; ``owner`` is the window it's in."""

    def __init__(self, owner: FarmbotWindow):
        super().__init__("Farms", "Farms", "Each farm is an emulator instance, with the accounts it plays under "
                         "it. Switch farms on, then press Start.", badge="Beta")
        self.owner = owner
        self.hub = owner.hub or owner
        top = QWidget()
        top.setStyleSheet("background: transparent;")
        head = QHBoxLayout(top)
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(12)
        self.summary = StrongBodyLabel()
        head.addWidget(self.summary)
        head.addStretch(1)
        self.all_button = PushButton(FIF.PLAY, "Start")  # (the title bar has the accent one)
        self.all_button.setMinimumWidth(130)
        self.all_button.clicked.connect(self._start_or_stop_all)
        head.addWidget(self.all_button)
        self.add(top)
        self.maximum = LineEdit()  # (a text field, as number() explains)
        self.maximum.setFixedWidth(110)
        self.maximum.setAlignment(Qt.AlignRight)
        self.maximum.setPlaceholderText(f"0–{instances.MOST}")
        self.maximum.setText(str(self.hub.farm_queue.limit))
        self.maximum.textChanged.connect(self._limit_changed)
        self.limit_card = Card(FIF.COMMAND_PROMPT, "Most emulators open at once",
                               "Farms past the limit wait their turn. 0: no limit.",
                               self.maximum, _muted(BodyLabel("0 = no limit")))
        shared = self.add(Group("For every farm"))
        shared.addSettingCard(self.limit_card)
        self.switching = SwitchButton()
        self.switching.setChecked(instances.switching())
        self.switching.checkedChanged.connect(self.hub.set_switching)
        self.switch_card = Card(FIF.SYNC, "Switch accounts when full",
                                "Once an account's storages are full, it plays the emulator's next one.",
                                self.switching)
        self.switch_card.setToolTip("Once an account's storages are full, a farm whose emulator holds more accounts "
                                    "(the game's Settings → Switch ID) plays the next one, until every one is full. "
                                    "On, it can also switch every few attacks.")
        shared.addSettingCard(self.switch_card)
        self.every = LineEdit()  # (a text field, as number() explains)
        self.every.setFixedWidth(110)
        self.every.setAlignment(Qt.AlignRight)
        self.every.setPlaceholderText(f"0–{instances.SWITCH_EVERY_MOST}")
        self.every.setText(str(instances.switch_every()))
        self.every.textChanged.connect(self._every_changed)
        self.every_card = Card(FIF.SYNC, "Also switch every",
                               "Plays each account this many attacks, then the next, in turn (for achievements "
                               "counted per account). 0: only when full.",
                               self.every, _muted(BodyLabel("attacks")))
        self.switching.checkedChanged.connect(lambda _on: self._show_detect())
        shared.addSettingCard(self.every_card)
        self.every_builder = LineEdit()
        self.every_builder.setFixedWidth(110)
        self.every_builder.setAlignment(Qt.AlignRight)
        self.every_builder.setPlaceholderText(f"0–{instances.SWITCH_EVERY_MOST}")
        self.every_builder.setText(str(instances.switch_every_builder()))
        self.every_builder.textChanged.connect(self._every_builder_changed)
        self.every_builder_card = Card(FIF.SYNC, "Or every so many in the Builder Base",
                                       "Builder Base attacks counted by themselves. 0: counted with the others.",
                                       self.every_builder, _muted(BodyLabel("attacks")))
        shared.addSettingCard(self.every_builder_card)
        self.detect = SwitchButton()
        self.detect.setChecked(instances.detect_accounts())
        self.detect.checkedChanged.connect(self.hub.set_detect_accounts)
        self.detect_card = Card(FIF.PEOPLE, "Tell accounts apart by name",
                                "Each account gets its own profile. Switching accounts needs this on.",
                                self.detect)
        self.detect_card.setToolTip("Each account gets its own profile, made the first time the bot sees its name. "
                                    "Off: a farm plays with the profile you pick for it (at the bottom of the side "
                                    "bar) and makes none. Switching accounts needs this on.")
        shared.addSettingCard(self.detect_card)
        self._show_detect()
        self.rows: dict[int, FarmRow] = {}
        self.spares: list[SpareRow] = []
        self.accounts = AccountsPanel(self.hub, self)  # the farms, each with its accounts
        self.add(self.accounts)
        bar = QWidget()
        bar.setStyleSheet("background: transparent;")
        line = QHBoxLayout(bar)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(8)
        self.add_button = DropDownPushButton(FIF.ADD, "New instance")
        self.add_button.setToolTip("Make a new emulator instance, a copy of one with the game, and a farm for it")
        self.add_menu = RoundMenu(parent=self.add_button)
        self.add_button.setMenu(self.add_menu)
        line.addWidget(self.add_button)
        self.new_profile_button = PushButton(FIF.PEOPLE, "New profile")
        self.new_profile_button.setToolTip("Make a profile by hand, from the starred profile's settings")
        self.new_profile_button.clicked.connect(lambda: self.hub.new_profile())
        line.addWidget(self.new_profile_button)
        rescan = TransparentToolButton(FIF.SYNC)
        rescan.setToolTip("Look again for emulator instances (made in an emulator's own manager, say)")
        rescan.clicked.connect(lambda: self.hub.scan_emulators())
        line.addWidget(rescan)
        line.addStretch(1)
        self.add(bar)
        self.footer = tint(CaptionLabel(), MUTED)
        self.footer.setWordWrap(True)
        self.add(self.footer)
        self.layout_.addStretch(1)  # (room left over goes under it all, not between the title and the farms)
        self.picked: list[int] = instances.picked()
        self._choices: list = []
        self.timer = QTimer(self, interval=1000, timeout=self.tick)
        self.timer.start()

    def rebuild(self) -> None:
        """The farms there are, and the instances that could be farms."""
        for row in [*self.rows.values(), *self.spares]:
            row.hide()
            row.deleteLater()
        self.rows, self.spares = {}, []
        numbers = instances.numbers()
        self.picked = instances.picked()
        for n in numbers:
            self.rows[n] = FarmRow(self, n)  # placed in its account's group
        self._show_all()
        self._fill_choices(numbers)
        self.accounts.refresh()

    def _show_detect(self) -> None:
        """Switching accounts tells them apart by name: off with it."""
        on = self.detect.isChecked()
        self.switch_card.setEnabled(on)
        self.every_card.setVisible(on and self.switching.isChecked())
        self.every_builder_card.setVisible(on and self.switching.isChecked())

    def _every_changed(self, text: str) -> None:
        value = int(text) if text.isdecimal() and len(text) <= 3 else -1
        if not 0 <= value <= instances.SWITCH_EVERY_MOST:
            self.every_card.show_error(f"A whole number from 0 to {instances.SWITCH_EVERY_MOST} (0: only when full)")
            return
        self.every_card.show_error(None)
        try:
            instances.save_switch_every(value)
        except OSError as exc:
            log.warning("Couldn't save Switch every: %s", exc)

    def _every_builder_changed(self, text: str) -> None:
        value = int(text) if text.isdecimal() and len(text) <= 3 else -1
        if not 0 <= value <= instances.SWITCH_EVERY_MOST:
            self.every_builder_card.show_error(
                f"A whole number from 0 to {instances.SWITCH_EVERY_MOST} (0: counted with the others)")
            return
        self.every_builder_card.show_error(None)
        try:
            instances.save_switch_every_builder(value)
        except OSError as exc:
            log.warning("Couldn't save Switch every in the Builder Base: %s", exc)

    def _limit_changed(self, text: str) -> None:
        value = int(text) if text.isdecimal() and len(text) <= 2 else -1
        if not 0 <= value <= instances.MOST:
            self.limit_card.show_error(f"A whole number from 0 to {instances.MOST} (0: no limit)")
            return
        self.limit_card.show_error(None)
        try:
            instances.save_active_limit(value)
        except OSError as exc:
            log.warning("Couldn't save the farm limit: %s", exc)
        self.hub.farm_queue.set_limit(value)

    def _fill_choices(self, numbers: list[int]) -> None:
        """The instances no farm plays yet (a row each, after the farms), and
        New instance's menu: one per emulator."""
        devices = self.hub.farm_devices()
        # (an empty placeholder LDPlayer keeps, never started, isn't listed: it
        # has no game, and a new instance is a copy of a farm's anyway)
        self._choices = [c for c in self.hub.found if not c.empty
                         and not any(instances.same_instance(d, c.device(d)) for d in devices.values())]
        if len(numbers) < instances.MOST:
            from farmbot import portmap

            for choice in self._choices:
                # One whose port a farm's instance wants (MuMu's first and LDPlayer's
                # first are both on 5555) can't farm next to it: BlueStacks moves.
                clash = portmap.clash(choice.device(), devices, self.hub.found)
                if clash is not None and portmap.movable(choice.device(), devices[clash]):
                    clash = None
                self.spares.append(SpareRow(self, choice, clash))  # under "Other emulator instances"
        self.add_menu.clear()
        for emulator in self.hub.found_emulators:
            if emulator.mode == "bluestacks":
                text = "BlueStacks: in its Multi-Instance Manager…"
            else:
                source = instances.source_for(emulator, devices, self.hub.found)
                named = next((c for c in self.hub.found if c.mode == emulator.mode and c.install == emulator.install
                              and instances.same_instance(c.device(source), source)), None)
                text = (f"{emulator.name}: a copy of "
                        f"{_instance_name(named) if named else instances.describe(source)}")
            new = Action(FIF.COPY, text)
            new.setEnabled(not self.hub.creating)
            new.triggered.connect(lambda _=False, e=emulator: self.hub.create_farm(e))
            self.add_menu.addAction(new)
        room = len(numbers) < instances.MOST
        busy = self.hub.creating
        self.add_button.setEnabled(room and bool(self.hub.found_emulators))
        if busy:
            self.footer.setText(busy)
        elif not self.hub.found_emulators:
            self.footer.setText("No emulator found: install BlueStacks, LDPlayer or MuMu Player (Settings → Emulator).")
        elif not room:
            self.footer.setText(f"COCFARM runs {instances.MOST} farms at most.")
        else:
            self.footer.setText("Farms can mix emulators. A new instance is a copy, signed in to the same account: "
                                "switch it to another account once (Supercell ID) and it stays on it. Each instance "
                                "needs about 2 CPU cores and 4 GB of memory.")

    def refresh(self) -> None:
        if self.switching.isChecked() != instances.switching():  # (switched in another farm's window)
            self.switching.blockSignals(True)
            self.switching.setChecked(instances.switching())
            self.switching.blockSignals(False)
        if self.detect.isChecked() != instances.detect_accounts():  # (switched in another farm's window)
            self.detect.blockSignals(True)
            self.detect.setChecked(instances.detect_accounts())
            self.detect.blockSignals(False)
        self._show_detect()
        every = str(instances.switch_every())
        if not self.every.hasFocus() and self.every.text() != every:  # (set in another farm's window)
            self.every.blockSignals(True)
            self.every.setText(every)
            self.every.blockSignals(False)
        every = str(instances.switch_every_builder())
        if not self.every_builder.hasFocus() and self.every_builder.text() != every:
            self.every_builder.blockSignals(True)
            self.every_builder.setText(every)
            self.every_builder.blockSignals(False)
        limit = str(self.hub.farm_queue.limit)
        if not self.maximum.hasFocus() and self.maximum.text() != limit:  # (set in another farm's window)
            self.maximum.blockSignals(True)
            self.maximum.setText(limit)
            self.maximum.blockSignals(False)
            self.limit_card.show_error(None)
        if list(self.rows) != instances.numbers():
            self.rebuild()
            return
        self.picked = instances.picked()
        for row in self.rows.values():
            row.refresh()
        self._show_all()
        self.accounts.refresh(force=False)

    def tick(self) -> None:
        if self.isVisible():
            self.refresh()
            self.hub.look_for_open()  # (every few seconds at most, on a worker thread)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.refresh()

    def farming(self) -> list[int]:
        """The farms farming (not those switching off)."""
        on = []
        for n in self.rows:
            window = self.hub.farm_window(n, create=False)
            if window is not None and window._running() and not window.switching_off():
                on.append(n)
        return on

    def _show_all(self) -> None:
        on, picked = len(self.farming()), len([n for n in self.picked if n in self.rows])
        queued = len(self.hub.farm_queue.waiting)
        if on:
            self.summary.setText(f"{on} farm{'s' * (on != 1)} farming" + (f" · {queued} queued" if queued else ""))
        else:
            self.summary.setText(f"{picked} of {len(self.rows)} farms picked" if len(self.rows) > 1 else "")
        self.all_button.setText("Stop" if on else "Start")
        self.all_button.setIcon(FIF.PAUSE if on else FIF.PLAY)
        self.all_button.setEnabled(bool(on or picked))
        self.all_button.setToolTip("Switch every farm off, each after its current step" if on else
                                   "Farm with every farm picked" if picked else "Pick a farm with its switch first")

    def _start_or_stop_all(self) -> None:
        on = self.farming()
        if on:
            for n in on:
                self.hub.farm_window(n).stop_soon()
        else:
            for n in self.picked:
                if n in self.rows:
                    self.hub.start_farm(n)
        self.refresh()

    def _add(self, choice: instances.Choice) -> None:
        self.hub.add_farm(choice.device())


def _instance_name(choice: instances.Choice) -> str:
    """An instance as its emulator's manager names it, e.g. "LDPlayer-1 (instance 1)"."""
    if choice.mode == "bluestacks":
        return choice.label
    number, _, name = choice.label.partition(": ")
    return f"{name or number} (instance {int(choice.key) + 1})"


class FarmbotWindow(MakingMixin, ControlsMixin, DashboardMixin, StatusMixin, HistoryMixin, HomeVillageMixin,
                    ArmyListMixin, WarsRaidsMixin, BuilderBaseMixin, HowItPlaysMixin, PicturesMixin, SettingsPageMixin, BrowserMixin,
                    UpdatesMixin, ChecksMixin, FormStateMixin, FluentWindow):
    """A farm's window. Farm 1's is the hub, which keeps the others (made
    hidden, soon after COCFARM opens). One window at a time is COCFARM's main
    one: View on the Farms page puts another farm's window in its place.
    A farm can also be opened in a window of its own (``separate``):
    closing that one switches the farm off."""

    def __init__(self, config_path: str, serial: str | None = None, farm: int = 1,
                 hub: FarmbotWindow | None = None):
        super().__init__()
        # Windows 11's see-through Mica background is drawn again at every step
        # of a resize, which makes dragging the window's edge stutter.
        self.setMicaEffectEnabled(False)
        self.setCustomBackgroundColor(QColor(look.WINDOW.light), QColor(look.WINDOW.dark))
        fill_behind(self)  # (and no white strip while it grows)
        self.farm, self.hub = farm, hub
        self.children: dict[int, FarmbotWindow] = {}  # the hub's: the other farms' windows
        self._closing = False
        self._copies_said: set[str] = set()  # profiles whose likely copies were named
        self._names_read_again: set[str] = set()  # "Account 1" profiles whose name was read again
        self.full_accounts: set[str] = set()  # Switch accounts when full: the accounts found full this run
        self.separate = False  # opened in a window of its own, beside the main one
        self._left_until: tuple[datetime, str] | None = None  # closed between upgrades until then, and what for
        self.main_view = 1  # the hub's: the farm in COCFARM's main window
        self.found: list[instances.Choice] = []  # the hub's: every emulator instance on this PC
        self.found_emulators: list[instances.Emulator] = []
        self.open_farms: set[int] = set()  # the hub's: the farms whose emulator instance is open (open_now)
        self._open_looking = False  # the hub's: a look for open instances is under way
        self._open_at: float | None = None  # the hub's: when the last look finished (monotonic)
        self.creating = ""  # the hub's: what Create new instance is doing
        self.last_input = time.monotonic()  # the hub's: when the mouse or keyboard was last used
        self._prebuilding = False  # the hub's: _prebuild has a turn coming
        self._build_overlay: splash.Overlay | None = None  # the hub's: shown while View builds a farm's window
        self._app_filter = False  # the hub's: its filter of every event in COCFARM is on
        self._stop_when_paused = False  # switched off: stops at the next safe point
        self._profile_cache: dict[int, tuple[float, ProfilesConfig]] = {}
        self.config_path = Path(config_path)
        if farm == 1:  # the other farms' folders are beside its file
            instances.ROOT = self.config_path.resolve().parent
        self.farm_queue = hub.farm_queue if hub is not None else instances.FarmQueue(instances.active_limit())
        if farm == 1 and not self.config_path.exists():
            self._offer_carry()  # (a new folder: maybe your farms are in the one you used before)
        # A new install (nothing of an earlier COCFARM here) gets the onboarding; an update never does.
        # Decided before ensure_config writes the settings file (see farmbot/onboarding.py).
        self.onboarding_due = farm == 1 and onboarding.start_if_new(self.config_path)
        self.onboarding_dialog = None
        self.first_run = ensure_config(self.config_path)
        if farm == 1:
            instances.mend_sizes()  # farms added before 0.9.10 had none of farm 1's button sizes
        if self.first_run:
            log.info("First run: created %s with the settings for BlueStacks at 860 x 672", self.config_path)
        self.profiles = accounts.Profiles.beside(self.config_path)
        self.config = accounts.load_active(self.config_path)  # with its profile's settings, if one is in use
        if self.first_run and self.onboarding_due and self.config.bot.language != i18n.current():
            # The language Windows is in (run_gui picked it): kept, so skipping the tour keeps it too.
            self.config.bot.language = i18n.current()
            save_config(self.config, self.config_path)
        self.tour_step = 0  # where the tour opens (past its language step once one was picked there)
        if serial:
            self.config.device.serial = serial
        if farm > 1:
            self.config.home = self.config_path.parent  # its attack history and error screens
        self.events: queue.Queue = queue.Queue()
        self.web_server = None  # the dashboard (farmbot/web.py), while it's on
        self.web_devices = None  # ...and the browsers signed in to it (farmbot/webauth.py)
        self._web_said: dict[int, str] = {}  # farm -> why what the page asked didn't work
        self.stop_event: threading.Event | None = None
        self.pause_event = threading.Event()  # Pause: the bot waits at its next safe point
        self.play_next: list[str] = []  # the account the browser page's Start asked for (none, or one)
        self.reread_switch_list = threading.Event()  # Read again (Farms page): its bot reads the Switch ID list
        # Read my army from the game (Army tab), the farm playing: the profiles that asked ("": the main
        # settings), shared with its bot, which reads My Army at that profile's next visit home.
        self.read_army: set[str] = set()
        # Each army file as last looked at (its time, its army): a newer army in it goes in attack.army.
        self._army_seen: dict[Path, tuple[int | None, Any]] = {}
        self._army_asked: set[Path] = set()  # army files of reads asked of the running bot, not in yet
        self._army_choices: list = []  # the armies in the Army tab's dropdown, in its order (armylist.Choice)
        self._army_reading = False  # a read of the army while the farm is stopped, going on (Start waits)
        self.thread: threading.Thread | None = None
        self.bindings: dict[str, Binding] = {}
        self.cards: dict[str, Card] = {}
        self.dependents: list[tuple[str, list[Binding], Any]] = []
        # Settings shown only while another has a value (see shown_when): hidden, not greyed out.
        # What shows only while a setting says so: (its path, or several: any of them), the cards' paths
        # (or the cards and folds themselves), and the value it needs (see shown_when).
        self.shown: list[tuple[str | tuple[str, ...], list[str | QWidget], Any]] = []
        self.preset_errors: dict[str, CaptionLabel] = {}  # under the armies by castle level: what's wrong in them
        self.fold_cards: dict[str, FoldCard] = {}  # settings that are a fold of their own (the pickers)
        # Share sliders: (path, the storage size it's a share of, its label, the resource's name)
        self.shares: list[tuple[str, str, QLabel, str]] = []
        self.has_errors = self.save_failed = False
        self._loading = False
        self.session_start: float | None = None
        self.stats = {"bases": 0, "attacks": 0}
        self.run_from = 0  # attacks before this run: the Dashboard says how many it played
        self.stopped_by_you = False
        self.gained = {"gold": 0, "elixir": 0, "dark": 0}
        self.update_release = None  # a newer release on GitHub
        self.update_staged: Path | None = None  # downloaded and unpacked, ready to install
        self.update_busy = False
        self.update_bar: InfoBar | None = None

        # The version is in every bug report screenshot; the window's number, with several open.
        self.setWindowTitle(f"{APP_NAME} {__version__}" + (f" · Farm {farm}" if farm > 1 or len(instances.numbers()) > 1
                                                           else ""))
        self.setWindowIcon(QIcon(str(LOGO)))
        self._sharp_title_icon()
        self._title_bar_left()
        PageFrame(self.stackedWidget)
        self.stackedWidget.setAnimationEnabled(False)  # (a page opens at once, rather than sliding in for 300 ms)
        # Keep page names visible next to the icons (recognition over recall).
        self.navigationInterface.setExpandWidth(200)
        self.navigationInterface.setMinimumExpandWidth(900)
        self.side_bar = SideBarMotion(self.navigationInterface.panel)
        self.resize(1160, 780)
        self.setMinimumSize(*splash.SMALLEST)
        # Theme first: set once every widget exists, it would restyle them all again (seconds).
        self._theme = None
        self._applying_theme = False
        self._folds_of, self._in_folds = -1, {}  # fold -> the settings in it, worked out for so many settings
        self._usual: dict[str, Any] | None = None  # every setting as it comes
        self._opening = 0  # pages about to be opened, once the click that asked is drawn
        if hub is not None and hub._theme == self.config.bot.theme:  # set already: restyling every window takes seconds
            self._theme = hub._theme
        elif self.config.bot.theme in THEMES:
            self._apply_theme(self.config.bot.theme)
        self._build_title_bar()
        self.pages: dict[str, QWidget] = {}
        self.mirrors: dict[str, list[Binding]] = {}  # a setting shown on two pages
        self.fight_choices: list[Binding] = []  # war's and ranked's "Army and attack to use" dropdowns (the modes listed)
        self._showing_modes = False  # (the Mode dropdown being filled: not a pick)
        self.mirror_cards: dict[str, list[Card]] = {}
        # Red badges on the side bar's pages and the tabs holding a setting with a mistake.
        self.error_badges: list[QWidget] = []
        self.error_places: list[tuple[str, str | None]] = []  # (page, tab) of each, shown
        self.first_error: Card | None = None
        self._syncing = False
        self.status_now = Status("ready", "")
        self.problem: Problem | None = None
        self.check_passed = False  # the emulator and game check passed this session
        self._found: dict[str, bool] = {}
        self.auto_village: str | None = None  # Auto switch: the village it moved on to this run
        self._verdict_kind = "wait"
        # Pages of settings only, built when first opened (or while nobody uses COCFARM): building
        # them all at once held a farm's window up for seconds. Until then their settings are
        # kept in ``_pending`` as the window would show them, so saving still has all of them.
        self._pending: dict[str, Any] = {}
        self._wired = False  # each setting's change is followed (and saved)
        self._lazy: dict[str, Callable[[], QWidget]] = {}  # page -> what builds it, until it's built
        self._making: list[Making] = []  # being made in pieces, the first of them now
        self._maker = QTimer(self, singleShot=True, timeout=self._make_piece)
        self._broken: set[int] = set()  # what couldn't be made: not tried again unasked
        self._place_wanted: tuple[str, str | None] | None = None
        self.fill_later: list[FoldCard] = []  # cards with insides made when first opened (see _unfilled)
        self._shells: dict[str, QWidget] = {}  # page -> what's in the side bar's stack for it
        self._page_order: list[str] = []
        self.find_setting = FindSetting(self)
        self.navigationInterface.addWidget("find", self.find_setting, None, NavigationItemPosition.TOP)
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self.find_setting.open)
        self._add_page(self._home(), FIF.PIE_SINGLE, "Dashboard")
        self._lazy_page(self._home_village, "home_village", FIF.HOME, "Home village")
        self._lazy_page(self._builder_base, "builder_base", Glyph.HAMMER, "Builder base")
        self._lazy_page(self._wars_and_raids, "wars_and_raids", Glyph.SWORDS, "Wars & raids")
        self._lazy_page(self._how_it_plays, "how_it_plays", FIF.CALENDAR, "How it plays")
        self._add_page(self._history(), FIF.HISTORY, "History")
        self._add_page(self._settings(), FIF.SETTING, "Settings", NavigationItemPosition.BOTTOM)
        self.farms_page = FarmsPage(self)  # every farm, and every account's profile
        self._add_page(self.farms_page, FIF.APPLICATION, "Farms", NavigationItemPosition.BOTTOM)
        # This farm's account; a click lists the accounts (pick one to change its settings) and the
        # Farms page: every farm and every account.
        self.profile_nav = NavigationAvatarWidget("")
        self.navigationInterface.addWidget("profile", self.profile_nav, self._profile_menu,
                                           NavigationItemPosition.BOTTOM, tooltip="Accounts, farms")
        self._show_profiles()
        self._find_bluestacks()  # fills Settings → Emulator
        self._dock_side_bar()
        self.stackedWidget.currentChanged.connect(self._page_shown)  # (back and forth too, not only clicks)

        self.save_timer = QTimer(self, singleShot=True, interval=400, timeout=self._autosave)
        self._load()
        for binding in self.bindings.values():
            binding.connect(lambda *_: self._changed())
        self._wired = True  # (settings changed before this aren't saved: they're as loaded)
        self._changed(save=False)
        self._show_ready(validate(self.collect())[0])

        self.log_handler = _QueueLogHandler(self.events, farm)
        logging.getLogger().addHandler(self.log_handler)
        logging.getLogger().setLevel(logging.INFO)
        self.poll_timer = QTimer(self, interval=100, timeout=self._poll)
        self.poll_timer.start()
        self.clock_timer = QTimer(self, interval=1000, timeout=self._tick)
        self.clock_timer.start()
        QShortcut(QKeySequence("F5"), self, activated=self.start)
        if farm == 1:  # the main window looks for updates and tells what's new, for every farm
            if self.onboarding_due:
                QTimer.singleShot(300, self.show_onboarding)
            self.update_timer = QTimer(self, interval=600_000, timeout=self._check_for_update)  # hourly at most
            self.update_timer.start()
            QTimer.singleShot(1500, lambda: splash.after(self._after_update))
            QTimer.singleShot(600, lambda: splash.after(self._whats_new))
            self._check_for_update()
            QTimer.singleShot(0, self._apply_web)
            self.scan_emulators()
            self.farms_page.rebuild()
            QTimer.singleShot(1500, lambda: splash.after(self._prebuild))  # the other farms' windows, so they show at once
        else:
            self.farms_page.rebuild()
        QShortcut(QKeySequence("Esc"), self, activated=self.stop)
        for i, name in enumerate(PAGES, start=1):
            QShortcut(QKeySequence(f"Ctrl+{i}"), self, activated=lambda n=name: self.show_page(n))
        qconfig.themeChanged.connect(self._theme_signal)
        if farm == 1:  # one filter for every farm's window: each event passes through all of them
            QApplication.instance().installEventFilter(self)  # Enter presses the focused button
            self._app_filter = True
            self._by_keys = False  # the keyboard was last used to move about, not the mouse
            self._ring: FocusRing | None = None
            QApplication.instance().focusChanged.connect(self._show_focus)
        if self.LAZY_PAGES:
            QTimer.singleShot(1500, self._build_pages_idle)
        else:
            self.build_all_pages()

    _INPUT = (QEvent.KeyPress, QEvent.MouseButtonPress, QEvent.MouseMove, QEvent.Wheel)

    def eventFilter(self, obj, event) -> bool:
        kind = event.type()
        if kind in self._INPUT:
            self.last_input = time.monotonic()
            if kind == QEvent.KeyPress and event.key() in FocusRing.KEYS:
                self._by_keys = True
            elif kind == QEvent.MouseButtonPress and self._by_keys:
                self._by_keys = False
                self._show_focus(None, None)
            if (kind == QEvent.KeyPress and event.key() in (Qt.Key_Return, Qt.Key_Enter)
                    and obj is QApplication.focusWidget() and isinstance(obj, QAbstractButton) and obj.isEnabled()
                    and isinstance(obj.window(), FarmbotWindow)):
                obj.animateClick()
                return True
        return super().eventFilter(obj, event)

    def _show_focus(self, _old: QWidget | None, now: QWidget | None) -> None:
        if self._closing:
            return
        if now is not None and (not self._by_keys or isinstance(now, QAbstractScrollArea)):
            now = None
        if self._ring is not None and not isValid(self._ring):  # (gone with the page it was on)
            self._ring = None
        if self._ring is None:
            if now is None:
                return
            self._ring = FocusRing()
        self._ring.follow(now)

    # ------------------------------------------------------------ chrome
    TITLE_ICON = 28  # px; Fluent's own title bar icon is 18, too small for a detailed emblem

    def _title_bar_left(self) -> None:
        """No Back arrow (the pages aren't a history to go back through), and the
        title bar from the window's left edge, its logo leftmost."""
        back = self.navigationInterface.panel.returnButton
        room = back.sizePolicy()
        room.setRetainSizeWhenHidden(True)  # (its room kept: the menu button stays below the title bar)
        back.setSizePolicy(room)
        self.navigationInterface.setReturnButtonVisible(False)
        self.titleBar.hBoxLayout.setContentsMargins(14, 0, 0, 0)

    def resizeEvent(self, e) -> None:  # noqa: N802 (Qt's name)
        super().resizeEvent(e)
        self.titleBar.setGeometry(0, 0, self.width(), self.titleBar.height())  # (FluentWindow leaves 46 for Back)

    def _sharp_title_icon(self) -> None:
        """Draw the title bar logo larger, scaled smoothly at the screen's
        pixel density, so the emblem stays crisp."""
        label = getattr(self.titleBar, "iconLabel", None)
        if label is None:
            return
        ratio = self.devicePixelRatioF()
        side = round(self.TITLE_ICON * ratio)
        pixmap = QPixmap(str(LOGO)).scaled(side, side, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        pixmap.setDevicePixelRatio(ratio)
        label.setFixedSize(self.TITLE_ICON, self.TITLE_ICON)
        label.setPixmap(pixmap)

    def _build_title_bar(self) -> None:
        bar = QWidget()
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(0, 0, 12, 0)
        layout.setSpacing(10)
        self.state_chip = QLabel("Idle")
        self.state_chip.setAlignment(Qt.AlignCenter)
        self.state_chip.setMinimumWidth(84)
        self.status_label = CaptionLabel("")
        self.status_label.setMinimumWidth(320)
        self.save_label = CaptionLabel("")
        self.save_label.mousePressEvent = lambda _e: self._go_to_error()  # "Fix 1 setting": show it
        self.start_button = PrimaryPushButton(FIF.PLAY, "Start")
        self.start_button.setToolTip("Start farming (F5)")
        self.start_button.clicked.connect(self.start)
        self.stop_button = PushButton(FIF.PAUSE, "Pause")
        self.stop_button.clicked.connect(self.stop)
        self._show_pause_button()
        self.stop_button.setEnabled(False)
        for w in (self.state_chip, self.status_label, self.save_label, self.start_button, self.stop_button):
            layout.addWidget(w)
        self.titleBar.hBoxLayout.insertWidget(3, bar, 0, Qt.AlignVCenter)
        # Keep troubleshooting local to this fork.
        self.help_button = TransparentToolButton(FIF.HELP.icon())
        self.help_button.setIconSize(QSize(20, 20))
        self.help_button.setFixedSize(32, 32)
        self.help_button.setToolTip("Check the bot's vision")
        self.help_button.setAccessibleName("Help")
        self.help_button.clicked.connect(self._open_help)
        self.titleBar.hBoxLayout.insertWidget(2, self.help_button, 0, Qt.AlignVCenter)

    def _open_help(self) -> None:
        self.show_page("Settings", "report")

    def _add_page(self, page: QWidget, icon, text: str, position=NavigationItemPosition.TOP,
                  key: str | None = None) -> None:
        self._build_tick()
        self.pages[key or text] = page
        self._page_order.append(key or text)
        self._tabs_built_later(page)
        self.addSubInterface(page, icon, text, position)
        self._build_tick()

    def _dock_side_bar(self) -> None:
        """The side bar open beside the pages, page names showing, as in every
        COCFARM window. Opened while the window was narrow (a farm's window
        is made hidden, before it has its place), it would float over the
        pages instead ("menu" mode) and stay that way."""
        panel = self.navigationInterface.panel
        if panel.displayMode == NavigationDisplayMode.EXPAND:
            return
        if panel.displayMode == NavigationDisplayMode.MENU:  # back into the window's side first
            panel.expandAni.setProperty("expand", False)
            panel._onExpandAniFinished()
            panel.resize(48, panel.height())
        if self.width() < self.minimumWidth():  # (not placed yet: the size it will have)
            self.resize(max(self.width(), 1160), self.height())
        panel.expand(useAni=False)

    def showEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        # Only the floating state is put right: one collapsed with ≡ stays so.
        if self.navigationInterface.panel.displayMode == NavigationDisplayMode.MENU:
            self._dock_side_bar()
        super().showEvent(event)

    def _side_bar_like(self, other: FarmbotWindow) -> None:
        """Open or collapsed, as ``other``'s side bar (the window this one takes the place of)."""
        mine, theirs = self.navigationInterface.panel, other.navigationInterface.panel
        if theirs.displayMode == NavigationDisplayMode.EXPAND:
            self._dock_side_bar()
        elif mine.displayMode in (NavigationDisplayMode.EXPAND, NavigationDisplayMode.MENU):
            self._dock_side_bar()
            mine.collapse()

    def _page_shown(self, *_) -> None:
        """The page switched to (by a click, Back or COCFARM): its settings are made, if they aren't yet."""
        current = self.stackedWidget.currentWidget()
        for name, shell in self._shells.items():
            if shell is current:
                self._show_soon(name)

    def _show_soon(self, name: str) -> None:
        if name in self._lazy and self.isVisible():
            # The click shows first (the side bar's mark moves), then the page's title and tabs.
            self._open_next(lambda: (self._page_frame(name), self._show_soon(name)))
            return
        self._page_frame(name)
        page = self.pages[name]
        if isinstance(page, TabbedPage) and page.current in page.unbuilt:
            if self.isVisible():
                self._build_tab_soon(page, page.current)
            else:
                page.build_tab(page.current)

    def switchTo(self, interface: QWidget) -> None:  # noqa: N802 (Qt's name)
        for name, shell in self._shells.items():
            if shell is interface:
                self._show_soon(name)
        super().switchTo(interface)

    def current_page(self) -> str:
        """The page showing in the window."""
        current = self.stackedWidget.currentWidget()
        return next((key for key, w in {**self.pages, **self._shells}.items() if w is current), "Dashboard")

    def show_page(self, name: str, tab: str | None = None, soon: bool | None = None) -> None:
        """Open a page (and tab). ``soon``: its settings made in pieces once
        it shows, if they aren't there yet (by default, when someone's looking)."""
        name, tab = place_now(name, tab)
        soon = self.isVisible() if soon is None else soon
        self._page_frame(name)
        page = self.pages[name]
        if isinstance(page, TabbedPage):
            page.show_tab(tab or page.current, soon)
        self.switchTo(self._shells.get(name, page))

    def _storage_group(self, group, village: str) -> Pieces:
        """What it reads from the game, folded under ``group``: what the
        storages hold, filled in by the bot, editable by hand (editing one
        turns reading it from the game off, so it's kept)."""
        prefix = "builder_" if village == "builder" else ""
        read = f"storage.{prefix}read"
        amounts = MoreCard(FIF.VIEW, "What it reads from the game", "Your storage sizes and village data, and reading them again"
                           if village == "home" else "Your storage sizes, and reading them again")
        _add_expanding(group, amounts)
        yield
        self.switch(amounts, read, FIF.SYNC, "Read storage sizes",
                    "Once a day it taps your loot (top right) to see what the storages hold. Off: it keeps the "
                    "amounts below.")
        yield
        kinds = {"gold": "Gold", "elixir": "Elixir"}
        if village == "home":
            kinds["dark"] = "Dark elixir"
        paths = []
        for kind, name in kinds.items():
            path = f"storage.{prefix}{kind}"
            paths.append(path)
            self.amount(amounts, path, icons.icon(kind, 28), f"{name} storages hold",
                        "Wrong? Type the right amount (reading then turns off).")
            edit = self.bindings[path].widgets[0]
            edit.setPlaceholderText("not known yet")
            edit.textEdited.connect(lambda _, r=read: self.bindings[r].set(False))  # typed by you, not the bot
            yield

        def clear() -> None:
            before, account = {p: self.bindings[p].get() for p in (*paths, read)}, self.config.profiles.active

            def undo() -> None:
                if self.config.profiles.active == account:  # (not onto the account switched to since)
                    for path, value in before.items():
                        self.bindings[path].set(value)

            for path in paths:
                self.bindings[path].set("")
            self.bindings[read].set(True)
            undo_notice("Storage sizes cleared", undo, self)

        button = PushButton(FIF.DELETE, "Clear")
        button.clicked.connect(clear)
        self._card(amounts, None, FIF.BROOM, "Read them again",
                   "Clears the amounts so they're read again. Do it when you switch accounts.", button)
        yield
        return amounts

    def fight_choice(self, group, path: str, icon, title: str, help_text: str) -> Card:
        """What war or ranked battles are fought with (``path``): the mode in
        use, the built-in war strategy, or another mode."""
        w = ComboBox()
        w.setMinimumWidth(220)
        binding = bind_setup_choice(w)
        self.fight_choices.append(binding)
        binding.refill(self._fight_names())
        self._bind(path, binding)
        return self._card(group, path, icon, title, help_text, w)

    def _fight_names(self) -> list[str]:
        """What war and ranked battles can be fought with besides "This mode"
        and "Built-in": the account's modes, then the built-in strategies."""
        from farmbot import playmodes, strategies

        village = self.current_village()
        return playmodes.load(self._modes_file()).names() + [
            s.name for s in strategies.ordered(village.town_hall if village is not None else None)]

    # ------------------------------------------------------------ modes (farmbot/playmodes.py)
    def _modes_file(self) -> Path:
        """The account's modes, kept beside its village export."""
        from farmbot import playmodes

        return playmodes.beside_village(self.village_file(self.config.profiles.active or None))

    def _show_plan(self, form: dict[str, Any], values: dict[str, Any]) -> None:
        """The Dashboard's "Loot to look for" and "Army": what's set."""
        from farmbot import strategies

        def least(kind: str) -> str:
            amount = values.get(f"search.min_{kind}") or 0
            return f"{amount:,}" if amount else tr("any")

        gold, elixir, dark = least("gold"), least("elixir"), least("dark")
        if form.get("search.maintain_only"):
            loot = "Attacks are off: it only looks after the village."
        elif form.get("attack.league_bonus"):
            loot = "Every base: League bonus farming is on."
        elif form.get("search.match_any"):
            loot = f"One of these is enough: gold {gold}, elixir {elixir}, dark elixir {dark}"
        else:
            loot = f"At least: gold {gold}, elixir {elixir}, dark elixir {dark}"
        self.loot_row.setContent(loot)
        recipe = str(form.get("attack.recipe") or "").strip()
        strategy = strategies.bringing(self.config.attack)
        picked = self._picked_army()
        self.army_row.setContent(f"Built for you: {strategy.name}" if strategy is not None else
                                 f"Built for you: {picked}" if picked else
                                 f"Your saved recipe: {recipe}" if recipe else "The army you have now in the game")

    def _mode_card(self, group) -> Card:
        self.mode_box = ComboBox()
        self.mode_box.setMinimumWidth(200)
        self.mode_box.currentIndexChanged.connect(self._pick_mode)
        more = TransparentToolButton(FIF.MORE)
        more.setToolTip("Save, rename, delete or copy modes")
        more.clicked.connect(lambda: self._mode_menu(more))
        card = self._card(group, None, FIF.PLAY, "Mode", MODE_HELP, self.mode_box, more)
        card.setToolTip("How this account plays: its army, attack and search settings, and what it does (farm, war, "
                        "ranked, donate). Your changes are kept in the mode in use. Each account has its own modes.")
        return card

    def _show_modes(self) -> None:
        """The account's modes in the Mode dropdown (the starting ones made
        the first time), and in war's and ranked's dropdowns."""
        from farmbot import playmodes

        if not hasattr(self, "mode_box"):
            return
        try:
            store = playmodes.ensure(self._modes_file(), self.config)
        except Exception:  # noqa: BLE001 - (no farm folder yet: no modes shown)
            log.debug("Modes not shown", exc_info=True)
            return
        self._showing_modes = True
        try:
            self.mode_box.clear()
            self.mode_box.addItems(store.names())
            if store.active in store.modes:
                self.mode_box.setCurrentIndex(store.names().index(store.active))
            else:
                self.mode_box.setCurrentIndex(-1)
                self.mode_box.setPlaceholderText("Pick a mode")
        finally:
            self._showing_modes = False
        names = self._fight_names()
        for choice in self.fight_choices:
            choice.refill(names)

    def _pick_mode(self, *_) -> None:
        """A mode picked: its settings put in place (the one before keeps the
        settings as they were), with an undo in History."""
        from farmbot import playmodes

        if self._showing_modes or self._loading:
            return
        path = self._modes_file()
        store = playmodes.load(path)
        names, at = store.names(), self.mode_box.currentIndex()
        if not 0 <= at < len(names) or names[at] == store.active:
            return
        self._use_mode(names[at])  # (by its place: the name shown may be translated)

    def _use_mode(self, name: str) -> str:
        """Plays in the mode ``name`` from now on. Why not, if it can't ("": it does)."""
        from farmbot import playmodes

        path = self._modes_file()
        store = playmodes.load(path)
        if name == store.active:
            return ""
        if not self._autosave():  # (the settings as shown kept in the mode being left)
            notice(InfoBarIcon.ERROR, "Mode not changed", "A setting has a mistake: fix the red text first.",
                   duration=4000, parent=self)
            self._show_modes()
            return "a setting has a mistake."
        try:
            new = playmodes.use(path, name, self.config)
        except (KeyError, ValueError, TypeError, OSError) as exc:
            notice(InfoBarIcon.ERROR, "Mode not changed", str(exc), duration=5000, parent=self)
            self._show_modes()
            return str(exc)
        self._apply_changes(f'Mode "{name}"', new, snapshots.changes(self.config, new))
        self._autosave()
        self._show_modes()
        notice(InfoBarIcon.SUCCESS, "Mode changed", f'This account now plays in "{name}".', duration=3000,
               parent=self)
        return ""

    def _mode_menu(self, button: QWidget) -> None:
        from farmbot import playmodes

        store = playmodes.load(self._modes_file())
        name = store.active
        menu = RoundMenu(parent=self)
        save = Action(FIF.SAVE, "Save as a new mode…")
        save.triggered.connect(self._save_mode_as)
        menu.addAction(save)
        if name:
            rename = Action(FIF.EDIT, f'Rename "{name}"')
            rename.triggered.connect(lambda: self._rename_mode(name))
            menu.addAction(rename)
            others = [n for n in self.profiles.names() if n != (self.config.profiles.active or "")]
            copy_to = RoundMenu(f'Copy "{name}" to', self)
            copy_to.setIcon(FIF.COPY)
            for other in others:
                action = Action(FIF.PEOPLE, other)
                action.triggered.connect(lambda _=False, o=other: self._copy_mode(name, o))
                copy_to.addAction(action)
            if others:
                menu.addMenu(copy_to)
        drop = RoundMenu("Delete", self)
        drop.setIcon(FIF.DELETE)
        for other in store.names():
            if other != name:
                action = Action(FIF.DELETE, other)
                action.triggered.connect(lambda _=False, o=other: self._delete_mode(o))
                drop.addAction(action)
        if len(store.names()) > 1:
            menu.addMenu(drop)
        menu.exec(button.mapToGlobal(button.rect().bottomLeft()))

    def _save_mode_as(self) -> None:
        from farmbot import playmodes

        box = NameDialog("Save as a new mode", "", self)
        box.yesButton.setText("Save")
        if not box.exec():
            return
        if not self._autosave():
            notice(InfoBarIcon.ERROR, "Not saved", "A setting has a mistake: fix the red text first.", duration=4000,
                   parent=self)
            return
        try:
            name = playmodes.save_as(self._modes_file(), box.edit.text(), self.config)
        except (ValueError, OSError) as exc:
            notice(InfoBarIcon.ERROR, "Not saved", str(exc), duration=5000, parent=self)
            return
        self._show_modes()
        notice(InfoBarIcon.SUCCESS, "Mode saved", f'"{name}" has your settings now, and is in use.', duration=3000,
               parent=self)

    def _rename_mode(self, name: str) -> None:
        from farmbot import playmodes

        box = NameDialog(f'Rename "{name}"', name, self)
        if not box.exec():
            return
        try:
            new = playmodes.rename(self._modes_file(), name, box.edit.text())
        except (KeyError, ValueError, OSError) as exc:
            notice(InfoBarIcon.ERROR, "Not renamed", str(exc), duration=5000, parent=self)
            return
        for path in ("war.strategy", "ranked.strategy"):  # (a battle fought with it follows the new name)
            if self._value(path) == name:
                self._set_value(path, new)
        self._show_modes()

    def _delete_mode(self, name: str) -> None:
        from farmbot import playmodes

        file = self._modes_file()
        before = playmodes.load(file).modes
        try:
            playmodes.delete(file, name)
        except (ValueError, OSError) as exc:
            notice(InfoBarIcon.ERROR, "Not deleted", str(exc), duration=5000, parent=self)
            return
        self._show_modes()

        def undo() -> None:
            store = playmodes.load(file)
            store.modes = {**{n: store.modes.get(n, kept) for n, kept in before.items()
                              if n in store.modes or n == name}, **store.modes}
            store.save()
            self._show_modes()

        undo_notice(f'"{name}" deleted', undo, self)

    def _copy_mode(self, name: str, target: str) -> None:
        """The mode ``name`` copied to the account ``target``'s modes; if
        it's the mode that account plays in, its settings are made the mode's."""
        from farmbot import playmodes

        self._autosave()
        source = self._modes_file()
        there = playmodes.beside_village(self.village_file(target))
        theirs = playmodes.load(there)
        if name in theirs.modes:
            box = Confirm(f'Replace {target}\'s "{name}"?', f'{target} has a mode "{name}" already: it gets this '
                             "one's settings instead.", self)
            if not box.exec():
                return
        try:
            if not theirs.modes:  # (its starting modes made first, from its own settings)
                playmodes.ensure(there, self.profiles.load(target, load_config(self.config_path)))
            playmodes.copy_to(source, name, there)
            if playmodes.load(there).active == name:
                self._mode_settings_to(target, name, there)
        except (KeyError, ValueError, TypeError, OSError) as exc:
            notice(InfoBarIcon.ERROR, "Not copied", str(exc), duration=5000, parent=self)
            return
        notice(InfoBarIcon.SUCCESS, "Mode copied", f'{target} has "{name}" now.', duration=3000, parent=self)

    def _mode_settings_to(self, target: str, name: str, there: Path) -> None:
        """Account ``target`` plays in its mode ``name``, just replaced: its
        settings made the mode's (the farm showing it, if any, shows them)."""
        from farmbot import playmodes

        main = self.hub or self
        for window in main.farm_windows().values():
            window._flush_save()
        settings = self.profiles.load(target, load_config(self.config_path))
        self.profiles.save(target, playmodes.apply(settings, playmodes.load(there).modes[name]))
        for n in main.farms_using(target):
            window = main.farm_window(n, create=False)
            if window is not None:
                window._use_profile(target)

    def _setup_names(self) -> list[str]:
        """Every attack setup's name: the saved ones, then the built-in."""
        from farmbot import setups, strategies

        village = self.current_village()
        return list(setups.load_all(self._setups_file())) + [
            s.name for s in strategies.ordered(village.town_hall if village is not None else None)]

    def _show_profiles(self) -> None:
        """The farm's account, at the bottom of the side bar (click: switch
        farms), and its modes on the Dashboard."""
        active = self.config.profiles.active
        several = len(instances.numbers()) > 1
        self.profile_nav.setName(f"Farm {self.farm} · {active}" if several and active else
                                 active or (f"Farm {self.farm}" if several else "No account yet"))
        self._show_modes()

    # ------------------------------------------------------------ farms (the main window's)
    def farm_window(self, n: int, create: bool = True) -> FarmbotWindow | None:
        """Farm ``n``'s window, made (hidden) when first needed with ``create``."""
        hub = self.hub or self
        if n == 1:
            return hub
        window = hub.children.get(n)
        if window is None and create:
            busy = not hub.building_unseen
            if busy:
                QApplication.setOverrideCursor(Qt.WaitCursor)  # a second or two: not built yet
            try:
                with hub._building():
                    window = FarmbotWindow(str(instances.config_path(n)), farm=n, hub=hub)
            finally:
                if busy:
                    QApplication.restoreOverrideCursor()
            hub.children[n] = window
        return window

    def farm_windows(self) -> dict[int, FarmbotWindow]:
        hub = self.hub or self
        return {1: hub, **hub.children}

    def farm_devices(self) -> dict[int, DeviceConfig]:
        """Each farm's emulator instance."""
        found = {}
        for n in instances.numbers():
            window = self.farm_window(n, create=False)
            try:
                found[n] = window.config.device if window is not None else instances.device_of(n)
            except (OSError, ValueError) as exc:
                log.warning("Farm %d's settings can't be read: %s", n, exc)
        return found

    IDLE_BEFORE_PREBUILD = 6.0  # s without the mouse or keyboard, COCFARM not the window in front
    IDLE_BEFORE_PREBUILD_IN_FRONT = 60.0  # s, while it is

    def _prebuild(self) -> None:
        """Make the farms' windows one by one while nobody uses COCFARM, so
        View and the own-window button show them at once. Building one holds
        COCFARM up for a second or two, so not while it's being used."""
        if self._prebuilding or self._closing:
            return
        if self._build_overlay is not None:  # View is building one now
            QTimer.singleShot(1000, self._prebuild)
            return
        missing = [n for n in instances.numbers() if n > 1 and n not in self.children]
        if not missing:
            return
        self._prebuilding = True
        idle = time.monotonic() - self.last_input
        # A second or more each, so while COCFARM is the window in front (someone reading a
        # page: a click then froze for a second) only after a long while untouched.
        need = self.IDLE_BEFORE_PREBUILD if QApplication.activeWindow() is None else self.IDLE_BEFORE_PREBUILD_IN_FRONT
        if idle >= need:
            with self._unseen():
                self.farm_window(missing[0])
            self.last_input = time.monotonic()  # the next one after as long untouched again
            wait = int(self.IDLE_BEFORE_PREBUILD * 1000)
        else:
            wait = min(int((need - idle) * 1000) + 100, 2000)  # (looked at again soon: COCFARM may go behind)
        QTimer.singleShot(wait, self._prebuild_again)

    def _prebuild_again(self) -> None:
        self._prebuilding = False
        self._prebuild()

    def scan_emulators(self, background: bool = True) -> None:
        """Every emulator instance on this PC. It asks the emulators' own
        tools (MuMu's can take a while), so not on the window's thread."""
        hub = self.hub or self

        def work() -> None:
            try:
                found_emulators, found = instances.emulators(), instances.choices()
            except Exception as exc:  # an emulator's own tool failed: say so rather than break the page
                log.warning("Couldn't list the emulators' instances: %s", exc)
                return
            if background:
                hub.events.put(("call", lambda: hub._scanned(found_emulators, found)))
            else:
                hub._scanned(found_emulators, found)

        if background:
            hub._spawn(work)
        else:
            work()

    def _scanned(self, found_emulators: list[instances.Emulator], found: list[instances.Choice]) -> None:
        self.found_emulators, self.found = found_emulators, found
        from farmbot import bluestacks

        # BlueStacks is moved off the other emulators' ports (it keeps the one
        # it's given), while another emulator is installed.
        others = any(e.mode != "bluestacks" for e in found_emulators)
        bluestacks.other_ports = (lambda cfg, listed=found: instances.other_ports(cfg, listed)) if others else None
        self.rebuild_farm_pages()
        if self.onboarding_dialog is not None:  # its list of instances
            self.onboarding_dialog.refresh()

    def look_for_open(self) -> None:
        """Which farms' emulator instances are open on this PC (each
        emulator's own tool is asked: a worker thread's job), every
        open_now.EVERY seconds at most. Nothing is started or stopped."""
        hub = self.hub or self
        if hub._open_looking or (hub._open_at is not None and time.monotonic() - hub._open_at < open_now.EVERY):
            return
        hub._open_looking = True

        def work() -> None:
            try:
                found = open_now.open_choices()
            except Exception as exc:  # noqa: BLE001 - an emulator's tool failed: none known open
                log.debug("Couldn't tell which emulator instances are open: %s", exc)
                found = None
            hub.events.put(("call", lambda: hub._looked_for_open(found)))

        hub._spawn(work)

    def _looked_for_open(self, found: list[instances.Choice] | None) -> None:
        self._open_looking, self._open_at = False, time.monotonic()
        if found is None:
            return
        farms = open_now.open_farms(self.farm_devices(), found)
        if farms != self.open_farms:
            self.open_farms = farms
            self.refresh_farm_pages()

    def rebuild_farm_pages(self) -> None:
        for window in self.farm_windows().values():
            window.farms_page.rebuild()
        self._retitle()

    def refresh_farm_pages(self) -> None:
        for window in self.farm_windows().values():
            window.farms_page.refresh()

    def _retitle(self) -> None:
        several = len(instances.numbers()) > 1
        for n, window in self.farm_windows().items():
            window.setWindowTitle(f"{APP_NAME} {__version__}" + (f" · Farm {n}" if several or n > 1 else ""))

    def view_farm(self, n: int, here: FarmbotWindow | None = None) -> None:
        """Show farm ``n`` in COCFARM's main window: its window takes the
        place of the one showing there, on the same page."""
        hub = self.hub or self
        main = hub.farm_window(hub.main_view, create=False) or hub
        place = main if main.isVisible() else (here or main)
        page = place.current_page()
        loading = None
        built = hub.farm_window(n, create=False)
        if (built is None or page in built._lazy) and built is not place and place.isVisible():
            # Its window or this page of it not built yet: the logo breathes over this window meanwhile.
            loading = hub._build_overlay = splash.Overlay(place, isDarkTheme(), f"Loading farm {n}…")
            loading.tick()
        try:
            target = hub.farm_window(n)
            if target is not place:
                target.build_page(page)
        finally:
            hub._build_overlay = None
        if target is place:
            if loading is not None:
                loading.reveal()
            return
        maximized = place.isMaximized()
        target.separate = False
        target.setGeometry(place.geometry())
        target._side_bar_like(place)
        if loading is not None:  # loaded: the logo grows away on the new window, showing it
            reveal = splash.Overlay(target, isDarkTheme(), scale=loading.scale())
            loading.deleteLater()
            QTimer.singleShot(0, reveal.reveal)
        target.show_page(page)
        target.showMaximized() if maximized else target.showNormal()
        target.raise_()
        target.activateWindow()
        if not place.separate:
            place.hide()
        hub.main_view = n
        hub.refresh_farm_pages()

    def open_separately(self, n: int) -> None:
        """Farm ``n`` in a window of its own, beside the main one."""
        hub = self.hub or self
        if n == hub.main_view:
            return
        window = hub.farm_window(n)
        if not window.isVisible():
            main = hub.farm_window(hub.main_view, create=False) or hub
            window.separate = True
            window.setGeometry(main.geometry().translated(40, 40))
            window.showNormal()
        window.raise_()
        window.activateWindow()
        hub.refresh_farm_pages()

    def add_farm(self, device: DeviceConfig, quiet: bool = False, account: str = "") -> int | None:
        """A farm for this emulator instance, with the last farm's settings;
        ``account``: the profile it plays, when known."""
        hub = self.hub or self
        source = instances.numbers()[-1]
        window = hub.farm_window(source, create=False)
        if window is not None:
            window._flush_save()  # the new farm starts from its settings
        others = hub.farm_devices()
        try:
            n = instances.add(device, source, account=account)
        except (OSError, ValueError) as exc:
            notice(InfoBarIcon.ERROR, "Couldn't add it", str(exc), duration=6000, parent=self._shown())
            return None
        hub.rebuild_farm_pages()
        clash = instances.port_clash(device, others, hub.found)
        from farmbot import portmap

        if clash is not None and portmap.movable(device, others[clash]):
            notice(InfoBarIcon.INFORMATION, f"Added farm {n}", f"Its instance has the same connection port as farm "
                   f"{clash}'s. BlueStacks keeps whatever port it's given, so COCFARM gives it another one when it "
                   "starts: both can farm at the same time.", duration=10000, parent=self._shown())
        elif clash is not None and "ldplayer" in (device.mode, others[clash].mode):
            notice(InfoBarIcon.INFORMATION, f"Added farm {n}", f"Its instance has the same connection port "
                   f"as farm {clash}'s. When both farm, COCFARM copies the LDPlayer one (with the game and its login) "
                   "to an instance with a port of its own: that takes a few minutes and several GB of disk, and the "
                   "old instance can be deleted after.", duration=12000, parent=self._shown())
        elif clash is not None:
            notice(InfoBarIcon.WARNING, f"Added farm {n}, but…", f"Its emulator instance has the same connection "
                   f"port as farm {clash}'s, so the two can't play at the same time. Give one of them another "
                   "instance (or another port in the emulator's settings).", duration=12000, parent=self._shown())
        elif not quiet:
            notice(InfoBarIcon.SUCCESS, f"Added farm {n}", "It's picked: Start farms it.", duration=5000,
                   parent=self._shown())
        QTimer.singleShot(500, hub._prebuild)
        return n

    def _shown(self) -> FarmbotWindow:
        """The window to tell things in: COCFARM's main one."""
        hub = self.hub or self
        main = hub.farm_window(hub.main_view, create=False)
        return main if main is not None and main.isVisible() else self

    def create_farm(self, emulator: instances.Emulator, close: bool = False) -> None:
        """Create new instance: a copy of one of ``emulator``'s instances (the
        last farm's on it, with the game set up), and a farm for it."""
        hub = self.hub or self
        if emulator.mode == "bluestacks":
            hub._create_in_bluestacks()
            return
        devices = hub.farm_devices()
        device = instances.source_for(emulator, devices, hub.found)
        playing = next((n for n, d in devices.items() if instances.same_instance(d, device) and hub.farm_running(n)),
                       None)
        if playing is not None:
            notice(InfoBarIcon.WARNING, f"Switch farm {playing} off first", "Its emulator instance is the one "
                   "copied, and a running one can't be.", duration=6000, parent=self._shown())
            return
        copied = next((n for n, d in devices.items() if instances.same_instance(d, device)), None)
        account = hub.farm_profile(copied) if copied is not None else ""
        if account not in hub.profiles.names():
            account = ""
        hub.creating = f"Copying {instances.describe(device)}… copying the game takes a minute or two."
        hub.rebuild_farm_pages()
        events = hub.events

        # A new LDPlayer instance never gets a number whose port another farm's
        # instance wants, nor one another LDPlayer has (one numbering for both).
        from farmbot import ldplayer, portmap

        avoid: set[int] = set()
        if device.mode == "ldplayer":
            picked = ldplayer.pick_install(device, ldplayer.find_installs())  # ("": the newest found)
            avoid = portmap.ldplayer_avoid(picked.name if picked else device.ldplayer, devices.values(), hub.found)

        def work() -> None:
            try:
                key = instances.create_instance(device, close=close, avoid=avoid)
            except instances.StillOpen as exc:
                events.put(("call", lambda name=str(exc): hub._created(emulator, None, still_open=name)))
            except Exception as exc:
                events.put(("call", lambda message=str(exc): hub._created(emulator, None, error=message)))
            else:
                made = copy.deepcopy(device)
                instances.set_key(made, key)
                events.put(("call", lambda: hub._created(emulator, made, account=account)))

        hub._spawn(work)

    def _created(self, emulator: instances.Emulator, device: DeviceConfig | None, still_open: str = "",
                 error: str = "", account: str = "") -> None:
        self.creating = ""
        self.scan_emulators()  # the new instance
        self.rebuild_farm_pages()
        shown = self._shown()
        if still_open:
            box = Confirm(f"Close {still_open} to copy it?", "A running emulator instance can't be copied. COCFARM "
                          "closes it, makes the copy, and it can be opened again after.", shown)
            box.yesButton.setText("Close and copy")
            if box.exec():
                self.create_farm(emulator, close=True)
            return
        if error:
            notice(InfoBarIcon.ERROR, "Couldn't make the instance", error, duration=8000, parent=shown)
            return
        n = self.add_farm(device, account=account)
        if n is not None:
            where = f"{account}'s account, so it's listed under {account}" if account else "the same account"
            notice(InfoBarIcon.SUCCESS, f"Made farm {n}'s instance", f"It's a copy, signed in to {where}. To farm "
                   "another account with it, open it once and sign in to that account with Supercell ID: the farm "
                   "moves to that account's group when it sees the new name.", duration=15000, parent=shown)

    def delete_instance(self, choice: instances.Choice, close: bool = False) -> None:
        """Delete an emulator instance no farm plays, after asking."""
        hub = self.hub or self
        shown = hub._shown()
        name = f"{choice.emulator}'s {_instance_name(choice)}"
        if not close:
            box = Confirm(f"Delete {name}?", "The emulator instance is deleted, with everything in it: the game "
                          "and its files. It can't be undone. The Clash of Clans account itself is safe (it's kept "
                          "by Supercell, not in the emulator).", shown)
            box.yesButton.setText("Delete")
            if not box.exec():
                return
        device = choice.device()
        events = hub.events

        def work() -> None:
            try:
                instances.delete_instance(device, close=close)
            except instances.StillOpen:
                events.put(("call", lambda: hub._deleted(choice, still_open=True)))
            except Exception as exc:
                events.put(("call", lambda message=str(exc): hub._deleted(choice, error=message)))
            else:
                events.put(("call", lambda: hub._deleted(choice)))

        hub._spawn(work)

    def _deleted(self, choice: instances.Choice, still_open: bool = False, error: str = "") -> None:
        shown = self._shown()
        if still_open:
            box = Confirm(f"Close {_instance_name(choice)} to delete it?", "It's open in the emulator. COCFARM "
                          "closes it, then deletes it.", shown)
            box.yesButton.setText("Close and delete")
            if box.exec():
                self.delete_instance(choice, close=True)
            return
        if error:
            notice(InfoBarIcon.ERROR, "Couldn't delete it", error, duration=8000, parent=shown)
        else:
            notice(InfoBarIcon.SUCCESS, "Deleted", f"{choice.emulator}'s {_instance_name(choice)} is gone.",
                   duration=5000, parent=shown)
        self.scan_emulators()

    def open_bluestacks_manager(self) -> bool:
        import subprocess

        manager = instances.bluestacks_manager()
        try:
            if manager is None:
                raise OSError("it wasn't found in the BlueStacks folder")
            subprocess.Popen([str(manager)])
            return True
        except OSError as exc:
            notice(InfoBarIcon.ERROR, "Couldn't open BlueStacks' Multi-Instance Manager", str(exc), duration=6000,
                   parent=self._shown())
            return False

    def _create_in_bluestacks(self) -> None:
        """BlueStacks makes instances only in its Multi-Instance Manager: open
        it, and add a farm for the instance made there once it shows up."""
        import subprocess

        manager = instances.bluestacks_manager()
        if manager is None:
            notice(InfoBarIcon.ERROR, "BlueStacks' Multi-Instance Manager wasn't found",
                   "Open it from the BlueStacks folder, make an instance, then press the refresh button here.",
                   duration=8000, parent=self._shown())
            return
        before = {c.key for c in instances.choices(DeviceConfig(mode="bluestacks"))}
        try:
            subprocess.Popen([str(manager)])
        except OSError as exc:
            notice(InfoBarIcon.ERROR, "Couldn't open it", str(exc), duration=6000, parent=self._shown())
            return
        self.creating = ("Waiting for the new BlueStacks instance: in the Multi-Instance Manager, press Instance, "
                         "then Clone, and clone the instance with the game.")
        self.rebuild_farm_pages()
        tries = {"left": 200}  # 10 minutes

        def look() -> None:
            tries["left"] -= 1
            made = [c for c in instances.choices(DeviceConfig(mode="bluestacks")) if c.key not in before]
            if made or tries["left"] <= 0:
                timer.stop()
                self.creating = ""
                self.scan_emulators()
                self.rebuild_farm_pages()
                if made:
                    self.add_farm(made[0].device())

        timer = QTimer(self, interval=3000, timeout=look)
        timer.start()

    def farm_running(self, n: int) -> bool:
        window = self.farm_window(n, create=False)
        return window is not None and window._running()

    def farm_profile(self, n: int) -> str:
        """The profile farm ``n`` plays with ("": none yet)."""
        return self.farm_accounts(n).active

    def farm_accounts(self, n: int) -> ProfilesConfig:
        """Farm ``n``'s accounts: the profile it plays with, whether it
        switches accounts when full, and its Switch ID list as last seen."""
        window = self.farm_window(n, create=False)
        if window is not None:
            return window.config.profiles
        path = instances.config_path(n)
        try:
            stamp = path.stat().st_mtime
            cached = self._profile_cache.get(n)
            if cached is None or cached[0] != stamp:
                cached = (stamp, load_config(path).profiles)
                self._profile_cache[n] = cached
            return cached[1]
        except (OSError, ValueError):
            return ProfilesConfig()

    def read_switch_list_again(self, n: int) -> None:
        """Read again (Farms page): farm ``n``'s saved Switch ID list is
        forgotten, and (running) its bot reads the list at its next Home; else
        it's read the next time the farm starts."""
        self.edit_farm(n, lambda config: config.profiles.switch_list.clear())
        window = self.farm_window(n, create=False)
        if window is not None and window._running():
            window.reread_switch_list.set()
        self.refresh_farm_pages()

    def set_detect_accounts(self, on: bool) -> None:
        """Tell accounts apart by name, for every farm (Farms page): farms
        started from now on."""
        try:
            instances.save_detect_accounts(on)
        except OSError as exc:
            log.warning("Couldn't save Tell accounts apart by name: %s", exc)
        if any(w._running() for w in self.farm_windows().values()):
            notice(InfoBarIcon.INFORMATION, "From the next start", "Farms playing now go on as they were till they're "
                   "stopped and started again.", duration=6000, parent=self)
        self.refresh_farm_pages()

    def new_profile(self) -> str | None:
        """New profile (Farms page): one made by hand, from the starred
        profile's settings (else the ones in use). Its name, or None."""
        box = NameDialog("New profile", "", self)
        box.yesButton.setText("Make")
        if not box.exec() or not box.edit.text().strip():
            return None
        wanted = box.edit.text().strip()
        if wanted.lower() in {n.lower() for n in self.profiles.names()}:
            notice(InfoBarIcon.ERROR, "Couldn't make it", f"There's a profile called {wanted} already.",
                   duration=6000, parent=self)
            return None
        self._flush_save()
        try:
            name = self.profiles.create(wanted, accounts.fresh_settings(self.profiles, load_config(self.config_path)))
        except (OSError, ValueError) as exc:
            notice(InfoBarIcon.ERROR, "Couldn't make it", str(exc), duration=6000, parent=self)
            return None
        notice(InfoBarIcon.SUCCESS, "New profile", f"Made {name}. Pick it at the bottom of the side bar to "
               "change its settings" + ("." if instances.detect_accounts() else " and play with it."),
               duration=6000, parent=self)
        self.refresh_farm_pages()
        return name

    def set_switching(self, on: bool) -> None:
        """Switch accounts when full, for every farm (Farms page): running
        farms do from their next full storage."""
        try:
            instances.save_switching(on)
        except OSError as exc:
            log.warning("Couldn't save Switch accounts when full: %s", exc)
        self.refresh_farm_pages()

    def farms_using(self, name: str) -> list[int]:
        return [n for n in instances.numbers() if name and self.farm_profile(n) == name]

    def edit_farm(self, n: int, change: Callable[[Config], Any]) -> None:
        """Change farm ``n``'s settings file (its window's settings, if it has one)."""
        window = self.farm_window(n, create=False)
        if window is not None:
            window._flush_save()
            change(window.config)
            accounts.save_active(window.config, window.config_path)
            window._show_profiles()
            return
        path = instances.config_path(n)
        config = load_config(path)
        change(config)
        save_config(config, path)

    def start_farm(self, n: int) -> None:
        window = self.farm_window(n)
        window.start(show=False)
        if not window._running() and not window.isVisible():  # it says why in its own window
            self.view_farm(n)

    def remove_farm(self, n: int) -> None:
        hub = self.hub or self
        # Its folder first: if that can't go, the farm (and its window) stay as they were.
        try:
            instances.remove(n)
        except (OSError, ValueError) as exc:
            notice(InfoBarIcon.ERROR, "Couldn't remove it", str(exc), duration=6000, parent=hub)
            hub.rebuild_farm_pages()
            return
        window = hub.children.pop(n, None)
        if window is not None:
            window.stop_now()
            window._closing = True
            window.close()
            window.deleteLater()
        if hub.main_view == n:
            hub.main_view = 1
            hub.showNormal()
        hub.rebuild_farm_pages()

    def _spawn(self, target: Callable, *args) -> threading.Thread:
        """A worker thread, its log lines marked as this window's farm's."""
        def run() -> None:
            instances.mark(self.farm)
            target(*args)

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return thread

    def _flush_save(self) -> None:
        """Save edits still waiting to be (they belong to the profile in use)."""
        if self.save_timer.isActive():
            self.save_timer.stop()
            self._autosave()

    def _use_profile(self, name: str) -> None:
        """Put profile ``name``'s settings ("": the main file's) in place:
        the running bot holds the same Config, so it plays with them too."""
        self._flush_save()  # the last edits belong to the profile being left
        main = load_config(self.config_path)
        source = self.profiles.load(name, main) if name else main
        before = copy.deepcopy(self.config)
        try:
            accounts.take(source, self.config)
            self.config.profiles.active = name
            accounts.save_active(self.config, self.config_path)
        except (OSError, ValueError):
            # The live config had switched already: put it back, or the next
            # save would write the old profile's values over the new one's.
            for f in dataclasses.fields(self.config):
                setattr(self.config, f.name, getattr(before, f.name))
            raise
        self._load()
        self._changed(save=False)
        self._show_profiles()

    def _profile_menu(self) -> None:
        """The side bar's account: every account's profile, to see and change
        its settings here without starting the farm (picked while it's
        stopped: a farm playing uses the account the game shows), and Farms."""
        hub = self.hub or self
        QTimer.singleShot(0, self._unpick_profile_nav)  # (only the page shown is picked in the side bar)
        names = self.profiles.names()
        running = self._running()
        active = self.config.profiles.active
        menu = RoundMenu(parent=self)
        for name in names:
            farm = None if name == active else next((n for n in hub.farms_using(name) if n != self.farm), None)
            action = Action(FIF.ACCEPT if name == active else FIF.PEOPLE,
                            f"{name} (farm {farm})" if farm else name)
            if farm:  # its settings are that farm's: shown there
                action.triggered.connect(lambda _=False, f=farm: hub.view_farm(f, self))
            else:
                action.setEnabled(not running and name != active)
                action.triggered.connect(lambda _=False, n=name: self._pick_profile(n))
            menu.addAction(action)
        if not names:
            none = Action(FIF.PEOPLE, "No accounts yet: made when the bot sees one in the game"
                          if instances.detect_accounts() else "No profiles yet: make one on the Farms page")
            none.setEnabled(False)
            menu.addAction(none)
        elif running:
            hint = Action(FIF.INFO, "Stop the farm to change another account's settings")
            hint.setEnabled(False)
            menu.addAction(hint)
        menu.addSeparator()
        farms = Action(FIF.APPLICATION, "Farms and accounts")
        farms.triggered.connect(lambda _=False: self.show_page("Farms"))
        menu.addAction(farms)
        nav = self.profile_nav
        menu.exec(nav.mapToGlobal(nav.rect().topRight()), aniType=MenuAnimationType.PULL_UP)

    def _unpick_profile_nav(self) -> None:
        page = self.stackedWidget.currentWidget()
        if page is not None and page.objectName():
            self.navigationInterface.setCurrentItem(page.objectName())

    def _pick_profile(self, name: str) -> None:
        """Show (and change) profile ``name``'s settings. Starting the farm
        still puts in place the profile of the account the game shows."""
        if self._running() or name == self.config.profiles.active:
            return
        self._use_profile(name)
        (self.hub or self).refresh_farm_pages()
        notice(InfoBarIcon.SUCCESS, f"{name}'s settings", "Changes now go to this account. When the farm "
               "starts, the bot uses the settings of the account the game shows." if instances.detect_accounts()
               else "This farm plays with these settings.", duration=6000, parent=self)

    def _switch_list_seen(self, names: list[str], whole: bool = False, full: set[str] | None = None) -> None:
        """The bot read this farm's Switch ID list: kept (the Farms page lists
        them under the farm), in the list's order. Read ``whole``: it
        replaces the one kept; else the ones seen now come first, the rest
        (further down, not scrolled to) after. ``full``: this run's full
        accounts (marked on the page)."""
        from farmbot.tasks.switch_account import simple

        if full is not None and full != self.full_accounts:
            self.full_accounts = set(full)
            (self.hub or self).refresh_farm_pages()
        old = self.config.profiles.switch_list
        now = {simple(n) for n in names}
        merged = list(names) if whole else [*names, *(n for n in old if simple(n) not in now)]
        if merged == old:
            return
        self._flush_save()
        self.config.profiles.switch_list = merged
        accounts.save_active(self.config, self.config_path)
        (self.hub or self).refresh_farm_pages()

    def _account_from_bot(self, mask: np.ndarray | None, picture: np.ndarray | None = None,
                          card: tuple | None = None, create: bool = True, tag: str = "",
                          ask: bool = False) -> str | None:
        """Bot thread: the profile for the account with this name (switched
        to on the window's thread, which owns the settings). ``card``: just
        switched to with a Switch ID card (the profile its Supercell ID loaded
        before, its name, its Supercell ID's key, the other cards' keys);
        ``create`` off: only a profile the name plainly is; ``tag``, ``ask``:
        its player tag, or that it can be read (:func:`accounts.for_account`)."""
        box: dict[str, str | None] = {}
        done = threading.Event()
        self.events.put(("account", (mask, box, done, picture, card, create, tag, ask)))
        while not done.wait(ACCOUNT_POLL):
            if self.stop_event is None or self.stop_event.is_set():
                return None
        return box.get("name")

    def _rename_profile(self, old: str, new: str) -> str | None:
        """Rename profile ``old`` to ``new`` in every farm's settings that
        use it. The new name, or None if it couldn't be renamed."""
        hub = self.hub or self
        for window in hub.farm_windows().values():
            window._flush_save()
        try:
            new = self.profiles.rename(old, new)
        except (OSError, ValueError) as exc:
            log.info("Couldn't rename profile %s to %s: %s", old, new, exc)
            return None
        _history_kept(lambda file: snapshots.rename(file, old, new), self.config_path)

        def renamed(config: Config) -> None:
            if config.profiles.active == old:
                config.profiles.active = new
            if config.profiles.default == old:
                config.profiles.default = new

        for n in instances.numbers():
            hub.edit_farm(n, renamed)
        hub.rebuild_farm_pages()
        log.info("Renamed profile %s to %s (the account's name)", old, new)
        notice(InfoBarIcon.SUCCESS, "Account named", f"{old} is now {new}, after the account's name.",
               duration=6000, parent=self)
        return new

    def _account_seen(self, mask: np.ndarray | None, picture: np.ndarray | None = None,
                      card: tuple | None = None, create: bool = True, tag: str = "", ask: bool = False) -> str | None:
        if self.save_timer.isActive():
            self.save_timer.stop()
            self._autosave()
        try:
            namer = accounts.namer_for(picture)
            if card is not None:
                name, made = accounts.for_card(self.profiles, self.config, mask, card[0], card[1], namer, *card[2:],
                                               tag=tag, ask=ask)
            elif mask is None and not tag:
                return None
            else:
                name, made = accounts.for_account(self.profiles, self.config, mask, namer, create, tag, ask)
        except (OSError, ValueError) as exc:
            log.warning("Couldn't pick a profile: %s", exc)
            return None
        if name is None or name == accounts.ASK:
            return name
        if not made and mask is not None and name not in self._names_read_again:
            # Made while its name couldn't be read ("Account 1"): read again,
            # once a session, and named after the account if that works.
            self._names_read_again.add(name)
            new = accounts.read_later(self.profiles, name, mask, namer)
            if new is not None:
                name = self._rename_profile(name, new) or name
        if made:
            starred = self.config.profiles.default
            known = starred and self.profiles.path(starred).is_file()
            source = f"{starred}'s settings" if known else "the settings in use"
            notice(InfoBarIcon.SUCCESS, "New account", f"Made the profile {name} for it, from {source}. "
                   "Manage accounts on the Farms page.", duration=8000,
                   parent=self)
        if name != self.config.profiles.active:
            self._use_profile(name)
        else:
            self._show_profiles()
        self._say_copies(name)
        return name

    def _say_copies(self, name: str) -> None:
        """Once a session: other profiles that look made for the same account
        (up to 1.15 one could get several). Said, never deleted here: only
        the player knows whether they're one account."""
        if name in self._copies_said:
            return
        self._copies_said.add(name)
        copies = self.profiles.copies(name)
        if copies:
            log.info("Profile %s is the one in use; these look like copies of it: %s", name, ", ".join(copies))
            notice(InfoBarIcon.INFORMATION, "Profiles for one account?", f"{', '.join(copies)} may be the same account as "
                   f"{name}, which this farm uses. If so, you can delete the others on the Farms page.",
                   duration=12000, parent=self)

    def _open_history_file(self) -> None:
        import os

        path = instances.resolve(self.config, self.config.bot.history) if self.config.bot.history else None
        if not path or not path.is_file():
            notice(InfoBarIcon.WARNING, "No history yet", "The file appears after the first attack.", duration=4000,
                   parent=self)
            return
        os.startfile(str(path.resolve()))  # Windows: opens with the default app for .csv

    def _plans_card(self, group) -> None:
        """Upgrade plans by Town Hall level (``upgrade.plans``): the picks
        above kept for a level, used in their place while the village is at
        it (``farmbot/thplans.py``)."""
        from farmbot import thplans

        level = ComboBox()
        level.addItems([f"Town Hall {n}" for n in thplans.LEVELS])
        level.setMinimumWidth(130)
        keep = PushButton(FIF.SAVE, "Keep the picks")
        remove = PushButton(FIF.DELETE, "Remove")
        held = {"plans": {}}
        callbacks: list = []
        intro = ("Save the picks above as a Town Hall level's plan. It's used while your village is at that level.")

        def chosen() -> int:
            return level.currentIndex() + thplans.LEVELS.start

        def show() -> None:
            plans = held["plans"]
            village = self.current_village()
            now = village.town_hall if village is not None else None
            lines = [f"TH {lv}{' (now)' if now and int(lv) == now else ''}: {thplans.describe(plan)}"
                     for lv, plan in plans.items()]
            # Each part in the window's language: the joined text is none the catalog has.
            card.help_text = tr(intro) + ("\n" + "\n".join(lines) if lines else tr("\nNo plans yet."))
            card.setContent(card.help_text)
            remove.setEnabled(str(chosen()) in plans)

        def set_plans(value) -> None:
            held["plans"] = thplans.clean(value)
            show()

        def changed() -> None:
            show()
            for cb in callbacks:
                cb()

        def keep_picks() -> None:
            only, research = self.bindings["upgrade.only"].get(), self.bindings["upgrade.research_only"].get()
            held["plans"] = thplans.with_plan(held["plans"], chosen(), only, research)
            changed()

        def remove_plan() -> None:
            before, account = held["plans"], self.config.profiles.active
            held["plans"] = thplans.with_plan(held["plans"], chosen(), [], [])
            changed()

            def undo() -> None:
                if self.config.profiles.active == account:
                    held["plans"] = before
                    changed()

            undo_notice("Plan removed", undo, self)

        keep.clicked.connect(keep_picks)
        remove.clicked.connect(remove_plan)
        level.currentIndexChanged.connect(lambda *_: show())
        card = self._card(group, "upgrade.plans", FIF.CALENDAR, "Plans by Town Hall level", intro,
                          level, keep, remove)
        village = self.current_village()
        if village is not None and village.town_hall in thplans.LEVELS:
            level.setCurrentIndex(village.town_hall - thplans.LEVELS.start)  # (the village's level first)
        self._bind("upgrade.plans", Binding(lambda: dict(held["plans"]), set_plans, callbacks.append,
                                            [level, keep, remove]))
        show()

    # ------------------------------------------------------------ attack setups
    def _setups_file(self) -> Path:
        from farmbot import setups

        return setups.path_for(self.config_path)

    def _show_setups(self, current: str = "") -> None:
        from farmbot import setups, strategies

        names = self._setup_names()
        fights = self._fight_names()
        for choice in self.fight_choices:
            choice.refill(fights)
        self.setup_name.clear()
        self.setup_name.addItems(names)
        self.setup_name.setText(current)

    def _save_setup(self) -> None:
        from farmbot import setups

        if not self._autosave():
            notice(InfoBarIcon.ERROR, "Not saved", "A setting has a mistake: fix the red text first.",
                   duration=4000, parent=self)
            return
        try:
            name = setups.save(self._setups_file(), self.setup_name.text(), self.config.attack)
        except (ValueError, OSError) as exc:
            notice(InfoBarIcon.WARNING, "Not saved", str(exc).capitalize(), duration=4000, parent=self)
            return
        self._show_setups(name)
        notice(InfoBarIcon.SUCCESS, "Setup saved", f"\"{name}\" can be loaded again from here.", duration=3000,
               parent=self)

    def _load_setup(self) -> None:
        from farmbot import setups, strategies
        from farmbot.config import Config

        name = self.setup_name.text().strip()
        builtin = strategies.named(name)
        if builtin is not None:
            self._load_strategy(builtin)
            return
        data = setups.load_all(self._setups_file()).get(name)
        if data is None:
            notice(InfoBarIcon.WARNING, "No such setup", "Pick a saved setup from the list first.", duration=3000,
                   parent=self)
            return
        try:
            theirs = setups.attack_of(data)
        except (ValueError, TypeError) as exc:
            notice(InfoBarIcon.ERROR, "Can't load it", str(exc), duration=5000, parent=self)
            return
        from farmbot.config import clean_army

        self._autosave()  # (the tab as shown; a mistake in it stays to be fixed)
        new = copy.deepcopy(self.config)
        for path in form_values(Config()):  # the attack settings on the window, and the army (kept by the setup too)
            if path.startswith("attack."):
                key = path.split(".", 1)[1]
                setattr(new.attack, key, copy.deepcopy(getattr(theirs, key)))
        new.attack.army, new.attack.army_name = clean_army(theirs.army), theirs.army_name
        if self._review_and_apply(f"Load \"{name}\"?", f'Loaded setup "{name}"', new):
            notice(InfoBarIcon.SUCCESS, "Setup loaded", f"The attack settings are now \"{name}\"'s.", duration=3000,
                   parent=self)

    def _copy_share_code(self) -> None:
        from farmbot import sharing

        if not self._autosave():
            notice(InfoBarIcon.ERROR, "Not copied", "A setting has a mistake: fix the red text first.",
                   duration=4000, parent=self)
            return
        part = "all" if self.share_part.currentIndex() == 1 else "attack"
        QApplication.clipboard().setText(sharing.make_code(self.config, part, self.setup_name.text()))
        notice(InfoBarIcon.SUCCESS, "Code copied", "Paste it in Discord; whoever copies it can load it with "
               "Paste code.", duration=4000, parent=self)

    def _paste_share_code(self) -> None:
        from farmbot import sharing

        self._autosave()  # (the settings as shown; a mistake in them stays to be fixed)
        try:
            shared = sharing.read_code(QApplication.clipboard().text())
            shown = sharing.applied(self.config, shared)
        except ValueError as exc:
            notice(InfoBarIcon.WARNING, "Can't load it", str(exc).capitalize(), duration=6000, parent=self)
            return
        label = f'Pasted code "{shared.name}"' if shared.name else "Pasted code"
        if self._review_and_apply("Load this share code?", label, shown):
            self._list_code_army(shared)
            notice(InfoBarIcon.SUCCESS, "Code loaded", "The settings are now the code's. History undoes it.",
                   duration=4000, parent=self)

    def _show_settings_history(self) -> None:
        """The copies, pastes and setup loads of the last week, to undo one."""
        self._flush_save()
        box = HistoryDialog(snapshots.load(snapshots.path_for(self.config_path), self.config.profiles.active or ""),
                            self)
        if box.exec() and box.chosen is not None:
            self._restore(box.chosen)

    def _restore(self, snap: snapshots.Snapshot) -> bool:
        """The settings ``snap`` kept, put back (reviewed first). True once done."""
        self._autosave()  # (the settings as shown; a mistake in them stays to be fixed)
        try:
            new, skipped = snapshots.restored(self.config, snap)
        except ValueError as exc:
            notice(InfoBarIcon.WARNING, "Can't restore it", str(exc).capitalize(), duration=6000, parent=self)
            return False
        if skipped:
            log.info("Restore of %r: %s not put back (gone or changed since)", snap.label, ", ".join(skipped))
        if not self._review_and_apply("Restore these settings?", f"Restored {snap.label}", new):
            return False
        notice(InfoBarIcon.SUCCESS, "Restored", "Some settings couldn't be restored: they've changed since."
               if skipped else "The settings are back as they were.", duration=4000, parent=self)
        return True

    def _review_and_apply(self, title: str, label: str, new: Config, brings: tuple[str, list] | None = None) -> bool:
        """The settings ``new`` would change, shown in the Review window; on
        Apply, the old values kept a week (History) and the new ones put in.
        True once applied. ``brings``: a built-in setup's name and its army,
        put in too if its switch in the window is left on."""
        from farmbot import army

        changed = snapshots.changes(self.config, new)
        wanted = new.attack.army if any(c.path == "attack.army" for c in changed) else []
        if brings is not None:
            wanted = brings[1]
        kept, problems = self._army_fit(wanted)
        picked = self._picked_army() if brings is not None else ""
        box = ReviewDialog(title, review_rows(changed, self.cards, self.config, new), wanted or None,
                           army.short_of(wanted, kept) if wanted else set(),
                           [_army_problem(line) for line in problems], self.library().root, self,
                           brings=brings[1] if brings is not None else None, recipe=self.config.attack.recipe,
                           **({"picked": picked} if picked else {}))
        if not box.exec():
            return False
        if brings is not None and box.use_army is not None and box.use_army.isChecked():
            new.attack.army_name, new.attack.army = brings[0], copy.deepcopy(brings[1])
            changed = snapshots.changes(self.config, new)
        if not changed:
            return False
        self._apply_changes(label, new, changed)
        return True

    def _apply_changes(self, label: str, new: Config, changed: list) -> None:
        """The settings ``changed`` (``snapshots.changes``) given ``new``'s
        values, the old ones kept a week (History: ``label``)."""
        if not changed:
            return
        try:
            snapshots.record(snapshots.path_for(self.config_path), self.config.profiles.active or "", label, changed)
        except OSError:
            log.warning("Settings history not saved", exc_info=True)
            notice(InfoBarIcon.WARNING, "No undo saved", "The settings history couldn't be written, so History "
                   "can't undo this one.", duration=6000, parent=self)
        values = form_values(new)
        for change in changed:
            section, key = change.path.split(".", 1)
            if change.path in BY_PATH and change.path in values:
                self._set_value(change.path, values[change.path])
            else:  # (not on the window: kept in the settings file)
                setattr(getattr(self.config, section), key, copy.deepcopy(getattr(getattr(new, section), key)))
        self._show_army()
        self._changed()

    # The army (attack.army): read from the game, shown, checked against the account a code is loaded on.
    def _army_fit(self, wanted: list) -> tuple[list, list[str]]:
        """``army.fit`` for the account in use: the army it can take, and
        what of ``wanted`` it can't (lines: none for an empty army), with
        what the bot can't pick for want of a picture."""
        from farmbot import army
        from farmbot.tasks import army as army_reading

        if not wanted:
            return [], []
        root = self.library().root
        return army.fit(wanted, self._army_have(), lambda unit: army_reading.has_picture(unit, root))

    def _army_have(self):
        """What the account in use has unlocked and its army space (``army.Have``)."""
        from farmbot import army, armydata

        profile = self.config.profiles.active or None
        try:
            return armydata.have(self.village_file(profile), self.army_file(profile))
        except Exception:  # no farm folder yet
            log.debug("No village data to check the army with", exc_info=True)
            return army.Have(None, None)

    def _show_army(self) -> None:
        """The Army card: attack.army as a short list, or what an empty one
        means (with army.ENABLED off, only there for a built-in setup's army;
        on, it's the list of armies: _show_army_list)."""
        from farmbot import army, strategies

        card = getattr(self, "army_card", None)
        if card is None:  # (the Attack tab isn't built yet: shown when it is)
            return
        if army.ENABLED:
            self._show_army_list(card)
            return
        wanted = strategies.army_in_use(self.config.attack)
        summary = army.describe(wanted) if wanted else ""
        strategy = strategies.bringing(self.config.attack)
        if strategy is not None:
            summary = f"{strategy.name}: {summary}"
        card.setVisible(bool(wanted))
        card.contentLabel.setText(f"{summary}\nThe Army recipe above isn't used while an army is set." if summary
                                  else "None: the army is left as it is (or the recipe above makes it)")
        if "attack.recipe" in self.bindings:  # (greyed: an army set wins over it)
            self.bindings["attack.recipe"].enable(not wanted)
        card._fit_soon()

    # The list of armies (farmbot/armylist.py), while army.ENABLED.
    def _armies(self) -> dict:
        from farmbot import armylist

        return armylist.load(armylist.path_for(self.config_path))

    def _save_armies(self, data: dict) -> bool:
        from farmbot import armylist

        try:
            armylist.save(armylist.path_for(self.config_path), data)
        except OSError as exc:
            log.warning("The army list wasn't saved: %s", exc)
            notice(InfoBarIcon.WARNING, "Army list not saved", str(exc), duration=6000, parent=self)
            return False
        return True

    def _picked_army(self) -> str:
        """The army picked for this account that isn't a built-in setup's ("" if none)."""
        from farmbot import strategies

        attack = self.config.attack
        if not strategies.army_in_use(attack) or strategies.bringing(attack) is not None:
            return ""
        return attack.army_name or tr("Unsaved army")

    def _adopt_army(self) -> None:
        """Settings from before the list: their recipe's name and army put in it (once)."""
        from farmbot import army, armylist

        attack = self.config.attack
        if army.ENABLED and (attack.recipe or attack.army and not attack.army_name):
            data = self._armies()
            if armylist.adopt(data, self.config.profiles.active or "", attack):
                self._save_armies(data)

    def _built_in_armies(self) -> list[tuple[str, list]]:
        """The built-in strategies' armies for this account's Town Hall (every one until it's known),
        sized to its camps; not one whose main troop isn't unlocked."""
        from farmbot import strategies

        village, have = self.current_village(), self._army_have()
        level = village.town_hall if village is not None else None
        found = [(s.name, strategies.army_for(s, have)) for s in strategies.ordered(level)
                 if not level or level in s.levels]
        return [(name, entries) for name, entries in found if entries]

    def _show_army_list(self, card) -> None:
        """The dropdown filled in again, the army in the settings picked in it, and what's in it."""
        from farmbot import armydata, armylist

        profile = self.config.profiles.active or ""
        attack = dataclasses.replace(self.config.attack, recipe=str(self._value("attack.recipe") or "").strip())
        data = self._armies()
        now = armylist.picked(data, profile, attack)
        try:
            had = armydata.own(self.army_file(profile or None))
        except Exception:  # no farm folder yet
            had = []
        found = armylist.choices(data, profile, self._built_in_armies(), had)
        at = next((i for i, c in enumerate(found) if (c.kind, c.name) == (now.kind, now.name)), None)
        if at is None:
            at = len(found)
            found.append(now)
        found[at] = now
        self._army_choices = found
        box = self.army_choice
        box.blockSignals(True)
        box.clear()
        for choice in found:
            box.addItem(army_label(choice))
        box.setCurrentIndex(at)
        box.blockSignals(False)
        self.save_army_button.setVisible(now.kind == "unsaved")
        for button in (self.rename_army_button, self.delete_army_button):
            button.setVisible(now.kind == "army")
        card.help_text = army_about(now)  # (what it goes back to after a mistake is put right)
        card.setContent(card.help_text)
        card._place_controls()  # (fewer or more buttons than for the army before)
        card._fit_soon()

    def _pick_army(self, *_) -> None:
        """An army picked in the list: the bot makes it at its next visit home."""
        from farmbot import army

        at = self.army_choice.currentIndex()
        if self._loading or not 0 <= at < len(self._army_choices):
            return
        choice = self._army_choices[at]
        self._use_army(choice)
        if choice.kind in ("army", "unsaved"):  # (the others are this account's own, or sized to it)
            _, problems = self._army_fit(choice.army or [])
            problems = [line for line in problems if line not in (army.NOT_READ, army.SPACE_NOT_SEEN)]
            if problems:
                notice(InfoBarIcon.WARNING, "This account can't take the whole army",
                       "\n".join(_army_problem(line) for line in problems), duration=10000, parent=self)

    def _use_army(self, choice) -> None:
        from farmbot import armylist

        armylist.apply(self.config.attack, choice)
        self._set_value("attack.recipe", self.config.attack.recipe)
        self._show_army()
        self._changed()

    def _add_army(self, name: str, entries: list) -> str:
        """``entries`` in the list (once) and picked; the name they have there."""
        from farmbot import armylist

        data = self._armies()
        name = armylist.keep(data, name, entries)
        self._save_armies(data)
        self._use_army(armylist.Choice("army", name, entries))
        return name

    def _save_army(self) -> None:
        """The unsaved army picked now, kept in the list."""
        from farmbot import armylist

        attack = self.config.attack
        if attack.army:
            self._add_army(attack.army_name or armylist.DEFAULT_NAME, attack.army)

    def _rename_army(self) -> None:
        from farmbot import armylist

        old = self.config.attack.army_name
        box = NameDialog("Rename this army", old, self)
        if not box.exec() or box.edit.text().strip() == old:
            return
        data = self._armies()
        try:
            new = armylist.rename(data, old, box.edit.text())
        except ValueError as exc:
            notice(InfoBarIcon.WARNING, "Not renamed", str(exc).capitalize(), duration=4000, parent=self)
            return
        if self._save_armies(data):
            self.config.attack.army_name = new
            self._show_army()
            self._changed()

    def _delete_army(self) -> None:
        """The picked army off the list (Undo puts it back). It stays the account's army until another is picked."""
        name = self.config.attack.army_name
        data = self._armies()
        entries = data["armies"].pop(name, None)
        if entries is None or not self._save_armies(data):
            return
        self._show_army()

        def back() -> None:
            now = self._armies()
            now["armies"].setdefault(name, entries)
            self._save_armies(now)
            self._show_army()

        undo_notice(f'"{name}" deleted', back, self)

    def _copy_army_code(self) -> None:
        from farmbot import sharing

        at = self.army_choice.currentIndex()
        choice = self._army_choices[at] if 0 <= at < len(self._army_choices) else None
        if choice is None or choice.kind == "none":
            notice(InfoBarIcon.WARNING, "Not copied", "Pick an army first.", duration=4000, parent=self)
        elif not choice.army:
            notice(InfoBarIcon.WARNING, "Not copied", "Its troops aren't known: press Read my saved recipes first.",
                   duration=5000, parent=self)
        else:
            theirs = copy.deepcopy(self.config)
            theirs.attack.army, theirs.attack.army_name = copy.deepcopy(choice.army), choice.name
            QApplication.clipboard().setText(sharing.make_code(theirs, "army", choice.name))
            notice(InfoBarIcon.SUCCESS, "Code copied", "Paste it in Discord; whoever copies it can add the army with "
                   "Paste army code.", duration=4000, parent=self)

    def _paste_army_code(self) -> None:
        """The army of a share code (of any kind): shown, then added to the list and picked. Nothing else of the code."""
        from farmbot import army, sharing

        try:
            found = sharing.army_of(sharing.read_code(QApplication.clipboard().text()))
        except ValueError as exc:
            said = str(exc)
            notice(InfoBarIcon.WARNING, "Can't load it", said[:1].upper() + said[1:], duration=6000, parent=self)
            return
        if found is None:
            notice(InfoBarIcon.WARNING, "Can't load it", "That code has no army in it.", duration=5000, parent=self)
            return
        name, entries = found
        said = army.describe(entries)
        _, problems = self._army_fit(entries)
        if problems:
            said += "\n\n" + tr("This account can't take the whole army:\n") + "\n".join(
                f"  • {_army_problem(line)}" for line in problems)
        box = Confirm(f'Use the army "{name}"?', said, self)
        box.yesButton.setText("Use it")
        if box.exec():
            name = self._add_army(name, entries)
            notice(InfoBarIcon.SUCCESS, "Army added", f'The bot makes "{name}" your army at its next visit home.',
                   duration=4000, parent=self)

    def _list_code_army(self, shared) -> None:
        """A share code loaded on the Attacking tab: the army or the recipe's name it carried, in the list too."""
        from farmbot import army, armylist, sharing, strategies

        if not army.ENABLED:
            return
        attack, data = self.config.attack, self._armies()
        found = sharing.army_of(shared)
        if found is not None and attack.army == found[1] and strategies.bringing(attack) is None:
            attack.army_name = armylist.keep(data, found[0], found[1])
        elif shared.settings.get("attack", {}).get("recipe"):
            armylist.note_recipe(data, self.config.profiles.active or "", shared.settings["attack"]["recipe"])
        else:
            return
        self._save_armies(data)
        self._show_army()
        self._changed()

    def _read_my_recipes(self) -> None:
        """The game's saved recipes read into the list, the farm stopped and
        the game open on the village (nothing is started, used or changed)."""
        if self._running():
            notice(InfoBarIcon.WARNING, "Army", "Stop the farm first, then read your saved recipes", duration=5000,
                   parent=self)
            return
        profile = self.config.profiles.active or ""
        picture = self.profiles.mask(profile) if profile else None
        self._army_busy(True)

        def work() -> None:
            read = None
            try:
                game = self._army_game()
                read, said = ((None, "Start the game on this account first") if game is None
                              else self._read_recipes_in(game, profile, picture))
            except Exception as exc:  # noqa: BLE001 - said in the window
                log.warning("Couldn't read the saved recipes: %s", diag.failure(exc))
                diag.traceback_to_file(log, exc)
                said = f"Couldn't read the saved recipes: {exc}"
            self.events.put(("call", lambda: self._recipes_read(profile, read, said)))

        self._spawn(work)

    @staticmethod
    def _read_recipes_in(game, profile: str = "", picture: np.ndarray | None = None) -> tuple[list | None, str]:
        """The saved recipes (``recipes.read_recipes``), or why they weren't read."""
        from farmbot.tasks import recipes

        said = _not_on_account(game, profile, picture)
        if said:
            return None, said
        read = recipes.read_recipes(game)
        return read, "" if read is not None else "Your saved recipes couldn't be read: the log says why"

    def _recipes_read(self, profile: str, read: list | None, said: str) -> None:
        """The recipes read: listed for ``profile`` in place of the ones before; not read, nothing changes."""
        from datetime import date

        from farmbot import armylist

        self._army_busy(False)
        if read is None:
            log.warning("Read my saved recipes (profile %s): %s", profile or "-", said)
            notice(InfoBarIcon.WARNING, "Army", said, duration=6000, parent=self)
            return
        data = self._armies()
        shown = (self.config.profiles.active or "") == profile
        picked = str(self._value("attack.recipe") or "").strip() if shown else ""
        # (another account shown since: a name its settings may use stays, as one not read)
        waiting = [] if shown else [name for name, army_, unread in data["recipes"].get(profile, {}).get("list", [])
                                    if army_ is None and not unread]
        armylist.set_recipes(data, profile, read, [picked] if picked else waiting, date.today())
        if not self._save_armies(data):
            return
        self._show_army()
        count, unread = len(read), sum(1 for _, _, wrong in read if wrong)
        text = f"{count} saved recipes are in the list now." if count else "There are no saved recipes in the game."
        if unread:
            text = tr(text) + " " + tr(f"The troops of {unread} couldn't be read: the bot can still use them.")
        notice(InfoBarIcon.SUCCESS, "Army", text, duration=6000, parent=self)

    def _army_busy(self, on: bool) -> None:
        """While the game is read with the farm stopped: no other read, and Start waits."""
        self._army_reading = on
        for name in ("read_army_button", "read_recipes_button"):
            if hasattr(self, name):
                getattr(self, name).setEnabled(not on)

    def _take_army(self, read: list) -> None:
        """An army read in the game: in the list, and attack.army from now on (saved)."""
        from farmbot import armylist
        from farmbot.config import clean_army

        entries = clean_army(read)
        if entries:
            self._add_army(armylist.DEFAULT_NAME, entries)

    def _clear_army(self) -> None:
        def give(army: list, name: str) -> None:
            self.config.attack.army, self.config.attack.army_name = army, name
            self._show_army()
            self._changed()

        before, name = self.config.attack.army, self.config.attack.army_name
        account = self.config.profiles.active
        give([], "")
        if before:
            undo_notice("Army cleared", lambda: self.config.profiles.active == account and give(before, name), self)

    def _watch_army_file(self) -> Path | None:
        """The army file of the account in use, looked at once so only a
        newer army in it is taken (None: no farm folder yet)."""
        from farmbot import armydata

        try:
            path = self.army_file(self.config.profiles.active or None)
        except Exception:  # no farm folder yet
            return None
        if path not in self._army_seen:
            self._army_seen[path] = (_stamp(path), armydata.load(path).get("army"))
        return path

    def _look_for_read_army(self) -> None:
        """Each second: an army the bot read (its army file newer, with
        another army in it, or the one asked for) goes in attack.army."""
        from farmbot import armydata

        path = self._watch_army_file()
        if path is None:
            return
        stamp, before = self._army_seen[path]
        now = _stamp(path)
        if now != stamp:
            read = armydata.load(path).get("army")
            self._army_seen[path] = (now, read)
            if isinstance(read, list) and (read != before or path in self._army_asked):
                self._army_asked.discard(path)
                self._take_army(read)
        if path in self._army_asked and (self.config.profiles.active or "") not in self.read_army:
            if _stamp(path) != self._army_seen[path][0]:
                return  # (just written: taken at the next look)
            self._army_asked.discard(path)  # the bot read nothing (it said why in the log)
            notice(InfoBarIcon.WARNING, "Army", "The bot couldn't read your army: the log says why", duration=6000,
                   parent=self)

    def _read_my_army(self) -> None:
        """Read my army from the game. A farm playing: its bot reads it at
        this profile's next visit home. Stopped: read now, from the game as
        it is (the emulator and the game must be open on the village, on this
        profile's account: nothing is started, set up or closed)."""
        profile = self.config.profiles.active or ""
        path = self.army_file(profile or None)
        if self._running():
            self.read_army.add(profile)
            self._army_asked.add(path)
            notice(InfoBarIcon.INFORMATION, "Army", "The bot reads it on its next visit home", duration=4000,
                   parent=self)
            return
        self._army_busy(True)
        picture = self.profiles.mask(profile) if profile else None

        def work() -> None:
            try:
                game = self._army_game()
                said = ("Start the game on this account first" if game is None
                        else self._read_army_in(game, path, profile, picture))
            except Exception as exc:  # noqa: BLE001 - said in the window
                log.warning("Couldn't read the army: %s", diag.failure(exc))
                diag.traceback_to_file(log, exc)
                said = f"Couldn't read the army: {exc}"
            self.events.put(("call", lambda: self._army_read(path, profile, picture is None, said)))

        self._spawn(work)

    def _army_device(self):
        """This farm's emulator as it is now, by ADB (None: it isn't open,
        or doesn't answer). Only connected to: never started, set up,
        restarted or closed, whatever its settings."""
        from farmbot import bluestacks, open_now
        from farmbot.device import AdbDevice, DeviceError

        cfg = self.config.device
        if cfg.mode in EMULATORS:
            found = [c for c in open_now.open_choices() if open_now.open_farms({self.farm: cfg}, [c])]
            if not found or found[0].port is None:
                return None
            serial, adb = f"127.0.0.1:{found[0].port}", self._emulator_adb(found[0])
        else:
            serial = cfg.serial
            adb = bluestacks.adb_program(cfg, bluestacks.find_install() if cfg.adb_path in ("", "adb") else None)
        device = AdbDevice(serial, adb)
        try:
            device.connect()
            device.shell("echo", "ok")
        except DeviceError as exc:
            log.info("Read my army: %s doesn't answer (%s)", serial, exc)
            return None
        return device

    def _emulator_adb(self, choice) -> str:
        """The adb that comes with the emulator ``choice`` is in (the one the
        farm uses), or the configured one."""
        from farmbot import bluestacks, ldplayer, mumu

        cfg = self.config.device
        if choice.mode == "ldplayer":
            install = next((i for i in ldplayer.find_installs() if i.name == choice.install), None)
        elif choice.mode == "mumu":
            install = mumu.find_install()
        else:
            return bluestacks.adb_program(cfg, bluestacks.find_install())
        return str(install.adb) if install is not None and install.adb.is_file() else (cfg.adb_path or "adb")

    def _army_game(self):
        """The game on this farm's emulator as it is now, for reading the
        army while the farm is stopped (None: the emulator isn't open)."""
        from farmbot.game import Game
        from farmbot.vision import Vision

        device = self._army_device()
        if device is None:
            return None
        cfg = self.config.device
        game = Game(device, Vision(self.library(), self.config.bot.threshold), ui_scale=cfg.ui_scale,
                    window_scale=cfg.window_scale, picture_scales=cfg.picture_scales)
        game.package = cfg.package
        return game

    @staticmethod
    def _read_army_in(game, path: Path, profile: str = "", picture: np.ndarray | None = None) -> str | None:
        """My Army read and kept in ``path``, with the game on the village
        and, when the profile has a picture of its name, on that account
        (None), or what stopped it. Only the army window is tapped."""
        from datetime import date

        from farmbot import armydata
        from farmbot.tasks import army as army_reading, clan

        said = _not_on_account(game, profile, picture)
        if said:
            return said
        if clan._open_army(game) is None:
            return "The army window didn't open: try again"
        try:
            read, space = army_reading.read_army(game)
        except army_reading.ArmyReadError as exc:
            return f"Couldn't read the army: {exc}"
        finally:
            clan._close_army(game)
        armydata.save(path, army=read, space=space, today=date.today())
        return None

    def _army_read(self, path: Path, profile: str, unchecked: bool, said: str | None) -> None:
        """A read done while the farm was stopped: shown, or why not
        (``unchecked``: the profile has no picture to tell its account by)."""
        from farmbot import armydata

        self._army_busy(False)
        if said:
            log.warning("Read my army (profile %s): %s", profile or "-", said)  # (the notice goes in seconds)
            notice(InfoBarIcon.WARNING, "Army", said, duration=6000, parent=self)
            return
        self.read_army.discard(profile)  # (asked of a farm since stopped: read now)
        self._army_asked.discard(path)
        read = armydata.load(path).get("army")
        if not isinstance(read, list):
            return
        if (self.config.profiles.active or "") == profile:  # (another shown now: taken when it is again)
            self._army_seen[path] = (_stamp(path), read)
            self._take_army(read)
        if profile and unchecked:
            notice(InfoBarIcon.SUCCESS, "Army", f"Read for profile {profile} and kept (it has no name picture to "
                   "check the account by)", duration=6000, parent=self)
        else:
            notice(InfoBarIcon.SUCCESS, "Army", "Read: it's in the list and picked now", duration=4000, parent=self)

    def _load_strategy(self, strategy) -> None:
        """A built-in strategy: its settings over the tab's as they are now,
        and its army if it brings one and it's wanted. Another built-in
        strategy's army goes (it doesn't suit these settings)."""
        from farmbot import strategies
        from farmbot.config import Config

        self._autosave()  # (the tab as shown; a mistake in it stays to be fixed)
        theirs = strategies.applied(self.config.attack, strategy)
        new = copy.deepcopy(self.config)
        for path in strategy.settings:  # (star_focus and the like too: not on the window, kept in the file)
            setattr(new.attack, path, copy.deepcopy(getattr(theirs, path)))
        if strategies.bringing(new.attack) is not None:
            new.attack.army, new.attack.army_name = [], ""
        army_ = strategies.army_for(strategy, self._army_have())
        if self._review_and_apply(f"Load \"{strategy.name}\"?", f'Loaded setup "{strategy.name}"', new,
                                  brings=(strategy.name, army_) if army_ else None):
            notice(InfoBarIcon.SUCCESS, f"\"{strategy.name}\" loaded", strategy.tip if army_ else strategy.by_hand,
                   duration=15000, parent=self)

    def _delete_setup(self) -> None:
        from farmbot import setups

        name = self.setup_name.text().strip()
        if name not in setups.load_all(self._setups_file()):
            return
        file = self._setups_file()
        kept = setups.load_all(file)[name]
        try:
            setups.delete(file, name)
        except OSError as exc:  # (the file in use, or read-only)
            notice(InfoBarIcon.WARNING, "Not deleted", str(exc), duration=4000, parent=self)
            return
        self._show_setups()
        undo_notice(f'"{name}" deleted', lambda: (setups.put_back(file, name, kept), self._show_setups()), self)

    def _pick_advice(self) -> None:
        found = self.advice
        if found is None:
            return
        added = []
        for path, names in (("upgrade.only", found.picks), ("upgrade.research_only", found.research)):
            if names and path in self.bindings:
                have = list(self.bindings[path].get() or [])
                new = [n for n in names if n not in have]
                if new:
                    self.bindings[path].set(have + new)
                    added += new
        if found.picks and "upgrade.buildings" in self.bindings:
            self.bindings["upgrade.buildings"].set(True)
        if found.research and "upgrade.lab" in self.bindings:
            self.bindings["upgrade.lab"].set(True)
        self._changed()
        notice(InfoBarIcon.SUCCESS, "Picked for the bot", ", ".join(added) + " added below." if added else
               "They were picked already.", duration=4000, parent=self)

    def _copy_error_screen(self) -> None:
        image = self._review("Copy")
        if image is None:
            return
        QApplication.clipboard().setPixmap(to_pixmap(image))
        notice(InfoBarIcon.SUCCESS, "Copied the picture",
               "Just as you checked it. Paste it into the bug report's Screenshots box (Ctrl+V).",
               duration=5000, parent=self)

    def _open_screen(self) -> None:
        import cv2

        from farmbot.game import normalize_screen
        from farmbot.vision import Vision

        path, _ = QFileDialog.getOpenFileName(self, "Open screenshot", "", "Images (*.png *.jpg *.jpeg *.webp *.bmp)")
        if not path:
            return
        image = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            notice(InfoBarIcon.ERROR, "Can't open that file", path, duration=4000, parent=self)
            return
        vision = Vision(self.library(), self.config.bot.threshold)
        self.canvas.set_image(normalize_screen(image, vision, self.config.device.ui_scale))

    def _save_picture(self) -> None:
        crop = self.canvas.crop()
        if crop is None:
            return
        picture = self.selected_picture()
        try:
            path = catalog.save_crop(Path(self.config.bot.templates), picture, crop, self.variant_name.text().strip())
        except OSError as exc:
            notice(InfoBarIcon.ERROR, "Couldn't save", str(exc), duration=4000, parent=self)
            return
        notice(InfoBarIcon.SUCCESS, "Picture saved", f"{picture.title}: COCFARM uses it from now on.", duration=2500,
               parent=self)
        self.canvas.select(None)
        self._refresh_pictures(keep=picture.name)

    def show_onboarding(self) -> None:
        """A new install's guided tour (farmbot/tour.py), until it's finished or skipped."""
        if self.onboarding_dialog is not None or not onboarding.due(self.config_path):
            return
        from farmbot import tour

        tour.show(self, self.tour_step)

    def reopen(self) -> FarmbotWindow:
        """This (main) window made again, e.g. in another language: the new
        one opens where this one was, this one closes. Its tour, if it's not
        done, shows again in the new one past its language step."""
        for attr in ("_wake_server", "_show_server"):
            server = getattr(self, attr, None)
            if server is not None:  # (the new window listens for a second COCFARM instead)
                server.close()
                setattr(self, attr, None)
        before = getattr(self, "_before_tour", None)  # (the size it goes back to after the tour)
        new = FarmbotWindow(str(self.config_path))
        new.tour_step = 1  # (tour.WELCOME: the step after the language)
        new.listen_for_wake()
        new.setGeometry(self.geometry())
        if self.onboarding_dialog is not None:
            # The tour opens in the new window before it shows: no glimpse of the Dashboard behind it.
            new.show_onboarding()
            new.setGeometry(self.geometry())
            if before is not None:
                new._before_tour = before
            self.onboarding_dialog.done_ = True
        new.setWindowOpacity(0.0)
        new.show()  # (shown before this one closes: COCFARM stays open)

        def swapped() -> None:
            if self.onboarding_dialog is not None:
                self.onboarding_dialog.close()
                self.onboarding_dialog = None
            self.close()
            self.deleteLater()

        motion.run(new.setWindowOpacity, motion.MOVE, swapped, new)
        return new

    def _restart_to_update(self) -> None:
        if self._running():  # finish the current step first, like Stop
            self._update_note("Stopping farming first…")
            self.update_button.setEnabled(False)
            self.stop()
            QTimer.singleShot(500, self._restart_to_update)
            return
        others = [n for n in self.children if self.farm_running(n)]
        if others:  # the update restarts COCFARM: every farm stops
            notice(InfoBarIcon.WARNING, "Switch the other farms off first",
                   "Updating restarts COCFARM. Switch farm " + ", ".join(map(str, others))
                   + " off on the Farms page, then press Restart again.", duration=8000, parent=self)
            self.update_button.setEnabled(True)
            return
        from farmbot import update

        try:
            update.install(self.update_staged, version=self.update_release.version)
        except OSError as exc:
            self._update_failed(f"Couldn't start the update: {exc}")
            return
        self.close()
        QApplication.instance().quit()

    def _after_update(self) -> None:
        from farmbot.update import finished_install

        message = finished_install()
        if message:
            notice(InfoBarIcon.SUCCESS if message.startswith("Updated") else InfoBarIcon.WARNING, "Update", message,
                   duration=10000, parent=self)

    def go_to_card(self, card: QWidget) -> bool:
        """Open the page and tab ``card`` is on, the folds it's in, scroll to
        it and outline it. Hidden while a switch is off: the switch instead,
        saying so. False: it's on no page."""
        wanted = card
        while (switch := self._switch_hiding(card)) is not None and switch is not card:
            card = switch
        place = self._place_of(card)
        if place is None:
            return False
        if card is not wanted:
            title = card_title(card)
            notice(InfoBarIcon.INFORMATION, card_title(wanted), f"It shows once this is set: {title}",
                   duration=6000, parent=self)
        page_key, tab = place
        self.show_page(page_key, tab)
        page = self.pages[page_key]
        body = page.tab_pages[tab] if tab is not None else page
        shown = []

        def show() -> None:
            if shown:
                return
            shown.append(True)
            body.ensureWidgetVisible(card, 0, 80)
            _point_at(card)

        folds = _folded_in(card)
        if not folds:
            QTimer.singleShot(80, show)
            return True
        # Folded: scrolled to once the fold has grown (and the page with it), else it's still below the view.
        folds[-1].expandAni.finished.connect(lambda: QTimer.singleShot(60, show), Qt.SingleShotConnection)
        for fold in folds:
            fold.setExpand(True)
        QTimer.singleShot(1500, show)  # (in case the fold doesn't animate)
        return True

    # ------------------------------------------------------------ bot
    def _running(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def start(self, *_, show: bool = True) -> None:
        self.save_timer.stop()
        if not self._running():
            self.full_accounts = set()  # (a new run: they're looked at again)
        if self._running():
            if self.pause_event.is_set():  # Resume
                self.pause_event.clear()
                self._show_pause_button()
                self.start_button.setEnabled(False)
                self._show_status(describe_status("Resuming"))
            return
        if self._army_reading:  # (two would drive the game at once)
            notice(InfoBarIcon.WARNING, "Can't start yet", "Your army is being read from the game: press Start "
                   "again once it's done.", duration=5000, parent=self)
            return
        if not self._autosave():
            if not self.save_failed:
                notice(InfoBarIcon.ERROR, "Can't start yet", "A setting has a mistake: look for the red text, fix it, "
                       "then press Start again.", duration=5000, parent=self)
            else:  # (nothing is red then: the file couldn't be written)
                notice(InfoBarIcon.ERROR, "Can't start yet", "COCFARM couldn't save your settings. Close any program "
                       "that has its files open, and make sure the disk isn't full, then press Start again.",
                       duration=8000, parent=self)
            return
        attacking = not self.config.search.maintain_only
        missing = catalog.missing(self.library(), required_only=True) if attacking else []
        if missing:
            self._pictures_bar(InfoBarIcon.ERROR, "A button picture is missing", "The bot finds buttons by their "
                               "pictures, and can't attack without: " + ", ".join(p.title for p in missing) + ".")
            return
        if attacking and catalog.slow_exit(self.library()):
            self._pictures_bar(InfoBarIcon.INFORMATION, "Tip", "Without the Return Home and Okay pictures the bot closes "
                               "the game to leave each battle, which takes about 30 s longer.")
        if self.config.upgrade.wake_up and self.farm == 1:
            threading.Thread(target=wakeup.cancel, daemon=True, name="wake-up").start()  # (set again on leaving)
        self.stop_event = threading.Event()
        self._stop_when_paused = False
        self.pause_event.clear()
        self._show_pause_button()
        self.session_start = time.monotonic()
        self.thread = self._spawn(self._run_bot, self.stop_event)
        self.problem = None
        self.auto_village = None
        self.run_from, self.stopped_by_you = self.stats["attacks"], False
        self._show_status(describe_status("Starting…"))
        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self._changed(save=False)
        self._show_profiles()  # picked by the bot while it runs
        if show:
            self.show_page("Dashboard")
            self._watch_view()

    def _wake_switched(self, on: bool) -> None:
        """Close between upgrades: on, the emulator is opened by COCFARM (it
        wakes to none otherwise); off, the wake-up set in Windows goes."""
        if on:
            if self.config.device.mode in EMULATORS:
                self._set_value("device.launch_emulator", True)  # (kept for its page if that isn't built)
        else:
            threading.Thread(target=wakeup.cancel, daemon=True, name="wake-up").start()

    def _close_for_wake(self) -> None:
        """Closed between upgrades: the emulator (if COCFARM opens it) and
        COCFARM close, unless another farm still plays."""
        hub = self.hub or self
        if self._running() or any(w._running() for w in hub.farm_windows().values() if w is not self):
            log.info("Close between upgrades: another farm is playing, so COCFARM stays open")
            return
        device = self.config.device

        def close_then_quit() -> None:
            if device.mode in EMULATORS and device.launch_emulator:
                from farmbot.bluestacks import close_emulator

                try:
                    close_emulator(device)
                except Exception as exc:  # noqa: BLE001 - COCFARM closes anyway
                    log.info("Couldn't close the emulator: %s", exc)
            self.events.put(("call", hub.close))

        log.info("Close between upgrades: closing the emulator and COCFARM")
        self._spawn(close_then_quit)

    def start_on_wake(self) -> None:
        """Opened by Windows (Close COCFARM between upgrades): farm 1 starts
        by itself, unless the setting went off meanwhile or it's playing."""
        if self._running():
            return
        if not (self.config.upgrade.wake_up and (self.config.upgrade.enabled or self.config.builder.upgrade)):
            log.info("Opened by Windows, but Close COCFARM between upgrades is off: not starting")
            return
        log.info("Opened by Windows between upgrades: starting")
        self.start()

    def listen_for_wake(self) -> None:
        """A COCFARM opened by Windows while this one is open hands the
        start over to it (one COCFARM, one bot on the emulator). Never keeps
        the window from opening: without Qt's networking (a build missing
        it, as 1.9.0) a second COCFARM just opens beside this one."""
        try:
            from PySide6.QtNetwork import QLocalServer
        except ImportError as exc:
            log.warning("Can't listen for a second COCFARM opening (%s)", exc)
            return

        from farmbot.gui_wake import wake_pipe

        server = QLocalServer(self)
        if not server.listen(wake_pipe()):
            QLocalServer.removeServer(wake_pipe())  # (left by one that crashed)
            server.listen(wake_pipe())

        def came() -> None:
            sock = server.nextPendingConnection()
            if sock is not None:
                sock.disconnected.connect(sock.deleteLater)
                QTimer.singleShot(0, self.start_on_wake)

        server.newConnection.connect(came)
        self._wake_server = server
        self._listen_for_show()

    def _listen_for_show(self) -> None:
        """COCFARM opened again on these settings (a second click on its
        icon): this window comes to the front, and that one closes (two
        would play the same farms)."""
        from PySide6.QtNetwork import QLocalServer

        from farmbot.gui_wake import show_pipe

        name = show_pipe(self.config_path.parent)
        server = QLocalServer(self)
        if not server.listen(name):
            QLocalServer.removeServer(name)  # (left by one that crashed)
            server.listen(name)

        def came() -> None:
            sock = server.nextPendingConnection()
            if sock is not None:
                sock.disconnected.connect(sock.deleteLater)
                log.info("COCFARM was opened again: showing this window instead")
                QTimer.singleShot(0, self.bring_up)

        server.newConnection.connect(came)
        self._show_server = server

    def bring_up(self) -> None:
        """To the front, out of the taskbar if minimised."""
        if self.isMinimized() or not self.isVisible():
            self.showNormal()
        self.raise_()
        self.activateWindow()

    def stop_soon(self) -> None:
        """Switch off (the Farms page's switch, closing a farm's window): stop
        once the current action is done, never in the middle of a battle."""
        if self.stop_event is None or not self._running() or self.stop_event.is_set():
            return
        if self.pause_event.is_set() and self.status_now.state == "paused":  # waiting at a safe point already
            self.stop()
            return
        self._stop_when_paused = True
        if not self.pause_event.is_set():
            self.stop()
        self._show_status(describe_status("Switching off after the current action…"))

    def switching_off(self) -> bool:
        return self._running() and (self._stop_when_paused or bool(self.stop_event and self.stop_event.is_set()))

    def stop_now(self) -> None:
        """Stop straight away (the Farms page's switch, closing a farm's window)."""
        if self.stop_event is None or not self._running() or self.stop_event.is_set():
            return
        if not self.pause_event.is_set():
            self.stop()
        self.stop()

    def stop(self) -> None:
        """First press: pause once the current action is done. Second
        press (the button is red by then): stop now, even mid-battle."""
        if not (self.stop_event and self._running()):
            return
        if not self.pause_event.is_set():
            self.pause_event.set()
            self._show_resume_button()
            self._show_status(describe_status("Pausing after the current action…"))
        else:
            self.stop_event.set()
            self.stopped_by_you = True
            self.stop_button.setEnabled(False)
            self.start_button.setEnabled(False)
            self._show_status(describe_status("Stopping now…"))

    def _pictures_bar(self, icon: InfoBarIcon, title: str, text: str) -> None:
        go = PushButton("Open Pictures")
        bar = notice(icon, title, text, duration=8000, parent=self, button=go)
        go.clicked.connect(lambda: (self.show_page("Settings", "pictures"), bar.close()))

    def _run_bot(self, stop_event: threading.Event) -> None:
        from farmbot.bot import Bot
        from farmbot.bluestacks import (close_emulator, emulator_closed, no_unowned_players,
                                       open_device_retrying, restart_emulator)
        from farmbot.platform import open_device
        from farmbot.game import Game
        from farmbot.vision import TemplateLibrary, Vision

        from farmbot.game import Stopped

        from farmbot import claims
        from farmbot.device import DeviceError

        device_cfg = self.config.device
        if device_cfg.mode == "bluestacks":
            device_cfg = copy.copy(device_cfg)  # keep the claimed binding until this worker exits
        instances.active[self.farm] = device_cfg  # other farms leave its emulator alone
        instance = claims.instance_name(device_cfg)
        instances.hooks[self.farm] = {"status": lambda s: self.events.put(("status", s)),
                                      "moved": lambda was, now: self.events.put(("moved", (was, now))),
                                      "stopped": stop_event.is_set}
        # Close between upgrades: COCFARM's own farm only (Windows opens COCFARM with it), and with the
        # emulator opened by COCFARM (else it'd wake to no emulator); otherwise it waits with COCFARM open.
        wakes = (self.farm == 1 and not self.separate
                 and (device_cfg.mode not in EMULATORS or device_cfg.launch_emulator))
        if self.config.upgrade.wake_up and (self.config.upgrade.enabled or self.config.builder.upgrade) and not wakes:
            log.info("Close between upgrades: %s, so it waits with COCFARM open instead",
                     "only farm 1 closes COCFARM" if self.farm != 1 or self.separate
                     else "Open the emulator automatically is off")

        # The limit on open emulators, any mix of them: only ones COCFARM opens (and so can close).
        farms = ((self.hub or self).farm_queue
                 if device_cfg.mode in EMULATORS and device_cfg.launch_emulator else None)
        holding = False  # a slot: this farm's emulator is (or may be) open
        close_instance = partial(close_emulator, only_instance=True)

        def capped_bluestacks() -> bool:
            return device_cfg.mode == "bluestacks" and farms is not None and bool(farms.limit)

        def connect(restart: bool = False):
            if capped_bluestacks():
                if restart:
                    close_instance(device_cfg)
                return open_device_retrying(device_cfg, closer=close_instance)
            if restart:
                return restart_emulator(device_cfg)
            return open_device(device_cfg, retry=True)

        def say_paused() -> None:  # (what Stop waits to hear before switching the farm off)
            self.events.put(("status", "Paused by you: press Resume to carry on"))

        def say_startup_hold() -> None:
            log.warning("Waiting for a verified BlueStacks inventory with no unowned players")
            self.events.put(("status", " ".join((tr("Close"), "BlueStacks"))))

        def take_turn() -> None:
            nonlocal holding
            if farms is None or holding:
                return
            if not farms.acquire(self.farm, stop_event, self.pause_event,
                                 lambda: self.events.put(("status", "Queued: waiting for a free emulator slot")),
                                 say_paused, on_startup_hold=say_startup_hold,
                                 startup_ready=no_unowned_players if device_cfg.mode == "bluestacks" else None):
                raise Stopped()
            holding = True

        def end_turn() -> None:
            """Close the emulator and free the slot (kept if it couldn't be closed)."""
            nonlocal holding
            if not holding:
                return
            try:
                close_instance(device_cfg)
            except Exception as exc:
                if device_cfg.mode != "bluestacks":
                    raise
                emulator = instances.describe(device_cfg)
                log.warning("Emulator slot held until exit is confirmed: %s (%s)", emulator, exc)
                self.events.put(("status", " ".join((tr("Close"), emulator))))
                while not emulator_closed(device_cfg):
                    if stop_event.wait(1):  # Stop ends the farm: its slot is freed as it finishes
                        raise Stopped()
            holding = False
            farms.release(self.farm)

        def hand_off(bot, seconds: float) -> bool:
            if farms is None or not farms.limit or not holding or (not seconds and not farms.should_yield(self.farm)):
                return False
            log.info("Closing the emulator to give another farm a turn")
            if not seconds:
                self.events.put(("status", "Queued: giving another farm a turn"))
            end_turn()
            end, paused = time.monotonic() + seconds, False
            while time.monotonic() < end or bot.pause_reason():  # (outside playing hours: closed till then)
                if self.pause_event.is_set() and not paused:
                    say_paused()
                paused = self.pause_event.is_set()
                if stop_event.wait(HAND_OFF_POLL):
                    raise Stopped()
            take_turn()
            self.events.put(("status", "Connecting to the device…"))
            bot.use_device(connect())
            bot.ensure_game_running()
            return True

        def wait_while(reason) -> None:
            """Wait with the emulator closed while ``reason()`` says the schedule
            keeps the farm from playing (Stop: Stopped, and nothing opens again)."""
            said = None  # (what its card says: told again when that changes)
            while why := reason():
                now_said = "paused" if self.pause_event.is_set() else why
                if now_said != said:
                    if self.pause_event.is_set():
                        say_paused()
                    else:
                        self.events.put(("status", "Paused: " + why))  # (as the bot says it: its card reads it)
                said = now_said
                if stop_event.wait(HAND_OFF_POLL):
                    raise Stopped()

        def sleep_device(bot) -> None:
            """"Close the emulator outside these hours": close it until the bot
            may play again, then open it again for the bot."""
            try:
                if holding and farms.limit:
                    end_turn()  # (its slot goes to a queued farm meanwhile)
                else:
                    close_instance(device_cfg)  # (only its own BlueStacks instance: others may be playing)
            except Stopped:
                raise
            except Exception as exc:  # noqa: BLE001 - it waits with the emulator open instead
                log.warning("Couldn't close the emulator: %s", exc)
            instances.connected.discard(self.farm)
            wait_while(bot.pause_reason)
            take_turn()
            self.events.put(("status", "Connecting to the device…"))
            bot.use_device(connect())
            instances.connected.add(self.farm)
            bot.ensure_game_running()

        sleeps = self.config.schedule.close_emulator and device_cfg.mode in EMULATORS and device_cfg.launch_emulator

        played = False  # a village has shown since Start

        def attempt() -> None:
            nonlocal played
            if sleeps:  # started outside its hours: the emulator opens when they begin
                from farmbot.botparts.schedule import closed_reason

                wait_while(lambda: closed_reason(self.config, datetime.now()))
            take_turn()
            self.events.put(("status", "Connecting to the device…"))
            device = connect()
            instances.connected.add(self.farm)
            vision = Vision(TemplateLibrary(self.config.bot.templates), self.config.bot.threshold)
            game = Game(device, vision, stop_event=stop_event, ui_scale=self.config.device.ui_scale,
                        window_scale=self.config.device.window_scale,
                        picture_scales=self.config.device.picture_scales)
            bot = Bot(game, self.config,
                      on_status=lambda s: self.events.put(("status", s)),
                      on_base=lambda loot, ok: self.events.put(("base", (loot, ok, game.screen))),
                      on_resources=lambda loot: self.events.put(("resources", loot)),
                      on_suggestion=lambda found: self.events.put(("ai_suggestion", found)),
                      on_attack=lambda record: self.events.put(("attack", record)),
                      on_builder=lambda battle: self.events.put(("builder", battle)),
                      on_storage_max=lambda village, maxes: self.events.put(("storage_max", (village, maxes))),
                      on_account=self._account_from_bot if instances.detect_accounts() else None,
                      on_switch_list=lambda names, whole, full: self.events.put(("switch_list", (names, whole, full))),
                      reread_switch_list=self.reread_switch_list,
                      play_next=self.play_next,
                      on_play_next=lambda name, ok: self.events.put(("play_next", (name, ok))),
                      list_accounts=lambda: (web := (self.hub or self).config.web).enabled and web.control,
                      read_army=self.read_army,
                      on_village=lambda name, v: self.events.put(("village", (name, v))),
                      village_path=self.village_file,
                      supercell_ids=profiles.supercell_ids if (profiles := getattr(self, "profiles", None)) else None,
                      player_tags=profiles.player_tags if profiles else None,
                      pause_event=self.pause_event,
                      reopen_device=(lambda: connect(restart=True)) if device_cfg.mode in EMULATORS else None,
                      schedule_wake=wakeup.schedule if wakes else None,
                      hand_off=lambda seconds: hand_off(bot, seconds),
                      sleep_device=(lambda: sleep_device(bot)) if sleeps else None)
            try:
                bot.run()
            finally:
                played = played or getattr(game, "village_seen", False)
            if bot.left_until is not None:
                self.events.put(("left", (bot.left_until, bot.left_for)))

        restarts: list[float] = []  # when this farm was started again by itself
        try:
            elsewhere = claims.claim(instance, self.farm)
            if elsewhere is not None:  # another COCFARM program's farm plays it (two would fight over it)
                raise DeviceError(f"{instances.describe(device_cfg)} is played by farm {elsewhere} in another "
                                  "COCFARM window: stop it there first, or give this farm another instance")
            while True:
                try:
                    attempt()
                    break
                except Stopped:
                    raise
                except Exception as exc:  # shown in the window instead of a silent thread death
                    log.error("Bot stopped: %s", exc)
                    log.info("Bot stopped by %s", diag.failure(exc), extra=diag.FILE_ONLY)
                    diag.traceback_to_file(log, exc, "bot stopped")
                    wait = restart_wait(exc, restarts, time.monotonic(), played)
                    if wait is None:
                        self.events.put(("error", str(exc)))
                        break
                    if holding and farms.limit:  # (a queued farm can play while this one waits)
                        try:
                            end_turn()
                        except Exception as close:  # noqa: BLE001 - kept its slot: it tries again with it
                            log.info("Couldn't close the emulator: %s", close)
                    if not self._wait_to_restart(stop_event, wait, exc):
                        break
                    restarts.append(time.monotonic())
                    log.warning("Starting the farm again (restart %d since Start)", len(restarts))
                    if capped_bluestacks():
                        end_turn()  # no-op if the slot was already released before waiting
                    elif device_cfg.mode in EMULATORS and device_cfg.launch_emulator:
                        try:
                            close_emulator(device_cfg)  # (a fresh start: it may be what went wrong)
                        except Exception as close:  # noqa: BLE001 - opening it again tries anyway
                            log.info("Couldn't close the emulator: %s", close)
        except Stopped:  # Stop pressed while it waited for another farm
            pass
        except Exception as exc:  # shown in the window instead of a silent thread death
            log.error("Bot stopped: %s", exc)
            log.info("Bot stopped by %s", diag.failure(exc), extra=diag.FILE_ONLY)
            diag.traceback_to_file(log, exc, "bot stopped")
            self.events.put(("error", str(exc)))
        finally:
            if holding and farms.limit:  # its emulator closes, so a queued farm can open its own
                try:
                    end_turn()
                except Exception as exc:  # noqa: BLE001 - the slot is freed anyway: this farm is done
                    log.warning("Couldn't close the emulator: %s", exc)
            if holding:
                farms.release(self.farm)
            instances.active.pop(self.farm, None)
            instances.connected.discard(self.farm)
            instances.hooks.pop(self.farm, None)
            account = instances.accounts_playing.pop(self.farm, None)
            if account:
                claims.release(claims.account_name(account))
            claims.release(instance)
            self.events.put(("finished", None))

    def _wait_to_restart(self, stop_event: threading.Event, seconds: float, exc: Exception) -> bool:
        """Wait before starting the stopped farm again, saying how long on its
        card (and on Discord). False if Pause or Stop was pressed meanwhile
        (either ends the farm: there's no game to pause)."""
        from farmbot.notify import Notifier

        minutes, problem = max(1, round(seconds / 60)), explain(str(exc), self._emulator_name())
        log.warning("Starting the farm again in %d minutes", minutes)
        notifier = Notifier(self.config.notify)
        notifier.who = notifier.who or self.config.profiles.active
        notifier.send(f"Farm {self.farm}: starting again in {minutes} min",
                      f"It stopped ({str(exc)[:300]}); COCFARM restarts the emulator and carries on.",
                      "on_stopped", "info")
        end, said = time.monotonic() + seconds, None
        while (left := end - time.monotonic()) > 0:
            minutes = max(1, round(left / 60))
            if minutes != said:
                said = minutes
                self.events.put(("status", f"Starting again in {minutes} min after a problem: {problem.title}"))
                self.events.put(("trouble", problem.why))  # (what to do, meanwhile)
            if stop_event.wait(min(1.0, left)) or self.pause_event.is_set():
                log.info("Not starting again: stopped")
                return False
        return True

    def _moved_instance(self, was: int, now: int) -> None:
        """The farm was copied to another LDPlayer instance (its old one shared
        a port with another farm's): kept in its settings and shown."""
        path = "device.ldplayer_index"  # shown from 1; a page not built yet keeps it as its box's text
        self._set_value(path, now + 1 if path in self.bindings else str(now + 1))
        self.config.device.ldplayer_index = now
        self._autosave()
        self.scan_emulators()  # the new instance (and the spare) listed on the Farms page
        old = instances.Choice(str(was), f"{was + 1}", "ldplayer", self.config.device.ldplayer)
        delete = None
        if instances.can_delete(old):  # (the emulator's first instance can't be)
            delete = PushButton(f"Delete instance {was + 1}")
            delete.clicked.connect(lambda: (self.hub or self).delete_instance(old))
        notice(InfoBarIcon.INFORMATION, f"Farm {self.farm} moved to instance {now + 1}",
               f"Its instance {was + 1} had the same connection port as another farm's, so COCFARM copied it "
               f"(with the game and its login) to instance {now + 1}, which has a port of its own. Instance "
               f"{was + 1} isn't needed any more: deleting it frees its disk space.",
               duration=30000, parent=self._shown(), button=delete)

    def _onboarding_check(self) -> None:
        """The connection check's result, shown in the onboarding too while it's open."""
        if self.onboarding_dialog is not None:
            self.onboarding_dialog.show_check()

    def _show_problem(self, problem: Problem) -> None:
        self.problem = problem
        self._show_status(Status("problem", problem.title, problem.why))
        self.big_trouble.setText(f"Technical details: {problem.details}")
        tint(self.big_trouble, MUTED)
        self.big_trouble.show()
        fix = PushButton(problem.action_text)
        bar = notice(InfoBarIcon.ERROR, problem.title, problem.why, duration=10000, parent=self, button=fix)
        fix.clicked.connect(lambda: (self._do_fix(problem.action, retry=self.start), bar.close()))

    def _language_changed(self, code: str | None) -> None:
        """A new language picked: it shows once COCFARM restarts. A bar says
        so in that language, with a button that restarts it (told once per pick)."""
        shown = getattr(self, "_language_told", i18n.current())
        if not code or code == shown:
            return
        self._language_told = code
        self._close_language_bar()
        if code == i18n.current() or not self.isVisible():
            return
        button = PrimaryPushButton(FIF.SYNC, i18n.speak(code, "Restart"))
        button.clicked.connect(self._restart_for_language)
        self.language_bar = notice(InfoBarIcon.INFORMATION, i18n.speak(code, "Language"),
                                   i18n.speak(code, "COCFARM shows in this language once it restarts."), -1,
                                   self, button)

    def _close_language_bar(self) -> None:
        bar, self.language_bar = getattr(self, "language_bar", None), None
        if bar is not None:
            try:
                bar.close()
            except RuntimeError:  # already closed with its X, and deleted
                pass

    def _restart_for_language(self) -> None:
        """COCFARM closes and opens again, in the language picked."""
        if self._running() or any(self.farm_running(n) for n in self.children):  # (closing stops every farm)
            notice(InfoBarIcon.WARNING, "Stop farming first",
                   "Restarting COCFARM stops every farm. Stop them, then press Restart again.", 8000, self)
            return
        from farmbot import update

        self._close_language_bar()
        self._flush_save()
        try:
            update.restart()
        except OSError as exc:
            notice(InfoBarIcon.ERROR, "Couldn't restart", f"Close COCFARM and open it again. ({exc})", 8000, self)
            return
        self.close()
        QApplication.instance().quit()

    def _apply_theme(self, name: str) -> None:
        global _setting_theme
        self._theme = name
        theme = {"auto": Theme.AUTO, "light": Theme.LIGHT, "dark": Theme.DARK}[name]
        if qconfig.get(qconfig.themeMode) != theme:  # the same theme again would only restyle every widget (seconds)
            _setting_theme = self._applying_theme = True  # setTheme restyles every widget itself, after its themeChanged
            try:
                setTheme(theme, lazy=True)  # (what's in view now; the rest as it's shown, or before: _restyle_rest)
            finally:
                _setting_theme = self._applying_theme = False
            QTimer.singleShot(0, self._restyle_rest)
        self._theme_changed()

    def _restyle_rest(self) -> None:
        """After a change of theme: every widget out of view given it too, a
        few at a time (all at once held the window up for seconds)."""
        self._to_restyle = fluent.left_to_restyle()
        self._restyle_some()

    def _restyle_some(self) -> None:
        until = time.perf_counter() + PIECE_S
        while self._to_restyle and time.perf_counter() < until:
            fluent.restyle(self._to_restyle.pop())
        if self._to_restyle:
            QTimer.singleShot(4, self, self._restyle_some)

    def _theme_changed(self) -> None:
        """Recolour everything coloured by hand for the theme now showing."""
        _sync_accent()
        self.backgroundColorAni.stop()  # (at once, as the page on it: it faded after, dark round a light page)
        self.setBackgroundColor(self._normalBackgroundColor())
        fill_behind(self)
        retint()
        if hasattr(self, "big_state"):
            self._show_status(self.status_now)
            self._verdict(self._verdict_kind)
        if hasattr(self, "picture_list") and self.picture_list.count():
            for i in range(self.picture_list.count()):
                item = self.picture_list.item(i)
                item.setForeground(QColor(str(PICTURE_MARKS[item.text()[0]])))

    def _poll(self) -> None:
        if splash.leaving():  # (the scan's farm list, log lines: after the card has gone, or it pauses)
            return
        try:
            while True:
                kind, data = self.events.get_nowait()
                if kind == "log":
                    self._append_log(*data)
                    level, line = data[:2]
                    if level >= logging.ERROR and "Cycle failed" in line and self._running():
                        # The bot carries on by itself; say so, in plain words.
                        problem = explain(line.split(": ", 2)[-1], self._emulator_name())
                        self.big_trouble.setText(f"⚠  Last round didn't work: {in_sentence(problem.title)}. "
                                                 "It's trying again.")
                        tint(self.big_trouble, WARN)
                        self.big_trouble.show()
                elif kind == "status":
                    if data.startswith("Attacking (builder base): base"):
                        self._bb_stage("Second base" if data.endswith("2") else "First base")
                    status = describe_status(data)
                    if self._stop_when_paused and data.startswith("Paused by you"):  # at a safe point: off now
                        self.stop()
                    if data.startswith("Paused: you're playing on another device") and self.pause_event.is_set():
                        self._show_resume_button()  # (the bot paused itself: bot.other_device "pause")
                    if data.startswith("Storage full: switching to the "):
                        self.auto_village = "builder" if data.endswith("builder base") else "home"
                        self._changed(save=False)  # the Dashboard shows that village's panel
                    if data.startswith("Stopped: storage full"):
                        notice(InfoBarIcon.SUCCESS, status.headline, status.detail, duration=-1, parent=self)
                    if data.startswith(("Attack ", "Searching")):
                        self.big_trouble.hide()  # a round went through: earlier trouble is over
                    self._show_status(status)
                    if data.endswith("done"):
                        self.stats["attacks"] += 1
                        self._update_stats()
                elif kind == "trouble":  # what to do about the problem it waits after
                    if self.status_now.state == "waiting":
                        self.big_trouble.setText(data)
                        tint(self.big_trouble, WARN)
                        self.big_trouble.show()
                elif kind == "base":
                    self._show_base(*data)
                elif kind == "resources":
                    self.resources_label.setText(
                        f"You have  gold {data.gold:,}  ·  elixir {data.elixir:,}  ·  dark {data.dark:,}")
                elif kind == "storage_max":  # read in the game: shown (and saved) like a typed amount
                    village, maxes = data
                    for resource, most in maxes.items():
                        path = f"storage.{'builder_' if village == 'builder' else ''}{resource}"
                        self._set_value(path, f"{most:,}")
                    if village == "home":
                        self._fit_search_minimums(maxes)
                    self.save_timer.start()  # the day they were read too, even if the amounts didn't change
                elif kind == "village":  # the account's export, read in the game
                    name, village = data
                    if (name or None) == (self.config.profiles.active or None):
                        self._village_for, self._village = (name or None,), village
                        self._fit_search_minimums()
                        self._changed(save=False)
                elif kind == "builder":
                    self._bb_show(data)
                    self._bb_stage("Done")
                elif kind == "attack":
                    self._show_attack(data)
                    if data.gained:
                        for key in self.gained:
                            self.gained[key] += getattr(data.gained, key)
                        self._update_stats()
                    self._show_today()
                    self._history_behind = True  # (read again when it's looked at: not after each attack, unseen)
                    self._catch_up_history()
                    self._show_learned()
                elif kind == "seen":
                    self._show_seen(data)
                elif kind == "screen":
                    self._show_screen(data)
                elif kind == "game":
                    self._show_game(*data)
                elif kind == "update":
                    self._show_update(*data)
                elif kind == "update_progress":
                    self._show_update_progress(*data)
                elif kind == "update_ready":
                    self._update_ready(data)
                elif kind == "update_failed":
                    self._update_failed(data)
                elif kind == "notify":
                    self.notify_result.setText(_notify_result(data))
                    tint(self.notify_result, GOOD if data and all(data.values()) else BAD)
                elif kind == "ai_models":
                    self._show_ai_models(*data)
                elif kind == "ai_answer":
                    self._show_ai_answer(*data)
                elif kind == "ai_command":
                    self._show_ai_proposal(*data)
                elif kind == "ai_suggestion":
                    self._show_ai_suggestion(data)
                elif kind == "telegram_chat":
                    self._show_telegram_chat(*data)
                elif kind == "device":
                    self._show_device(*data)
                elif kind == "moved":
                    self._moved_instance(*data)
                elif kind == "switch_list":
                    self._switch_list_seen(*data)
                elif kind == "account":  # the bot waits for the answer
                    mask, box, done, picture, card, create, tag, ask = data
                    try:
                        box["name"] = self._account_seen(mask, picture, card, create, tag, ask)
                    finally:
                        done.set()
                elif kind == "call":  # a worker's result, handled on the window's thread
                    data()
                elif kind == "error":
                    self._show_problem(explain(data, self._emulator_name()))
                elif kind == "play_next":
                    name, ok = data
                    if not ok:
                        (self.hub or self)._web_said[self.farm] = (
                            f"Couldn't switch to {name}: it wasn't found in the game's list of accounts, or another "
                            "farm plays it.")
                elif kind == "left":
                    self._left_until = data
                elif kind == "finished":
                    self._stop_when_paused = False
                    if not self._running():  # (else started again already, maybe for another account)
                        self.play_next.clear()
                    QTimer.singleShot(0, self.refresh_farm_pages)  # its row says it's off
                    if self.status_now.state != "problem":
                        self._show_status(self._stopped_status())
                    self.stop_button.setEnabled(False)
                    self.pause_event.clear()
                    self._show_pause_button()
                    self._changed(save=False)
                    self._show_big_buttons()
                    self._show_profiles()
                    if self._left_until is not None:
                        (until, war), self._left_until = self._left_until, None
                        self._show_status(describe_status(
                            f"Closed until {until:%a %H:%M}: Windows opens COCFARM for the clan war" if war else
                            f"Closed until {until:%a %H:%M}: Windows opens COCFARM for the next upgrade"))
                        QTimer.singleShot(3000, self._close_for_wake)
        except queue.Empty:
            pass

    def _ai_group(self, page: Page) -> None:
        """Bug report → your own AI: Ollama, on this PC, explains the errors."""
        ai = page.add(Group("Ask your own AI (optional)"))
        self.switch(ai, "ai.enabled", FIF.ROBOT, "Use your Ollama",
                    "A free AI on this PC (Ollama) explains errors and changes settings from a sentence.")
        self.text(ai, "ai.ollama_url", FIF.LINK, "Ollama address",
                  "Where Ollama answers: this PC unless you run it elsewhere.", width=220)
        self.ai_model = EditableComboBox()
        self.ai_model.setFixedWidth(200)
        self.ai_model.setPlaceholderText("the best tested one")
        self._bind("ai.model", bind_line(self.ai_model))
        refresh = PushButton(FIF.SYNC, "List models")
        refresh.clicked.connect(self._list_ai_models)
        self._card(ai, "ai.model", FIF.TILES, "Model",
                   "Gemma, Qwen, Llama or any other you downloaded with Ollama (\"ollama pull qwen3.5:4b\"). "
                   "Smaller ones answer sooner.", self.ai_model, refresh)
        self.ai_button = PushButton(FIF.QUESTION, "Explain")
        self.ai_button.clicked.connect(self._ask_ai)
        self.ai_status = CaptionLabel("")
        wrong = self._card(ai, None, FIF.CHAT, "What went wrong?",
                   "Sends the same report as Copy the log to your Ollama, and shows its answer below.",
                   self.ai_status, self.ai_button)
        self.ai_answer = BodyLabel("")
        self.ai_answer.setWordWrap(True)
        self.ai_answer.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.ai_answer.hide()
        page.add(self.ai_answer)
        command = self._ai_command_cards(ai, page)
        self.number(ai, "ai.suggest_every", FIF.ROBOT, "Suggest what to do next",
                    "Every this many attacks, your Ollama suggests a next step. 0: never.", "attacks")
        self.shown_when("ai.enabled", "ai.ollama_url", "ai.model", wrong, command, "ai.suggest_every")
        self._commander_cards(ai)

    def _commander_cards(self, group) -> None:
        """The attack commander (``farmbot/commander.py``)."""
        self.segments(group, "ai.commander", FIF.FLAG, "Attack commander",
                      "Plans your home village attacks: the side, the waves, the spells. Suggest: only writes its plan "
                      "in the log. Plan: attacks follow it. Plan and command: it gives orders during the battle too.",
                      {"off": "Off", "suggest": "Suggest", "plan": "Plan", "full": "Plan and command"}, width=125)
        self.segments(group, "ai.commander_by", FIF.PEOPLE, "Who commands",
                      "COCFARM's own rules answer at once and need nothing else. Your Ollama: the model above, with "
                      "Use your Ollama on; if it's slow or wrong, the attack goes on by the plan.",
                      {"scorer": "COCFARM's rules", "ollama": "Your Ollama"}, width=130)
        self.toggle_row(group, FIF.GAME, "Attacks it plans",
                        "Farming attacks are only planned, one plan for several attacks.",
                        {"ai.commander_war": "War", "ai.commander_ranked": "Ranked", "ai.commander_farming": "Farming"})
        self.shown_when("ai.commander", "ai.commander_by", "ai.commander_war", "ai.commander_ranked",
                        "ai.commander_farming", when=("suggest", "plan", "full"))

    def _ai_command_cards(self, group, page: Page) -> Card:
        """Settings changed by a sentence (``farmbot/aicommand.py``): what
        would change is shown, and set only on Apply (saved as always)."""
        self.ai_command = LineEdit()
        self.ai_command.setPlaceholderText("e.g. only bases with 600k gold, and a break every hour")
        self.ai_command.setMinimumWidth(320)
        self.ai_command.returnPressed.connect(self._ask_ai_command)
        self.ai_command_button = PushButton(FIF.SEND, "Ask")
        self.ai_command_button.clicked.connect(self._ask_ai_command)
        card = self._card(group, None, FIF.EDIT, "Change settings in words",
                   "Say what you want; your Ollama works out which settings that is. You see what would "
                   "change first, and nothing changes until you press Apply.", self.ai_command,
                   self.ai_command_button)
        self.ai_proposal = BodyLabel("")
        self.ai_proposal.setWordWrap(True)
        self.ai_proposal.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.ai_apply = PrimaryPushButton(FIF.ACCEPT, "Apply")
        self.ai_apply.clicked.connect(self._apply_ai_proposal)
        self.ai_cancel = PushButton(FIF.CLOSE, "Cancel")
        self.ai_cancel.clicked.connect(lambda: self._show_ai_proposal(None, ""))
        row = QWidget()
        buttons = QHBoxLayout(row)
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.addWidget(self.ai_apply)
        buttons.addWidget(self.ai_cancel)
        buttons.addStretch(1)
        for w in (self.ai_proposal, row):
            w.hide()
            page.add(w)
        self.ai_proposal_row = row
        self._proposal = None
        return card

    def ai_settings(self) -> list:
        """Every setting a sentence may change, as the window shows it now."""
        from farmbot import aicommand
        from farmbot.config import RESOURCES, SIDES

        values = self.collect()
        needs = self._switches_needed()
        out = []
        for path, binding in self.bindings.items():
            if not aicommand.allowed(path) or path not in values:
                continue
            field = BY_PATH[path]
            choices = getattr(binding, "choices", None)
            if field.kind == "sides":
                choices = {k: k.upper() for k in SIDES}
            elif field.kind == "resources":
                choices = {k: k for k in RESOURCES}
            if field.kind == "text" and not choices:
                continue  # (free text: names, addresses)
            card = self.cards.get(path)
            title = card_title(card) or path
            out.append(aicommand.Setting(path, title, field.kind, values[path], field.low, field.high, choices,
                                         help=aicommand.first_sentence(getattr(card, "help_text", "") or ""),
                                         needs=needs.get(id(binding), ""), backwards=path in aicommand.BACKWARDS))
        return out

    def _switches_needed(self) -> dict[int, str]:
        """For each setting's binding (by id): the switch it does nothing
        without (its path)."""
        out: dict[int, str] = {}
        for switch, bindings in self._needing():
            if switch in self.bindings and BY_PATH.get(switch, None) is not None and BY_PATH[switch].kind == "bool":
                for b in bindings:
                    out.setdefault(id(b), switch)
        return out

    def _needing(self) -> list[tuple[str, list[Binding]]]:
        """Each switch with the settings that do nothing while it's off,
        greyed out (:meth:`depends`) or hidden (:meth:`shown_when`)."""
        out = [(switch, bindings) for switch, bindings, when in self.dependents if when is True]
        for switch, things, when in self.shown:
            if when is not True or not isinstance(switch, str):
                continue
            hidden = []
            for thing in things:
                if isinstance(thing, str):
                    hidden += [self.bindings[thing]] if thing in self.bindings else []
                else:  # (a card or a fold: every setting in it)
                    hidden += [b for b in self.bindings.values() if b.widgets and thing.isAncestorOf(b.widgets[0])]
            out.append((switch, hidden))
        return out

    def _ask_ai_command(self) -> None:
        sentence = self.ai_command.text().strip()
        if not sentence:
            return
        if not self._value("ai.enabled"):
            self._show_ai_proposal(None, "Turn on Use your Ollama first.")
            return
        from farmbot import ai, aicommand

        url, model = self._value("ai.ollama_url") or "", self._value("ai.model") or ""
        self.build_all_pages()  # (every setting on offer, with its title: pages not opened yet too)
        settings = self.ai_settings()
        self.ai_command_button.setEnabled(False)
        self.ai_proposal.setText("Asking your Ollama… (the first time takes longer)")
        tint(self.ai_proposal, MUTED)
        self.ai_proposal.show()
        self.ai_proposal_row.hide()

        def work() -> None:
            try:
                self.events.put(("ai_command", (aicommand.ask(url, model, sentence, settings), "")))
            except ai.AIError as exc:
                self.events.put(("ai_command", (None, str(exc))))
            except Exception as exc:  # noqa: BLE001 (never the window's problem)
                self.events.put(("ai_command", (None, f"Something went wrong: {exc}")))

        self._spawn(work)

    def _show_ai_proposal(self, proposal, error: str) -> None:
        """What a sentence would change, with Apply and Cancel (or why not)."""
        self.ai_command_button.setEnabled(True)
        self._proposal = None
        self.ai_proposal_row.hide()
        if proposal is None:
            self.ai_proposal.setText(f"✗ {error}" if error else "")
            tint(self.ai_proposal, BAD)
            self.ai_proposal.setVisible(bool(error))
            return
        from farmbot import aicommand

        settings = self.ai_settings()
        titles = {s.path: s for s in settings}
        lines = []
        for path, value in proposal.changes.items():
            s = titles.get(path)
            name = aicommand.label(s, settings) if s else path
            def shown(v, s=s):
                if isinstance(v, bool):
                    return "On" if (s.told(v) if s else v) else "Off"
                return (s.choices or {}).get(str(v), v) if s else v

            off = self._off_by(path, proposal.changes)
            lines.append(f"• {name}: {shown(s.current) if s else '?'} → {shown(value)}"
                         + (f"  (has no effect while {off} is off)" if off else ""))
        for refused in proposal.refused:
            lines.append(f"✗ Not changed: {refused}")
        note = proposal.note
        if proposal.changes:
            self._proposal = proposal
            self.ai_proposal_row.show()
            text = "Would change:\n" + "\n".join(lines)
        else:
            text = "Nothing to change." + ("\n" + "\n".join(lines) if lines else "")
        self.ai_proposal.setText(text + (f"\n{note}" if note else "")
                                 + ("\nAn AI can be wrong: check before applying." if proposal.changes else ""))
        tint(self.ai_proposal, MUTED if proposal.changes else BAD)
        self.ai_proposal.show()

    def _show_ai_suggestion(self, found) -> None:
        """A suggestion from the AI (farmbot/aiadvice.py), in a note for a minute."""
        notice(InfoBarIcon.INFORMATION, "Your AI suggests", found.text(), 60_000, self)

    def _off_by(self, path: str, changes: dict | None = None) -> str:
        """The title of the switch that makes ``path`` do nothing while it's
        off (see :meth:`_needing`), if it is off now and ``changes``
        don't turn it on."""
        binding = self.bindings.get(path)
        changes = changes or {}
        for switch, bindings in self._needing():
            if binding not in bindings or switch not in self.bindings:
                continue
            if not changes.get(switch, self.bindings[switch].get()):
                card = self.cards.get(switch)
                return card_title(card) or switch
        return ""

    def _apply_ai_proposal(self) -> None:
        """The approved changes set in the window, checked with the rest of
        the form first (saved as any change is)."""
        from farmbot.form import validate

        proposal = self._proposal
        if proposal is None:
            return
        values = {**self.collect(), **proposal.changes}
        _, errors = validate(values)  # (the whole form: pairs like "from"/"to" checked together)
        if errors:
            path, message = next(iter(errors.items()))
            card = self.cards.get(path)
            self.ai_proposal.setText(f"✗ Not applied: {card_title(card) or path}: {message}")
            tint(self.ai_proposal, BAD)
            self.ai_proposal_row.hide()
            self._proposal = None
            return
        for path, value in proposal.changes.items():
            self.bindings[path].set(value)
        self._proposal = None
        self.ai_proposal_row.hide()
        self.ai_proposal.setText(f"✓ Applied {len(proposal.changes)} change"
                                 f"{'' if len(proposal.changes) == 1 else 's'}.")
        tint(self.ai_proposal, GOOD)

    def _list_ai_models(self) -> None:
        url = self._value("ai.ollama_url") or ""
        self.ai_status.setText("Asking Ollama…")
        tint(self.ai_status, MUTED)

        def work() -> None:
            from farmbot import ai

            try:
                self.events.put(("ai_models", (ai.models(url), "")))
            except ai.AIError as exc:
                self.events.put(("ai_models", ([], str(exc))))

        self._spawn(work)

    def _show_ai_models(self, names: list[str], error: str) -> None:
        current = self.ai_model.text()
        self.ai_model.clear()
        self.ai_model.addItems(names)
        self.ai_model.setText(current or (names[0] if names else ""))
        if error:
            self.ai_status.setText(f"✗ {error}")
        else:
            self.ai_status.setText(f"✓ {len(names)} model{'' if len(names) == 1 else 's'}" if names else
                                   "✗ No model yet: in a terminal, \"ollama pull qwen3.5:4b\"")
        tint(self.ai_status, GOOD if names and not error else BAD)

    def _ask_ai(self) -> None:
        if not self._autosave():
            return
        if not self.config.ai.enabled:
            self.ai_status.setText("Turn on Use your Ollama first.")
            tint(self.ai_status, BAD)
            return
        from farmbot import ai

        try:
            text, _kept = self._log_report(budget=ai.LOG_BUDGET)
        except Exception as exc:  # noqa: BLE001 (a log that can't be read)
            self._show_ai_answer("", f"Couldn't read the log: {exc}")
            return
        url, model = self.config.ai.ollama_url, self.config.ai.model
        self.ai_button.setEnabled(False)
        self.ai_status.setText("Thinking… (a minute or two on a slow PC)")
        tint(self.ai_status, MUTED)

        def work() -> None:
            try:
                self.events.put(("ai_answer", (ai.explain(url, model, text), "")))
            except ai.AIError as exc:
                self.events.put(("ai_answer", ("", str(exc))))
            except Exception as exc:  # noqa: BLE001 (never the window's problem)
                self.events.put(("ai_answer", ("", f"Something went wrong: {exc}")))

        self._spawn(work)

    def _show_ai_answer(self, answer: str, error: str) -> None:
        self.ai_button.setEnabled(True)
        if error:
            self.ai_status.setText(f"✗ {error}")
            tint(self.ai_status, BAD)
            return
        self.ai_status.setText("✓ Its answer is below (an AI can be wrong: check before changing much)")
        tint(self.ai_status, GOOD)
        self.ai_answer.setText(answer)
        self.ai_answer.show()

    def _log_report(self, budget: int | None = None) -> tuple[str, int]:
        """The scrubbed report Copy the log makes, and the log lines kept:
        one place for what is taken out, for the clipboard and the AI alike."""
        from farmbot import logshare

        names = set(self.profiles.names())
        if self.config.profiles.active:
            names.add(self.config.profiles.active)
        files = logshare.log_files()
        # (No log file: the bot isn't writing one. The window's own log, then.)
        lines = None if files else self.log_view.toPlainText().splitlines()
        try:
            farms = max(len(instances.picked()), 1)
        except OSError:
            farms = 1
        sections = [*logshare.emulator_section(self.config.device, farms), "",
                    *logshare.settings_section(self.config)]
        extra = {} if budget is None else {"budget": budget}
        text, kept, _total = logshare.report(names, files=files, lines=lines, titles=logshare.instance_titles(),
                                             sections=sections, **extra)
        return text, kept

    def _copy_logs(self) -> None:
        """The log, personal details taken out, to the clipboard: as much as
        a GitHub issue takes, the newest lines kept."""
        try:
            text, kept = self._log_report()
        except Exception as exc:  # (a file that can't be read: say so, rather than copy nothing)
            log.warning("Couldn't copy the log: %s", exc)
            notice(InfoBarIcon.ERROR, "Couldn't copy the log", str(exc), duration=6000, parent=self)
            return
        QApplication.clipboard().setText(text)
        notice(InfoBarIcon.SUCCESS, "Copied for a bug report",
               f"Your emulator, your settings, the errors of the last days and {kept:,} log lines, with player "
               "names, instance names and other "
               "personal details taken out. Paste it into the bug report's \"COCFARM report\" box.",
               duration=6000, parent=self)

    def _theme_signal(self, *_) -> None:
        if self._applying_theme:  # (_apply_theme does the rest once it's all restyled)
            _sync_accent()
        else:
            self._theme_changed()

    def closeEvent(self, event) -> None:
        hub = self.hub or self
        if not self._closing and self.separate:  # a farm in a window of its own: switch it off
            instances.pick(self.farm, False)
            self.stop_soon()
            self._flush_save()
            self.separate = False
            self.hide()
            event.ignore()
            hub.refresh_farm_pages()
            return
        if not self._closing:  # COCFARM's main window: COCFARM closes, and every farm stops
            self._closing = True
            for window in list(hub.farm_windows().values()):
                if window is not self:
                    window._closing = True
                    window.stop_now()
                    window.close()
        if self.web_server is not None:
            self.web_server.close()
            self.web_server = None
        QApplication.instance().removeEventFilter(self)
        # Let go of the app-wide hooks, so a closed window can be freed.
        logging.getLogger().removeHandler(self.log_handler)
        try:
            qconfig.themeChanged.disconnect(self._theme_signal)
        except (RuntimeError, TypeError):
            log.debug("The theme signal was already let go", exc_info=True)
        self.stop_now()  # (stop() would only pause at the next safe point: for ever, the window gone)
        if self.save_timer.isActive():
            self.save_timer.stop()
            self._autosave()
        super().closeEvent(event)


def _notify_result(sent: dict[str, bool]) -> str:
    """The Alerts test's outcome: which channels took the message."""
    ok = [name for name, done in sent.items() if done]
    failed = [name for name, done in sent.items() if not done]
    if not sent:
        return "✗ Nothing is set up"
    if not failed:
        return f"✓ Sent: check {', '.join(ok)}"
    return (f"✓ Sent to {', '.join(ok)} · " if ok else "") + f"✗ Not sent to {', '.join(failed)}: check its settings"


def _history_kept(change: Callable[[Path], None], config_path: str | Path) -> None:
    """A change to the settings history (``snapshots``) that mustn't stop what it goes with."""
    try:
        change(snapshots.path_for(config_path))
    except OSError:
        log.warning("Settings history not updated", exc_info=True)


def _not_on_account(game, profile: str, picture: np.ndarray | None) -> str:
    """Why the game can't be read for ``profile``: it isn't on the village, or (told by
    the picture of the account's name) on another account; "" when it can."""
    from farmbot import screens

    if screens.identify(game) is not screens.Screen.HOME:
        return "Start the game on this account first"
    if picture is not None:
        seen = accounts.name_mask(game.screen)
        if seen is None or accounts.likeness(seen, picture) < accounts.SAME:
            return f"The game is on another account: switch it to {profile} first"
    return ""


def _army_problem(line: str) -> str:
    """One of ``army.fit``'s lines (English: it's logged too) in the
    window's language; the units keep the game's English names."""
    import re

    def said(pattern: str) -> dict[str, str] | None:
        m = re.fullmatch(pattern, line)
        return m.groupdict() if m else None

    if line == "The bot hasn't read this account's village yet, so it can't check the army":
        return tr("The bot hasn't read this account's village yet, so it can't check the army")
    if line == "The bot hasn't seen this account's army space yet, so it can't check it":
        return tr("The bot hasn't seen this account's army space yet, so it can't check it")
    if (m := said(r"No (?P<name>.+) \((?P<kind>troop|spell|siege|hero)\)")) is not None:
        name = m["name"]
        return tr({"troop": f"No {name} (troop)", "spell": f"No {name} (spell)",
                   "siege": f"No {name} (siege machine)", "hero": f"No {name} (hero)"}[m["kind"]])
    if (m := said(r"(?P<name>.+): can't be checked here: built if the game offers it")) is not None:
        name = m["name"]
        return tr(f"{name}: can't be checked here: built if the game offers it")
    if (m := said(r"(?P<name>.+): the bot can't pick it yet \(add its picture under Settings → Pictures\)")) is not None:
        name = m["name"]
        return tr(f"{name}: the bot can't pick it yet (add its picture under Settings → Pictures)")
    if (m := said(r"(?P<name>.+) doesn't fit in the space")) is not None:
        name = m["name"]
        return tr(f"{name} doesn't fit in the space")
    if (m := said(r"The army needs (?P<n>\d+) troop space; this account's camps hold (?P<m>\d+)")) is not None:
        n, m = m["n"], m["m"]
        return tr(f"The army needs {n} troop space; this account's camps hold {m}")
    if (m := said(r"The spells need (?P<n>\d+) spell space; this account holds (?P<m>\d+)")) is not None:
        n, m = m["n"], m["m"]
        return tr(f"The spells need {n} spell space; this account holds {m}")
    if (m := said(r"The siege machines need (?P<n>\d+) siege space; this account holds (?P<m>\d+)")) is not None:
        n, m = m["n"], m["m"]
        return tr(f"The siege machines need {n} siege space; this account holds {m}")
    return line  # (a line this doesn't know yet: as army.py says it)


def _stamp(path: Path) -> int | None:
    """When the file was last written (None: there's none)."""
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


def create_app() -> QApplication:
    app = splash.application()
    app.setApplicationName(APP_NAME)
    app.setWindowIcon(QIcon(str(LOGO)))
    setTheme(Theme.DARK)
    setThemeColor(str(ACCENT))
    return app


def run_gui(config_path: str, serial: str | None = None, start: bool = False) -> int:
    app = create_app()
    from farmbot import gui_lang
    if onboarding.new_install(config_path):  # a first start: the language Windows is in (the tour's first step)
        language = gui_lang.system_language()
    else:
        try:
            language = load_config(config_path).bot.language
        except Exception:  # (an unreadable file: the window says why, in English)
            language = i18n.ENGLISH
    gui_lang.install(app, language)
    splash.message("Building the window…")
    window = FarmbotWindow(config_path, serial)
    window.listen_for_wake()
    splash.finish(window)  # shows the window
    from farmbot import recovery

    recovery.started()  # (the next start won't ask what went wrong)
    if start:  # opened by Windows (Close COCFARM between upgrades)
        QTimer.singleShot(3000, window.start_on_wake)
    return app.exec()


__all__ = ["FarmbotWindow", "create_app", "run_gui"]
