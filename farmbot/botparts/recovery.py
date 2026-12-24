"""Getting the game going again: the view, the emulator's display, another device, the maintenance break."""

from __future__ import annotations

import logging
from datetime import timedelta

from farmbot import diag, display, instances, screens
from farmbot.device import Device, DeviceError, GameNotInstalled
from farmbot.game import Stopped
from farmbot.tasks import village

log = logging.getLogger("farmbot.bot")  # (its lines keep the name they had in bot.py)

MAINTENANCE_LOOK = 5 * 60  # seconds between looks while the game's on its maintenance break
MAINTENANCE_MOST = timedelta(hours=6)  # waited out at most: longer, and something else is wrong
OTHER_DEVICE_POLL = 5.0  # s between looks at Pause/Stop while the account is left to another device
PLAYING_ELSEWHERE = "Paused: you're playing on another device"  # (the window shows Resume on it)
RECENTRE = True  # TEMPORARY: put the village back in the middle before map jobs (see Bot._centred)
RECENTRE_RETIRE = 10  # rounds in a row the village came back centred by itself: then no longer looked at
REFOCUS_SETTLE = 3.0  # s for the game to come back from the background
PINCH_REOPENS = 3  # reopenings of the game for a pinch that moved the view, at most this many...
PINCH_REOPEN_WINDOW = 3600.0  # ...in this many seconds: the emulator itself then needs a restart
BLOCKED_WAIT = 180  # seconds the game stays closed after "Unable to attack Village!", at least...
BLOCKED_WAIT_MAX = 300  # ...and at most (a different wait each time)
STOP_APP_WAIT = 3  # after closing the game, before opening it again


class RecoveryMixin:
    """Getting the game going again (a part of :class:`farmbot.bot.Bot`)."""

    def _mend_pinch(self) -> None:
        """A zoom-out moved the map over instead of zooming (the emulator's
        pinch stopped getting through: LDPlayer's two-finger touch, which
        its ctrl+scroll zoom uses too). Reopening the game brings it back."""
        if not self.game.pinch_pans:
            return
        self.game.pinch_pans = False
        if self._refocus_mends_pinch():
            return
        now = self.game.clock()
        recent = [t for t in getattr(self, "_pinch_reopens", []) if now - t < PINCH_REOPEN_WINDOW]
        if len(recent) >= PINCH_REOPENS:
            log.warning("Zooming out still moves the view after reopening the game %d times: restart the emulator "
                        "to bring its two-finger touch back (the view is dragged back after each zoom-out meanwhile)",
                        len(recent))
            self._pinch_reopens = recent
            return
        self._pinch_reopens = recent + [now]
        log.warning("Zooming out stopped working (the view moved instead): reopening the game")
        self.status("Reopening the game (zooming out stopped working)")
        self.game.device.stop_app(self.config.device.package)
        self.game.wait(STOP_APP_WAIT)
        self.ensure_game_running()
        self._left_selected = self._left_zoomed_in = False  # (the game opens afresh)
        screens.settle(self.game)

    def _refocus_mends_pinch(self) -> bool:
        """The quick mend first: the game sent to the background and brought
        back (it forgets the touch it thought was held), then one zoom-out to
        see that it zooms again. False if the device can't, or the pinch still
        only drags the map (the game is reopened then)."""
        refocus = getattr(self.game.device, "refocus_app", None)
        if refocus is None:
            return False
        log.info("Zooming out isn't working: putting the game in the background and back")
        self.status("Bringing the game back (zooming out stopped working)")
        try:
            refocus(self.config.device.package)
        except Exception as exc:  # noqa: BLE001 (the reopen below is the way out)
            log.info("Couldn't put the game in the background and back (%s)", exc)
            return False
        self.game.wait(REFOCUS_SETTLE)
        if screens.settle(self.game) is not screens.Screen.HOME:
            return False
        self.game.zoom_out(force=True)
        if self.game.pinch_pans:
            self.game.pinch_pans = False
            log.info("Zooming out still moves the view: reopening the game")
            return False
        log.info("Zooming out works again")
        return True

    def _centred(self, zoom: bool = False) -> None:
        """TEMPORARY (the game's November 2026 update): back from a battle,
        the village no longer comes back centred. Before a job that taps
        the map (collecting, the loot cart, the treasury, gravestones, the
        boat), put the zoomed-out village back where the game showed it
        when it loaded: once a round, and only in a round that has such a
        job. The first zoomed-out village after a load is kept as the
        centred one (with the game already open when the bot started, the
        first one seen is all there is). Once the game has come back
        centred RECENTRE_RETIRE rounds in a row (fixed in an update), it
        isn't looked at again; RECENTRE off: never. The village is zoomed
        out first, once a round (back from a battle it's zoomed in a
        little); ``zoom``: zoomed out again (the boat: the view may be as
        the last job left it)."""
        if zoom or self._zoom_due:
            self._zoom_due = False
            self.game.zoom_out()
            self._left_zoomed_in = False
            self._mend_pinch()  # (the pinch only dragged the map: mended before the job taps it)
            if self._home_fresh or self.game.zoom_reference is None:
                # The village all the way out, as the game loaded it: a later
                # zoom-out leaving it well bigger didn't zoom (see Game._pinch_ignored).
                self.game.zoom_reference = self.game.refresh().copy()
        if not (RECENTRE and self._centre_due) or self._centred_in_a_row >= RECENTRE_RETIRE:
            return
        self._centre_due = False
        screen = self.game.refresh()
        if self._home_view is None or self._home_fresh:
            self._home_view, self._home_fresh = screen.copy(), False
            return
        if self.game.recentre(self._home_view) is not None:
            self._centred_in_a_row = 0
            return
        self._centred_in_a_row += 1
        if self._centred_in_a_row >= RECENTRE_RETIRE:
            log.info("The village has come back centred %d rounds in a row: no longer checked", RECENTRE_RETIRE)

    def use_device(self, device: Device) -> None:
        """Drive ``device`` from now on: the emulator was closed and opened
        again (another farm had a turn), so the game opens afresh, rested,
        and the display is checked again."""
        self.game.device = device
        self.game.screen = None
        self._left_selected = self._left_zoomed_in = False  # (the game opens afresh)
        self._fresh_at = None
        self._check_display()

    def restart_game(self) -> None:
        """Closes the game and starts it again (after a failed round)."""
        log.warning("Restarting the game after a failed round")
        self.game.device.stop_app(self.config.device.package)
        self.game.wait(STOP_APP_WAIT)
        self.ensure_game_running()

    def _wait_out_blocked(self, exc: Exception) -> None:
        """"Unable to attack Village! Try again later.": a battle left without
        surrendering still runs, and the game won't start another until it's
        over. Close the game, wait 3 to 5 minutes, start it again: the next
        round searches again from the village."""
        seconds = self.game.rng.uniform(BLOCKED_WAIT, BLOCKED_WAIT_MAX)
        log.warning("%s: closing the game for %.1f minutes [%s]", exc, seconds / 60, self._diagnostics())
        self._save_error_screen()
        self.status(f"Can't attack yet: the game is closed for {round(seconds / 60)} minutes")
        self.game.device.stop_app(self.config.device.package)
        self._rest(seconds)
        self.checkpoint()
        self.ensure_game_running()
        log.info("The game is back after the lockout: searching again")

    def _leave_to_other_device(self, on: bool | None = None) -> None:
        """Whether "Another device is connecting" is left up (bot.other_device
        not "reload") rather than its Reload tapped: see village.clear_popups."""
        if on is None:
            on = self.config.bot.other_device != "reload" and not self._device_reload_next
        try:
            self.game.leave_to_other_device = on
        except AttributeError:  # (a stand-in game that takes no new attributes)
            pass
        self._device_reload_next = False

    def _other_device_shown(self) -> bool:
        """bot.other_device leaves the account to another device, and its
        window shows now."""
        if self.config.bot.other_device == "reload" or not getattr(self.game, "leave_to_other_device", False):
            return False
        try:
            self.game.refresh()
            return village.another_device(self.game)
        except Exception as exc:  # noqa: BLE001 - (the emulator gone, say: the usual recovery follows)
            log.debug("Couldn't look for the other device's window: %s", exc)
            return False

    def _wait_for_other_device(self) -> None:
        """The account was opened on another device: left to it for
        bot.other_device_wait minutes ("wait") or until Resume ("pause"); then
        the next round's Reload takes it back (once: if the other device takes
        it again, it's left again)."""
        cfg = self.config.bot
        log.info("Another device is playing this account: %s", "paused until Resume" if cfg.other_device == "pause"
                 else f"waiting {cfg.other_device_wait} min")
        self.notifier.send("Playing on another device", "Someone opened this account elsewhere, so the farm "
                           + ("pauses: press Resume to carry on." if cfg.other_device == "pause" else
                              f"waits {cfg.other_device_wait} minute{'s' if cfg.other_device_wait != 1 else ''} "
                              "before taking it back."), "on_stopped", "info")
        if cfg.other_device == "pause":
            self.pause_event.set()  # (the window shows Resume: see its "status" event)
            self.status(PLAYING_ELSEWHERE)
            while self.pause_event.is_set():
                self.game.rest(OTHER_DEVICE_POLL)  # (only Stop ends it, not your clicks as Resume is pressed)
            if self._watcher is not None:
                self._watcher.clear()
            log.info("Resumed")
            self.status("Resuming")
        else:
            until = (self._now() + timedelta(minutes=cfg.other_device_wait)).strftime("%H:%M")
            self.status(f"You're playing on another device: farming again at {until}")
            self._rest(cfg.other_device_wait * 60)
            self.checkpoint()
        self._device_reload_next = True  # (the next round takes it back)

    def _wait_out_maintenance(self, exc: Exception) -> None:
        """Supercell's maintenance break: the game is closed and looked at
        again every few minutes, until it opens (said once, not every look).
        Stops only after MAINTENANCE_MOST."""
        now = self._now()
        if self._maintenance_since is None:
            self._maintenance_since = now
            log.warning("%s: waiting it out, looking again every %d minutes", exc, MAINTENANCE_LOOK // 60)
            self._save_error_screen()
            self.notifier.send("Maintenance break", "Clash of Clans is on a maintenance break: the farm waits and "
                               "carries on when it's over.", "on_stopped", "info")
        elif now - self._maintenance_since >= MAINTENANCE_MOST:
            hours = MAINTENANCE_MOST.total_seconds() / 3600
            raise screens.MaintenanceBreak() from RuntimeError(f"still on it after {hours:g} hours")
        self.status(f"Maintenance break: looking again in {MAINTENANCE_LOOK // 60} min")
        try:
            self.game.device.stop_app(self.config.device.package)
        except DeviceError as stop:
            log.info("Couldn't close the game: %s", stop)
        self._rest(MAINTENANCE_LOOK)
        self.checkpoint()

    def _check_display(self) -> None:
        """The display Android uses put back to the standard (an emulator
        the bot sets up), or warned about (manual): another size or density
        draws the game's windows at sizes its pictures don't match. The
        game, if running, is closed to start again at the right one. A phone
        keeps its own: the game's scale is measured there."""
        from farmbot.config import EMULATORS

        if self.config.device.mode == "phone":
            return
        emulator = self.config.device.mode in EMULATORS
        try:
            wrong = display.check(self.game.device, fix=emulator)
        except Exception as exc:  # noqa: BLE001 - a check that fails isn't a reason not to play
            log.warning("Couldn't check the display: %s", diag.failure(exc))
            return
        if not wrong:
            return
        if emulator:
            log.warning("The emulator's display was off: %s. Closing the game to start it at the right one",
                        "; ".join(wrong))
            self.game.device.stop_app(self.config.device.package)
            self.game.screen = None
        else:
            std = display.standard
            log.warning("This device's display isn't the one COCFARM's pictures were made on: %s. "
                        "Buttons may be missed; set it to %dx%d at %d DPI", "; ".join(wrong),
                        std.WIDTH, std.HEIGHT, std.DPI)

    def _log_device(self) -> None:
        """The game's version and the device's display, once a run: what a
        failure later on may come down to (a game update, a changed display)."""
        found = diag.device_facts(self.game.device, self.config.device.package)
        if found:
            log.info("Playing on %s", diag.describe_facts(found))
        from farmbot import compat

        folder = instances.resolve(self.config, ".")
        try:
            old = compat.changed(folder, found.get("game"))
        except Exception as exc:  # noqa: BLE001 - a check that fails isn't a reason not to play
            log.info("Couldn't compare the game's version: %s", exc)
            old = None
        if old:
            log.info("The game updated from %s to %s: the home screen gets a look first", old, found["game"])
            self._updated_from = (old, found["game"])
            self._version_folder = folder

    def _look_after_update(self, home: bool = True) -> None:
        """The first home screen after a game update: the buttons and the
        resource bars still seen as before? (``farmbot/compat.py``). Not on
        a screen that isn't the home one for sure (a news window the update
        brought, not closed yet): looked at next round instead."""
        update = self._updated_from
        if update is None or not home:
            return
        self._updated_from = None
        from farmbot import compat

        problems = compat.check_home(self.game, self.config.regions)
        folder = self._version_folder
        if folder is not None:
            compat.keep(folder, update[1])  # (looked at: not again)
        if not problems:
            log.info("After the game's update to %s: the home screen looks as before", update[1])
            return
        text = compat.advice(*update, problems)
        log.warning(text)
        self.notifier.send("The game updated: check COCFARM", text, "on_critical_error", "error")

    def recover(self) -> None:
        """After a failed round: close the game and start it again, or, if
        that can't be done (the device doesn't answer), the emulator."""
        try:
            self.restart_game()
            return
        except (Stopped, GameNotInstalled, village.OtherDevice):  # a new emulator won't install the game; (OtherDevice:
            raise  # the game restarted onto "Another device is connecting": left to you, not taken back)
        except Exception as exc:  # ADB gone, say: the emulator needs restarting
            log.error("Couldn't restart the game: %s", diag.failure(exc))
        if self._reopen_device is None:
            log.error("The game couldn't be restarted, and the emulator can't be restarted from here")
            return
        log.warning("Restarting the emulator")
        self.status("Restarting the emulator")
        self.notifier.send("Restarting the emulator", "The game kept failing, so COCFARM is restarting the "
                           "emulator. It carries on by itself once the game is back.", "on_emulator_restart", "warn")
        self.game.device = self._reopen_device()
        self.game.screen = None
        self._check_display()
        self.ensure_game_running()
