"""The Settings page, and the emulator's settings."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QSizePolicy
from qfluentwidgets import (BodyLabel, CaptionLabel, ComboBox, EditableComboBox, FluentIcon as FIF, LineEdit,
                            PrimaryPushButton, ProgressBar, PushButton, SettingCardGroup, StrongBodyLabel)

from farmbot import __version__, i18n, standard
from farmbot.form import parse_amount
from farmbot.glyphs import Glyph
from farmbot.guiparts.bindings import bind_choice, bind_combo, bind_line, Binding
from farmbot.guiparts.cards import _add_expanding, Card, ListCard, MoreCard
from farmbot.guiparts.dialogs import SuggestedDialog, VillageDialog
from farmbot.guiparts.looks import _muted, ICON_TOOLS, tint
from farmbot.guiparts.pages import Group, TabbedPage
from farmbot.i18n import tr
from farmbot.look import MUTED

THEMES = {"auto": "Follow Windows", "light": "Light", "dark": "Dark"}
def emulator_defaults() -> dict[str, dict[str, str]]:
    """Emulator -> setting -> what COCFARM sets it to, read from what each
    emulator's set-up writes (``farmbot/standard.py`` in its own terms)."""
    from farmbot import bluestacks, ldplayer, mumu

    m, b = mumu.WANTED, bluestacks.wanted_settings()
    ld = {flag: want for flag, (_key, want) in ldplayer.MODIFY.items()}
    off = lambda v: "off" if str(v).lower() in ("0", "false") else "on"  # noqa: E731
    return {
        "MuMu Player": {
            "Screen": f"{m['resolution_width.custom']} x {m['resolution_height.custom']}",
            "DPI": m["resolution_dpi.custom"],
            "Frame rate": f"{m['max_frame_rate']} FPS",
            "Vertical sync": off(m["vertical_sync"]),
            "High / adaptive FPS": off(m["dynamic_adjust_frame_rate"]),
            "CPU cores": m["performance_cpu.custom"],
            "Memory": f"{m['performance_mem.custom']} GB",
            "Phone": f"{m['phone_brand']} {m['phone_model']} ({m['phone_miit']})",
        },
        "LDPlayer": {
            "Screen": f"{standard.WIDTH} x {standard.HEIGHT}",
            "DPI": str(standard.DPI),
            "Frame rate": f"{ldplayer.CONFIG['basicSettings.fps']} FPS",
            "Vertical sync": off(ldplayer.CONFIG["basicSettings.verticalSync"]),
            "High / adaptive FPS": off(ldplayer.CONFIG["basicSettings.heightFrameRate"]),
            "CPU cores": str(ld["--cpu"]),
            "Memory": f"{ld['--memory'] / 1024:g} GB",
            "Phone": f"{ld['--manufacturer']} {ld['--model']}",
        },
        "BlueStacks": {
            "Screen": f"{b['fb_width']} x {b['fb_height']}",
            "DPI": str(b["dpi"]),
            "Frame rate": f"{b['max_fps']} FPS",
            "Vertical sync": off(b["enable_vsync"]),
            "High / adaptive FPS": off(b["enable_high_fps"]),
            "CPU cores": str(b["cpus"]),
            "Memory": f"{b['ram'] / 1024:g} GB",
            "Phone": f"{standard.BRAND} {standard.MODEL_NAME} ({standard.MODEL})",
        },
    }


class SettingsPageMixin:
    """The Settings page (a part of :class:`farmbot.gui.FarmbotWindow`)."""

    # ------------------------------------------------------------ emulator
    def _emulator_cards(self, group: SettingCardGroup, more: MoreCard) -> None:
        """Settings → Emulator's first cards: the emulator, its instance, and
        the connection and game check (the onboarding walks through these too);
        the ones rarely needed go in ``more``."""
        self.segments(group, "device.mode", FIF.PHONE, "Emulator",
                      "The Android emulator Clash of Clans runs in on this PC. Other: any device by its address "
                      "(its Device address).", {"bluestacks": "BlueStacks", "ldplayer": "LDPlayer", "mumu": "MuMu",
                                   "manual": "Other"}, width=90)
        self.bluestacks_info = BodyLabel("")
        self.bluestacks_info.setWordWrap(True)
        self.bluestacks_info.setMinimumWidth(240)
        self.bluestacks_info.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        refresh = PushButton(FIF.SYNC, "Look again")
        refresh.setToolTip("Look for BlueStacks, LDPlayer and MuMu again, e.g. after installing one")
        refresh.clicked.connect(self._find_bluestacks)
        self.found_card = self._card(more, None, FIF.VIEW, "On this PC", "", self.bluestacks_info, refresh)
        self.instance_box = EditableComboBox()
        self.instance_box.setFixedWidth(240)
        self.instance_box.setPlaceholderText("Main instance")
        self._bind("device.bluestacks_instance", bind_combo(self.instance_box))
        self.instance_card = self._card(group, "device.bluestacks_instance", FIF.APPLICATION, "BlueStacks window",
                                        "Which BlueStacks instance plays the game. Empty uses the main one.",
                                        self.instance_box)
        self.shown_when("device.mode", "device.bluestacks_instance", when="bluestacks")
        self.number(group, "device.ldplayer_index", FIF.COPY, "LDPlayer instance number",
                    "1 is the first instance in LDMultiPlayer.")
        self.shown_when("device.mode", "device.ldplayer_index", when="ldplayer")
        self.number(group, "device.mumu_index", FIF.COPY, "MuMu instance number",
                    "1 is the first instance in MuMu Multi-instance.")
        self.shown_when("device.mode", "device.mumu_index", when="mumu")
        self.text(group, "device.serial", FIF.CONNECT, "Device address",
                  "For Emulator = Other: the ADB address of any emulator or phone, e.g. 127.0.0.1:5555.", width=200)
        self.shown_when("device.mode", "device.serial", when="manual")
        self.switch(more, "device.launch_emulator", FIF.ROBOT, "Open the emulator automatically",
                    "When you press Start and it isn't open yet.")

        test = PushButton(FIF.SYNC, "Check now")
        test.clicked.connect(self._test_connection)
        self.test_button = test
        self.device_result = CaptionLabel("Not checked yet")
        self.device_result.setWordWrap(True)
        tint(self.device_result, MUTED)
        self._card(group, None, FIF.CONNECT, "Check the connection",
                   "Opens the emulator if needed and sets it up for COCFARM (it may restart once).",
                   self.device_result, test)
        self.game_installed = CaptionLabel("Not checked yet")
        self.game_logged_in = CaptionLabel("Not checked yet")
        for label in (self.game_installed, self.game_logged_in):
            label.setWordWrap(True)
            tint(label, MUTED)
        self._card(group, None, FIF.GAME, "Clash of Clans installed",
                   "Install it from the Play Store inside the emulator.", self.game_installed)
        self._card(group, None, FIF.VPN, "Signed in to your account",
                   "Open the game once in the emulator and sign in; COCFARM can't do this part.", self.game_logged_in)
        self.fix_button = PrimaryPushButton("")
        self.fix_button.clicked.connect(lambda: self._do_fix(self.fix_action, retry=self._test_connection))
        self.fix_action = ""
        self.fix_card = self._card(group, None, FIF.INFO, "What to do", " ", self.fix_button)
        self.fix_card.hide()

    def _mirror(self, path: str, binding: Binding, card: Card) -> None:
        """Show the setting ``path`` (bound elsewhere) on a second card too."""
        self.mirrors.setdefault(path, []).append(binding)
        self.mirror_cards.setdefault(path, []).append(card)

        def changed(*_):
            if not self._syncing and self._value(path) != binding.get():
                self._set_value(path, binding.get())

        binding.connect(changed)

    def _sync_mirrors(self) -> None:
        self._syncing = True
        try:
            for path, bindings in self.mirrors.items():
                value = self._value(path)
                for b in bindings:
                    if b.get() != value:
                        b.set(value)
        finally:
            self._syncing = False

    def show_village(self) -> None:
        """The village data kept for this account, in a window."""
        self._dialog = VillageDialog(self.village_file(self.config.profiles.active or None), self)
        self._dialog.show()

    def _minimums_typed(self, *_) -> None:
        self.config.search.minimums_by_hand = True
        self._show_suggested()

    def _suggested_switched(self, on: bool) -> None:
        if on == (not self.config.search.minimums_by_hand):
            return  # (shown again, not switched)
        if on:
            self._suggested_minimums()
        else:  # the amounts stay as they are, now yours
            self.config.search.minimums_by_hand = True
            self._show_suggested()
            self._changed()

    def show_suggested_table(self) -> None:
        village = self.current_village()
        self._dialog = SuggestedDialog(village.town_hall if village else None, self)
        self._dialog.show()

    def _suggested_minimums(self) -> None:
        """Back to the Town Hall's amounts (or the starting ones), which then
        follow the Town Hall again."""
        from farmbot.config import SEARCH_DEFAULTS, town_hall_minimums

        self.config.search.minimums_by_hand = False
        village = self.current_village()
        amounts = town_hall_minimums(village.town_hall) if village else SEARCH_DEFAULTS
        for kind, amount in amounts.items():
            self.bindings[f"search.min_{kind}"].set(f"{amount:,}")
        self._show_suggested()
        self._changed()

    def _show_suggested(self) -> None:
        from farmbot.config import town_hall_minimums

        card = getattr(self, "suggested_card", None)
        if card is None:
            return
        by_hand = self.config.search.minimums_by_hand
        switch = self.suggested_switch
        if switch.isChecked() == by_hand:
            switch.blockSignals(True)
            switch.setChecked(not by_hand)
            switch.blockSignals(False)
        village = self.current_village()
        if village is None:
            amounts = "Your Town Hall isn't known yet (the bot reads it from the game): 300,000 gold and elixir. "
        else:
            amount = town_hall_minimums(village.town_hall)["gold"]
            amounts = f"Town Hall {village.town_hall}: {amount:,} gold and {amount:,} elixir. "
        # Each part in the window's language: the joined text is none the catalog has.
        card.help_text = tr(amounts) + tr("Off: the amounts above are yours and stay as you set them." if by_hand else
                                          "They follow your Town Hall as it goes up. Typing your own turns this off.")
        card.show_error(None)

    def _fit_search_minimums(self, storage: dict[str, int] | None = None) -> None:
        """Search minimums never set by hand: from the Town Hall if it's
        known, else the storages (``storage``: just read; None: as shown),
        as the bot does (see ``config.search_minimums_for``)."""
        from farmbot.config import search_minimums_for

        paths = {k: f"search.min_{k}" for k in ("gold", "elixir", "dark")}
        if any(self._value(p) is None for p in paths.values()):
            return
        try:
            current = {k: parse_amount(self._value(p) or "0") for k, p in paths.items()}
            if storage is None:
                storage = {k: parse_amount(self._value(f"storage.{k}")) for k in paths
                           if str(self._value(f"storage.{k}") or "").strip()}
        except ValueError:
            return
        village = self.current_village()
        for kind, least in search_minimums_for(storage, current, village and village.town_hall,
                                               self.config.search.minimums_by_hand).items():
            if self._value(paths[kind]) != f"{least:,}":
                self._set_value(paths[kind], f"{least:,}")

    def _emulator_defaults(self) -> ListCard:
        """What COCFARM sets each emulator to (``farmbot/standard.py``): shown,
        not settings."""
        card = ListCard("Emulator set-up (fixed)",
                        "What COCFARM sets each emulator to. Changes in the emulator are put back when it connects.")
        grid = QGridLayout()
        grid.setHorizontalSpacing(24)
        grid.setVerticalSpacing(4)
        rows = emulator_defaults()
        names = list(rows)
        for col, name in enumerate(names, start=1):
            grid.addWidget(StrongBodyLabel(name), 0, col)
        for row, setting in enumerate(rows[names[0]], start=1):
            grid.addWidget(_muted(BodyLabel(setting)), row, 0)
            for col, name in enumerate(names, start=1):
                value = BodyLabel(rows[name][setting])
                value.setWordWrap(True)  # (a phone's name, in the smallest window)
                grid.addWidget(value, row, col, Qt.AlignTop)
                grid.setColumnStretch(col, 1)
        card.column.addLayout(grid)
        self.emulator_defaults_card = card
        return card

    def _do_fix(self, action: str, retry: Callable[[], None]) -> None:
        """The button under a problem: do the next step it names."""
        if action == "setup":  # the emulator or its instance
            self.show_page("Settings", "settings")
        elif action == "autostart":
            self.bindings["device.launch_emulator"].set(True)
            self._autosave()
            retry()
        elif action == "pictures":
            self.show_page("Settings", "pictures")
        elif action == "logs":
            import os

            folder = Path("logs").resolve()
            folder.mkdir(exist_ok=True)
            os.startfile(str(folder))  # Windows: opens it in Explorer
        else:
            retry()

    # ------------------------------------------------------------ advanced
    def _settings(self) -> TabbedPage:
        page = TabbedPage("settings", "Settings", "Your emulator, how COCFARM looks, alerts on your phone, and help.")
        tab = page.tab("settings", "Emulator", "How COCFARM finds and controls the emulator: set once.")
        emulator = tab.add(Group("Emulator"))
        # Set once and rarely looked at again: folded.
        link = MoreCard(FIF.PHONE, "More emulator options", "What's installed, opening it by itself, its sound, and ADB")
        self._emulator_cards(emulator, link)
        self.switch(link, "device.enable_adb", ICON_TOOLS, "Turn on ADB",
                    "ADB is how COCFARM controls the emulator in the background. If it's off, COCFARM turns it on "
                    "(the emulator restarts once).")
        self.depends("device.mode", "device.enable_adb", when=("bluestacks", "ldplayer"))  # always on in MuMu
        self.switch(link, "device.mute", FIF.MUTE, "Keep the emulator muted",
                    "Turns the emulator's sound down to nothing each time COCFARM connects to it. On by default. "
                    "Off: the volume is left as you set it.")
        # Only shown, never changed, and rarely looked at: folded too.
        fixed = MoreCard(FIF.FIT_PAGE, "Emulator set-up", "The screen, frame rate and memory COCFARM sets each emulator to")
        fixed.addSettingCard(self._emulator_defaults())
        self.ldplayer_box = EditableComboBox()
        self.ldplayer_box.setFixedWidth(240)
        self.ldplayer_box.setPlaceholderText("Newest installed")
        self._bind("device.ldplayer", bind_combo(self.ldplayer_box))
        self._card(link, "device.ldplayer", FIF.APPLICATION, "LDPlayer version",
                   "Which LDPlayer to use (9 or newer). Empty uses the newest one installed.", self.ldplayer_box)
        self.shown_when("device.mode", "device.ldplayer", when="ldplayer")
        self.text(link, "device.adb_path", ICON_TOOLS, "ADB program",
                  "\"adb\" uses the one that comes with the emulator; or the full path to adb.exe.", width=200)
        _add_expanding(emulator, link)
        _add_expanding(emulator, fixed)

        tab = page.tab("app", "App", "COCFARM itself: how it looks, and its updates.")
        look = tab.add(Group("Appearance"))
        self.segments(look, "bot.theme", FIF.PALETTE, "Theme", "Light or dark window. Follow Windows uses your "
                      "Windows setting.", THEMES, width=120)
        from farmbot import gui_lang

        languages = ComboBox()
        self._bind("bot.language", bind_choice(languages, {
            code: own if own == name else f"{own} · {name}"  # the language Windows is in first
            for code, name, own in i18n.available(first=gui_lang.system_language())}))
        languages.setMinimumWidth(220)
        languages.setMaxVisibleItems(10)  # (30 languages: the list scrolls rather than fill the screen)
        self._card(look, "bot.language", FIF.LANGUAGE, "Language", "The window's language. It changes when "
                   "COCFARM opens again.", languages)

        updates = tab.add(Group("Updates"))
        self.update_button = PushButton(FIF.SYNC, "Check now")
        self.update_button.clicked.connect(self._update_clicked)
        self.update_progress = ProgressBar()
        self.update_progress.setFixedWidth(160)
        self.update_progress.hide()
        self.update_card = self._card(updates, None, FIF.UPDATE, f"COCFARM {__version__}",
                                      "Updates come from COCFARM's GitHub releases. Your settings and history are kept.",
                                      self.update_progress, self.update_button)
        news = PushButton(FIF.MEGAPHONE, "What's new")
        news.clicked.connect(lambda: self._whats_new(force=True))
        self.update_card.hBoxLayout.insertWidget(self.update_card.hBoxLayout.indexOf(self.update_button), news)
        self.switch(updates, "bot.check_updates", FIF.ROBOT, "Look for updates by itself",
                    "Checks GitHub when the window opens, and every hour while it's open.")
        if self.farm == 1:  # (one page for every farm: the main window's)
            self._web_group(tab)
        tab = page.tab("alerts", "Alerts", "Messages on your phone through Discord or Telegram, or on this PC, so "
                       "you know what the bot did while you were away. Optional: set up any of them.")
        where = tab.add(Group("Where they go"))
        self.text(where, "notify.discord_webhook", FIF.LINK, "Discord webhook",
                  "Messages go to a Discord channel: Server Settings → Integrations → Webhooks → New Webhook → "
                  "Copy Webhook URL, then paste it here.", width=300)
        self.text(where, "notify.telegram_token", FIF.SEND, "Telegram bot token",
                  "Messages from your own Telegram bot: write /newbot to @BotFather, then paste the token it gives "
                  "you here.", width=300)
        find_chat = PushButton(FIF.SEARCH, "Find my chat")
        find_chat.setToolTip("Send your bot any message in Telegram first, then press this")
        find_chat.clicked.connect(self._find_telegram_chat)
        self.telegram_chat = LineEdit()
        self.telegram_chat.setFixedWidth(150)
        self._bind("notify.telegram_chat_id", bind_line(self.telegram_chat))
        self._card(where, "notify.telegram_chat_id", FIF.CHAT, "Telegram chat",
                   "Where the bot writes. Send your bot a message in Telegram, then press Find my chat.",
                   self.telegram_chat, find_chat)
        self.switch(where, "notify.desktop", FIF.MEGAPHONE, "Windows notifications",
                    "The same messages as notifications on this PC (they show as from Windows PowerShell).")
        self.shown_when("notify.telegram_token", "notify.telegram_chat_id")
        notify = problems = MoreCard(FIF.MESSAGE, "Which messages to send", "Storages, stops, upgrades, raids, a daily summary and "
                                     "problems")
        self.switch(notify, "notify.on_storage_full", FIF.SAVE, "When storage is full",
                    "A message when the storages you picked under How it plays → When to stop are full, or the "
                    "amounts you set there are reached.")
        self.switch(notify, "notify.on_stopped", FIF.POWER_BUTTON, "When the bot stops",
                    "After a run, or when a problem stops it.")
        self.switch(notify, "notify.daily_summary", FIF.MAIL, "Daily summary",
                    "Yesterday's attacks and loot, sent after midnight.")
        self.switch(notify, "notify.on_raids", Glyph.CASTLE, "After Clan Capital raids",
                    "The districts raided, each with its % destroyed before and after.")
        self.number(notify, "notify.progress_every", FIF.SYNC, "Progress update every",
                    "Attacks, loot and the run so far, every so many attacks. 0: none.", suffix="attacks")
        self.switch(notify, "notify.on_upgrade_done", FIF.CONSTRACT, "When an upgrade is done",
                    "A message once a building, hero or research the village data showed under way is finished.")
        self.switch(notify, "notify.on_upgrade_started", FIF.CONSTRACT, "When an upgrade starts",
                    "A message when COCFARM starts an upgrade: what it is, and when it'll be done.")
        self.switch(problems, "notify.on_critical_error", FIF.INFO, "When a round fails",
                    "An alert when an error makes COCFARM restart the game, or stops the bot.")
        self.switch(problems, "notify.on_deploy_failed", FIF.PEOPLE, "When troops won't deploy",
                    "An alert when no troop or hero would go down in a battle, after every retry.")
        self.switch(problems, "notify.on_emulator_restart", FIF.PHONE, "When the emulator is restarted",
                    "A message when the game kept failing and COCFARM restarted the emulator.")
        self.number(problems, "notify.alert_cooldown_minutes", FIF.HISTORY, "Same alert at most every",
                    "Repeats inside this time aren't sent; the next alert says how many there were.", suffix="min")
        test_notify = PushButton(FIF.SEND, "Send")
        test_notify.clicked.connect(self._test_notify)
        self.notify_result = CaptionLabel("")
        self._card(where, None, FIF.SEND, "Send a test message", "Sends a message to each of the above that's set up.",
                   self.notify_result, test_notify)
        _add_expanding(where, notify)
        page.tab("report", "Help", "Check the bot's vision", self._bug_report)
        page.on_show["report"] = self._refresh_error_screens
        page.tab("pictures", "Pictures", "COCFARM finds buttons by comparing the screen with small pictures of "
                 "them. Pick one, show the screen it's on, and drag a box tightly around it.", self._pictures)
        return page
