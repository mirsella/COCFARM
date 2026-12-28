"""The pictures page and the bug report: screens looked at, cropped, blacked out and saved."""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QListWidgetItem, QVBoxLayout
from qfluentwidgets import (BodyLabel, CaptionLabel, FluentIcon as FIF, LineEdit, ListWidget, PrimaryPushButton,
                            PushButton, SubtitleLabel)

from farmbot import catalog, diag, instances
from farmbot.geometry import Rect
from farmbot.glyphs import Glyph
from farmbot.guiparts.canvas import CropCanvas, RedactEditor
from farmbot.guiparts.cards import Wrapping
from farmbot.guiparts.dialogs import ShareDialog
from farmbot.guiparts.looks import _heading, _muted, PICTURE_MARKS, tint
from farmbot.guiparts.pages import Group, Page, Pieces
from farmbot.look import BAD, GOOD, MUTED, WARN

log = logging.getLogger("farmbot.gui")  # (its lines keep the name they had in gui.py)


class PicturesMixin:
    """The pictures and the bug report (a part of :class:`farmbot.gui.FarmbotWindow`)."""

    PREVIEW_WIDTH = 360  # px: the Pictures tab's preview of the picture in use

    def _vision_group(self, tab: Page) -> None:
        """Settings → Help: what the bot finds on the screen, without attacking."""
        check = tab.add(Group("Check the bot's vision"))
        see = PushButton(FIF.VIEW, "What the bot sees")
        see.clicked.connect(self._inspect_screen)
        self.see_button = see
        self._card(check, None, FIF.SEARCH, "Look at a base",
                   "Show a base being scouted in the game, then press: shows the loot, troop cards and deploy "
                   "points it finds, without attacking.", see)
        self.seen_text = BodyLabel("")
        self.seen_text.setWordWrap(True)
        self.seen_view = QLabel()
        self.seen_view.setAlignment(Qt.AlignCenter)
        for w in (self.seen_text, self.seen_view):
            w.hide()
            tab.add(w)

    def _bug_report(self, page: Page) -> Pieces:
        """Settings → Help: The vision check, the log to copy, and the error screenshots
        with names blocked out."""
        from farmbot import redact

        self._vision_group(page)
        yield
        group = page.add(Group("Log"))
        self.report_errors = QLabel()
        self.report_errors.setToolTip("Errors in the step-by-step log since TwinHalls was opened")
        copy_logs = PrimaryPushButton(FIF.COPY, "Copy for a bug report")
        copy_logs.clicked.connect(self._copy_logs)
        self.copy_logs_button = copy_logs
        self._card(group, None, FIF.DOCUMENT, "Copy the log",
                   "Your emulator, settings and log, personal details taken out. Paste it into the bug report.",
                   self.report_errors, copy_logs)
        yield
        self._show_error_count()
        self._ai_group(page)
        yield

        page.add(_heading("Error screenshots"))
        page.add(_muted(BodyLabel(
            f"What the game showed when a round failed, from the last {redact.KEEP_DAYS} days. COCFARM blocks out "
            "by itself the name and clan at the top left (yours, or the defender's in an attack), clan chat, the "
            "names on a war map, and the Clan Castle when it has a picture of it (Pictures → Clan Castle). Drag "
            "on the picture to block more; drag a box to move it, or its edges and corners to resize it; "
            "right-click one to take it off. The saved files aren't changed."))).setWordWrap(True)
        body = QHBoxLayout()
        body.setSpacing(12)
        self.error_screen_list = ListWidget()
        self.error_screen_list.setFixedWidth(170)
        self.error_screen_list.setMinimumHeight(300)
        self.error_screen_list.currentRowChanged.connect(self._error_screen_selected)
        body.addWidget(self.error_screen_list)
        right = QVBoxLayout()
        right.setSpacing(8)
        self.error_screen_status = CaptionLabel("")
        self.error_screen_status.setWordWrap(True)
        right.addWidget(self.error_screen_status)
        buttons = Wrapping()  # (a second row where a language's words are long)
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setHorizontalSpacing(6)
        buttons.setVerticalSpacing(6)
        self.copy_screen_button = PushButton(FIF.COPY, "Copy picture")
        self.copy_screen_button.setToolTip("Shows the picture just as it will go, to check, then copies it: paste it "
                                           "into the bug report's Screenshots box with Ctrl+V")
        self.copy_screen_button.clicked.connect(self._copy_error_screen)
        self.remove_box_button = PushButton(FIF.DELETE, "Remove")
        self.remove_box_button.setToolTip("Takes the picked box off (or right-click a box, or press Delete)")
        self.remove_box_button.clicked.connect(lambda: self.error_canvas.remove_selected())
        self.undo_block_button = PushButton(FIF.RETURN, "Undo")
        self.undo_block_button.setToolTip("Takes back the last change to the boxes (Ctrl+Z)")
        self.undo_block_button.clicked.connect(lambda: self.error_canvas.undo())
        self.reset_boxes_button = PushButton(FIF.CANCEL, "Start over")
        self.reset_boxes_button.setToolTip("Back to the boxes COCFARM put there by itself")
        self.reset_boxes_button.clicked.connect(self._reset_boxes)
        buttons.addWidget(self.copy_screen_button)
        for w in (self.remove_box_button, self.undo_block_button, self.reset_boxes_button):
            buttons.addWidget(w)
            yield
        right.addLayout(buttons)
        self.error_canvas = RedactEditor()
        self.error_canvas.on_change = self._error_changed
        right.addWidget(self.error_canvas, 1)
        body.addLayout(right, 1)
        page.layout_.addLayout(body)
        self.error_screens: list[Path] = []
        self._error_shot = None  # (file, the screenshot as saved, the boxes COCFARM put there by itself)
        self._refresh_error_screens()

    @property
    def _error_view(self) -> np.ndarray | None:
        """The picked error screenshot, blocked out as shown."""
        return self.error_canvas.view() if self._error_shot else None

    def _refresh_error_screens(self) -> None:
        """The error screenshots of the last week, newest first (the one
        showing stays picked)."""
        from farmbot import redact

        if not hasattr(self, "error_screen_list"):
            return
        showing = self._error_shot[0] if self._error_shot else None
        self.error_screens = redact.recent(instances.resolve(self.config, self.config.bot.error_screens
                                                             or "screens/errors"))
        lst = self.error_screen_list
        lst.blockSignals(True)
        lst.clear()
        for path in self.error_screens:
            lst.addItem(f"{redact.taken_at(path):%a %d %b, %H:%M:%S}")
        lst.blockSignals(False)
        if not self.error_screens:
            self._error_shot = None
            self.error_canvas.clear()
            self.error_screen_status.setText(f"No error screenshots from the last {redact.KEEP_DAYS} days.")
            tint(self.error_screen_status, MUTED)
            self._error_buttons()
            return
        row = self.error_screens.index(showing) if showing in self.error_screens else 0
        lst.blockSignals(True)
        lst.setCurrentRow(row)
        lst.blockSignals(False)
        if self.error_screens[row] != showing:
            self._error_screen_selected(row)

    def _error_screen_selected(self, row: int) -> None:
        from farmbot import redact

        if not 0 <= row < len(self.error_screens):
            return
        path = self.error_screens[row]
        screen = redact.load(path)
        if screen is None:
            self._error_shot = None
            self.error_canvas.clear()
            self.error_screen_status.setText(f"Couldn't open {path.name}.")
            tint(self.error_screen_status, BAD)
            self._error_buttons()
            return
        found = redact.block(screen, self.library()).areas
        self._error_shot = (path, screen, found)
        self.error_canvas.set_image(screen, found)
        self._error_changed()

    def _error_changed(self) -> None:
        from farmbot import redact

        if not self._error_shot:
            return
        text, warn = redact.describe(self.error_canvas.areas, self._error_shot[2])
        self.error_screen_status.setText(text)
        tint(self.error_screen_status, WARN if warn else MUTED)
        self._error_buttons()

    def _error_buttons(self) -> None:
        editor = self.error_canvas
        have = self._error_shot is not None
        picked = editor.areas[editor.selected][0] if have and editor.selected is not None else None
        self.copy_screen_button.setEnabled(have)
        self.reset_boxes_button.setEnabled(have)
        self.remove_box_button.setEnabled(picked is not None)
        self.undo_block_button.setEnabled(have and editor.can_undo())

    def _block_by_hand(self, rect: Rect) -> None:
        """A box of the user's own over ``rect`` (as if dragged)."""
        if self._error_shot:
            self.error_canvas.add("by hand", rect)

    def _reset_boxes(self) -> None:
        if self._error_shot:
            self.error_canvas.reset(self._error_shot[2])

    def _review(self, action: str) -> np.ndarray | None:
        """The picture, shown just as it will go to be looked over (and more
        blocked on it): what to share, or None if the user went back. What
        was changed there stays, either way."""
        if not self._error_shot:
            return None
        _path, screen, found = self._error_shot
        box = ShareDialog(screen, self.error_canvas.areas, found, action, self)
        shared = box.exec()
        if box.editor.areas != self.error_canvas.areas:
            self.error_canvas.reset(box.editor.areas)
        return box.editor.view() if shared else None

    def _pictures(self, page: Page) -> Pieces:
        body = QHBoxLayout()
        body.setSpacing(16)
        self.picture_list = ListWidget()
        self.picture_list.setFixedWidth(240)
        self.picture_list.setMinimumHeight(480)
        self.picture_list.currentRowChanged.connect(lambda _: self._picture_selected())
        body.addWidget(self.picture_list)

        right = QVBoxLayout()
        right.setSpacing(10)
        self.picture_title = SubtitleLabel("")
        self.picture_title.setWordWrap(True)
        self.picture_where = BodyLabel("")
        self.picture_where.setWordWrap(True)
        self.picture_status = CaptionLabel("")
        self.picture_status.setWordWrap(True)
        # The picture, and what's known of it under it: a wide one (a window's
        # title) beside the words would squeeze them into a column.
        current = QVBoxLayout()
        current.setSpacing(4)
        self.picture_preview = QLabel()
        self.picture_preview.setFixedHeight(56)
        self.picture_preview.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        current.addWidget(self.picture_preview)
        current.addWidget(self.picture_status)
        for w in (self.picture_title, self.picture_where):
            right.addWidget(w)
            yield
        right.addLayout(current)

        buttons = QHBoxLayout()
        self.capture_button = PushButton(FIF.CAMERA, "Take screenshot")
        self.capture_button.setToolTip("Grab the game screen from the device")
        self.capture_button.clicked.connect(self._capture_screen)
        open_button = PushButton(FIF.FOLDER, "Open image…")
        open_button.clicked.connect(self._open_screen)
        self.variant_name = LineEdit()
        self.variant_name.setPlaceholderText("name, e.g. gold")
        self.variant_name.setFixedWidth(160)
        self.variant_name.textChanged.connect(lambda _: self._crop_changed())
        self.save_picture_button = PrimaryPushButton(FIF.SAVE, "Save picture")
        self.save_picture_button.clicked.connect(self._save_picture)
        # Two rows, so the panel fits beside the list at the window's smallest.
        for w in (self.capture_button, open_button):
            buttons.addWidget(w)
            yield
        buttons.addStretch(1)
        right.addLayout(buttons)
        save_row = QHBoxLayout()
        save_row.addWidget(self.variant_name)
        save_row.addWidget(self.save_picture_button)
        save_row.addStretch(1)
        right.addLayout(save_row)

        self.canvas = CropCanvas()
        self.canvas.on_change = self._crop_changed
        right.addWidget(self.canvas, 1)
        self.crop_info = CaptionLabel("")
        right.addWidget(self.crop_info)
        body.addLayout(right, 1)
        page.layout_.addLayout(body)
        self._refresh_pictures()

    def _refresh_pictures(self, keep: str | None = None) -> None:
        library = self.library()
        row = self.picture_list.currentRow()
        self.picture_list.blockSignals(True)
        self.picture_list.clear()
        for picture in catalog.PICTURES:
            have = catalog.present(library, picture)
            recommended = picture.feature == catalog.QUICK_EXIT
            mark = "✓" if have else "✗" if picture.required else "!" if recommended else "○"
            item = QListWidgetItem(f"{mark}  {picture.title}")
            item.setData(Qt.UserRole, picture.name)
            item.setToolTip(f"{picture.feature}{' (required)' if picture.required else ''}: "
                            f"{'in place' if have else 'missing'}")
            item.setForeground(QColor(str(PICTURE_MARKS[mark])))
            self.picture_list.addItem(item)
        if keep:
            row = next(i for i, p in enumerate(catalog.PICTURES) if p.name == keep)
        elif row < 0:  # the first picture worth adding
            row = next((i for i, p in enumerate(catalog.PICTURES)
                        if (p.required or p.feature == catalog.QUICK_EXIT) and not catalog.present(library, p)), 0)
        self.picture_list.blockSignals(False)
        self.picture_list.setCurrentRow(row)
        self._picture_selected()

    def selected_picture(self) -> catalog.Picture:
        item = self.picture_list.currentItem()
        return catalog.BY_NAME[item.data(Qt.UserRole)] if item else catalog.PICTURES[0]

    def _picture_selected(self) -> None:
        picture = self.selected_picture()
        library = self.library()
        self.picture_title.setText(picture.title + ("  · required" if picture.required else ""))
        self.picture_where.setText(f"{picture.where}\nNeeded for: {picture.feature}.")
        self.variant_name.setVisible(picture.folder)
        paths = library.paths(picture.name)
        if paths:
            pixmap = QPixmap(str(paths[0]))
            # At most 56 tall and PREVIEW_WIDTH wide, never stretched: a wide one never widens the page.
            scale = min(56 / max(pixmap.height(), 1), self.PREVIEW_WIDTH / max(pixmap.width(), 1), 1.0)
            self.picture_preview.setPixmap(pixmap.scaled(round(pixmap.width() * scale), round(pixmap.height() * scale),
                                                         Qt.KeepAspectRatio, Qt.SmoothTransformation))
            extra = f" (+{len(paths) - 1} more)" if len(paths) > 1 else ""
            self.picture_status.setText(f"✓ Added{extra}. Saving a new one replaces it." if not picture.folder else
                                        f"✓ {len(paths)} picture(s) added. Saving adds another.")
            tint(self.picture_status, GOOD)
        else:
            self.picture_preview.clear()
            if picture.required:
                text, colour = "✗ Not added yet.", BAD
            elif picture.feature == catalog.QUICK_EXIT:
                text, colour = "! Recommended: until it's added, the bot closes the game to leave each battle.", WARN
            else:
                text, colour = "○ Not added (optional).", MUTED
            self.picture_status.setText(text)
            tint(self.picture_status, colour)
        self._crop_changed()

    def _crop_changed(self) -> None:
        crop = self.canvas.crop()
        picture = self.selected_picture()
        needs_name = picture.folder and not self.variant_name.text().strip()
        self.save_picture_button.setEnabled(crop is not None and not needs_name)
        if self.canvas.image is None:
            self.crop_info.setText("")
            return
        if crop is None:
            self.crop_info.setText("Drag a box around the button's text. Leave out timers, numbers and anything that moves.")
            tint(self.crop_info, MUTED)
            return
        r = self.canvas.selection()
        lookalike = catalog.lookalike_score(self.canvas.image, crop)
        risky = lookalike >= self.config.bot.threshold - 0.05
        self.crop_info.setText(f"Box {r.w}×{r.h} at ({r.x}, {r.y}). "
                               + (f"⚠ Something else on screen looks {lookalike:.0%} similar: crop tighter."
                                  if risky else f"✓ Unique on this screen (next best {max(lookalike, 0):.0%}).")
                               + ("  Enter a name first." if needs_name else ""))
        tint(self.crop_info, WARN if risky or needs_name else GOOD)

    def _capture_screen(self) -> None:
        if not self._autosave():
            return
        self.capture_button.setEnabled(False)
        self.crop_info.setText("Taking a screenshot…")
        tint(self.crop_info, MUTED)

        def work() -> None:
            from farmbot.bluestacks import restart_emulator
            from farmbot.platform import open_device
            from farmbot.game import normalize_screen
            from farmbot.vision import Vision

            try:
                raw = open_device(self.config.device).screenshot()
                vision = Vision(self.library(), self.config.bot.threshold)
                self.events.put(("screen", normalize_screen(raw, vision, self.config.device.ui_scale)))
            except Exception as exc:
                log.warning("Couldn't take the screen: %s", diag.failure(exc))
                self.events.put(("screen", str(exc)))

        self._spawn(work)

    def _show_screen(self, result) -> None:
        self.capture_button.setEnabled(True)
        if isinstance(result, str):
            self.crop_info.setText(f"✗ {result}")
            tint(self.crop_info, BAD)
        else:
            self.canvas.set_image(result)
