"""The window's checks: alerts, the screen, the emulator and the game."""

from __future__ import annotations

import logging

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

from farmbot import diag
from farmbot.form import validate
from farmbot.friendly import explain
from farmbot.guiparts.looks import tint, to_pixmap
from farmbot.look import BAD, GOOD, MUTED, WARN

log = logging.getLogger("farmbot.gui")  # (its lines keep the name they had in gui.py)


# Why the village didn't load (gamecheck.why_not), and what to do about it.
NO_VILLAGE = {
    "login": "Clash of Clans is on its login screen. Sign in to your account in the emulator, wait for your village "
             "to show, then check again.",
    "maintenance": "Clash of Clans is on a maintenance break. Check again once the game is back.",
    "language": "The emulator isn't in English, so the game probably isn't either, and COCFARM reads its English "
                "buttons. In the game, tap the gear (Settings), pick Language, then English, and check again.",
    "display": "The game's screen is another size than COCFARM needs. Set the emulator to 860 x 672 at 240 DPI, "
               "restart it, then check again.",
    "": "Open Clash of Clans in the emulator and sign in. On a new account, play the tutorial to its end. If the "
        "village is there, close any window covering it, then check again.",
}


class ChecksMixin:
    """The checks (a part of :class:`farmbot.gui.FarmbotWindow`)."""

    def _test_notify(self) -> None:
        if not self._autosave():
            return
        from farmbot.notify import Notifier

        notifier = Notifier(self.config.notify)
        if not notifier.configured:
            self.notify_result.setText("Set up Discord, Telegram or Windows notifications first.")
            return
        self.notify_result.setText("Sending…")

        def work() -> None:
            ok = notifier.test()
            self.events.put(("notify", ok))

        self._spawn(work)

    def _find_telegram_chat(self) -> None:
        """Fill in the Telegram chat from the last message sent to the bot."""
        if not self._autosave():
            return
        token = self.config.notify.telegram_token.strip()
        if not token:
            self.notify_result.setText("Paste your Telegram bot token first.")
            tint(self.notify_result, BAD)
            return
        self.notify_result.setText("Asking Telegram…")

        def work() -> None:
            from farmbot.notify import telegram_chat

            try:
                self.events.put(("telegram_chat", (telegram_chat(token), "")))
            except Exception as exc:  # noqa: BLE001 (a wrong token, no network)
                self.events.put(("telegram_chat", (None, str(exc))))

        self._spawn(work)

    def _show_telegram_chat(self, chat: str | None, error: str) -> None:
        if chat:
            self.telegram_chat.setText(chat)  # (saved like a typed one)
            self.notify_result.setText("✓ Found your chat: press Send on Send a test message")
            tint(self.notify_result, GOOD)
        else:
            self.notify_result.setText(f"✗ {error}: check the token" if error else
                                       "✗ No message yet: send your bot a message in Telegram, then try again")
            tint(self.notify_result, BAD)

    def _inspect_screen(self) -> None:
        if not self._autosave():
            return
        self.see_button.setEnabled(False)
        self.seen_text.setText("Taking a screenshot…")
        self.seen_text.show()

        def work() -> None:
            from farmbot.platform import open_device
            from farmbot.game import normalize_screen
            from farmbot.inspect import describe
            from farmbot.vision import Vision

            try:
                vision = Vision(self.library(), self.config.bot.threshold)
                screen = normalize_screen(open_device(self.config.device).screenshot(), vision, self.config.device.ui_scale)
                self.events.put(("seen", describe(screen, self.config, vision)))
            except Exception as exc:
                log.warning("Couldn't tell what the game shows: %s", diag.failure(exc))
                diag.traceback_to_file(log, exc)
                self.events.put(("seen", str(exc)))

        self._spawn(work)

    def _show_seen(self, result) -> None:
        self.see_button.setEnabled(True)
        if isinstance(result, str):
            self.seen_text.setText(f"✗ {result}")
            tint(self.seen_text, BAD)
            self.seen_view.hide()
            return
        lines, overlay = result
        self.seen_text.setText("\n".join(lines))
        tint(self.seen_text, None)
        self.seen_view.setPixmap(to_pixmap(overlay).scaled(860, 400, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.seen_view.show()

    def _find_bluestacks(self) -> None:
        """Fill in what's installed: BlueStacks, every LDPlayer, and MuMu."""
        from farmbot import bluestacks, ldplayer, mumu

        lines = []
        install = bluestacks.find_install()
        current = self.instance_box.currentText()
        self.instance_box.clear()
        if install is None:
            lines.append("✗ BlueStacks 5: not installed")
        else:
            self.instance_box.addItems([i.display_name for i in install.instances])
            lines.append("✓ BlueStacks 5: installed")
        self.instance_box.setText(current)
        installs = ldplayer.find_installs()
        current = self.ldplayer_box.currentText()
        self.ldplayer_box.clear()
        self.ldplayer_box.addItems([i.name for i in installs])
        self.ldplayer_box.setText(current)
        lines.append(("✓ " + ", ".join(i.name for i in installs) + ": installed") if installs
                     else "✗ LDPlayer: not installed")
        mumu_install = mumu.find_install()
        lines.append("✓ MuMu Player: installed" if mumu_install else "✗ MuMu Player: not installed")
        self._found = {"bluestacks": install is not None, "ldplayer": bool(installs), "mumu": mumu_install is not None}
        if not any(self._found.values()):
            lines.append("Install BlueStacks 5 (bluestacks.com), LDPlayer 9 (ldplayer.net) or MuMu Player "
                         "(mumuplayer.com), then press Look again.")
        self.bluestacks_info.setText(chr(10).join(lines))
        tint(self.bluestacks_info, WARN if not any(self._found.values()) else None)

    def _test_connection(self) -> None:
        if not self._autosave():
            self._cant_check()
            return
        self.device_result.setText("Connecting… (opening the emulator can take a minute)")
        tint(self.device_result, MUTED)
        self.fix_card.hide()
        self.test_button.setEnabled(False)
        name = self._emulator_name()
        for label in (self.game_installed, self.game_logged_in):
            label.setText("Checking…")
            tint(label, MUTED)

        def work() -> None:
            from farmbot import gamecheck
            from farmbot.platform import open_device
            from farmbot.game import Game
            from farmbot.vision import Vision

            try:
                device = open_device(self.config.device)
                h, w = device.screenshot().shape[:2]
                self.events.put(("device", (True, f"✓ Connected to {name}")))
            except Exception as exc:
                log.warning("Couldn't connect: %s", diag.failure(exc))
                self.events.put(("device", (False, str(exc))))
                self.events.put(("game", (None, None)))
                return
            try:
                package = self.config.device.package
                found = gamecheck.installed(device, package)
                if not found:
                    self.events.put(("game", (found, found)))
                    return
                self.events.put(("game", (True, None)))
                game = Game(device, Vision(self.library(), self.config.bot.threshold),
                            ui_scale=self.config.device.ui_scale, window_scale=self.config.device.window_scale,
                            picture_scales=self.config.device.picture_scales)
                signed_in = gamecheck.logged_in(game, package)
                self.events.put(("game", (True, signed_in, "" if signed_in else gamecheck.why_not(game))))
            except Exception as exc:  # noqa: BLE001 - said, and the button freed: never stuck on "Checking…"
                log.warning("Couldn't check the game: %s", diag.failure(exc))
                self.events.put(("game", (None, None)))

        self._spawn(work)

    def _cant_check(self) -> None:
        """The check's settings aren't saved: said, not left at "Checking…"."""
        for label in (self.device_result, self.game_installed, self.game_logged_in):
            label.setText("Not checked yet")
            tint(label, MUTED)
        if self.save_failed:
            self._show_fix("COCFARM couldn't save your settings. Close any program that has its files open, and make "
                           "sure the disk isn't full, then check again.", "retry", "Check again")
        elif "device.serial" in validate(self.collect())[1]:
            self._show_fix("The emulator's ADB address needs its port too, like 127.0.0.1:5555.", "setup",
                           "Emulator settings")
        else:
            self._show_fix("A setting has a mistake: look for the red text, fix it, then check again.", "retry",
                           "Check again")
        self.test_button.setEnabled(True)
        self._onboarding_check()

    def _emulator_name(self) -> str:
        return {"bluestacks": "BlueStacks", "ldplayer": "LDPlayer", "mumu": "MuMu Player"}.get(
            self.config.device.mode, "the emulator")

    def _show_device(self, ok: bool, message: str) -> None:
        if ok:
            self.device_result.setText(message)
            tint(self.device_result, GOOD)
            self._onboarding_check()
            return
        problem = explain(message, self._emulator_name())
        self.device_result.setText(f"✗ {problem.title}")
        tint(self.device_result, BAD)
        self.device_result.setToolTip(problem.details)
        self._show_fix(problem.why, problem.action, problem.action_text)
        self.test_button.setEnabled(True)
        self._onboarding_check()

    def _show_fix(self, text: str, action: str, button: str) -> None:
        self.fix_card.help_text = text  # survives the error/explanation refresh
        self.fix_card.setContent(text)
        tint(self.fix_card.contentLabel, WARN)
        self.fix_action = action
        self.fix_button.setText(button)
        self.fix_card.show()

    def _show_game(self, installed: bool | None, logged_in: bool | None, why: str = "") -> None:
        def show(label: QLabel, state: bool | None, yes: str, no: str, pending: str) -> None:
            text, colour = (pending, MUTED) if state is None else (yes, GOOD) if state else (no, BAD)
            label.setText(text)
            tint(label, colour)

        show(self.game_installed, installed, "✓ Installed", "✗ Not installed", "Couldn't check")
        if installed is False:
            show(self.game_logged_in, False, "", "✗ Install the game first", "")
            self._show_fix("Clash of Clans isn't installed in the emulator. Open the Play Store in the emulator, "
                           "install it, sign in, then check again.", "retry", "Check again")
        else:
            show(self.game_logged_in, logged_in, "✓ Signed in (the village loaded)",
                 "✗ The village didn't load", "Checking…" if installed else "Couldn't check")
            if logged_in is False:
                self._show_fix(NO_VILLAGE[why], "retry", "Check again")
            elif installed is None and self.fix_card.isHidden():  # (else it says why there's no connection)
                self._show_fix("The emulator didn't answer. Wait until its home screen shows, then check again.",
                               "retry", "Check again")
        if not (installed and logged_in is None):  # (installed, still looking at the village: not done yet)
            self.test_button.setEnabled(True)
        if installed and logged_in:
            self.fix_card.hide()
            self.check_passed = True
        self._onboarding_check()
