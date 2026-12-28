"""The dashboard in a browser: its settings, and what it shows and does (farmbot/web.py)."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from qfluentwidgets import CaptionLabel, FluentIcon as FIF, PushButton

from farmbot import instances
from farmbot.guiparts.dialogs import DevicesDialog
from farmbot.guiparts.looks import tint
from farmbot.guiparts.pages import Group
from farmbot.look import BAD, MUTED

if TYPE_CHECKING:
    from farmbot.gui import FarmbotWindow

log = logging.getLogger("farmbot.gui")  # (its lines keep the name they had in gui.py)


class BrowserMixin:
    """The dashboard in a browser (a part of :class:`farmbot.gui.FarmbotWindow`)."""

    # ------------------------------------------------------------ dashboard in a browser
    def _web_group(self, tab) -> None:
        group = tab.add(Group("Dashboard in a browser"))
        self.switch(group, "web.enabled", FIF.GLOBE, "Dashboard in a browser",
                    "A page with what the farms are doing, the loot and the latest attacks.")
        self.number(group, "web.port", FIF.CONNECT, "Port", "The number after the address's colon. Change it "
                    "only if another program uses it.")
        self.switch(group, "web.lan", FIF.PHONE, "Open from other devices",
                    "On: other devices on your network, or on your Tailscale, can open it. Without a PIN (below), "
                    "that's anyone on it. Off: this PC only.")
        self.switch(group, "web.control", FIF.PLAY, "Allow control",
                    "Start, pause and stop each farm from the page on this PC, and change its mode.")
        self.switch(group, "web.control_lan", FIF.PHONE, "Control from other devices",
                    "Phones and tablets get the buttons too, once you've set a PIN below. The page isn't encrypted: "
                    "someone on the same Wi-Fi with the right tools could take over. Use it on Wi-Fi you trust, or "
                    "over Tailscale.")
        manage = PushButton(FIF.PHONE, "Manage")
        manage.clicked.connect(self._web_manage)
        self.web_address = CaptionLabel("Off")
        self.web_address.setTextInteractionFlags(Qt.TextSelectableByMouse)
        copy = PushButton(FIF.COPY, "Copy")
        copy.clicked.connect(lambda: QApplication.clipboard().setText(self._web_url()))
        open_page = PushButton(FIF.LINK, "Open")
        open_page.clicked.connect(self._open_web)
        self.web_buttons = (copy, open_page, manage)
        for button in self.web_buttons:
            button.setEnabled(False)
        address = self._card(group, None, FIF.LINK, "Address", "Open it in a browser.", self.web_address, copy,
                             open_page)
        devices = self._card(group, None, FIF.PEOPLE, "PIN and devices",
                             "Set a PIN to open the page with, and see or sign out the devices that did.", manage)
        self.shown_when("web.enabled", "web.port", "web.lan", "web.control", address, devices)
        for needed in ("web.enabled", "web.lan", "web.control"):
            self.shown_when(needed, "web.control_lan")

    def _open_web(self) -> None:
        import webbrowser

        if self.web_server is not None:
            webbrowser.open(self.web_server.ticket_url())  # (signs this PC's browser in)

    def _web_manage(self) -> None:
        if self.web_server is not None:
            DevicesDialog(self.web_server.devices, self).exec()

    def _web_url(self) -> str:
        from farmbot import web

        server = self.web_server
        return web.address(server.port, server.lan) if server is not None else ""

    def _apply_web(self) -> None:
        """Start, stop or restart the dashboard's server to match the settings (the main window's)."""
        from farmbot import web, webauth

        cfg = self.config.web
        want = (cfg.port, cfg.lan, cfg.control, cfg.control_lan) if cfg.enabled else None
        server = self.web_server
        have = ((server.wanted_port, server.lan, server.control is not None, server.control_lan)
                if server is not None else None)
        error = ""
        if want != have:
            if server is not None:
                server.close()
                self.web_server = None
            if want is not None:
                try:
                    if self.web_devices is None:
                        self.web_devices = webauth.Devices(Path(self.config_path).with_name(webauth.FILE))
                    self.web_server = web.Dashboard(self._web_snapshot, cfg.port, cfg.lan, self.web_devices,
                                                    control=self._web_control if cfg.control else None,
                                                    control_lan=cfg.control_lan)
                except OSError as exc:
                    log.warning("Dashboard not started on port %d: %s", cfg.port, exc)
                    error = f"Port {cfg.port} is in use by another program: pick another."
        if hasattr(self, "web_address"):
            url = self._web_url()
            self.web_address.setText(error or url or "Off")
            tint(self.web_address, BAD if error else MUTED)
            for button in self.web_buttons:
                button.setEnabled(bool(url))

    def _web_choices(self, window: FarmbotWindow) -> dict:
        """What the page offers for ``window``'s farm (on the server's thread: only reads)."""
        from farmbot import playmodes

        if not window._running():
            actions = ["start"]
        elif window.switching_off():
            actions = []
        else:
            actions = ["resume" if window.pause_event.is_set() else "pause", "stop"]
        store = playmodes.load(window._modes_file())
        return {"actions": actions, "modes": store.names(), "mode": store.active}

    @staticmethod
    def _web_state(window: FarmbotWindow, status) -> str:
        """The farm's state in a word: asked to pause or stop, that it's still finishing what it's doing."""
        if window.switching_off():
            return "Stopping"
        if window._running() and window.pause_event.is_set() and (
                getattr(status, "state", "") != "paused" or status.headline.startswith("Pausing")):
            return "Pausing"
        return getattr(status, "word", "")

    def _web_control(self, n: int, do: str, mode: str, account: str = "") -> None:
        """A button on the page (on the server's thread): done on the window's."""
        self.events.put(("call", lambda: self._web_do(n, do, mode, account)))

    def _web_do(self, n: int, do: str, mode: str, account: str = "") -> None:
        """What the page asked of farm ``n`` (Start: with ``account``, one of
        those it shares its emulator between). The page may be old by now:
        nothing is done that the farm isn't in the middle of any more."""
        if not self.config.web.control or n not in instances.numbers():
            return
        from farmbot import webdata

        self._web_said.pop(n, None)
        if do == "start":
            window = self.farm_window(n)
            plays = self.farm_accounts(n)
            if account and account != plays.active:
                if not webdata.in_list(account, plays.switch_list) or not instances.detect_accounts() or window.switching_off():
                    return  # (else the text is a visitor's, or the farm can't tell its accounts apart)
                window.play_next[:] = [account]
                if window._running():
                    if window.pause_event.is_set():
                        window.start(show=False)
                    return
            elif window._running():
                return
            window.start(show=False)
            if not window._running():
                window.play_next.clear()
                self._web_said[n] = "It couldn't start: its window on the PC says why."
            return
        window = self.farm_window(n, create=False)
        if window is None:
            return
        if do == "mode":
            from farmbot import playmodes

            known = mode in playmodes.load(window._modes_file()).names()  # (else the text is a visitor's)
            error = window._use_mode(mode) if known else "there's no such mode any more."
            if error:
                self._web_said[n] = f"Mode not changed: {error}"
        elif not window._running() or window.switching_off():
            return
        elif do == "pause" and not window.pause_event.is_set():
            window.stop()
        elif do == "resume" and window.pause_event.is_set():
            window.start(show=False)
        elif do == "stop":
            window.play_next.clear()
            window.stop_soon()

    def _web_snapshot(self) -> dict:
        """What the dashboard shows (on its server's thread: no Qt here, only reads)."""
        from datetime import datetime

        from farmbot import webdata

        farms, switches = [], instances.detect_accounts()  # (told apart by name: it can be asked for one)
        for n, window in sorted(self.farm_windows().items()):
            status = getattr(window, "status_now", None)
            farms.append({"farm": n, "account": window.config.profiles.active,
                          "state": self._web_state(window, status), "headline": getattr(status, "headline", ""),
                          "detail": getattr(status, "detail", ""), "said": self._web_said.get(n, ""),
                          "next": next(iter(list(window.play_next)), ""), "switches": switches,
                          **(self._web_choices(window) if self.config.web.control else {})})
        if self.config.web.control:  # (not opened yet: they can be started)
            shown = {f["farm"] for f in farms}
            farms += [{"farm": n, "account": self.farm_profile(n), "state": "Stopped", "headline": "", "detail": "",
                       "switches": switches, "actions": ["start"]} for n in instances.numbers() if n not in shown]
            farms.sort(key=lambda f: f["farm"])
        rows = sorted((r for _, book in self._histories() for r in book.rows), key=lambda r: r.time)
        now = datetime.now()
        plays = [(n, self.farm_accounts(n)) for n in instances.numbers()]
        return {"updated": f"{now:%H:%M:%S}", "farms": farms, **webdata.earned(rows, now.date()),
                "accounts": webdata.compared(rows, now.date()),
                "people": webdata.people(self.profiles.names(), rows,
                                         [(n, p.active, list(p.switch_list)) for n, p in plays],
                                         self.profiles.village_path, now)}
