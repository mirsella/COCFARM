"""TwinHalls updates: looked for, shown, downloaded."""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QAbstractButton
from qfluentwidgets import FluentIcon as FIF, InfoBar, InfoBarIcon, InfoBarPosition, PrimaryPushButton, PushButton

from farmbot import diag, splash
from farmbot.guiparts.dialogs import WhatsNewDialog
from farmbot.guiparts.looks import tint
from farmbot.look import BAD

log = logging.getLogger("farmbot.gui")  # (its lines keep the name they had in gui.py)


class UpdatesMixin:
    """TwinHalls updates (a part of :class:`farmbot.gui.FarmbotWindow`)."""

    def _check_for_update(self, force: bool = False) -> None:
        """Ask GitHub for a newer TwinHalls in the background (see farmbot/update.py
        for how often it really asks)."""
        repo = self.config.bot.update_repo
        if self.farm > 1:  # the main window looks for updates for every farm
            return
        if not repo or self.update_busy or not (force or self.config.bot.check_updates):
            return
        if force:
            self.update_button.setEnabled(False)
            self._update_note("Asking GitHub…")

        def work() -> None:
            from farmbot import update

            self.events.put(("update", (update.check(repo, force=force), force)))

        self._spawn(work)

    def _show_update(self, check, force: bool) -> None:
        from farmbot.update import can_install

        self.update_button.setEnabled(True)
        if self.update_staged:
            return
        release = check.release
        if force or release:
            self._update_note(check.note)
        if not release:
            return
        installable = can_install() and bool(release.download)
        self.update_button.setText("Update now" if installable else "Download")
        self.update_button.setIcon(FIF.DOWNLOAD)
        new = self.update_release is None or self.update_release.version != release.version
        self.update_release = release
        if new:
            self._update_bar(f"TwinHalls {release.version} is out",
                             PushButton(FIF.DOWNLOAD, "Update now" if installable else "Download"))

    def _update_bar(self, title: str, button: QAbstractButton) -> None:
        """A bar in the corner with one button, replacing the last one."""
        self._close_update_bar()
        # Built hidden and shown once the button is in: it's placed by its full width.
        self.update_bar = InfoBar(InfoBarIcon.SUCCESS, title, "", duration=-1, position=InfoBarPosition.BOTTOM_RIGHT,
                                  parent=self)
        button.clicked.connect(self._update_clicked)
        self.update_bar.addWidget(button)
        self.update_bar.show()

    def _close_update_bar(self) -> None:
        """Close the corner bar, if it's still there: its own X deletes it."""
        bar, self.update_bar = self.update_bar, None
        if bar is not None:
            try:
                bar.close()
            except RuntimeError:  # already closed with its X, and deleted
                pass

    def _update_clicked(self) -> None:
        self._close_update_bar()
        self._show_update_card()
        if self.update_staged:
            self._restart_to_update()
        elif self.update_release:
            self._download_update()
        else:
            self._check_for_update(force=True)

    def _show_update_card(self) -> None:
        """Open the tab with the update's progress, scrolled down to it (it's at the bottom)."""
        self.show_page("Settings", "app")
        body = self.pages["Settings"].tab_pages["app"]
        QTimer.singleShot(50, lambda: body.ensureWidgetVisible(self.update_card, 0, 80))

    def _download_update(self) -> None:
        import webbrowser

        from farmbot import update

        release = self.update_release
        if not update.can_install() or not release.download:
            webbrowser.open(release.url)
            return
        if self.update_busy:
            return
        self.update_busy = True
        self.update_button.setEnabled(False)
        self.update_progress.setValue(0)
        self.update_progress.show()
        self._update_note(f"Downloading TwinHalls {release.version}… You can keep farming meanwhile.")

        def progress(done: int, total: int) -> None:
            self.events.put(("update_progress", (done, total)))

        def work() -> None:
            try:
                staged = update.stage(release, progress=progress)  # (only the parts that changed, when it can)
                self.events.put(("update_ready", staged))
            except update.UpdateError as exc:
                self.events.put(("update_failed", str(exc)))
            except Exception as exc:
                log.error("Update failed: %s", diag.failure(exc))
                diag.traceback_to_file(log, exc, "update")
                self.events.put(("update_failed", f"Something went wrong: {exc}"))

        self._spawn(work)

    def _show_update_progress(self, done: int, total: int) -> None:
        if total:
            self.update_progress.setValue(int(done * 100 / total))
            self._update_note(f"Downloading TwinHalls {self.update_release.version}… "
                                        f"{done / 2**20:.0f} of {total / 2**20:.0f} MB")

    def _update_ready(self, staged: Path) -> None:
        self.update_busy = False
        self.update_staged = staged
        self.update_progress.hide()
        self.update_button.setEnabled(True)
        self.update_button.setText("Restart and update")
        self.update_button.setIcon(FIF.UPDATE)
        self._update_note(f"TwinHalls {self.update_release.version} is downloaded. It installs when "
                                    "TwinHalls restarts (about 10 seconds).")
        self._update_bar(f"TwinHalls {self.update_release.version} is ready",
                         PrimaryPushButton(FIF.UPDATE, "Restart and update"))

    def _update_failed(self, message: str) -> None:
        self.update_busy = False
        self.update_progress.hide()
        self.update_button.setEnabled(True)
        self._update_note(message, BAD)

    def _update_note(self, text: str, tone=None) -> None:
        self.update_card.setContent(text)
        tint(self.update_card.contentLabel, tone)

    def _offer_carry(self) -> None:
        """A new TwinHalls folder while Installed apps points to another one with
        your farms (a new release unzipped beside the old): ask to copy them here,
        on the loading card (a box only when there's no card)."""
        from PySide6.QtWidgets import QMessageBox

        from farmbot import carry

        old = carry.FOUND
        if old is None or carry.other_copy(self.config_path.resolve().parent, old) is None:
            return
        text = ("Your farms and accounts are in another TwinHalls folder. Bring them over? "
                "Settings, accounts, farms, the attack log and your own pictures are copied here; "
                "that folder stays as it is.")
        answer = splash.ask(text, ["Bring them over", "Start fresh"], detail=str(old))
        if answer is None:  # no loading card: a box instead
            answer = 0 if QMessageBox.question(
                None, "TwinHalls", f"{text}\n\n{old}", QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes) == QMessageBox.Yes else 1
        if answer != 0:
            log.info("Not bringing the settings over from %s", old)
            return
        splash.message("Bringing your farms over…")
        try:
            carry.bring(old, self.config_path.resolve().parent)
        except OSError as exc:
            log.error("Couldn't bring the settings over from %s: %s", old, exc)
            if splash.ask(f"Couldn't copy everything: {exc}", ["Okay"], detail=str(old)) is None:
                QMessageBox.warning(None, "TwinHalls", f"Couldn't copy everything from {old}: {exc}")
        splash.message("Building the window…")

    def _whats_new(self, force: bool = False) -> None:
        """Once after an update (or on request): what changed, in a player's words."""
        from farmbot import whatsnew

        if self.farm > 1 and not force:  # the main window tells: once is enough
            return
        notes = (whatsnew.latest() if force
                 else whatsnew.unseen(self.config_path.with_name("update.json"), first_run=self.first_run))
        if notes:
            WhatsNewDialog(notes, self).show()  # not modal: nothing waits on it
