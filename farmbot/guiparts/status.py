"""What the bot is doing, as the Dashboard shows it: the state, its buttons, the base, today's numbers and the log."""

from __future__ import annotations

import logging
import time
from typing import Any

import numpy as np
from PySide6.QtCore import QPoint, QTimer
from PySide6.QtWidgets import QApplication
from qfluentwidgets import FluentIcon as FIF, SegmentedWidget, setCustomStyleSheet

from farmbot import instances, motion, wakeup
from farmbot.form import plan_facts, plan_summary, plan_warning
from farmbot.friendly import Status
from farmbot.guiparts.bindings import _fade_in, bind_segments, Binding
from farmbot.guiparts.log_panel import linked_log_line, LOG_MIN, WATCH_HOLD_MS, WATCH_MARGIN
from farmbot.guiparts.looks import _short, STATES, tint
from farmbot.i18n import tr
from farmbot.look import BAD, GOOD, INK, MUTED, ON_ACCENT, SUBTLE, TEXT, WARN


class StatusMixin:
    """The bot's state on the Dashboard (a part of :class:`farmbot.gui.FarmbotWindow`)."""

    def _watch_view(self) -> None:
        """The dashboard as it's best watched while farming: the base being
        scouted at the top of the window, this session under it, and the
        step-by-step log open at the bottom."""
        self._show_details(True)

        def scroll() -> None:  # once the open log is laid out and fitted
            self._fit_log()
            QTimer.singleShot(0, self._scroll_to_watch)
        QTimer.singleShot(0, scroll)

    def _scroll_to_watch(self) -> None:
        """The village's panel at the top of the window; remembered, so the
        view stays there while what's above it changes size."""
        page = self.pages["Dashboard"]
        panel = self.builder_panel if not self.builder_panel.isHidden() else self.home_panel
        top = panel.mapTo(page.widget(), QPoint(0, 0)).y()
        page.verticalScrollBar().setValue(max(top - WATCH_MARGIN, 0))
        self._watching = True

    def _keep_watch_view(self, *_) -> None:
        if getattr(self, "_watching", False):
            self._scroll_to_watch()

    def _hold_watch_view(self) -> None:
        """Something above the watched panels changed size: the page moves
        under the view for a moment while it's laid out again. Don't draw
        that moment; draw once the view is back on the panels."""
        if not getattr(self, "_watching", False):
            return
        viewport = self.pages["Dashboard"].viewport()
        viewport.setUpdatesEnabled(False)

        def thaw() -> None:
            self._keep_watch_view()
            viewport.setUpdatesEnabled(True)
        QTimer.singleShot(WATCH_HOLD_MS, thaw)

    def _stop_watching(self, *_) -> None:  # scrolled by hand: leave the page where it's put
        self._watching = False

    def _fit_log(self) -> None:
        """The open log fills the window under the village's panels, scrolled
        to the top, and is never taller than the window: its whole box shows
        at once, whatever the window's size."""
        self._log_fit_due = False
        if self.log_view.isHidden():
            return
        page = self.pages["Dashboard"]
        panel = self.builder_panel if not self.builder_panel.isHidden() else self.home_panel
        top = panel.mapTo(page.widget(), QPoint(0, 0)).y()
        log_top = self.log_view.mapTo(page.widget(), QPoint(0, 0)).y()
        window = page.viewport().height() - 2 * WATCH_MARGIN
        room = window - (log_top - top)
        height = max(min(LOG_MIN, window), min(room, window))
        if height != self.log_view.height() or self.log_view.minimumHeight() != height:
            lines = self.log_view.verticalScrollBar()
            at_end = lines.value() >= lines.maximum() - 2
            self.log_view.setFixedHeight(max(height, 40))
            if at_end:  # following the newest lines: still on them at the new height
                QTimer.singleShot(0, lambda: lines.setValue(lines.maximum()))

    def _fit_log_soon(self) -> None:
        if not getattr(self, "_log_fit_due", False):
            self._log_fit_due = True
            QTimer.singleShot(0, self.log_view, self._fit_log)  # (not once the window is gone)

    def _when_builders_busy(self, group) -> None:
        """Upgrades: what it does once every builder and laboratory is busy,
        one choice for the two settings behind it (upgrade.pause_when_idle,
        upgrade.wake_up)."""
        w = SegmentedWidget()
        w.setFixedWidth(3 * 130)
        busy = bind_segments(w, {"farm": "Keep farming", "pause": "Close the game", "close": "Close COCFARM"})
        busy.set("farm")  # (neither setting on: the two below only say when they are)

        def one(value: str) -> Binding:
            def set_(on: Any) -> None:
                if on:
                    busy.set(value)
                elif busy.get() == value:
                    busy.set("farm")
            return Binding(lambda: busy.get() == value, set_, busy.connect, [w])

        self._bind("upgrade.pause_when_idle", one("pause"))
        self._bind("upgrade.wake_up", one("close"))
        was = {"close": False}

        def chosen() -> None:  # Close COCFARM picked or left: its wake-up in Windows follows
            now = busy.get() == "close"
            if now != was["close"]:
                was["close"] = now
                self._wake_switched(now)

        busy.connect(chosen)
        busy.after_set(chosen)  # (set by the program too, as the switch it replaces did)
        card = self._card(group, "upgrade.wake_up", FIF.PAUSE, "When every builder is busy",
                          "Farm on, or close until the first upgrade is done. Needs the village data.", w)
        card.setToolTip("Keep farming: it farms on. Close the game: until the first upgrade is done. Close "
                        "COCFARM: the game, the emulator and COCFARM close, and Windows opens them again when the "
                        f"first upgrade is done (task \"{wakeup.TASK}\"); it farms just until it can pay for the "
                        "next one. Needs the village data. With war attacks on, both also come back when "
                        "battle day begins, and for the war's last hours if you have attacks left.")
        self.cards["upgrade.pause_when_idle"] = card

    def _show_resume_button(self) -> None:
        """Paused: Resume to carry on, the red Stop now to end."""
        self._show_stop_now_button()
        self.start_button.setText("Resume")
        self.start_button.setIcon(FIF.PLAY)
        self.start_button.setToolTip("Carry on farming (F5)")
        self.start_button.setEnabled(True)
        self._show_big_buttons()

    def _show_pause_button(self) -> None:
        self.stop_button.setText("Pause")
        self.stop_button.setIcon(FIF.PAUSE)
        self.stop_button.setToolTip("Pause once the current action is done (Esc)")
        if self.stop_button.property("red"):
            self.stop_button.setProperty("red", False)
            setCustomStyleSheet(self.stop_button, "", "")
        self.start_button.setText("Start")
        self.start_button.setToolTip("Start farming (F5)")

    def _show_stop_now_button(self) -> None:
        self.stop_button.setText("Stop now")
        self.stop_button.setIcon(FIF.CLOSE)
        self.stop_button.setToolTip("Stop straight away, even in the middle of a battle (Esc)")
        red = ("PushButton { background: #c42b1c; color: white; border: 1px solid #a3261a; }"
               "PushButton:hover { background: #d13438; }"
               "PushButton:pressed { background: #a3261a; color: rgba(255,255,255,0.8); }")
        self.stop_button.setProperty("red", True)
        setCustomStyleSheet(self.stop_button, red, red)

    # ------------------------------------------------------------ events
    def _show_status(self, status: Status) -> None:
        """Show what the bot is doing: the title bar chip and the Dashboard's big panel."""
        self.status_now = status
        fg, bg = STATES[status.state]
        chip = f"{status.symbol}  {tr(status.word)}"
        if self.state_chip.text() != chip:  # (a new state: let it show)
            _fade_in(self.state_chip, motion.MOVE, 0.25)
        self.state_chip.setText(chip)
        self.state_chip.setStyleSheet(f"color: {fg}; background: {bg}; border-radius: 11px; padding: 3px 12px; "
                                      "font-weight: 600;")
        self.status_label.setText(status.headline)
        self.status_label.setToolTip(status.detail)
        self.big_state.setText(chip)
        strip = "#6b7280" if status.state in ("ready", "stopped") else bg  # (their chips' grey: too faint here)
        self.state_strip.setStyleSheet(f"background: {strip}; border-radius: 2px;")
        self.big_headline.setText(status.headline)
        for n, (box, name, what) in enumerate(self.big_fact):
            box.setVisible(n < len(status.facts))
            if n < len(status.facts):
                name.setText(status.facts[n][0])
                what.setText(status.facts[n][1])
        self.big_facts.setVisible(bool(status.facts))
        detail = status.warning if status.facts else status.detail
        self.big_detail.setText(detail)
        tint(self.big_detail, WARN if status.warning else INK)
        self.big_detail.setVisible(bool(detail))
        self.big_hint.setText(status.detail.split("\n")[-1] if status.facts else "")  # ("Press Start (F5).")
        self.big_hint.setVisible(bool(status.facts))
        if status.state not in ("running", "attacking"):
            self.big_trouble.hide()
        self._show_big_buttons()

    def _show_ready(self, values: dict[str, Any]) -> None:
        """Before Start: what it will do with these (validated) settings."""
        self._show_status(Status("ready", "Ready to farm", plan_summary(values, lines=True), plan_facts(values),
                                 plan_warning(values)))

    def _stopped_status(self) -> Status:
        """Why the run ended, when, and what it did: a returning player sees
        at a glance whether it stopped by itself."""
        attacks = self.stats["attacks"] - self.run_from
        played = f"Stopped at {time.strftime('%H:%M')} after {attacks} attack{'s' * (attacks != 1)}."
        status = self.status_now
        if self.stopped_by_you:
            return Status("stopped", "Stopped by you", f"{played} Press Start to go again.")
        if status.state == "stopped" and status.headline != "Stopped":  # it said why: storage full, attacks played
            return Status("stopped", status.headline, f"{played} {status.detail}")
        return Status("stopped", "Stopped", f"{played} Press Start to go again.")

    def _show_big_buttons(self) -> None:
        """The Dashboard's big buttons follow the state: Start, Pause, Resume/Stop now, or the fix for a problem."""
        if not hasattr(self, "big_primary"):
            return
        running, paused = self._running(), self.pause_event.is_set()
        self.scout_card.setVisible(running)
        if running and paused:
            primary, secondary = "Resume", "Stop now"
        elif running:
            primary, secondary = "Pause", ""
        elif self.status_now.state == "problem" and self.problem:
            primary = self.problem.action_text
            secondary = "Show the log" if self.problem.action == "retry" else "Start again"
        else:
            primary, secondary = "Start", ""
        self.big_primary.setText(primary)
        self.big_primary.setProperty("english", primary)  # (what it does, whatever the language shown)
        self.big_primary.setToolTip({"Start": "Start farming (F5)", "Pause": "Pause once the current step is done (Esc)",
                                     "Resume": "Carry on farming (F5)"}.get(primary, ""))
        self.big_primary.setEnabled(primary not in ("Start", "Resume") or self.start_button.isEnabled())
        self.big_secondary.setText(secondary)
        self.big_secondary.setProperty("english", secondary)
        # Start, Pause, Resume and Stop now are in the title bar: here only a problem's fix.
        fixing = self.status_now.state == "problem" and self.problem is not None and not running
        self.big_primary.setVisible(fixing)
        self.big_secondary.setVisible(fixing and bool(secondary))

    def _big_primary_clicked(self) -> None:
        text = self.big_primary.property("english") or self.big_primary.text()
        if text in ("Start", "Resume"):
            self.start()
        elif text == "Pause":
            self.stop()
        elif self.problem:
            self._do_fix(self.problem.action, retry=self.start)

    def _big_secondary_clicked(self) -> None:
        text = self.big_secondary.property("english") or self.big_secondary.text()
        if text == "Stop now":
            self.stop()
        elif text == "Start again":
            self.start()
        elif text == "Show the log":
            self._show_details(True)

    def _verdict(self, kind: str) -> None:
        self._verdict_kind = kind
        text, fg, bg = {"wait": ("Waiting for a base", MUTED, SUBTLE),
                        "attack": ("ATTACK", "#0b2e13", GOOD),
                        "skip": ("Skip", MUTED, SUBTLE)}[kind]
        self.verdict.setText(text)
        tint(self.verdict, fg, f"background: {bg}; border-radius: 14px; padding: 6px 18px; font-weight: 700;")

    def _tick(self) -> None:
        from farmbot import army

        if army.ENABLED:
            self._look_for_read_army()
        if self.session_start is not None and self._running():
            seconds = int(time.monotonic() - self.session_start)
            self.stat_value["runtime"].setText(f"{seconds // 3600}h {seconds // 60 % 60:02d}m")
            self.bb_value["runtime"].setText(f"{seconds // 3600}h {seconds // 60 % 60:02d}m")

    def _show_base(self, loot, accepted: bool, screen: np.ndarray | None = None) -> None:
        self.stats["bases"] += 1
        search = self.config.search
        for key, value, minimum in (("gold", loot.gold, search.min_gold), ("elixir", loot.elixir, search.min_elixir),
                                    ("dark", loot.dark, search.min_dark)):
            self.loot_value[key].setText(f"{value:,}")
            met = value >= minimum
            self.loot_note[key].setText(f"{'✓' if met else '✗'}  minimum {minimum:,}")
            tint(self.loot_note[key], GOOD if met else MUTED)
        from farmbot.tasks.search import loot_value

        total = loot_value(loot, search)
        self.total_note.setText(f"Total {total:,}")
        self._verdict("attack" if accepted else "skip")
        if accepted and search.sound_on_match:
            QApplication.beep()
        self._update_stats()

    def _show_attack(self, record) -> None:
        t = record.target
        parts = [f"Offered {_short(t.gold)} gold · {_short(t.elixir)} elixir · {_short(t.dark)} dark"]
        if record.taken is not None:
            parts.append(f"took {record.taken:.0%}")
        self.last_attack.setText("  ·  ".join(parts))
        g = record.gained
        self.last_attack_note.setText(
            f"Gained gold {g.gold:+,} · elixir {g.elixir:+,} · dark {g.dark:+,}" if g
            else "Gain unknown: your resources couldn't be read afterwards.")

    def _show_today(self) -> None:
        """Today's attacks from the history file, so totals survive a restart."""
        from datetime import date

        from farmbot import history

        if not self.config.bot.history:
            self.stat_note["attacks"].setText("")
            for label in self.gained_today.values():
                label.setText("")
            return
        count, gained = history.totals_for(instances.resolve(self.config, self.config.bot.history), date.today())
        self.stat_note["attacks"].setText(f"Today: {count}")
        self.stat_note["attacks"].setToolTip(f"Every attack is logged to {self.config.bot.history}")
        for key, label in self.gained_today.items():
            label.setText(f"Today {_short(getattr(gained, key))}")
        self.gained_note.setText(f"Today in total: {_short(gained.gold + gained.elixir + gained.dark)}")

    def _update_stats(self) -> None:
        self.stat_value["bases"].setText(f"{self.stats['bases']:,}")
        self.stat_value["attacks"].setText(f"{self.stats['attacks']:,}")
        for key, value in self.gained.items():
            self.gained_value[key].setText(_short(value))

    def _append_log(self, level: int, line: str, links=()) -> None:
        colour = BAD if level >= logging.ERROR else WARN if level >= logging.WARNING else GOOD if "→ attack" in line else TEXT
        self.log_view.appendHtml(f'<span style="color:{colour}; font-family: Consolas, monospace;">'
                                 f'{linked_log_line(line, links)}</span>')
        if level >= logging.ERROR:
            self.error_count += 1
            self._show_error_count()

    def _clear_log(self) -> None:
        self.log_view.clear()
        self.error_count = 0
        self._show_error_count()

    def _show_error_count(self) -> None:
        """The pill after the log's title: how many errors it holds (red
        when there are any)."""
        n = self.error_count
        back = BAD if n else SUBTLE
        for label in (self.error_ticker, getattr(self, "report_errors", None)):
            if label is None:
                continue
            label.setText("No errors" if not n else f"{n:,} error{'' if n == 1 else 's'}")
            tint(label, ON_ACCENT if n else MUTED,
                 lambda: f"background: {back}; border-radius: 8px; padding: 1px 10px; font-size: 12px; "
                         "font-weight: 600;")
