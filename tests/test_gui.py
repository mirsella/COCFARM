"""Builds the real window offscreen (needs PySide6-Fluent-Widgets)."""

import os
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")  # real fonts: text measures as it does on screen
pytest.importorskip("qfluentwidgets")


@pytest.fixture(scope="module")
def app():
    from farmbot.gui import create_app

    return create_app()


@pytest.fixture(autouse=True)
def _no_emulators(monkeypatch):
    """The Farms page asks the PC's emulators for their instances: none here."""
    from farmbot import instances

    monkeypatch.setattr(instances, "emulators", lambda: [])
    monkeypatch.setattr(instances, "choices", lambda cfg=None: [])


@pytest.fixture(autouse=True)
def _every_page_built(monkeypatch):
    """Most tests look at settings all over the window: every page built
    with it (the lazy-page tests below switch this back on)."""
    from farmbot.gui import FarmbotWindow

    monkeypatch.setattr(FarmbotWindow, "LAZY_PAGES", False)


@pytest.fixture(autouse=True)
def _free_windows(app):
    """Delete each test's windows: kept around, every later window (and
    every theme change) would restyle them too, each test slower than the last."""
    yield
    from PySide6.QtCore import QEvent

    for widget in app.topLevelWidgets():
        widget.close()
        widget.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_window_validates_and_autosaves(app, tmp_path):
    from farmbot.config import load_config
    from farmbot.gui import PAGES, FarmbotWindow

    path = tmp_path / "farmbot.toml"
    window = FarmbotWindow(str(path))
    try:
        for page in PAGES:
            window.show_page(page)
        window.bindings["search.min_gold"].set("lots")
        app.processEvents()
        assert window.has_errors and not window.start_button.isEnabled()
        assert "enter a number" in window.cards["search.min_gold"].contentLabel.text()

        window.bindings["search.min_gold"].set("1.2m")
        window.bindings["attack.sides"].set(["nw", "sw"])
        window.bindings["attack.waves"].set("3")
        app.processEvents()
        assert not window.has_errors and window.start_button.isEnabled()
        assert window._autosave()
        saved = load_config(path)
        assert saved.search.min_gold == 1_200_000
        assert saved.attack.sides == ["nw", "sw"] and saved.attack.waves == 3
    finally:
        window.close()


def test_obstacle_fold_preserves_choices_when_master_is_toggled(app, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from farmbot.config import load_config
    from farmbot.gui import FarmbotWindow, FoldCard

    path = tmp_path / "farmbot.toml"
    path.write_text("[bot]\ncheck_updates = false\n", encoding="utf-8")
    window = FarmbotWindow(str(path))
    window.show_page("Home village", "village")
    master = window.bindings["bot.remove_obstacles"].widgets[0]
    gem = window.bindings["bot.remove_gem_boxes"].widgets[0]
    stones = window.bindings["bot.remove_stones"].widgets[0]
    fold = next(card for card in window.findChildren(FoldCard) if card.card.titleLabel.text() == "Remove obstacles")
    assert not fold.isExpand and not master.isChecked()
    assert "Seasonal decorations are unsupported." in fold.card.contentLabel.text()
    QTest.mouseClick(fold.card.expandButton, Qt.LeftButton)
    assert fold.isExpand and gem.isChecked() and stones.isChecked()
    stones.click()
    assert window._autosave()
    saved = load_config(path).bot
    assert not saved.remove_obstacles and not saved.remove_stones and saved.remove_gem_boxes
    for enabled in (True, False, True):
        QTest.mouseClick(master.indicator, Qt.LeftButton)
        assert master.isChecked() is enabled
        assert not stones.isChecked() and gem.isChecked()
        assert window._autosave()
        saved = load_config(path).bot
        assert saved.remove_obstacles is enabled
        assert not saved.remove_stones and saved.remove_gem_boxes


def test_each_picker_group_shows_its_chips_and_the_order_fits(app, tmp_path):
    # (a group's tab passes True as it's clicked: that once hid every group)
    from qfluentwidgets import SegmentedWidget, SimpleCardWidget, TogglePushButton

    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.resize(1160, 780)
        window.show()  # (laid out as on screen)
        window.show_page("Home village", "upgrades")
        for path in ("upgrade.only", "upgrade.research_only", "upgrade.equipment_only"):
            card = next(w for w in window.pickers[path].binding.widgets if isinstance(w, SegmentedWidget)).parent()
            while not hasattr(card, "setExpand"):
                card = card.parent()
            card.setExpand(True)
            tabs = card.findChild(SegmentedWidget)
            for item in tabs.items.values():
                item.click()
                app.processEvents()
                shown = [b for b in card.findChildren(TogglePushButton) if b.isVisibleTo(card)]
                assert shown, item.text()
        # Picking makes the order longer: the card grows with it (it was a row short, the
        # order's last row cut off at its bottom).
        card = next(w for w in window.pickers["upgrade.only"].binding.widgets
                    if isinstance(w, SegmentedWidget)).parent()
        while not hasattr(card, "setExpand"):
            card = card.parent()
        panel = card.findChild(SimpleCardWidget)
        window.bindings["upgrade.enabled"].set(True)  # (off, its chips can't be picked)
        app.processEvents()
        chips = [b for b in card.findChildren(TogglePushButton) if b.isVisibleTo(card)]
        for chip in chips[:6]:
            chip.click()
            assert chip.isChecked(), chip.text()
            for _ in range(5):
                app.processEvents()
            assert panel.mapTo(card, panel.rect().bottomLeft()).y() <= card.height(), chip.text()
    finally:
        window.close()


def test_dependent_settings_are_hidden(app, tmp_path):
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.bindings["attack.hero_abilities"].set(False)
        app.processEvents()
        assert window.cards["attack.hero_ability_delay"].isHidden()
        window.bindings["attack.hero_abilities"].set(True)
        app.processEvents()
        assert not window.cards["attack.hero_ability_delay"].isHidden()
    finally:
        window.close()


def test_dashboard_shows_gains(app, tmp_path):
    from datetime import datetime

    from farmbot.gui import FarmbotWindow
    from farmbot.history import AttackRecord
    from farmbot.tasks.search import Loot

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.events.put(("resources", Loot(9_022_560, 22_598_371, 30_470)))
        record = AttackRecord(datetime.now(), Loot(500_000, 500_000, 0), Loot(1, 1, 1), Loot(400_001, -49_999, 1))
        window.events.put(("attack", record))
        window.events.put(("base", (Loot(1, 2, 3), True, np.zeros((920, 2000, 3), np.uint8))))
        window._poll()
        assert [window.loot_value[k].text() for k in ("gold", "elixir", "dark")] == ["1", "2", "3"]
        assert "9,022,560" in window.resources_label.text()
        gained = {k: v.text() for k, v in window.gained_value.items()}
        assert gained == {"gold": "400k", "elixir": "-50k", "dark": "0"}
    finally:
        window.close()


def test_vision_check_shows_what_was_found(app, tmp_path):
    from farmbot.config import Config
    from farmbot.gui import FarmbotWindow
    from farmbot.inspect import describe
    from farmbot.vision import TemplateLibrary, Vision

    from conftest import fixture

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        vision = Vision(TemplateLibrary(os.path.join(os.path.dirname(__file__), "..", "templates")))
        lines, overlay = describe(fixture("scout.webp"), Config(), vision)
        assert lines[0].startswith("Loot: gold 1,582,869") and "9 card(s)" in lines[1]
        window.events.put(("seen", (lines, overlay)))
        window._poll()
        assert "1,582,869" in window.seen_text.text() and not window.seen_view.pixmap().isNull()
        window.events.put(("seen", "BlueStacks 5 was not found."))
        window._poll()
        assert "not found" in window.seen_text.text() and window.seen_view.isHidden()

        home_lines, _ = describe(fixture("home.webp"), Config(), vision)
        assert home_lines[0] == "Home village: gold 9,022,560  elixir 22,598,371  dark 30,470"
    finally:
        window.close()


def test_the_emulator_set_up_is_shown_not_chosen(app, tmp_path):
    from PySide6.QtWidgets import QLabel, QLineEdit

    from farmbot import standard
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        assert not [p for p in window.bindings if p.startswith("device.") and
                    p.split(".")[1] in ("set_display", "display_width", "display_height", "display_dpi",
                                        "set_resources", "cpus", "memory")]
        # Shown per emulator, as each one's set-up writes it: nothing to change.
        shown = [label.text() for label in window.emulator_defaults_card.findChildren(QLabel)]
        for name in ("MuMu Player", "LDPlayer", "BlueStacks"):
            assert name in shown
        for value in (f"{standard.WIDTH} x {standard.HEIGHT}", str(standard.DPI), f"{standard.FPS} FPS",
                      f"{standard.BRAND} {standard.MODEL_NAME} ({standard.MODEL})"):
            assert value in shown
        assert not window.emulator_defaults_card.findChildren(QLineEdit)
    finally:
        window.close()


def test_the_builders_card_lists_what_is_under_way(app, tmp_path):
    import json
    import time

    from farmbot import townhall
    from farmbot.gui import FarmbotWindow
    from test_village_data import _export

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        card = window.upgrades_card
        assert not card.isVisibleTo(card.parentWidget())  # no village data: nothing to show
        data = json.loads(_export(th=12, huts=5, bob=2))
        left = int(time.time()) - data["timestamp"] + 3 * 86400 + 600  # (3 days from now)
        data["buildings"].append({"data": 1000009, "lvl": 18, "timer": left})
        townhall.save(tmp_path / "village.json", json.dumps(data), "2026-11-05")
        window._village_for = ()
        window._changed(save=False)
        assert card.isVisibleTo(card.parentWidget())
        from PySide6.QtWidgets import QLabel

        text = " | ".join(label.text() for label in card.findChildren(QLabel))
        assert "Home village | 1/5 busy" in text and "Archer Tower | 3d 0h" in text and "4 free" in text
        assert "Unlock B.O.B (6th builder)" in text and "1 of 4" in text  # (Control at 2: one task, by its level)
        assert "Best troop: level" in text
        assert window.upgrades_read.text().startswith("Village data from ")
        assert "start the bot" in window.upgrades_read.text()  # (the test's village data is from 2026-11-05)
    finally:
        window.close()


def test_builders_to_use_shows_once_the_village_says_how_many(app, tmp_path):
    from farmbot import townhall
    from farmbot.gui import FarmbotWindow
    from test_village_data import _export

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        card, binding = window.builders_card, window.bindings["upgrade.builders"]
        assert not card.isVisibleTo(card.parentWidget())  # no village data: how many isn't known
        assert binding.get() == 0
        townhall.save(tmp_path / "village.json", _export(th=12, huts=5, bob=True), "2026-11-05")
        window._village_for = ()
        window._changed(save=False)
        assert not card.isVisibleTo(card.parentWidget())  # known, but upgrades are off
        window.bindings["upgrade.enabled"].set(True)
        window.bindings["builder.upgrade"].set(True)
        window._changed(save=False)
        slider = binding.widgets[0]
        assert card.isVisibleTo(card.parentWidget())
        assert (slider.minimum(), slider.maximum(), slider.value()) == (0, 6, 5)  # all but one
        assert binding.get() == 0  # the default, kept as 0: it follows a new hut
        slider.setValue(3)
        assert binding.get() == 3
        assert window.collect()["upgrade.builders"] == 3
        slider.setValue(5)
        assert binding.get() == 0
        slider.setValue(0)  # none: kept as -1 (0 is all but one)
        assert binding.get() == -1 and window.collect()["upgrade.builders"] == -1
        binding.set(-1)
        assert slider.value() == 0
        slider.setValue(5)
        bb_card, bb = window.builder_builders_card, window.bindings["builder.upgrade_builders"]
        assert not bb_card.isVisibleTo(bb_card.parentWidget())  # the Master Builder alone: nothing to choose
        townhall.save(tmp_path / "village.json", _export(th=12, huts=5, bob=True, otto=True), "2026-11-05")
        window._village_for = ()
        window._changed(save=False)
        slider = bb.widgets[0]
        assert bb_card.isVisibleTo(bb_card.parentWidget())
        assert (slider.maximum(), slider.value(), bb.get()) == (2, 1, 0)  # the Master Builder and O.T.T.O: one
        slider.setValue(2)
        assert window.collect()["builder.upgrade_builders"] == 2
    finally:
        window.close()


def test_a_farm_window_made_hidden_has_its_side_bar_beside_the_pages(app, tmp_path):
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        panel = window.navigationInterface.panel
        least = window.minimumSize()
        window.setMinimumSize(0, 0)
        window.resize(500, 600)  # opened narrow (as a farm's window made hidden can be): a floating menu
        panel.expand(useAni=False)
        assert panel.displayMode.name == "MENU"
        window.setMinimumSize(least)
        window.resize(1160, 780)
        window.show()  # placed and shown: back beside the pages, as in every window
        app.processEvents()
        assert panel.displayMode.name == "EXPAND"
        assert window.navigationInterface.width() == panel.width() == 200
        assert window.stackedWidget.geometry().left() >= 200
    finally:
        window.close()


def test_pause_then_stop_now(app, tmp_path):
    import threading

    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    release = threading.Event()
    try:
        # Stand in for a running bot.
        window.stop_event = threading.Event()
        window.thread = threading.Thread(target=release.wait, daemon=True)
        window.thread.start()

        window.stop()  # first press: pause after the current action
        assert window.pause_event.is_set() and not window.stop_event.is_set()
        assert window.stop_button.text() == "Stop now" and window.start_button.text() == "Resume"
        assert window.start_button.isEnabled()

        window.start()  # Resume
        assert not window.pause_event.is_set() and window.stop_button.text() == "Pause"

        window.stop()
        window.stop()  # second press: stop straight away
        assert window.stop_event.is_set() and not window.stop_button.isEnabled()
    finally:
        release.set()
        window.close()


def _pump(app, seconds=0.0):
    import time

    end = time.monotonic() + seconds
    while True:
        app.processEvents()
        if time.monotonic() >= end:
            break
        time.sleep(0.01)


def test_every_setting_has_a_home_and_an_explanation(app, tmp_path):
    from farmbot.form import FIELDS
    from farmbot.gui import PAGES, FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        assert 5 <= len(PAGES) <= 8 and list(window.pages) == list(PAGES)
        # ...and the other way round: a switch on a page with no field is never saved (attack.end_when_full
        # was shown off while the bot played with it on, 1.12.2 to 1.13.0)
        unsaved = sorted(set(window.bindings) - {f.path for f in FIELDS})
        assert not unsaved, f"on a page but never saved: {unsaved}"
        for field in FIELDS:
            binding = window.bindings.get(field.path)
            assert binding is not None, f"{field.path} isn't on any page"
            widget = binding.widgets[0]
            assert any(page.isAncestorOf(widget) for page in window.pages.values()), field.path
            # The hour grid and the donation lists sit right under the switch that explains them.
            card = window.cards.get({"schedule.active_hours": "schedule.enabled",
                                     "clan.donate_army": "clan.donate_by",
                                     "clan.donate_presets": "clan.donate_by",
                                     "war.donate_army": "war.donate_by",
                                     "war.donate_presets": "war.donate_by",
                                     "upgrade.only": "upgrade.first",
                                     "upgrade.research_only": "upgrade.lab",
                                         "upgrade.equipment_only": "upgrade.equipment"}.get(field.path, field.path))
            assert (card is not None and card.help_text.strip()) or widget.toolTip().strip(), (
                f"{field.path} has no explanation"
            )
    finally:
        window.close()


def test_a_failed_check_says_what_to_do(app, tmp_path):
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.events.put(("device", (False, "BlueStacks is not running. Start it, or turn on 'Open the "
                                             "emulator automatically' in Setup.")))
        window._poll()
        assert window.device_result.text() == "✗ BlueStacks isn't open"
        assert window.fix_card.isVisibleTo(window.pages["Settings"])
        assert window.fix_button.text() == "Open it automatically" and window.fix_action == "autostart"
    finally:
        window.close()


def test_a_problem_shows_plain_words_and_a_fix(app, tmp_path):
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.events.put(("error", "could not connect to 127.0.0.1:5555: failed to connect"))
        window._poll()
        assert "Problem" in window.big_state.text() and "Problem" in window.state_chip.text()
        assert window.big_headline.text() == "Can't connect to BlueStacks"
        assert window.big_primary.text() == "Try again" and window.big_secondary.text() == "Show the log"
        assert "127.0.0.1" not in window.big_headline.text() + window.big_detail.text()  # details kept apart
        assert not window.big_primary.isHidden() and not window.big_secondary.isHidden()  # the fix, on the Dashboard
    finally:
        window.close()


def test_the_dashboard_leaves_start_to_the_title_bar_and_lists_the_plan(app, tmp_path):
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        assert window.status_now.state == "ready" and window.big_primary.text() == "Start"
        assert window.big_primary.isHidden() and window.big_secondary.isHidden()  # Start is in the title bar
        assert window.big_state.isHidden()  # (the state's word too)
        shown = [(name.text(), what.text()) for box, name, what in window.big_fact if not box.isHidden()]
        assert shown[0] == ("Village", "Home village") and [name for name, _ in shown][-1] == "When"
        assert window.big_hint.text() == "Press Start (F5)." and window.big_detail.isHidden()
    finally:
        window.close()


def test_the_builder_dashboard_shows_loot_from_the_first_battle(app, tmp_path):
    from farmbot.gui import FarmbotWindow
    from farmbot.tasks.search import Loot

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        assert not window.bb_empty.isHidden() and window.bb_loot.isHidden() and window.bb_last.isHidden()
        window._bb_show({"stages": 2, "seconds": 125, "gained": Loot(120_000, 95_000, 0), "walls": 1})
        assert window.bb_empty.isHidden() and not window.bb_loot.isHidden() and not window.bb_last.isHidden()
        assert window.bb_value["gold"].text() == "120k" and window.bb_value["elixir"].text() == "95k"
        assert window.bb_value["battles"].text() == "1" and window.bb_value["walls"].text() == "1"
        assert window.bb_value["last"].text().startswith("Both bases")
    finally:
        window.close()


def test_waiting_says_until_when(app, tmp_path):
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.events.put(("status", "Paused: outside active hours (resumes 17:00)"))
        window._poll()
        assert "Waiting" in window.big_state.text() and window.big_headline.text() == "Waiting until 17:00"
        assert window.status_label.text() == "Waiting until 17:00"
    finally:
        window.close()


def test_paused_for_another_device_shows_resume(app, tmp_path, monkeypatch):
    # bot.other_device "pause": the bot pauses itself; the window's buttons follow.
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        monkeypatch.setattr(window, "_running", lambda: True)
        window.pause_event.set()
        window.events.put(("status", "Paused: you're playing on another device"))
        window._poll()
        assert window.start_button.text() == "Resume" and window.start_button.isEnabled()
        assert window.big_primary.text() == "Resume"
        assert window.big_headline.text() == "Paused: you're playing elsewhere"
    finally:
        window.close()

def test_light_and_dark_theme(app, tmp_path):
    from qfluentwidgets import isDarkTheme

    from farmbot import look
    from farmbot.gui import MUTED, FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.bindings["bot.theme"].set("light")
        window._changed(save=False)
        _pump(app)
        assert window.getBackgroundColor().name() == look.WINDOW.light  # the frame with the page, not after it
        assert not isDarkTheme() and str(MUTED) == MUTED.light
        assert MUTED.light in window.total_note.styleSheet()  # recoloured for the new theme
        window.bindings["bot.theme"].set("dark")
        window._changed(save=False)
        _pump(app)
        assert isDarkTheme() and MUTED.dark in window.total_note.styleSheet()
    finally:
        window.close()


def _luminance(colour: str) -> float:
    r, g, b = (int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5))
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b)]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _contrast(a: str, b: str) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def test_text_colours_meet_wcag_aa_in_both_themes():
    from farmbot import look
    from farmbot.gui import PET, RESOURCE_COLOURS, STATES
    from farmbot.look import ACCENT, BAD, GOOD, INK, MUTED, ON_ACCENT, TEXT, WARN

    for behind in (look.WINDOW, look.PAGE, look.PANEL):
        for tone in (GOOD, BAD, WARN, MUTED, TEXT, INK, PET, ACCENT, *RESOURCE_COLOURS.values()):
            assert _contrast(tone.dark, behind.dark) >= 4.5, (tone.dark, behind.dark)
            assert _contrast(tone.light, behind.light) >= 4.5, (tone.light, behind.light)
    assert min(_contrast(ON_ACCENT.dark, ACCENT.dark), _contrast(ON_ACCENT.light, ACCENT.light)) >= 4.5
    for fg, bg in STATES.values():
        if bg != "transparent":  # (the quiet ones: MUTED on the window)
            assert _contrast(fg, bg) >= 4.5, (fg, bg)


def _over(fill: str, card: str) -> str:
    """An ``rgba(r,g,b,a)`` fill as it shows on ``card``."""
    *rgb, alpha = (float(v) for v in fill[fill.index("(") + 1:-1].split(","))
    back = (int(card[i:i + 2], 16) for i in (1, 3, 5))
    return "#" + "".join(f"{round(c * alpha + b * (1 - alpha)):02x}" for c, b in zip(rgb, back))


def test_pills_meet_wcag_aa_on_their_fill_in_both_themes():
    """A pill's 12 px text on its own tinted fill: the Farms page's account
    and "Emulator open" pills and the upgrade tags, on either card shade."""
    from farmbot.gui import OPEN_FILL, OPEN_TEXT, RESOURCE_TAGS, here_colours

    cards = {"dark": ("#2b2b2b", "#323232"), "light": ("#fbfbfb", "#fcfdfe")}
    pills = [here_colours(True), here_colours(False), (OPEN_TEXT, OPEN_FILL),
             *((tone, fill) for _, tone, fill in RESOURCE_TAGS.values())]
    for tone, fill in pills:
        for theme, shades in cards.items():
            text = getattr(tone, theme)
            back = getattr(fill, theme, fill)
            for card in shades:
                assert _contrast(text, _over(back, card)) >= 4.5, (theme, text, back, card)


def test_no_technical_words_outside_advanced(app, tmp_path):
    import re

    from PySide6.QtWidgets import QAbstractButton, QLabel, QLineEdit

    from farmbot.gui import FarmbotWindow

    jargon = re.compile(r"\b(template|templates|region|threshold|adb|ui_scale|csv|config|toml|dpi|serial)\b", re.I)
    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        found = []
        for name, page in window.pages.items():
            if name == "Settings":
                continue
            for w in page.findChildren(QLabel) + page.findChildren(QAbstractButton):
                if jargon.search(w.text()):
                    found.append(f"{name}: {w.text()!r}")
            for w in page.findChildren(QLineEdit):
                if jargon.search(w.placeholderText()):
                    found.append(f"{name}: placeholder {w.placeholderText()!r}")
        assert not found, found
    finally:
        window.close()


def test_enter_presses_the_focused_button(app, tmp_path, monkeypatch):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication

    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show()
        window.show_page("Dashboard")
        # Offscreen, which window has keyboard focus depends on the tests before: say it's this button.
        monkeypatch.setattr(QApplication, "focusWidget", staticmethod(lambda: window.details_button))
        _pump(app, 0.2)
        assert window.log_view.isHidden()
        QApplication.sendEvent(window.details_button, QKeyEvent(QEvent.KeyPress, Qt.Key_Return, Qt.NoModifier))
        _pump(app, 0.3)  # animateClick releases after a moment
        assert not window.log_view.isHidden()
    finally:
        window.close()


# Where each setting lives (docs/GUI_REDESIGN.md, section 3): page, or "page/tab".
MAPPING = {
    "Dashboard": ["bot.mode", "bot.auto_first"],
    "Home village/bases": ["search.min_gold", "search.min_elixir", "search.min_dark", "search.match_any",
                           "search.sound_on_match", "search.min_own_gold_share",
                           "search.maintain_only", "search.max_searches",
                           "search.lower_after", "search.lower_by", "search.min_loot_reach"],
    "Home village/attacking": ["attack.sides", "attack.placement", "attack.dark_run", "attack.dark_lightning", "attack.dark_leave", "attack.waves", "attack.troop_speed", "attack.wave_speed",
                               "attack.speed_up", "attack.league_bonus", "attack.league_bonus_damage", "attack.star_bonus", "bot.learn_attacks",
                               "attack.reward_first", "attack.reward_second", "attack.reward_final", "attack.end_when_no_loot", "attack.no_loot_seconds",
                               "attack.end_at_loot_share", "attack.end_at_damage", "attack.end_at_stars", "attack.end_when_full", "redline.enabled", "zone.enabled"],
    "Home village/army": ["attack.recipe", "attack.spell_placement", "attack.spells", "attack.unit_roles", "attack.quakes_per_spot", "attack.quake_aim", "attack.funnel", "attack.push_lead", "attack.rage_ahead", "attack.zap_air_defenses", "attack.lightning_target", "attack.totem_reach", "attack.spell_spot", "attack.use_siege",
                          "attack.super_troops", "attack.hero_abilities", "attack.hero_ability_delay",
                          "attack.ability_health", "attack.ability_max_wait", "attack.hero_walk",
                          "attack.walk_time", "attack.walk_invisibility_health", "attack.walk_fox",
                          "attack.walk_spear_early", "attack.warden_mode", "attack.revive_heroes"],
    "Home village/village": ["bot.collect_resources", "bot.collect_gold", "bot.collect_elixir", "bot.collect_dark", "bot.collect_ice", "bot.collect_every",
                             "bot.collect_minutes_min", "bot.collect_minutes_max", "bot.collect_on_start",
                             "bot.collect_after_break",
                             "bot.collect_loot_cart", "bot.craft_event", "bot.clear_gravestones",
                             "bot.remove_obstacles", "bot.remove_trees", "bot.remove_stones", "bot.remove_gem_boxes",
                             "bot.remove_bushes", "bot.remove_trunks", "bot.remove_mushrooms",
                             "bot.use_snacks", "bot.collect_treasury", "bot.read_village",
                             "storage.gold", "storage.elixir", "storage.dark",
                             "storage.read"],
    "Home village/upgrades": ["walls.enabled", "walls.use", "walls.keep_gold", "walls.keep_elixir",
                              "walls.only_when_full", "walls.save_minutes", "upgrade.enabled", "upgrade.order", "upgrade.pets", "upgrade.heroes",
                              "upgrade.lab", "upgrade.buildings", "upgrade.first", "upgrade.only", "upgrade.research_only", "upgrade.plans",
                              "upgrade.equipment", "upgrade.equipment_only", "upgrade.pause_when_idle",
                              "upgrade.start_gold",
                              "upgrade.start_elixir", "upgrade.start_dark", "upgrade.reserve_gold",
                              "upgrade.reserve_elixir", "upgrade.reserve_dark", "upgrade.new_buildings",
                              "upgrade.town_hall", "upgrade.wait_for_town_hall", "upgrade.wake_up", "upgrade.apprentice", "upgrade.lab_assistant", "upgrade.builders"],
    "Home village/clan": ["clan.donate", "clan.donate_every_min", "clan.donate_every_max", "clan.idle_actions",
                          "clan.donate_by", "clan.donate_army", "clan.donate_presets", "clan.donate_fill",
                          "clan.request_troops", "clan.request_every_minutes", "clan.empty_castle",
                          "clan_games.enabled", "clan_games.goal", "clan_games.trade_in", "clan_games.clear_out", "clan_games.stuck_after", "clan_games.fight_on",
                          "clan_games.rewards"],
    "Wars & raids/wars": ["war.enabled", "war.target", "war.max_stars", "war.strategy",
                          "war.donate", "war.donate_by", "war.donate_army", "war.donate_presets"],
    "Wars & raids/ranked": ["ranked.enabled", "ranked.strategy"],
    "Wars & raids/raids": ["capital.raid", "capital.pick_army", "capital.miner_heal_at", "capital.fortress_heal_at", "capital.district_order", "capital.late_heal", "capital.heal_lead", "capital.spells_near_drop", "capital.lightning_near_drop"],
    "Builder base/attacking": ["builder.corner", "builder.drop_distance", "builder.use_hero", "builder.troop_delay", "builder.troop_speed", "builder.first_hero",
                               "builder.switch_hero", "builder.switch_below", "builder.hero_ability",
                               "builder.hero_ability_after", "builder.troop_abilities", "builder.ability_delay",
                               "builder.speed_up", "builder.second_base", "builder.stage_delay", "builder.ability_batch",
                               "builder.end_at_damage", "builder.end_at_stars", "builder.return_home_after"],
    "Builder base/village": ["builder.collect_resources", "builder.collect_minutes", "builder.collect_cart", "builder.cart_every_min",
                             "builder.cart_every_max", "builder.clock_tower", "builder.remove_obstacles", "storage.builder_gold", "storage.builder_elixir",
                             "storage.builder_read"],
    "Builder base/upgrades": ["builder.walls", "builder.walls_use", "builder.walls_keep_gold", "builder.walls_keep_elixir",
                              "builder.upgrade", "builder.upgrade_order", "builder.upgrade_heroes", "builder.upgrade_lab",
                              "builder.upgrade_buildings", "builder.upgrade_first", "builder.toward_bob",
                              "builder.upgrade_builders"],
    "How it plays/hours": ["schedule.enabled", "schedule.active_hours", "schedule.close_emulator", "schedule.breaks", "schedule.break_by",
                     "schedule.break_every_min", "schedule.break_every_max", "schedule.break_play_min",
                     "schedule.break_play_max", "schedule.break_minutes_min", "schedule.break_minutes_max",
                     "schedule.day_off_every", "bot.other_device", "bot.other_device_wait", "bot.manual_pause",
                     "bot.manual_wait"],
    "How it plays/stop": ["bot.stop_when_full", "bot.keep_on_when_full", "bot.stop_at_gold", "bot.stop_at_elixir",
                     "bot.stop_at_dark", "schedule.daily_attacks_min",
                     "schedule.daily_attacks_max"],
    "How it plays/person": ["human.enabled", "human.tap_spread", "human.tap_hold", "human.waits", "human.swipes",
                                "human.curved_swipes", "human.fatigue",
                                "human.chore_order", "human.odd_hours", "human.offline_breaks", "human.uneven_days",
                                  "human.distracted", "human.browse",
                                "human.battle_rhythm", "human.look_at_bases", "human.result_pause", "human.end_spread",
                                 "human.scout_look", "human.near_misses", "human.few_sides", "human.hold_deploy"],
    "Settings/alerts": ["notify.discord_webhook", "notify.telegram_token", "notify.telegram_chat_id",
                        "notify.desktop", "notify.on_storage_full", "notify.on_stopped",
                        "notify.on_emulator_restart", "notify.daily_summary", "notify.on_raids", "notify.progress_every",
                        "notify.on_critical_error", "notify.on_deploy_failed", "notify.on_upgrade_done",
                        "notify.on_upgrade_started", "notify.alert_cooldown_minutes"],
    "Settings/app": ["bot.theme", "bot.language", "bot.check_updates", "web.enabled", "web.port", "web.lan", "web.control",
                     "web.control_lan"],
    "Settings/report": ["ai.enabled", "ai.ollama_url", "ai.model", "ai.suggest_every", "ai.commander",
                        "ai.commander_by", "ai.commander_war", "ai.commander_ranked", "ai.commander_farming"],
    "Settings/settings": ["device.mode", "device.bluestacks_instance", "device.launch_emulator", "device.enable_adb", "device.mute",
                          "device.ldplayer", "device.ldplayer_index", "device.mumu_index", "device.serial",
                          "device.adb_path"],
}


def test_settings_are_where_the_mapping_says(app, tmp_path):
    from farmbot.form import FIELDS
    from farmbot.gui import FarmbotWindow

    assert sorted(p for paths in MAPPING.values() for p in paths) == sorted(f.path for f in FIELDS)
    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        for place, paths in MAPPING.items():
            name, _, tab = place.partition("/")
            container = window.pages[name].tab_pages[tab] if tab else window.pages[name]
            for path in paths:
                assert container.isAncestorOf(window.bindings[path].widgets[0]), f"{path} isn't on {place}"
    finally:
        window.close()


def test_every_setting_can_be_reached(app, tmp_path):
    """Each setting's link opens its page, tab and folds and ends on its card
    in view, or on the switch that shows it; switched on, its own."""
    from farmbot.form import FIELDS
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show()
        lost = []
        for field in FIELDS:
            card = window._card_of(field.path)
            if card is None or not window.go_to_card(card):
                lost.append(field.path)
                continue
            seen, hops = card, 0
            while (switch := window._switch_hiding(seen)) is not None and hops < 5:
                seen, hops = switch, hops + 1
            page, tab = window._place_of(seen)
            body = window.pages[page].tab_pages[tab] if tab else window.pages[page]
            known = getattr(seen, "hidden_for", set()) - {"switch"}  # (the builders to use: once the village is read)
            if not known and not seen.isVisibleTo(body):
                lost.append(f"{field.path}: hidden")
        assert not lost, lost
    finally:
        window.close()


def test_a_setting_behind_a_switch_shows_once_its_on(app, tmp_path):
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        breaks, every, play = (window.cards[p] for p in ("schedule.break_by", "schedule.break_every_min",
                                                         "schedule.break_play_min"))
        assert breaks.isHidden() and every.isHidden() and play.isHidden()
        window.bindings["schedule.break_by"].set("minutes")  # two switches on one card: it needs both
        window.bindings["schedule.breaks"].set(True)
        window._changed(save=False)
        assert not breaks.isHidden() and every.isHidden() and not play.isHidden()
        window.bindings["schedule.breaks"].set(False)
        window._changed(save=False)
        assert breaks.isHidden() and play.isHidden()
        # Either village's upgrades use what it does with every builder busy; the default shows as picked.
        busy = window.cards["upgrade.wake_up"]
        assert busy.isHidden() and window.bindings["upgrade.wake_up"].widgets[0].currentRouteKey() == "farm"
        window.bindings["builder.upgrade"].set(True)
        window._changed(save=False)
        assert not busy.isHidden() and window.cards["upgrade.order"].isHidden()
    finally:
        window.close()


def _made(app, window, seconds=30.0):
    """Go on until what the window is making is made, and what waited for it done."""
    import time

    end = time.monotonic() + seconds
    _pump(app, 0.05)
    while window.is_making() and time.monotonic() < end:
        app.processEvents()
    assert not window.is_making()
    _pump(app, 0.05)


def test_the_search_box_finds_settings_on_pages_not_opened_yet(app, tmp_path, monkeypatch):
    from farmbot.gui import _folded_in

    window, _ = _lazy_window(tmp_path, monkeypatch)
    try:
        window.show()
        find = window.find_setting
        find.box.setText("funnel")
        find.box.returnPressed.emit()
        _made(app, window)
        _pump(app, 0.4)
        card = window.cards["attack.funnel"]
        assert window.current_page() == "Home village" and card.isVisible() and not _folded_in(card)
        find.box.setText("wall keep gold")  # hidden while walls are off: it goes to their switch
        find.search("wall keep gold")
        _made(app, window)
        label = next(k for k in find.found if "Home village" in k)
        find._picked(label)
        _made(app, window)
        assert window.pages["Home village"].tabs.currentRouteKey() == "upgrades"
        assert window.cards["walls.enabled"].isVisible()
        find.box.setText("wall")  # the list is wide enough for each setting and its place
        find.search("wall")
        find.box._showCompleterMenu()
        view = find.box._completerMenu.view
        assert view.width() >= max(view.fontMetrics().horizontalAdvance(label) for label in find.found) + 20
        find.box._completerMenu.close()
        find.search("zzzz")
        assert not find.found
    finally:
        window.close()


def test_the_search_box_works_from_the_keyboard(app, tmp_path, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    window, _ = _lazy_window(tmp_path, monkeypatch)
    try:
        window.show()
        window.build_all_pages()
        _pump(app, 0.3)  # (a window just shown opens its side bar)
        went = []
        monkeypatch.setattr(window, "go_to_card", went.append)
        find = window.find_setting
        window.navigationInterface.panel.collapse()  # collapsed: Ctrl+F opens the side bar
        for _ in range(100):  # (animated: longer on a busy PC)
            if find.isCompacted:
                break
            _pump(app, 0.05)
        assert find.isCompacted
        window.activateWindow()
        QTest.keyClick(window, Qt.Key_F, Qt.ControlModifier)
        _pump(app, 0.3)
        assert not find.isCompacted and find.box.isVisible() and find.box.hasFocus()

        for downs, row in ((2, 1), (0, 0)):  # the one picked with the arrows, else the first: that one alone
            QTest.keyClicks(find.box, "wall")
            _pump(app, 0.3)
            menu, cards = find.box._completerMenu, list(find.found.values())
            assert menu.isVisible()
            for _ in range(downs):
                QTest.keyClick(menu, Qt.Key_Down)
            QTest.keyClick(menu, Qt.Key_Return)
            _pump(app, 0.3)
            assert went == [cards[row]] and not menu.isVisible() and find.box.text() == ""
            went.clear()
        find.search("also switch every")  # hidden while Farms' switching is off: nowhere to go
        assert window.farms_page.every_card not in find.found.values()
    finally:
        window.close()


def test_a_setting_with_a_mistake_stays_in_view_with_its_switch_off(app, tmp_path):
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show_page("Home village", "attacking")
        card = window.cards["attack.no_loot_seconds"]
        window.bindings["attack.no_loot_seconds"].set("lots")
        window.bindings["attack.end_when_no_loot"].set(False)
        window._changed(save=False)
        assert window.has_errors and not card.isHidden()
        window.bindings["attack.no_loot_seconds"].set("20")
        window._changed(save=False)
        assert not window.has_errors and card.isHidden()
    finally:
        window.close()


def test_picking_a_mode_shows_what_it_uses(app, tmp_path):
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        names = [window.mode_box.itemText(i) for i in range(window.mode_box.count())]
        for mode, hidden in (("Donate only", True), ("Farm", False)):
            window.mode_box.setCurrentIndex(names.index(mode))
            assert window.cards["search.min_gold"].isHidden() is hidden, mode
    finally:
        window.close()


def test_links_to_the_pages_of_before_still_open(app, tmp_path, monkeypatch):
    from farmbot import diag

    window, _ = _lazy_window(tmp_path, monkeypatch)
    try:
        for name, tab, now, now_tab in (("Advanced", "pictures", "Settings", "pictures"),
                                        ("When to play", None, "How it plays", "hours"),
                                        ("Like a person", None, "How it plays", "person")):
            window.go_to_setting(diag.page(name, tab))
            assert (window.current_page(), window.pages[now].tabs.currentRouteKey()) == (now, now_tab)
    finally:
        window.close()


def test_the_dashboard_says_what_it_looks_for(app, tmp_path, monkeypatch):
    window, _ = _lazy_window(tmp_path, monkeypatch, _far_from_default)
    try:
        assert "gold 777,000" in window.loot_row.contentLabel.text()
        window.show_page("Home village", "army")
        window.bindings["attack.recipe"].set("Hogs")
        window.show_page("Home village", "bases")
        window.bindings["search.min_gold"].set("1m")
        window._changed(save=False)
        assert "gold 1,000,000" in window.loot_row.contentLabel.text()
        assert "Hogs" in window.army_row.contentLabel.text()
        window.bindings["bot.mode"].set("builder")  # nothing to look for there
        window._changed(save=False)
        assert window.loot_row.isHidden() and window.army_row.isHidden()
    finally:
        window.close()


def test_f5_starts_and_esc_pauses(app, tmp_path, monkeypatch):
    from PySide6.QtGui import QKeySequence, QShortcut

    from farmbot.gui import PAGES, FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        pressed = []
        monkeypatch.setattr(window, "start", lambda: pressed.append("start"))
        monkeypatch.setattr(window, "stop", lambda: pressed.append("stop"))
        shortcuts = {s.key().toString(): s for s in window.findChildren(QShortcut)}
        shortcuts["F5"].activated.emit()
        shortcuts["Esc"].activated.emit()
        assert pressed == ["start", "stop"]
        for i, name in enumerate(PAGES, start=1):
            shortcuts[QKeySequence(f"Ctrl+{i}").toString()].activated.emit()
            assert window.current_page() == name
    finally:
        window.close()


def _donation_window(app, tmp_path, **clan):
    from farmbot.config import ensure_config, load_config, save_config
    from farmbot.gui import FarmbotWindow

    path = tmp_path / "farmbot.toml"
    ensure_config(path)
    config = load_config(path)
    for key, value in clan.items():
        setattr(config.clan, key, value)
    save_config(config, path)
    window = FarmbotWindow(str(path))
    window.show()
    window.show_page("Home village", "clan")
    _pump(app)
    return window


def test_the_army_to_everyone_is_picked_in_order_even_with_donating_off(app, tmp_path):
    from PySide6.QtCore import Qt

    window = _donation_window(app, tmp_path, donate_by="same")
    try:
        from farmbot.gui import UnitTile

        binding = window.bindings["clan.donate_army"]
        order = binding.widgets[0]
        assert not window.bindings["clan.donate"].get() and order.isEnabled()  # choose first, switch on later
        card = _fold(order)
        card.setExpand(True)  # its tiles are made as it first opens
        _pump(app)
        tiles = {b.name: b for b in card.findChildren(UnitTile)}
        assert tiles["Dragon"].level_text() == "20 space"
        for name in ("Super Wizard", "Dragon", "Rage Spell"):
            tiles[name].click()
        assert binding.get() == ["Super Wizard", "Dragon", "Rage Spell"]  # the order they were picked
        # Each row says how many go; a click on it switches all that fit to one at most.
        row = order.itemWidget(order.item(0))
        button = next(b for b in row.findChildren(QtButton()) if b.text() == "All that fit")
        button.click()
        assert binding.get() == ["1 Super Wizard", "Dragon", "Rage Spell"] and button.text() == "1 at most"
        tiles["Dragon"].click()
        assert binding.get() == ["1 Super Wizard", "Rage Spell"]
        assert [order.item(i).data(Qt.UserRole) for i in range(order.count())] == ["Super Wizard", "Rage Spell"]
        card.setExpand(False)
        _pump(app)
        assert card.card.contentLabel.text() == "2 picked, first to last: Super Wizard (1 at most), Rage Spell"
        binding.set(["2 Valkyrie", "Dragon"])  # any count comes back as it was
        assert binding.get() == ["2 Valkyrie", "Dragon"]
        binding.set([])
        assert card.card.contentLabel.text().startswith("None picked: only what Fill the rest gives")
    finally:
        window.close()


def _fold(widget):
    """The card that folds ``widget`` away."""
    from qfluentwidgets import ExpandSettingCard

    while not isinstance(widget, ExpandSettingCard):
        widget = widget.parent()
    return widget


def QtButton():  # noqa: N802
    from qfluentwidgets import TransparentPushButton

    return TransparentPushButton


def test_what_to_give_shows_one_way_at_a_time_and_keeps_the_other(app, tmp_path):
    window = _donation_window(app, tmp_path, donate_by="same", donate_army=["Dragon"])
    try:
        by, army, presets = (window.bindings[p] for p in ("clan.donate_by", "clan.donate_army", "clan.donate_presets"))
        window.bindings["clan.donate"].set(True)
        _pump(app)
        army_card, levels_card = _fold(army.widgets[0]), _fold(presets.widgets[0])
        assert army_card.isVisible() and levels_card.isHidden()
        by.set("level")
        window._changed(save=False)
        _pump(app)
        assert army_card.isHidden() and levels_card.isVisible()
        assert army.get() == ["Dragon"]  # kept, for switching back
        from farmbot.castle import PRESETS
        assert presets.get()["13"] == ", ".join(PRESETS["13"])
    finally:
        window.close()


def test_what_to_give_war_bases_shows_one_way_at_a_time(app, tmp_path):
    from farmbot.gui import CastleArmies, next_count

    window = _donation_window(app, tmp_path)
    try:
        window.build_all_pages()
        on, by, army, presets = (window.bindings[f"war.{p}"] for p in ("donate", "donate_by", "donate_army",
                                                                       "donate_presets"))
        army_card, sizes_card = _fold(army.widgets[0]), _fold(presets.widgets[0])
        assert army_card.isHidden() and sizes_card.isHidden()  # off: nothing to pick
        on.set(True)
        window._changed(save=False)
        _pump(app)
        start = ["1 Ice Golem", "1 Furnace", "1 Ice Golem", "Archer"]
        assert army.get() == start
        one = next(w for w in window.findChildren(CastleArmies) if w.single)
        one._add("Furnace")  # (a unit twice; before the Archers, which take all the room left)
        assert army.get() == [*start[:3], "1 Furnace", "Archer"]
        assert _fold(one).card.contentLabel.text() == "1 Ice Golem, 1 Furnace, 1 Ice Golem, 1 Furnace, Archer"
        one._remove(one.list.item(3))
        assert army.get() == start and window._value("war.donate_army") == start
        assert not army_card.isHidden() and sizes_card.isHidden()
        by.set("room")
        window._changed(save=False)
        _pump(app)
        assert army_card.isHidden() and not sizes_card.isHidden()
        sizes = next(w for w in window.findChildren(CastleArmies) if w.by_room and not w.single)
        sizes.show_level("45")
        assert "45 troop space" in sizes.room.text()
        sizes._add("Wizard")
        sizes._copy_up()
        assert presets.get()["45"] == presets.get()["60"] == "1 Ice Golem, 1 Furnace, 1 Ice Golem, 1 Wizard, Archer"
        assert presets.get()["40"] == ", ".join(start)
        # A click on a count: 1 to 5 at most, then all that fit (clan chat's: 1, or all).
        from PySide6.QtWidgets import QPushButton
        item = sizes.list.item(0)
        seen = []
        for _ in range(6):
            sizes._count_clicked(item, QPushButton())
            seen.append(presets.get()["45"].split(",")[0])
        assert seen == ["2 Ice Golem", "3 Ice Golem", "4 Ice Golem", "5 Ice Golem", "Ice Golem", "1 Ice Golem"]
        assert [next_count(c, 1) for c in (None, 1, 2)] == [1, None, None]
    finally:
        window.close()


def test_armies_by_level_add_count_remove_and_copy_up(app, tmp_path):
    from PySide6.QtCore import Qt

    from farmbot.gui import CastleArmies

    window = _donation_window(app, tmp_path, donate_by="level", donate_presets={str(n): [] for n in range(1, 16)})
    try:
        levels = next(w for w in window.findChildren(CastleArmies) if not w.by_room)
        presets = window.bindings["clan.donate_presets"]
        levels.show_level("12")
        assert "Level 12: room for 50 troop space, 3 spell space, 2 siege machines" in levels.room.text()
        assert levels.none.isVisibleTo(levels) and not levels.list.isVisibleTo(levels)
        for name in ("Dragon", "Super Yeti", "Rage Spell"):
            levels._add(name)
        assert presets.get()["12"] == "Dragon, Super Yeti, Rage Spell"
        button = next(b for b in levels.list.itemWidget(levels.list.item(1)).findChildren(QtButton())
                      if b.text() == "All that fit")
        button.click()
        assert presets.get()["12"] == "Dragon, 1 Super Yeti, Rage Spell"
        levels._remove(levels.list.item(0))
        assert presets.get()["12"] == "1 Super Yeti, Rage Spell"
        assert [levels.list.item(i).text() for i in range(levels.list.count())] == ["1.  Super Yeti",
                                                                                    "2.  Rage Spell"]
        levels.copy_button.click()
        got = presets.get()
        assert got["13"] == got["14"] == got["15"] == "1 Super Yeti, Rage Spell" and got["11"] == ""
        assert levels.copied.text() == "Copied to levels 13–15"
        from farmbot.form import validate
        values, errors = validate(window.collect())
        assert not errors and values["clan.donate_presets"]["15"] == ["1 Super Yeti", "Rage Spell"]
        assert levels.list.item(0).data(Qt.UserRole) == "1 Super Yeti"
    finally:
        window.close()


def test_old_donation_lists_carry_over(app, tmp_path):
    from farmbot.config import Config
    from farmbot.form import donation_setup

    clan = Config().clan
    clan.donate_main, clan.donate_siege, clan.donate_spells = ["Dragon"], ["Battle Blimp"], ["Rage Spell"]
    assert donation_setup(clan)[:2] == ("same", ["Dragon", "Battle Blimp", "Rage Spell"])
    clan.donate_main = []
    by, army, presets = donation_setup(clan)
    assert by == "level" and army == []
    assert presets["13"] == ["1 Super Yeti", "1 Super Wizard", "1 Super Archer", "Electro Dragon", "Dragon",
                             "Battle Blimp", "Rage Spell"]  # the picked spells and siege in place of the preset's
    assert presets["3"] == ["Dragon", "Wizard", "Archer"]  # (no room for either at level 3)
    clan.donate_by = "same"
    assert donation_setup(clan)[0] == "same"  # picked once: the lists are left alone


def test_update_card_follows_the_update(app, tmp_path, monkeypatch):
    from farmbot import update
    from farmbot.gui import FarmbotWindow
    from farmbot.update import Check, Release

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        release = Release("9.9.9", "https://github.com/o/r/releases/v9.9.9", "https://dl/x.zip", 10)
        window._show_update(Check(None, "You have the newest COCFARM (0.5.0)."), True)
        assert "newest" in window.update_card.contentLabel.text()
        window._show_update(Check(release, "COCFARM 9.9.9 is out."), False)
        assert window.update_button.text() == "Download"  # run from source: the release page opens
        monkeypatch.setattr(update, "can_install", lambda: True)
        window._show_update(Check(release, "COCFARM 9.9.9 is out."), False)
        assert window.update_button.text() == "Update now"
        window._show_update_progress(5 * 2**20, 10 * 2**20)
        assert window.update_progress.value() == 50
        window._update_ready(tmp_path / "staged")
        assert window.update_button.text() == "Restart and update"
        window._update_failed("Not enough free disk space")
        assert "disk" in window.update_card.contentLabel.text()
    finally:
        window.close()


def test_update_now_scrolls_down_to_the_update(app, tmp_path, monkeypatch):
    """The update's progress is at the bottom of Settings → App: pressing
    Update now in the corner bar shows it, not the top of that tab."""
    import time

    from farmbot.gui import FarmbotWindow
    from farmbot.update import Check, Release

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.resize(1000, 600)
        window.show()
        window.show_page("Dashboard")
        app.processEvents()
        release = Release("9.9.9", "https://github.com/o/r/releases/v9.9.9", "https://dl/x.zip", 10)
        window._show_update(Check(release, "COCFARM 9.9.9 is out."), False)
        monkeypatch.setattr(window, "_download_update", lambda: None)
        window._update_clicked()
        end = time.monotonic() + 1
        while time.monotonic() < end:
            app.processEvents()
        body = window.pages["Settings"].tab_pages["app"]  # (the App tab, shown by itself)
        assert window.pages["Settings"].stack.currentWidget() is body
        card = window.update_card
        top = card.mapTo(body.viewport(), card.rect().topLeft()).y()
        assert 0 <= top and top + card.height() <= body.viewport().height()
    finally:
        window.close()


def test_update_now_works_after_the_bar_was_closed(app, tmp_path, monkeypatch):
    """The corner bar's X deletes it: Update now on the Settings card still downloads."""
    from shiboken6 import delete

    from farmbot.gui import FarmbotWindow
    from farmbot.update import Check, Release

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        release = Release("9.9.9", "https://github.com/o/r/releases/v9.9.9", "https://dl/x.zip", 10)
        window._show_update(Check(release, "COCFARM 9.9.9 is out."), False)
        assert window.update_bar is not None
        delete(window.update_bar)  # closed with its X
        downloads = []
        monkeypatch.setattr(window, "_download_update", lambda: downloads.append(1))
        window._update_clicked()
        assert downloads == [1] and window.update_bar is None
    finally:
        window.close()


def test_a_mistake_marks_its_page_and_tab_and_the_label_goes_there(app, tmp_path):
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show()
        window.bindings["bot.stop_when_full"].set([])
        window.bindings["bot.mode"].set("auto")  # auto switch needs storages to watch
        window._changed(save=False)
        app.processEvents()
        assert window.has_errors and window.error_places
        page, tab = window.error_places[0]
        assert window.error_badges  # a red badge on the side bar (and the tab, if any)
        window._go_to_error()
        app.processEvents()
        assert window.current_page() == page
        window.bindings["bot.mode"].set("home")
        window._changed(save=False)
        app.processEvents()
        assert not window.has_errors and not window.error_places and not window.error_badges
    finally:
        window.close()


def test_the_farms_page_stars_copies_renames_and_deletes_profiles(tmp_path, monkeypatch):
    from farmbot import accounts, gui
    from farmbot.config import Config, load_config, save_config

    main = Config()
    main.profiles.active = "Rex"
    save_config(main, tmp_path / "farmbot.toml")
    profiles = accounts.Profiles.beside(tmp_path / "farmbot.toml")
    rex, alt = Config(), Config()
    rex.builder.collect_every, rex.storage.gold = 3, 21_000_000
    alt.builder.collect_every, alt.storage.gold = 9, 8_000_000
    profiles.create("Rex", rex)
    profiles.create("Alt", alt)
    monkeypatch.setattr(gui.MessageBox, "exec", lambda self: True)  # every "are you sure?" answered yes
    _review(monkeypatch)

    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    panel = window.farms_page.accounts
    assert panel.rows.count() == 2

    panel._star("Rex")
    assert load_config(tmp_path / "farmbot.toml").profiles.default == "Rex"  # kept in the PC's file

    panel._copy("Rex", "Alt")
    copied = load_config(profiles.path("Alt"))
    assert copied.builder.collect_every == 3 and copied.storage.gold == 8_000_000

    assert window.farms_page.rows[1].title.text() == "Farm 1"  # each farm with its account:
    assert panel.groups[1].accounts == ["Rex"] and panel.groups[panel.OTHER].accounts == ["Alt"]  # listed under it
    window._use_profile("Alt")
    assert window.config.profiles.active == "Alt" and window.config.builder.collect_every == 3

    from farmbot import snapshots

    history = snapshots.path_for(tmp_path / "farmbot.toml")
    snapshots.record(history, "Rex", "Pasted code", snapshots.changes(Config(), rex))
    monkeypatch.setattr(gui.NameDialog, "exec", lambda self: self.edit.setText("Main") or True)
    panel._rename("Rex")
    assert profiles.names() == ["Alt", "Main"] and window.config.profiles.default == "Main"
    assert snapshots.load(history, "Rex") == [] and len(snapshots.load(history, "Main")) == 1  # its history too

    snapshots.record(history, "Alt", "Pasted code", snapshots.changes(Config(), alt))
    panel._delete("Alt")  # the one in use
    assert profiles.names() == ["Main"] and window.config.profiles.active == ""
    assert snapshots.load(history, "Alt") == []  # its history goes with it
    assert window.config.profiles.default == "Main"


def test_farms_switch_on_and_off_and_a_closed_farm_window_switches_off(app, tmp_path, monkeypatch):
    import time

    from farmbot import gui, instances
    from farmbot.config import Config, load_config, save_config

    main = Config()
    main.device.mode, main.device.ldplayer_index = "ldplayer", 0
    save_config(main, tmp_path / "farmbot.toml")
    stops = {}

    def fake_run(self, stop_event):  # a bot that farms until it's stopped, pausing when asked
        stops[self.farm] = stop_event
        while not stop_event.wait(0.05):
            if self.pause_event.is_set() and not getattr(self, "_said", False):
                self._said = True
                self.events.put(("status", "Paused by you: press Resume to carry on"))
        self.events.put(("finished", None))

    def settle():
        for _ in range(10):
            time.sleep(0.06)
            app.processEvents()

    monkeypatch.setattr(gui.FarmbotWindow, "_run_bot", fake_run)
    monkeypatch.setattr(instances, "choices", lambda cfg=None: [
        instances.Choice("0", "0: LDPlayer", "ldplayer"), instances.Choice("1", "1: LDPlayer-1", "ldplayer")])
    monkeypatch.setattr(instances, "emulators", lambda: [instances.Emulator("ldplayer", "LDPlayer 9", "")])
    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    window.scan_emulators(background=False)  # in the app, on a worker thread
    page = window.farms_page
    window.show_page("Farms")  # (the account at the bottom left lists the accounts, and Farms)
    assert window.stackedWidget.currentWidget() is page
    assert list(page.rows) == [1] and [c.key for c in page._choices] == ["1"]  # instance 0 is farm 1's
    assert [spare.title.text() for spare in page.spares] == ["LDPlayer-1 (instance 2)"]  # listed: not a farm yet
    assert [a.text() for a in page.add_menu.menuActions()] == ["LDPlayer 9: a copy of LDPlayer (instance 1)"]
    deleted = []
    monkeypatch.setattr(gui.MessageBox, "exec", lambda self: True)  # "delete it?" yes
    monkeypatch.setattr(instances, "delete_instance", lambda cfg, close=False: deleted.append(cfg.ldplayer_index))
    page.spares[0].delete_button.click()  # deleted in the emulator, on a worker thread
    for _ in range(20):
        time.sleep(0.02)
        app.processEvents()
    assert deleted == [1]
    page.spares[0].switch.setChecked(True)  # switched on: a farm now, picked
    assert list(page.rows) == [1, 2] and page._choices == [] and page.spares == []
    assert load_config(tmp_path / "instances" / "2" / "farmbot.toml").device.ldplayer_index == 1

    assert page.rows[1].switch.isChecked() and page.rows[2].switch.isChecked()  # a new farm is picked
    page.rows[1].switch.setChecked(False)  # a switch only picks: nothing farms before Start
    assert instances.picked(tmp_path) == [2] and not window._running()
    assert page.all_button.text() == "Start" and page.summary.text() == "1 of 2 farms picked"
    page.all_button.click()
    farm2 = window.children[2]  # made hidden, and farming
    assert farm2._running() and not farm2.isVisible() and not window._running()
    assert farm2.config.home == tmp_path / "instances" / "2"
    assert page.all_button.text() == "Stop" and page.summary.text() == "1 farm farming"
    page.rows[1].switch.setChecked(True)  # while farming, a switch starts its farm too
    assert window._running() and window.windowTitle().endswith("Farm 1")
    assert page.rows[1].view_button.text() == "Showing" and not page.rows[1].own_button.isEnabled()
    # Green marks the farm this window shows, red the others.
    assert str(gui.GOOD) in page.rows[1].title.styleSheet() and str(gui.BAD) in page.rows[2].title.styleSheet()

    window.show()
    window.show_page("Farms")
    page.rows[2].view_button.click()  # farm 2 in the main window, in farm 1's place: both keep farming
    assert farm2.isVisible() and not window.isVisible() and window.main_view == 2
    assert farm2.farms_page.rows[2].view_button.text() == "Showing"
    assert str(gui.GOOD) in farm2.farms_page.rows[2].title.styleSheet()
    assert str(gui.BAD) in farm2.farms_page.rows[1].title.styleSheet()  # (farm 1: not this window's now)
    assert farm2.stackedWidget.currentWidget() is farm2.farms_page  # the same page
    farm2.farms_page.rows[1].view_button.click()
    assert window.isVisible() and not farm2.isVisible() and window.main_view == 1
    assert window._running() and farm2._running()

    page.rows[2].own_button.click()  # a window of its own, beside the main one
    assert farm2.isVisible() and farm2.separate and window.isVisible()
    farm2.close()  # back to the main window: that farm is unpicked, and stops at its next safe point
    assert not farm2.isVisible() and farm2.pause_event.is_set() and not stops[2].is_set()
    page.refresh()
    assert page.rows[2].chip.text().endswith("Switching off") and not page.rows[2].switch.isChecked()
    settle()
    assert stops[2].is_set()
    assert window._running() and not stops[1].is_set()
    farm2.thread.join(5)

    page.rows[1].switch.setChecked(False)  # while farming, unpicking stops it
    settle()
    assert stops[1].is_set()
    window.thread.join(5)
    settle()

    assert page.all_button.text() == "Start" and not page.all_button.isEnabled()  # nothing picked
    page.rows[1].switch.setChecked(True)
    page.rows[2].switch.setChecked(True)
    assert not window._running() and not farm2._running()
    page.all_button.click()  # every farm picked
    assert window._running() and farm2._running() and page.summary.text() == "2 farms farming"
    window._said = farm2._said = False  # the fake bots say "paused" again
    page.all_button.click()  # Stop: each after its current step, and they stay picked
    assert window.switching_off() and farm2.switching_off() and page.all_button.text() == "Start"
    settle()
    window.thread.join(5)
    farm2.thread.join(5)
    settle()

    # A farm's own Stop, on its row: no need to show it in this window first.
    assert page.rows[2].stop_button.isHidden()  # (only while it farms)
    page.all_button.click()
    assert window._running() and farm2._running()
    page.refresh()
    assert not page.rows[2].stop_button.isHidden() and page.rows[2].stop_button.text() == "Stop"
    farm2._said = False
    page.rows[2].stop_button.click()  # after its current action; it stays picked, farm 1 farms on
    assert farm2.switching_off() and not window.switching_off() and page.rows[2].switch.isChecked()
    assert page.rows[2].stop_button.text() == "Stop now"
    page.rows[2].stop_button.click()  # a second press: straight away
    assert stops[2].is_set()
    farm2.thread.join(5)
    window._said = False
    page.all_button.click()
    settle()
    window.thread.join(5)
    farm2.thread.join(5)
    settle()
    assert not window._running() and not farm2._running() and instances.picked(tmp_path) == [1, 2]


def test_each_farm_shows_its_own_log_lines():
    import logging
    import queue

    from farmbot import instances
    from farmbot.gui import _QueueLogHandler

    events1, events2 = queue.Queue(), queue.Queue()
    log = logging.getLogger("farmbot.test_farms_log")
    handlers = [_QueueLogHandler(events1, 1), _QueueLogHandler(events2, 2)]
    for handler in handlers:
        log.addHandler(handler)
    try:
        log.warning("The window's own")
        instances.mark(2)
        log.warning("Farm two's")
    finally:
        instances.mark(0)
        for handler in handlers:
            log.removeHandler(handler)
    assert [events1.get_nowait()[1][1].split("  ", 1)[1] for _ in range(events1.qsize())] == ["The window's own"]
    assert [events2.get_nowait()[1][1].split("  ", 1)[1] for _ in range(events2.qsize())] == ["Farm two's"]


def test_dialogs_leave_the_title_bar_free(app, tmp_path):
    """With the account manager open, the title bar can still be dragged and
    its buttons light up and work in one click: the dimming starts below it."""
    from PySide6.QtCore import QPoint, Qt, QTimer
    from PySide6.QtTest import QTest

    from farmbot import gui

    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    window.resize(1100, 760)
    window.show()
    window.show_page("Farms")
    bar = window.titleBar
    seen = {}

    def check():
        dialog = window._dialog
        seen["top"] = dialog.geometry().top()
        seen["at_button"] = window.childAt(bar.minBtn.mapTo(window, bar.minBtn.rect().center()))
        seen["at_bar"] = window.childAt(bar.mapTo(window, QPoint(300, bar.height() // 2)))
        QTest.mouseClick(bar.minBtn, Qt.LeftButton)
        window.resize(1150, 780)  # the window resizing doesn't cover the title bar again
        app.processEvents()
        seen["top_after"] = dialog.geometry().top()
        seen["height"] = dialog.height() == window.height() - dialog.geometry().top()
        dialog.reject()

    clicked = []
    bar.minBtn.clicked.connect(lambda: clicked.append(True))
    bar.minBtn.clicked.disconnect()  # don't really minimise the test window
    bar.minBtn.clicked.connect(lambda: clicked.append(True))
    QTimer.singleShot(300, check)
    window._dialog = gui.NameDialog("Rename", "Rex", window)
    window._dialog.exec()
    assert seen["top"] == seen["top_after"] == bar.height()
    assert seen["height"]
    assert seen["at_button"] is bar.minBtn
    assert not isinstance(seen["at_bar"], gui.NameDialog) and seen["at_bar"] is not None
    assert clicked, "the minimise button didn't get the click"
    window.hide()


def test_dashboard_says_why_and_when_it_stopped(app, tmp_path):
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.run_from, window.stats["attacks"] = 2, 5
        window.stopped_by_you = True
        window.events.put(("finished", None))
        window._poll()
        assert window.big_headline.text() == "Stopped by you"
        assert "after 3 attacks" in window.big_detail.text() and "Stopped at " in window.big_detail.text()

        window.stopped_by_you = False
        window.events.put(("status", "Stopped: all 25 attacks played"))
        window.events.put(("finished", None))
        window._poll()
        assert window.big_headline.text() == "All 25 attacks played"
        assert window.stats["attacks"] == 5  # not counted as an attack done

        window.events.put(("status", "Stopped: storage full (gold)"))
        window.events.put(("finished", None))
        window._poll()
        assert window.big_headline.text() == "Storage full" and "Spend some loot" in window.big_detail.text()
    finally:
        window.close()


def test_rarely_changed_settings_are_folded_and_a_mistake_unfolds_them(app, tmp_path):
    from farmbot.gui import FarmbotWindow, _folded_in

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show_page("Home village", "attacking")
        for path in ("attack.waves", "attack.wave_speed", "attack.ability_health", "attack.no_loot_seconds"):
            assert _folded_in(window.cards[path]), path
        assert not _folded_in(window.cards["attack.sides"])
        window.bindings["attack.no_loot_seconds"].set("lots")
        app.processEvents()
        assert window.has_errors and not _folded_in(window.cards["attack.no_loot_seconds"])
    finally:
        window.close()


def test_whats_new_shows_once_after_an_update_and_never_to_a_new_player(app, tmp_path, monkeypatch):
    from farmbot import gui

    shown = []
    monkeypatch.setattr(gui.WhatsNewDialog, "show", lambda self: shown.append(self))
    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))  # a new player: nothing to show
    try:
        window._whats_new()
        assert not shown
        (tmp_path / "update.json").write_text('{"seen": "0.0.1"}')
        window.first_run = False
        window._whats_new()
        assert len(shown) == 1
        window._whats_new()  # once only
        assert len(shown) == 1
        window._whats_new(force=True)  # Settings → App → Updates → What's new
        assert len(shown) == 2
    finally:
        window.close()


def test_whats_new_closes_on_a_click_outside(app, tmp_path):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    from farmbot import gui

    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    window.resize(1100, 760)
    window.show()
    window.show_page("Farms")
    dialog = gui.WhatsNewDialog([("0.9.6", [("Fixed", "A change", "What it means.")])], window)
    dialog.show()
    app.processEvents()
    closed = []
    dialog.rejected.connect(lambda: closed.append(True))
    QTest.mouseClick(dialog.windowMask, Qt.LeftButton, pos=QPoint(10, 10))
    for _ in range(20):  # it fades out first (slower on a busy machine)
        if closed:
            break
        _pump(app, 0.1)
    assert closed
    window.hide()


def test_a_loot_minimum_no_base_meets_warns(app, tmp_path):
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        for key, typo in (("gold", "10m"), ("elixir", "10m"), ("dark", "100k")):
            card = window.cards[f"search.min_{key}"]
            window.bindings[f"search.min_{key}"].set(typo)
            window._changed(save=False)
            assert "No base offers" in card.contentLabel.text()
            window.bindings[f"search.min_{key}"].set("1m" if key != "dark" else "10k")
            window._changed(save=False)
            assert "No base offers" not in card.contentLabel.text()
        assert not window.has_errors  # a warning, not an error: it can still start
    finally:
        window.close()


def test_amounts_get_commas_as_they_are_typed(app):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from qfluentwidgets import LineEdit

    from farmbot.gui import with_commas

    box = with_commas(LineEdit())
    QTest.keyClicks(box, "10000000")
    assert box.text() == "10,000,000"
    QTest.keyClick(box, Qt.Key_Home)
    QTest.keyClick(box, Qt.Key_Delete)  # the 1, to type another first digit
    assert box.text() == "0,000,000"
    QTest.keyClicks(box, "2")
    assert box.text() == "20,000,000"
    box.clear()
    QTest.keyClicks(box, "1500000")
    for _ in range(4):
        QTest.keyClick(box, Qt.Key_Left)  # cursor between 1,500 and ,000
    QTest.keyClick(box, Qt.Key_Backspace)
    assert box.text() == "150,000" and box.text()[:box.cursorPosition()] == "150,"
    box.clear()
    QTest.keyClicks(box, "1.5m")
    assert box.text() == "1.5m"  # shorthand is left alone


def test_whole_numbers_may_have_commas():
    from farmbot.form import BY_PATH, _parse

    assert _parse(BY_PATH["search.max_searches"], "1,000") == 1000


def test_a_problem_bar_with_its_button_stays_inside_the_window(app, tmp_path):
    # A long message and its fix button on one line ran past the window's edge.
    import time

    from qfluentwidgets import InfoBar

    from farmbot.friendly import explain
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.resize(860, 640)
        window.show()
        app.processEvents()
        window._show_problem(explain("LDPlayer 9 did not answer over ADB within 120s: adb failed (1): adb.exe: "
                                     "device 'emulator-5554' not found", "LDPlayer"))
        for _ in range(10):  # the bars slide in
            app.processEvents()
            time.sleep(0.1)
        bars = [b for b in window.findChildren(InfoBar) if b.isVisible()]
        assert bars and all(window.rect().contains(b.geometry()) for b in bars), [(b.title, b.geometry(), window.rect()) for b in bars]
    finally:
        window.close()


def test_file_only_log_lines_stay_out_of_the_window():
    import logging
    import queue

    from farmbot.gui import _QueueLogHandler

    events = queue.Queue()
    log = logging.getLogger("farmbot.test_file_only")
    handler = _QueueLogHandler(events)
    log.addHandler(handler)
    try:
        log.warning("Touchscreen: details", extra={"file_only": True})
        log.warning("Searching")
    finally:
        log.removeHandler(handler)
    shown = [events.get_nowait()[1][1] for _ in range(events.qsize())]
    assert len(shown) == 1 and shown[0].endswith("Searching")


def test_farms_are_listed_with_their_accounts(app, tmp_path, monkeypatch):
    """A group per farm with the accounts it plays under it (switching: its
    Switch ID list's too); accounts no farm plays under Other accounts; the
    instances that aren't farms last. A copy of a farm's instance plays that
    farm's account."""
    from farmbot import accounts, gui, instances
    from farmbot.config import Config, load_config, save_config

    main = Config()
    main.device.mode, main.device.ldplayer_index = "ldplayer", 0
    main.profiles.active = "Bob"
    save_config(main, tmp_path / "farmbot.toml")
    profiles = accounts.Profiles.beside(tmp_path / "farmbot.toml")
    profiles.create("Bob", Config())
    profiles.create("Alt", Config())
    monkeypatch.setattr(instances, "ROOT", tmp_path)
    monkeypatch.setattr(instances, "choices", lambda cfg=None: [
        instances.Choice("0", "0: LDPlayer", "ldplayer"), instances.Choice("1", "1: LDPlayer-1", "ldplayer"),
        instances.Choice("2", "2: LDPlayer-2", "ldplayer")])
    monkeypatch.setattr(instances, "emulators", lambda: [instances.Emulator("ldplayer", "LDPlayer 9", "")])
    monkeypatch.setattr(instances, "emulator_badge", lambda mode, install="": (None, "9"))
    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    window.scan_emulators(background=False)
    page, panel = window.farms_page, window.farms_page.accounts
    assert list(panel.groups) == [1, panel.OTHER, panel.SPARE]
    assert page.rows[1].parent() is panel.groups[1]
    assert panel.groups[1].accounts == ["Bob"] and panel.groups[panel.OTHER].accounts == ["Alt"]
    assert page.spares and all(spare.parent() is panel.groups[panel.SPARE].body for spare in page.spares)

    page.spares[0].switch.setChecked(True)  # a farm now, its account not known yet
    assert list(page.rows) == [1, 2] and list(panel.groups) == [1, 2, panel.OTHER, panel.SPARE]
    assert panel.groups[2].accounts == []

    window.edit_farm(2, lambda c: setattr(c.profiles, "active", "Alt"))  # it saw Alt's name in the game
    page.refresh()
    assert panel.groups[2].accounts == ["Alt"] and panel.OTHER not in panel.groups

    assert panel.groups[1].accounts == ["Bob"]
    window._switch_list_seen(["Bob", "alt", "Kit"], whole=True)  # the bot read farm 1's Switch ID list
    assert window.config.profiles.switch_list == ["Bob", "alt", "Kit"]
    assert load_config(tmp_path / "farmbot.toml").profiles.switch_list == ["Bob", "alt", "Kit"]  # (the farm's file)
    page.refresh()
    assert panel.groups[1].accounts == ["Bob", "Alt", "Kit"]  # Kit: not played yet, no profile
    words = lambda: [w.text() for w in panel.groups[1].findChildren(gui.QLabel)]  # noqa: E731
    assert any(w.startswith("Can switch between 3 accounts (") for w in words())  # (the main switch is off)
    page.switching.setChecked(True)  # the main switch: every farm's
    assert instances.switching() and any(w == "Can switch between 3 accounts" for w in words())
    window._switch_list_seen(["Kit", "Zed"])  # further down the list: the others kept after
    assert window.config.profiles.switch_list == ["Kit", "Zed", "Bob", "alt"]
    window._switch_list_seen(["Bob", "Kit"], whole=True, full={"Bob"})  # the whole list read: it's the one kept
    assert window.config.profiles.switch_list == ["Bob", "Kit"]
    page.refresh()
    assert "Full" in words() and "Last played" in words() and "Playing now" not in words()  # (farm 1 isn't running)
    monkeypatch.setattr(window, "_running", lambda: True)
    page.refresh()
    assert "Playing now" in words()
    monkeypatch.setattr(window, "_running", lambda: False)
    window._switch_list_seen(["Bob"], whole=True)
    page.refresh()
    assert panel.groups[1].accounts == ["Bob"] and "One account on this emulator: it can't switch" in words()
    again = [b for b in panel.groups[1].findChildren(gui.TransparentPushButton) if b.text() == "Read again"]
    again[0].click()  # (an account added to the game since)
    assert window.config.profiles.switch_list == [] and not window.reread_switch_list.is_set()  # (not running)
    page.refresh()
    assert "Its accounts are read the next time it starts" in words()
    assert not [b for b in panel.groups[1].findChildren(gui.TransparentPushButton) if b.text() == "Read again"]
    window._switch_list_seen(["Bob"], whole=True)
    monkeypatch.setattr(window, "_running", lambda: True)
    window.read_switch_list_again(1)
    assert window.reread_switch_list.is_set()  # its bot reads the list at its next Home
    monkeypatch.setattr(window, "_running", lambda: False)

    made = load_config(tmp_path / "farmbot.toml").device
    made.ldplayer_index = 2
    window._created(instances.Emulator("ldplayer", "LDPlayer 9", ""), made, account="Bob")  # a copy of farm 1's
    assert load_config(tmp_path / "instances" / "3" / "farmbot.toml").profiles.active == "Bob"
    assert panel.groups[3].accounts == ["Bob"]


def test_settings_sharing_a_row_each_keep_their_own_value(app, tmp_path):
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        gold, elixir = window.bindings["bot.collect_gold"], window.bindings["bot.collect_elixir"]
        gold.set(False)
        elixir.set(True)
        form = window.collect()
        assert form["bot.collect_gold"] is False and form["bot.collect_elixir"] is True
        assert window.cards["bot.collect_gold"] is window.cards["bot.collect_dark"]
        window.bindings["bot.collect_resources"].set(False)
        app.processEvents()
        window._changed(save=False)
        assert not gold.widgets[0].isEnabled()
        low, high = window.bindings["schedule.break_every_min"], window.bindings["schedule.break_every_max"]
        low.set("90")
        high.set("150")
        form = window.collect()
        assert (form["schedule.break_every_min"], form["schedule.break_every_max"]) == ("90", "150")
        assert window.cards["schedule.break_every_min"] is window.cards["schedule.break_every_max"]
    finally:
        window.close()


def test_an_old_file_choosing_the_emulator_display_still_loads(tmp_path):
    # Before every emulator was set to farmbot.standard, the display, cores
    # and memory were settings; an old file's choices are skipped quietly.
    from farmbot.config import load_config

    path = tmp_path / "farmbot.toml"
    path.write_text('[device]\nmode = "ldplayer"\nset_display = false\ndisplay_width = 1280\n'
                    "display_height = 720\ndisplay_dpi = 320\nset_resources = false\ncpus = 4\nmemory = 8192\n",
                    encoding="utf-8")
    cfg = load_config(path)
    assert cfg.device.mode == "ldplayer" and not hasattr(cfg.device, "display_width")


def test_an_old_file_choosing_which_wall_still_loads(tmp_path):
    from farmbot.config import load_config

    path = tmp_path / "farmbot.toml"
    path.write_text('[walls]\nenabled = true\npick = "first"\n', encoding="utf-8")
    assert load_config(path).walls.enabled


def test_light_buttons_keep_white_text_readable(app):
    from qfluentwidgets import Theme, setTheme

    from farmbot.gui import ACCENT

    def luminance(hex_colour):
        channels = [int(hex_colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    setTheme(Theme.LIGHT)
    try:
        assert 1.05 / (luminance(str(ACCENT)) + 0.05) >= 4.5
    finally:
        setTheme(Theme.DARK)


def test_the_window_marks_what_isnt_unlocked(app, tmp_path):
    from farmbot import townhall
    from farmbot.gui import FarmbotWindow
    from test_village_data import _export
    townhall.save(tmp_path / "village.json", _export(th=2), "2026-11-05")
    w = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        w.bindings["search.min_dark"].set("1,000")
        w._village_for = ()
        w._changed(save=False)
        assert "keep this at 0" in w.cards["search.min_dark"].contentLabel.text()
        assert "Laboratory" in w.pages["Home village"].tab_pages["upgrades"].banner.label.text()
        assert w.town_hall_label.text() == "Town Hall 2"
        w.bindings["search.min_dark"].set("0")
        w._changed(save=False)
        assert "⚠" not in w.cards["search.min_dark"].contentLabel.text()  # 0: nothing to warn of
    finally:
        w.close()


def test_what_isnt_unlocked_is_greyed_out_with_a_notice(app, tmp_path):
    from farmbot import townhall
    from farmbot.gui import FarmbotWindow
    from test_village_data import _export
    townhall.save(tmp_path / "village.json", _export(th=2), "2026-11-05")
    w = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        w.bindings["walls.enabled"].set(True)
        w.bindings["walls.use"].set("both")
        w._village_for = ()
        w._changed(save=False)
        builder, home = w.pages["Builder base"], w.pages["Home village"]
        assert not builder.banner.isHidden() and "Town Hall 6" in builder.banner.label.text()
        assert not builder.stack.isEnabled()
        clan = home.tab_pages["clan"]
        assert "Clan Castle" in clan.banner.label.text()
        assert not w.cards["clan.donate"].isEnabled() and not w.cards["capital.raid"].isEnabled()
        wars = w.pages["Wars & raids"]
        assert all("Clan Castle" in wars.tab_pages[t].banner.label.text() for t in ("wars", "raids"))
        ranked = wars.tab_pages["ranked"].banner
        assert ranked is None or ranked.isHidden()  # (ranked battles need no clan)
        attacking = home.tab_pages["army"].banner.label.text()
        assert "Spells" in attacking and "Siege machines" in attacking and "Super troops" in attacking
        assert not w.cards["attack.super_troops"].isEnabled() and not w.cards["attack.use_siege"].isEnabled()
        assert w.cards["attack.sides"].isEnabled()  # what a Town Hall 2 has stays as it was
        assert not w.cards["search.min_dark"].isEnabled() and w.cards["search.min_gold"].isEnabled()
        ups = w.upgrade_list
        assert not ups.rows["research"].isEnabled() and ups.rows["building"].isEnabled()
        # a locked row fades whole (its name and tags too, not just its switch), and says why
        assert ups.rows["research"].graphicsEffect() is not None and "Town Hall 3" in ups.rows["research"].toolTip()
        assert ups.rows["building"].graphicsEffect() is None
        assert ups.tags["building"]["dark"].graphicsEffect() is not None  # no dark elixir yet
        assert ups.tags["building"]["gold"].graphicsEffect() is None
        assert "Dark elixir" in home.tab_pages["upgrades"].banner.label.text()
        assert home.tab_pages["bases"].banner is not None
        assert w.bindings["search.min_gold"].get() == "5,000"  # the Town Hall's minimums
        mode = w.bindings["bot.mode"].widgets[0]
        assert not mode.items["builder"].isEnabled() and not mode.items["auto"].isEnabled()
        assert mode.items["home"].isEnabled()
        walls = w.bindings["walls.use"].widgets[0]
        assert w.bindings["walls.use"].get() == "gold" and not walls.items["both"].isEnabled()
        assert walls.items["elixir"].graphicsEffect() is not None  # faded, not just switched off
        assert walls.graphicsEffect() is None and walls.items["gold"].graphicsEffect() is None
        from farmbot.gui import _fold_of
        timing = _fold_of(w.cards["attack.hero_ability_delay"])  # no heroes: their timings' fold is hidden
        assert timing is not None and not timing.isVisibleTo(timing.parentWidget())
        spells = w.bindings["attack.spells"].widgets[0]
        assert not spells.isEnabled() and spells.graphicsEffect() is not None
        assert not w.stop_full_buttons["dark"].isEnabled() and w.stop_full_buttons["gold"].isEnabled()
        assert "Dark" in w.pages["How it plays"].tab_pages["stop"].banner.label.text()
        # a Town Hall 16 with everything: all back, no notices
        townhall.save(tmp_path / "village.json", _export(th=16, lab=True, castle=True, heroes=4, pets=2),
                      "2026-11-06")
        w._village_for = ()
        w._changed(save=False)
        assert builder.banner.isHidden() and builder.stack.isEnabled()
        assert clan.banner.isHidden() and w.cards["clan.donate"].isEnabled()
        assert w.cards["attack.super_troops"].isEnabled() and w.upgrade_list.rows["research"].isEnabled()
        assert timing.isVisibleTo(timing.parentWidget())
        assert ups.rows["research"].graphicsEffect() is None and ups.tags["building"]["dark"].graphicsEffect() is None
        assert mode.items["builder"].isEnabled() and walls.items["elixir"].graphicsEffect() is None
        assert spells.isEnabled() and spells.graphicsEffect() is None and w.stop_full_buttons["dark"].isEnabled()
    finally:
        w.close()


def test_typed_minimums_stay_and_the_button_brings_the_town_halls_back(app, tmp_path):
    from farmbot import townhall
    from farmbot.gui import FarmbotWindow
    from test_village_data import _export
    townhall.save(tmp_path / "village.json", _export(th=2), "2026-11-05")
    w = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        assert w.bindings["search.min_gold"].get() == "5,000"
        assert "Town Hall 2" in w.suggested_card.help_text
        assert w.suggested_switch.isChecked()  # on to start with
        edit = w.bindings["search.min_gold"].widgets[0]
        edit.setText("10,000")
        edit.textEdited.emit("10,000")  # as if typed
        assert w.config.search.minimums_by_hand and not w.suggested_switch.isChecked()
        w._fit_search_minimums()
        assert w.bindings["search.min_gold"].get() == "10,000"
        w.suggested_switch.setChecked(True)
        assert w.bindings["search.min_gold"].get() == "5,000" and not w.config.search.minimums_by_hand
        w.suggested_switch.setChecked(False)  # switched off: kept as they are, and yours
        assert w.bindings["search.min_gold"].get() == "5,000" and w.config.search.minimums_by_hand
    finally:
        w.close()


def test_the_suggested_amounts_table_marks_your_town_hall(app, tmp_path):
    from farmbot import townhall
    from farmbot.config import MAX_TOWN_HALL
    from farmbot.gui import FarmbotWindow, SuggestedDialog
    from test_village_data import _export
    townhall.save(tmp_path / "village.json", _export(th=2), "2026-11-05")
    w = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        w.show_suggested_table()
        table = w._dialog
        assert isinstance(table, SuggestedDialog) and len(table.rows) == MAX_TOWN_HALL
        assert [c.text() for c in table.rows[2]] == ["2  (yours)", "5,000", "5,000", "0"]
        assert table.rows[14][1].text() == "900,000"
    finally:
        w.close()


def test_the_village_data_can_be_looked_through(app, tmp_path):
    from PySide6.QtWidgets import QLabel
    from farmbot import townhall
    from farmbot.gui import FarmbotWindow
    from test_village_data import _export
    w = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        w.show_village()
        assert "Not read yet" in " ".join(l.text() for l in w._dialog.findChildren(QLabel))
        w._dialog.close()
        townhall.save(tmp_path / "village.json", _export(th=2), "2026-11-05")
        w.show_village()
        texts = " ".join(l.text() for l in w._dialog.findChildren(QLabel))
        assert "Town Hall 2" in texts and "Laboratory" in texts and "#TEST" not in texts
        w._dialog.close()
    finally:
        w.close()


def test_start_shows_the_scouted_base_session_and_log(app, tmp_path):
    from farmbot.gui import WATCH_MARGIN, FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.resize(1180, 760)
        window.show()
        app.processEvents()
        assert window.log_view.isHidden()  # closed until farming starts
        window.show_page("Dashboard")
        window._watch_view()
        for _ in range(5):
            app.processEvents()
        page = window.pages["Dashboard"]
        assert not window.log_view.isHidden()
        top = window.home_panel.mapTo(page.widget(), window.home_panel.rect().topLeft()).y()
        bar = page.verticalScrollBar()
        assert bar.value() == min(top - WATCH_MARGIN, bar.maximum())  # the scouted base at the top
    finally:
        window.close()


# ---------------------------------------------------------------- pages built when first opened
LAZY = ("Home village", "Builder base", "Wars & raids", "How it plays")


def _lazy_window(tmp_path, monkeypatch, change=None):
    """A window whose settings-only pages aren't built yet, its settings
    first changed by ``change`` (as if set and saved in an earlier session)."""
    from farmbot.config import ensure_config, load_config, save_config
    from farmbot.gui import FarmbotWindow

    monkeypatch.setattr(FarmbotWindow, "LAZY_PAGES", True)
    path = tmp_path / "farmbot.toml"
    ensure_config(path)
    if change is not None:
        config = load_config(path)
        change(config)
        save_config(config, path)
    window = FarmbotWindow(str(path))
    window.IDLE_BEFORE_PAGES = 1e9  # not built behind the test's back
    return window, path


def test_pages_built_while_idle_leave_the_mouse_arrow_alone(app, tmp_path, monkeypatch):
    """Neither a page made ahead while nobody uses the window nor one opened
    by a click shows a busy cursor: the window goes on answering."""
    from PySide6.QtWidgets import QApplication

    window, _ = _lazy_window(tmp_path, monkeypatch)
    busy = []
    monkeypatch.setattr(QApplication, "setOverrideCursor", lambda *a: busy.append(a))
    monkeypatch.setattr(QApplication, "restoreOverrideCursor", lambda *a: None)
    try:
        window.show()
        window.IDLE_BEFORE_PAGES = 0
        window.last_input = 0.0
        window._build_pages_idle()
        for _ in range(200):
            _pump(app, 0.02)
            if "search.min_gold" in window.bindings:
                break
        assert "Home village" in window.pages and "search.min_gold" in window.bindings and busy == []
        window.IDLE_BEFORE_PAGES = 1e9
        window.show_page("How it plays")
        _made(app, window)
        assert "schedule.breaks" in window.bindings and busy == []
    finally:
        window.close()


def _far_from_default(config):
    config.attack.waves = 3
    config.attack.sides = ["nw", "se"]
    config.schedule.break_every_min, config.schedule.break_every_max = 31, 40
    config.human.enabled = False
    config.builder.collect_every = 9
    config.storage.gold = 4_000_000
    config.search.min_gold = 777_000
    config.search.minimums_by_hand = True


def test_pages_not_opened_yet_are_not_built_and_open_when_asked(app, tmp_path, monkeypatch):
    window, _ = _lazy_window(tmp_path, monkeypatch, _far_from_default)
    try:
        assert not set(LAZY) & set(window.pages)
        assert "attack.waves" not in window.bindings and window.collect()["attack.waves"] == "3"
        window.show_page("Home village", "attacking")
        assert window.current_page() == "Home village" and "Home village" in window.pages
        assert window.bindings["attack.waves"].get() == "3"
        assert "search.min_gold" not in window.bindings  # (only the tab asked for)
        window.show_page("Home village", "bases")
        assert window.bindings["search.min_gold"].get() == "777,000"
        assert list(window.pages)[:3] == ["Dashboard", "Home village", "History"]  # (the side bar's order)
        window.switchTo(window._shells["How it plays"])  # a click in the side bar
        assert window.bindings["schedule.break_every_min"].get() == "31"
    finally:
        window.close()


def test_saving_keeps_the_settings_of_pages_not_built_yet(app, tmp_path, monkeypatch):
    from farmbot.config import load_config

    window, path = _lazy_window(tmp_path, monkeypatch, _far_from_default)
    try:
        window.bindings["bot.mode"].set("builder")  # on the Dashboard
        app.processEvents()
        assert window._autosave()
        saved = load_config(path)
        assert saved.bot.mode == "builder"
        assert saved.attack.waves == 3 and saved.attack.sides == ["nw", "se"]
        assert saved.schedule.break_every_min == 31 and not saved.human.enabled
        assert saved.builder.collect_every == 9 and saved.storage.gold == 4_000_000
        assert saved.search.min_gold == 777_000
        assert not set(LAZY) & set(window.pages)  # (nothing built to save them)
    finally:
        window.close()


def test_opening_tabs_one_by_one_changes_no_setting(app, tmp_path, monkeypatch):
    """Each tab, made when first opened, takes its settings as kept: what
    the window would save stays the same after every one."""
    from farmbot.form import validate
    from farmbot.gui import TabbedPage

    window, _ = _lazy_window(tmp_path, monkeypatch, _far_from_default)
    try:
        before = validate(window.collect())
        for name in list(window._page_order):
            window.show_page(name)
            page = window.pages[name]
            for key in list(page.tab_pages) if isinstance(page, TabbedPage) else []:
                window.show_page(name, key)
                assert validate(window.collect()) == before, f"{name}/{key}"
    finally:
        window.close()


def test_a_minimum_typed_in_the_onboarding_reaches_its_page_before_that_is_built(app, tmp_path, monkeypatch):
    from farmbot import onboarding, tour
    from farmbot.config import load_config

    window, path = _lazy_window(tmp_path, monkeypatch)
    try:
        onboarding.begin(path)
        dialog = tour.show(window)
        dialog.go(tour.FARM)
        edit = dialog.loot_boxes["gold"]
        edit.setText("2m")
        edit.textEdited.emit("2m")
        app.processEvents()
        assert window._autosave() and load_config(path).search.min_gold == 2_000_000
        window.show_page("Home village", "bases")
        assert window.bindings["search.min_gold"].get() == "2m"
        # The storages the game showed, read while the bot plays.
        window.events.put(("storage_max", ("builder", {"gold": 1_500_000})))
        window._poll()
        assert window._autosave() and load_config(path).storage.builder_gold == 1_500_000
        window.show_page("Builder base", "village")  # (its tab is made when first shown)
        assert window.bindings["storage.builder_gold"].get() == "1,500,000"
    finally:
        window.close()


def test_a_first_start_keeps_the_language_windows_is_in(app, tmp_path, monkeypatch):
    """run_gui picks Windows' language on a new install: kept in the settings,
    so skipping the tour keeps it too."""
    from farmbot import i18n, onboarding
    from farmbot.config import load_config
    from farmbot.gui import FarmbotWindow

    monkeypatch.setattr(onboarding, "installed_elsewhere", lambda folder: False)
    path = tmp_path / "farmbot.toml"
    i18n.use("de")
    try:
        window = FarmbotWindow(str(path))
        try:
            assert window.onboarding_due and load_config(path).bot.language == "de"
        finally:
            window.close()
    finally:
        i18n.use(i18n.ENGLISH)


def test_a_language_picked_in_the_tour_remakes_the_window_in_it(app, tmp_path, monkeypatch):
    import time

    from farmbot import gui_lang, i18n, onboarding, tour
    from farmbot.config import load_config
    from farmbot.gui import FarmbotWindow

    monkeypatch.setattr(onboarding, "installed_elsewhere", lambda folder: False)
    path = tmp_path / "farmbot.toml"
    window = FarmbotWindow(str(path))
    new = None
    try:
        dialog = tour.show(window)
        assert dialog.stack.currentIndex() == tour.LANGUAGE
        dialog.pick_language("fr")
        assert dialog.language_tiles["fr"].styleSheet().count("2px") == 1  # (shown as picked)
        dialog._next()
        assert i18n.current() == "fr" and load_config(path).bot.language == "fr"
        # Seen at once, in the new language, while the window is made again: nothing more to press.
        assert dialog.next_button.text() == i18n.tr("Switching language…") != "Switching language…"
        assert not dialog.next_button.isEnabled() and not dialog.language_tiles["en"].isEnabled()
        assert app.overrideCursor() is not None
        end = time.time() + 5
        new = None
        while new is None and time.time() < end:
            app.processEvents()
            new = next((w for w in app.topLevelWidgets() if isinstance(w, FarmbotWindow) and w is not window
                        and w.isVisible()), None)
        assert new is not None and app.overrideCursor() is None
        # The tour is already open as the new window first shows: no Dashboard in between.
        assert new.onboarding_dialog is not None and new.onboarding_dialog.isVisibleTo(new)
        end = time.time() + 2
        while window.onboarding_dialog is not None and time.time() < end:  # (the new one fades in, then this closes)
            app.processEvents()
        assert not window.isVisible() and window.onboarding_dialog is None and new.windowOpacity() == 1.0
        assert new.tour_step == tour.WELCOME and onboarding.due(path)  # its tour goes on, past the language
        assert new.onboarding_dialog.stack.currentIndex() == tour.WELCOME
        assert new.onboarding_dialog.rail_steps[tour.LANGUAGE][0].text() == "✓"  # (that step done)
        assert new.onboarding_dialog.title.text() == i18n.tr("Welcome to COCFARM") != "Welcome to COCFARM"
        assert new.big_primary.text() == i18n.tr("Start") != "Start"
    finally:
        gui_lang.uninstall(app)
        for w in (window, new):
            if w is not None:
                w.close()


def test_a_language_picked_in_the_settings_offers_a_restart_in_it(app, tmp_path, monkeypatch):
    from qfluentwidgets import PrimaryPushButton

    from farmbot import i18n, update
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    restarts, quits = [], []
    monkeypatch.setattr(update, "restart", lambda: restarts.append(1))
    monkeypatch.setattr(app, "quit", lambda: quits.append(1))
    try:
        window.show()
        window._language_changed("fr")
        bar = window.language_bar
        assert bar is not None and bar.title == "Langue"  # (in the language picked, not the one in use)
        assert "redémarrage" in bar.content
        button = bar.findChild(PrimaryPushButton)
        assert button.text() == "Redémarrer"
        window._language_changed("fr")  # (told once per pick)
        assert window.language_bar is bar
        button.click()
        assert restarts == [1] and quits == [1] and not window.isVisible()
        assert i18n.current() == "en"
    finally:
        window.close()


def test_a_mistake_on_a_page_not_built_yet_still_shows(app, tmp_path, monkeypatch):
    window, _ = _lazy_window(tmp_path, monkeypatch)
    try:
        window._set_value("search.min_gold", "lots")  # e.g. from the onboarding, before the page is built
        app.processEvents()
        assert window.has_errors and "Home village" in window.pages  # built, so its card shows it
        assert "enter a number" in window.cards["search.min_gold"].contentLabel.text()
        assert ("Home village", "bases") in window.error_places
    finally:
        window.close()


def test_pages_get_built_while_nobody_uses_coc_farm(app, tmp_path, monkeypatch):
    import time

    window, _ = _lazy_window(tmp_path, monkeypatch)
    try:
        window.IDLE_BEFORE_PAGES = 0.0
        deadline = time.monotonic() + 30
        while window._lazy and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.02)
        assert not window._lazy and set(LAZY) <= set(window.pages)
    finally:
        window.close()


def test_a_window_opening_with_town_hall_minimums_saves_nothing_yet(app, tmp_path, monkeypatch):
    from farmbot import townhall
    from test_village_data import _export

    townhall.save(tmp_path / "village.json", _export(th=2), "2026-11-05")

    def saved_minimums(config):
        from farmbot.config import town_hall_minimums

        for kind, amount in town_hall_minimums(9).items():  # set for another Town Hall, never typed
            setattr(config.search, f"min_{kind}", amount)
        config.search.minimums_by_hand = False

    window, _ = _lazy_window(tmp_path, monkeypatch, saved_minimums)
    try:
        assert "Home village" not in window.pages
        assert window._value("search.min_gold") == "5,000"  # (as the bot will use)
        assert not window.save_timer.isActive()  # just opening it writes no file
        window.show_page("Home village", "bases")
        assert window.bindings["search.min_gold"].get() == "5,000"
    finally:
        window.close()


def test_switching_accounts_before_their_pages_are_built_keeps_each_ones_settings(app, tmp_path, monkeypatch):
    from farmbot import accounts
    from farmbot.config import Config, load_config

    def two_accounts(config):
        config.attack.waves = 2
        config.profiles.active = "A"

    window, path = _lazy_window(tmp_path, monkeypatch, two_accounts)
    try:
        profiles = accounts.Profiles.beside(path)
        a, b = Config(), Config()
        a.attack.waves, b.attack.waves = 2, 3
        profiles.create("A", a)
        profiles.create("B", b)
        window._use_profile("A")
        assert window._value("attack.waves") == "2" and "Home village" not in window.pages
        window._use_profile("B")
        assert window._value("attack.waves") == "3"
        assert window._autosave()
        assert load_config(profiles.path("A")).attack.waves == 2
        assert load_config(profiles.path("B")).attack.waves == 3
        window.show_page("Home village", "attacking")
        assert window.bindings["attack.waves"].get() == "3"
    finally:
        window.close()


@pytest.mark.parametrize("lazy", [False, True])
def test_a_farm_moved_to_another_ldplayer_instance_keeps_it(app, tmp_path, monkeypatch, lazy):
    # Its old instance shared a port with another farm's: the copy's number
    # is saved, and kept by later saves (built page or not).
    from farmbot.config import load_config
    from farmbot.gui import FarmbotWindow
    from farmbot.form import apply_form

    monkeypatch.setattr(FarmbotWindow, "LAZY_PAGES", lazy)
    monkeypatch.setattr(FarmbotWindow, "IDLE_BEFORE_PAGES", 1e5)
    path = tmp_path / "farmbot.toml"
    window = FarmbotWindow(str(path))
    window._prebuild = lambda: None
    try:
        window.events.put(("moved", (0, 2)))
        window._poll()
        for _ in range(5):
            app.processEvents()
        assert window.config.device.ldplayer_index == 2
        assert load_config(path).device.ldplayer_index == 2
        apply_form(window.config, window.collect())
        assert window.config.device.ldplayer_index == 2
    finally:
        window.close()


def test_an_old_record_raids_setting_still_loads(tmp_path):
    """Record raids is gone: a settings file that still has it loads fine."""
    from farmbot.config import load_config as load

    (tmp_path / "farmbot.toml").write_text("[capital]\nraid = true\nrecord = true\n", encoding="utf-8")
    config = load(tmp_path / "farmbot.toml")
    assert config.capital.raid and not hasattr(config.capital, "record")


def test_an_instance_on_a_farms_port_cant_be_switched_on(app, tmp_path, monkeypatch):
    """MuMu's first instance holds 5555, LDPlayer's first instance's port: that
    one isn't offered as a farm; BlueStacks on 5555 is (it's moved when it
    starts), and so is an LDPlayer instance with a port of its own."""
    from farmbot import gui, instances
    from farmbot.config import Config, save_config

    main = Config()
    main.device.mode, main.device.mumu_index = "mumu", 0
    save_config(main, tmp_path / "farmbot.toml")
    monkeypatch.setattr(instances, "ROOT", tmp_path)
    monkeypatch.setattr(instances, "choices", lambda cfg=None: [
        instances.Choice("0", "0: MuMu", "mumu", port=16384),
        instances.Choice("0", "0: LDPlayer", "ldplayer", install="LDPlayer 9", port=5555),
        instances.Choice("1", "1: LDPlayer-1", "ldplayer", install="LDPlayer 9", port=5557),
        instances.Choice("Pie64", "Pie64", "bluestacks", port=5555)])
    monkeypatch.setattr(instances, "emulators", lambda: [instances.Emulator("mumu", "MuMu Player", ""),
                                                         instances.Emulator("ldplayer", "LDPlayer 9", ""),
                                                         instances.Emulator("bluestacks", "BlueStacks", "")])
    monkeypatch.setattr(instances, "emulator_badge", lambda mode, install="": (None, ""))
    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    window.scan_emulators(background=False)
    offered = {(s.choice.mode, s.choice.key): s.switch.isEnabled() for s in window.farms_page.spares}
    assert offered == {("ldplayer", "0"): False, ("ldplayer", "1"): True, ("bluestacks", "Pie64"): True}


def test_an_empty_ldplayer_placeholder_isnt_listed(app, tmp_path, monkeypatch):
    """LDPlayer remakes its deleted first instance with no disks: not shown."""
    from farmbot import gui, instances
    from farmbot.config import Config, save_config

    main = Config()
    main.device.mode, main.device.ldplayer, main.device.ldplayer_index = "ldplayer", "LDPlayer 9", 1
    save_config(main, tmp_path / "farmbot.toml")
    monkeypatch.setattr(instances, "ROOT", tmp_path)
    monkeypatch.setattr(instances, "choices", lambda cfg=None: [
        instances.Choice("0", "0: LDPlayer", "ldplayer", install="LDPlayer 9", port=5555, empty=True),
        instances.Choice("1", "1: LDPlayer-1", "ldplayer", install="LDPlayer 9", port=5557),
        instances.Choice("2", "2: LDPlayer-2", "ldplayer", install="LDPlayer 9", port=5559)])
    monkeypatch.setattr(instances, "emulators", lambda: [instances.Emulator("ldplayer", "LDPlayer 9", "")])
    monkeypatch.setattr(instances, "emulator_badge", lambda mode, install="": (None, ""))
    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    window.scan_emulators(background=False)
    assert [s.choice.key for s in window.farms_page.spares] == ["2"]


def test_an_ldplayer_folder_without_disks_is_empty(tmp_path):
    from farmbot import instances

    (tmp_path / "leidian0").mkdir()
    (tmp_path / "leidian0" / "player_life").write_text("")
    (tmp_path / "leidian1").mkdir()
    (tmp_path / "leidian1" / "data.vmdk").write_text("")
    (tmp_path / "leidian2").mkdir()  # LDPlayer 14's
    (tmp_path / "leidian2" / "data.vdi").write_text("")
    assert instances._no_disks(tmp_path / "leidian0")
    assert not instances._no_disks(tmp_path / "leidian1")
    assert not instances._no_disks(tmp_path / "leidian2")
    assert not instances._no_disks(tmp_path / "missing")


def test_a_moved_farm_offers_to_delete_its_old_instance(app, tmp_path, monkeypatch):
    from farmbot import gui

    shown = []
    monkeypatch.setattr(gui, "notice", lambda *a, **k: shown.append(k.get("button")))
    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    monkeypatch.setattr(window, "scan_emulators", lambda *a, **k: None)
    window.config.device.mode = "ldplayer"
    window._moved_instance(2, 4)
    assert window.config.device.ldplayer_index == 4
    assert shown[-1] is not None and shown[-1].text() == "Delete instance 3"
    window._moved_instance(0, 4)  # LDPlayer's own first instance stays
    assert shown[-1] is None


def test_stop_cancels_the_restart_wait(app, tmp_path):
    import threading

    from farmbot import gui

    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    stop = threading.Event()
    stop.set()
    assert not window._wait_to_restart(stop, 600, RuntimeError("boom"))
    assert window._wait_to_restart(threading.Event(), 0, RuntimeError("boom"))
    window.pause_event.set()  # Pause's first press: no game to pause, so the farm ends
    assert not window._wait_to_restart(threading.Event(), 600, RuntimeError("boom"))


def test_waiting_after_a_problem_says_what_to_do_meanwhile(app, tmp_path):
    import threading

    from farmbot import gui
    from farmbot.config import save_config, Config

    save_config(Config(), tmp_path / "farmbot.toml")
    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        assert window._wait_to_restart(threading.Event(), 0.05, RuntimeError("no cards found in the troop bar"))
        window._poll()
        assert window.status_now.state == "waiting" and "No army to attack with" in window.big_detail.text()
        assert not window.big_trouble.isHidden() and "Train an army" in window.big_trouble.text()
        window.events.put(("status", "Searching"))
        window._poll()
        assert window.big_trouble.isHidden()
    finally:
        window.close()


def test_start_with_settings_that_cant_be_saved_doesnt_blame_a_mistake(app, tmp_path, monkeypatch):
    from farmbot import accounts, gui
    from farmbot.config import save_config, Config

    save_config(Config(), tmp_path / "farmbot.toml")
    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    said = []

    def refuse(*args):
        raise PermissionError(13, "Permission denied")

    try:
        with monkeypatch.context() as patch:
            patch.setattr(accounts, "save_active", refuse)
            patch.setattr(gui, "notice", lambda icon, title, text, **k: said.append(text))
            window.start()
            assert len(said) == 1 and "couldn't save your settings" in said[0]
            # One only the settings as a whole tell of (no red text): a mistake, not a file held open.
            window.config.device.package = "not a package"
            window.start()
            assert len(said) == 2 and "A setting has a mistake" in said[1]
    finally:
        window.close()


def test_the_war_star_slider_shows_while_clan_wars_is_on(app, tmp_path):
    from farmbot import gui
    from farmbot.config import Config, save_config

    save_config(Config(), tmp_path / "farmbot.toml")
    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    slider, label = window.bindings["war.max_stars"].widgets
    assert window.cards["war.max_stars"].isHidden()
    window.bindings["war.enabled"].set(True)
    app.processEvents()
    assert not window.cards["war.max_stars"].isHidden()
    assert slider.isEnabled() and slider.graphicsEffect() is None and label.graphicsEffect() is None


def test_war_ranked_and_raid_attacks_are_marked_beta(app, tmp_path):
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        for key, title in (("ranked.enabled", "Ranked battles"), ("war.enabled", "Clan wars"),
                           ("capital.raid", "Clan Capital raids")):
            group = window.cards[key].parent()
            assert group.titleLabel.text() == title and group.badge.text() == "Beta"
        assert not hasattr(window.cards["attack.speed_up"].parent(), "badge")
    finally:
        window.close()


def test_the_log_is_copied_for_github_without_personal_details(app, tmp_path, monkeypatch):
    import logging

    from farmbot import logshare
    from farmbot.gui import FarmbotWindow

    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "farmbot.log").write_text(
        "2026-11-12 10:00:00,000 INFO    farmbot.bot: Account: profile Ava\n"
        "2026-11-12 10:00:01,000 ERROR   farmbot.bot: Couldn't save C:\\Users\\jdoe\\cocfarm\\screens\\a.png\n",
        encoding="utf-8")
    monkeypatch.setattr(logshare, "log_file", lambda: logs / "farmbot.log")
    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        monkeypatch.setattr(window.profiles, "names", lambda: ["Ava"])
        assert window.error_ticker.text() == "No errors"
        window._append_log(logging.ERROR, "10:00:01  Couldn't save")
        window._append_log(logging.INFO, "10:00:02  Searching")
        assert window.error_ticker.text() == "1 error" and window.report_errors.text() == "1 error"
        assert window.copy_logs_button.window() is window  # (in Settings → Help)
        window.copy_logs_button.click()
        copied = app.clipboard().text()
        assert "profile <player>" in copied and "C:\\Users\\<user>\\cocfarm" in copied
        assert "Ava" not in copied and "jdoe" not in copied and "1 error" in copied
        window.clear_log_button.click()
        assert window.error_ticker.text() == "No errors"
    finally:
        window.close()


def _error_window(tmp_path, *shots):
    """A window whose farm has these error screenshots (from the fixtures, or
    plain grey), named as the bot names them, so many hours old."""
    import shutil
    from datetime import datetime, timedelta

    from farmbot import imagefile, instances
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    window.config.bot.templates = str(tmp_path / "pictures")
    window.config.bot.error_screens = str(tmp_path / "errors")  # (the farm's own folder)
    folder = instances.resolve(window.config, window.config.bot.error_screens)
    folder.mkdir(parents=True)
    for source, hours in shots:
        path = folder / f"{datetime.now() - timedelta(hours=hours):%Y%m%d-%H%M%S}.png"
        if source:
            if not (Path(__file__).parent / "fixtures" / source).is_file():  # (not published)
                pytest.skip(f"screenshot {source} not available")
            shutil.copy(Path(__file__).parent / "fixtures" / source, path)
        else:
            imagefile.write(str(path), np.full((920, 1177, 3), 200, np.uint8))
    window.show_page("Settings")
    window.pages["Settings"].show_tab("report")
    return window, folder


def test_error_screenshots_of_the_last_week_are_shown_with_names_blocked(app, tmp_path):
    from farmbot import imagefile
    from farmbot.geometry import Rect
    from farmbot.redact import FILL

    window, folder = _error_window(tmp_path, (None, 1), (None, 72), (None, 240))
    try:
        (folder / "mine.png").write_bytes(b"")  # (not one of the bot's)
        window._refresh_error_screens()
        assert window.error_screen_list.count() == 2  # (the 10-day-old one is kept on disk, not shown)
        assert len(list(folder.glob("*.png"))) == 4
        shown = window._error_view
        assert (shown[20, 20] == FILL).all() and (shown[500, 600] == 200).all()  # the name corner blocked
        assert [what for what, _ in window.error_canvas.areas] == ["name and clan"]
        assert "Clan Castle wasn't found" in window.error_screen_status.text()
        assert not window.undo_block_button.isEnabled()
        window._block_by_hand(Rect(500, 400, 100, 100))
        assert (window._error_view[450, 550] == FILL).all() and "1 area you added" in window.error_screen_status.text()
        assert window.remove_box_button.isEnabled()
        assert (imagefile.read(str(sorted(folder.glob("2*.png"))[-1]))[20, 20] == 200).all()  # the file isn't changed
        window.undo_block_button.click()
        assert (window._error_view[450, 550] == 200).all()
    finally:
        window.close()


def test_the_boxes_can_be_moved_resized_removed_and_added(app, tmp_path):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    from farmbot.geometry import Rect
    from farmbot.redact import FILL

    window, _ = _error_window(tmp_path, (None, 1))
    try:
        editor = window.error_canvas
        editor.setMinimumSize(1177, 920)
        editor.resize(1177, 920)  # (one widget pixel to an image pixel)
        corner = editor.areas[0][1]
        at = editor.shown(corner)
        end = at.bottomRight() + QPoint(60, 40)
        QTest.mousePress(editor, Qt.LeftButton, Qt.NoModifier, at.bottomRight())  # its corner, dragged out
        QTest.mouseMove(editor, end)
        QTest.mouseRelease(editor, Qt.LeftButton, Qt.NoModifier, end)
        grown = editor.areas[0][1]
        assert (grown.x, grown.y) == (0, 0) and grown.w > corner.w + 50 and grown.h > corner.h + 30
        assert (window._error_view[corner.h + 20, corner.w + 30] == FILL).all()
        middle = editor.shown(grown).center()
        QTest.mousePress(editor, Qt.LeftButton, Qt.NoModifier, middle)  # moved
        QTest.mouseMove(editor, middle + QPoint(300, 200))
        QTest.mouseRelease(editor, Qt.LeftButton, Qt.NoModifier, middle + QPoint(300, 200))
        assert editor.areas[0][1].x > 250 and editor.areas[0][1].w == grown.w
        QTest.mouseClick(editor, Qt.RightButton, Qt.NoModifier, editor.shown(editor.areas[0][1]).center())  # off
        assert editor.areas == [] and (window._error_view[20, 20] == 200).all()
        assert "took the box off the name and clan" in window.error_screen_status.text()
        QTest.mousePress(editor, Qt.LeftButton, Qt.NoModifier, QPoint(700, 600))  # a new one
        QTest.mouseMove(editor, QPoint(800, 650))
        QTest.mouseRelease(editor, Qt.LeftButton, Qt.NoModifier, QPoint(800, 650))
        assert [what for what, _ in editor.areas] == ["by hand"]
        added = editor.areas[0][1]
        assert abs(added.w - 100) <= 2 and abs(added.h - 50) <= 2
        QTest.mouseClick(editor, Qt.LeftButton, Qt.NoModifier, QPoint(300, 300))  # a click: no box
        assert len(editor.areas) == 1 and editor.selected is None
        window.reset_boxes_button.click()
        assert [what for what, _ in editor.areas] == ["name and clan"]
    finally:
        window.close()


def test_a_picture_is_shown_to_check_before_it_is_copied(app, tmp_path, monkeypatch):
    from farmbot import gui
    from farmbot.geometry import Rect
    from farmbot.redact import FILL

    window, _ = _error_window(tmp_path, (None, 1))
    try:
        shown = []

        def answer(yes):
            def exec_(box):
                shown.append(box)
                box.editor.add("by hand", Rect(100, 600, 50, 50))  # one more, there
                return yes
            return exec_

        monkeypatch.setattr(gui.ShareDialog, "exec", answer(False))  # "Back"
        app.clipboard().clear()
        window.copy_screen_button.click()
        assert shown and app.clipboard().image().isNull()
        assert "1 area you added" in shown[0].status.text() and shown[0].yesButton.text() == "Copy"
        assert len(window.error_canvas.areas) == 2  # going back keeps what was changed there
        monkeypatch.setattr(gui.ShareDialog, "exec", answer(True))
        window.copy_screen_button.click()
        copied = app.clipboard().image()
        assert not copied.isNull() and copied.pixelColor(120, 620).getRgb()[:3] == FILL
        assert len(window.error_canvas.areas) == 3  # and so does what was added when copying
    finally:
        window.close()


def test_the_bug_report_tab_and_its_check_fit_the_smallest_window(app, tmp_path):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    from farmbot import gui

    window, _ = _error_window(tmp_path, ("war_enemy_map.png", 1))
    try:
        window.resize(window.minimumSize())
        window.show()
        _pump(app, 0.2)
        for gone in ("save_screen_button", "mark_castle_button"):
            assert not hasattr(window, gone)
        row = [window.copy_screen_button, window.remove_box_button, window.undo_block_button,
               window.reset_boxes_button]
        page = window.pages["Settings"].tab_pages["report"]
        right = page.mapTo(window, QPoint(page.viewport().width(), 0)).x()
        assert all(b.mapTo(window, QPoint(b.width(), 0)).x() <= right for b in row)  # none cut off at the side
        _, screen, found = window._error_shot
        box = gui.ShareDialog(screen, window.error_canvas.areas, found, "Copy", window)
        box.show()
        _pump(app, 0.4)
        editor_bottom = box.editor.mapTo(window, QPoint(0, box.editor.height())).y()
        assert editor_bottom <= box.remove_button.mapTo(window, QPoint(0, 0)).y()  # the buttons aren't covered
        assert box.yesButton.mapTo(window, QPoint(0, box.yesButton.height())).y() <= window.height()
        closed = []
        box.rejected.connect(lambda: closed.append(True))
        QTest.mouseClick(box.windowMask, Qt.LeftButton, pos=QPoint(5, box.windowMask.height() - 5))
        for _ in range(20):  # it fades out first (slower on a busy machine)
            if closed:
                break
            _pump(app, 0.1)
        assert closed  # a click beside it goes back
    finally:
        window.hide()


@pytest.mark.parametrize("why, shown", [("", "the next upgrade"), ("battle day", "the clan war")])
def test_closed_between_upgrades_it_says_until_when_and_for_what(app, tmp_path, monkeypatch, why, shown):
    from datetime import datetime

    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    closed = []
    monkeypatch.setattr(window, "_close_for_wake", lambda: closed.append(1))
    try:
        window.events.put(("left", (datetime(2026, 12, 25, 18, 2), why)))
        window.events.put(("finished", None))
        window._poll()
        assert "18:02" in window.big_headline.text() and window.big_headline.text().endswith(shown)
        assert window._left_until is None
    finally:
        window.close()


def test_closing_between_upgrades_opens_the_emulator_itself_too(app, tmp_path, monkeypatch):
    """Turned on with Settings not built yet: Open the emulator automatically goes on (kept for its page)."""
    from farmbot import wakeup
    from farmbot.config import load_config

    monkeypatch.setattr(wakeup, "cancel", lambda *a, **k: False)

    def off(config):
        config.device.launch_emulator = False

    window, path = _lazy_window(tmp_path, monkeypatch, off)
    try:
        window.show_page("Home village", "upgrades")
        window.bindings["upgrade.wake_up"].set(True)
        app.processEvents()
        assert window._autosave()
        saved = load_config(path)
        assert saved.upgrade.wake_up and saved.device.launch_emulator
    finally:
        window.close()


def test_the_farms_page_marks_the_open_farm_and_its_account(app, tmp_path, monkeypatch):
    from farmbot import accounts, gui, instances
    from farmbot.instances import Choice
    from farmbot.config import Config, save_config

    main = Config()
    main.device.mode, main.device.ldplayer_index = "ldplayer", 0
    main.profiles.active = "Bob"
    save_config(main, tmp_path / "farmbot.toml")
    profiles = accounts.Profiles.beside(tmp_path / "farmbot.toml")
    profiles.create("Bob", Config())
    profiles.create("Alt", Config())
    monkeypatch.setattr(instances, "ROOT", tmp_path)
    monkeypatch.setattr(instances, "choices", lambda cfg=None: [Choice("0", "0: LDPlayer", "ldplayer")])
    monkeypatch.setattr(instances, "emulators", lambda: [instances.Emulator("ldplayer", "LDPlayer 9", "")])
    monkeypatch.setattr(instances, "emulator_badge", lambda mode, install="": (None, "9"))
    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    window.scan_emulators(background=False)
    page, panel = window.farms_page, window.farms_page.accounts

    def marks(group):
        return [w for w in panel.groups[group].findChildren(gui.QLabel, "emulator_open") if not w.isHidden()]

    assert panel.groups[1].accounts == ["Bob"]
    assert marks(1) == [] and page.rows[1].open_label.isHidden()
    window._looked_for_open([Choice("0", "LDPlayer", "ldplayer", "LDPlayer 9", 5555)])  # its window opened
    assert window.open_farms == {1}
    assert not page.rows[1].open_label.isHidden()
    assert len(marks(1)) == 1 and marks(panel.OTHER) == []  # the farm's row (its accounts are under it)
    window._looked_for_open([])  # closed again
    assert window.open_farms == set() and marks(1) == []
    window._looked_for_open(None)  # a look that failed: what was known stays
    assert window.open_farms == set()


def test_looks_for_open_instances_are_spaced_out(app, tmp_path, monkeypatch):
    from farmbot import gui, open_now

    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    spawned = []
    monkeypatch.setattr(window, "_spawn", lambda target, *a: spawned.append(target))
    window.look_for_open()
    window.look_for_open()  # one under way
    assert len(spawned) == 1
    spawned[0]()  # the worker: its answer goes to the window's queue
    window._looked_for_open([])
    window.look_for_open()  # just looked
    assert len(spawned) == 1
    window._open_at -= open_now.EVERY + 1
    window.look_for_open()
    assert len(spawned) == 2


def test_a_new_folder_brings_the_farms_over_from_the_last_one(app, tmp_path, monkeypatch):
    # A new release unzipped into its own folder, while Installed apps still
    # points to the old one with the accounts: asked, they're copied here.
    from PySide6.QtWidgets import QMessageBox

    from farmbot import carry
    from farmbot.gui import FarmbotWindow

    old = tmp_path / "old"
    (old / "profiles").mkdir(parents=True)
    (old / "profiles" / "Main.toml").write_text("", encoding="utf-8")
    (old / "farmbot.toml").write_text('[profiles]\nactive = "Main"\n', encoding="utf-8")
    (old / "onboarding.json").write_text("{}", encoding="utf-8")
    here = tmp_path / "new"
    here.mkdir()
    monkeypatch.setattr(carry, "FOUND", old)
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or QMessageBox.Yes)
    window = FarmbotWindow(str(here / "farmbot.toml"))
    assert asked and str(old) in asked[0]
    assert window.profiles.names() == ["Main"] and window.config.profiles.active == "Main"
    assert not window.first_run and not window.onboarding_due  # its settings came over: no first-run tour
    assert (old / "profiles" / "Main.toml").is_file()



def test_walls_take_a_place_in_what_to_upgrade_first_and_one_switch(app, tmp_path):
    # Walls take a place in "What to upgrade first" (both villages); they're
    # switched on by the Walls card alone, so their row has no switch.
    from farmbot.config import load_config
    from farmbot.gui import FarmbotWindow

    path = tmp_path / "farmbot.toml"
    window = FarmbotWindow(str(path))
    try:
        for page, setting in (("Home village", "walls.enabled"), ("Builder base", "builder.walls")):
            window.show_page(page, "upgrades")
            app.processEvents()
            listing = window.bindings["upgrade.order" if page == "Home village" else "builder.upgrade_order"]
            rows = listing.widgets[0].parent()
            while not hasattr(rows, "switches"):
                rows = rows.parent()
            assert rows.order[-1] == "walls"  # last, as by default
            row = rows.switches["walls"]
            assert row.isHidden() and window.bindings[setting].get() is False
            rows.move("walls", -1)
            app.processEvents()
        assert window._autosave()
        saved = load_config(path)
        assert saved.upgrade.order[-2:] == ["walls", "building"]
        assert saved.builder.upgrade_order[-2:] == ["walls", "building"]
    finally:
        window.close()


def test_equipment_and_research_tiles_show_levels_and_maxed(app, tmp_path):
    import json

    from farmbot import townhall, upgradable
    from farmbot.gui import FarmbotWindow, LevelTile
    from farmbot.tasks.row_names import RESEARCHABLE

    export = {"buildings": [{"data": 1000001, "lvl": 16}, {"data": 1000007, "lvl": 14}],
              "heroes": [{"data": 28000000, "lvl": 90}],  # (the King only)
              "equipment": [{"data": 90000001, "lvl": 18}, {"data": 90000010, "lvl": 20},
                            {"data": 90000032, "lvl": 1}, {"data": 90000052, "lvl": 1}],
              "units": [{"data": 4000000, "lvl": 12}, {"data": 4000001, "lvl": 13}]}
    village_file = tmp_path / townhall.VILLAGE_FILE
    village_file.write_text(json.dumps({"export": export, "read_on": "2026-11-18"}), encoding="utf-8")
    village = townhall.load(village_file)
    # The laboratory's list, read at these levels: the Barbarian isn't in it (nothing left), the Archer is.
    upgradable.save(upgradable.path_for(village_file), "research", village, set(RESEARCHABLE) - {"Barbarian"},
                    "2026-11-18")
    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show_page("Home village", "upgrades")
        window._village_for = None
        window._grey_done(window.current_village())
        for path in ("upgrade.equipment_only", "upgrade.research_only"):
            card = window.pickers[path].order
            while not hasattr(card, "setExpand"):
                card = card.parent()
            card.fill_now()
        tiles = {b.name: b for p in ("upgrade.equipment_only", "upgrade.research_only")
                 for b in window.pickers[p].buttons.values() if isinstance(b, LevelTile)}
        assert tiles["Rage Vial"].level_text() == "Lv 18" and tiles["Rage Vial"].maxed
        assert tiles["Giant Gauntlet"].level_text() == "Lv 20" and not tiles["Giant Gauntlet"].maxed
        # Not had: the Dragon Duke's Fire Heart (no Duke), an Epic at level 1 (listed for everyone), the
        # Queen's (no Queen), a troop not unlocked. Hidden, and so are the groups left empty.
        equipment = window.pickers["upgrade.equipment_only"]
        assert {"Fire Heart", "Snake Bracelet", "Archer Puppet"} <= equipment.hidden
        assert "Rage Vial" not in equipment.hidden and not tiles["Fire Heart"].isVisibleTo(tiles["Fire Heart"].parent())
        tabs = next(w for w in equipment.binding.widgets if type(w).__name__ == "SegmentedWidget")
        assert [h for h, item in tabs.items.items() if not item.isHidden()] == ["Barbarian King"]
        equipment.pick(["Rage Vial", "Fire Heart", "Giant Gauntlet"], True)  # (All: only what's shown and not maxed)
        assert equipment.names() == ["Giant Gauntlet"]
        assert tiles["Barbarian"].level_text() == "Lv 12" and tiles["Barbarian"].maxed
        assert tiles["Archer"].level_text() == "Lv 13" and not tiles["Archer"].maxed
        assert "Wizard" in window.pickers["upgrade.research_only"].hidden  # (not unlocked)
        for tile in tiles.values():
            tile.grab()  # (paints without trouble)
    finally:
        window.close()


def test_a_switched_off_kind_greys_out_its_picks_card(app, tmp_path):
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show_page("Home village", "upgrades")
        window.bindings["upgrade.enabled"].set(True)
        for switch, path in (("upgrade.equipment", "upgrade.equipment_only"), ("upgrade.lab", "upgrade.research_only"),
                             ("upgrade.buildings", "upgrade.only")):
            card = window.pickers[path].order
            while not hasattr(card, "setExpand"):
                card = card.parent()
            window.bindings[switch].set(True)
            window._changed()
            card.setExpand(True)
            assert card.isEnabled() and card.isExpand
            window.bindings[switch].set(False)
            window._changed()
            assert not card.isEnabled() and not card.isExpand, path  # greyed out and folded away
            window.bindings[switch].set(True)
            window._changed()
            assert card.isEnabled(), path
            window.bindings["upgrade.enabled"].set(False)  # (upgrades as a whole off: the same)
            window._changed()
            assert not card.isVisibleTo(window), path  # (hidden, with the fold it's in)
            window.bindings["upgrade.enabled"].set(True)
            window._changed()
            assert card.isEnabled(), path
    finally:
        window.close()


def test_upgrade_plans_by_town_hall_level(app, tmp_path):
    from farmbot.config import ensure_config, load_config, save_config
    from farmbot.form import validate
    from farmbot.gui import FarmbotWindow

    path = tmp_path / "farmbot.toml"
    ensure_config(path)
    config = load_config(path)
    config.upgrade.enabled = True
    config.upgrade.plans = {"12": {"only": ["Cannon"], "research_only": []}}
    save_config(config, path)
    window = FarmbotWindow(str(path))
    try:
        window.show()
        window.show_page("Home village", "upgrades")
        _pump(app)
        card = window.cards["upgrade.plans"]
        assert "TH 12: Cannon" in card.help_text
        level, keep, remove = card.controls
        level.setCurrentIndex(13 - 1)
        window.bindings["upgrade.only"].set(["Eagle Artillery", "Scattershot"])
        window.bindings["upgrade.research_only"].set(["Electro Dragon"])
        keep.click()
        assert "TH 13: Eagle Artillery, Scattershot; research: Electro Dragon" in card.help_text
        level.setCurrentIndex(12 - 1)
        assert remove.isEnabled()
        remove.click()
        values, errors = validate(window.collect())
        assert not errors and values["upgrade.plans"] == {
            "13": {"only": ["Eagle Artillery", "Scattershot"], "research_only": ["Electro Dragon"]}}
        config.upgrade.plans = values["upgrade.plans"]
        save_config(config, path)
        assert load_config(path).upgrade.plans["13"]["only"] == ["Eagle Artillery", "Scattershot"]
    finally:
        window.close()


def test_settings_changed_in_words_are_previewed_then_applied(app, tmp_path):
    from farmbot.aicommand import Proposal
    from farmbot.config import ensure_config
    from farmbot.gui import FarmbotWindow

    path = tmp_path / "farmbot.toml"
    ensure_config(path)
    window = FarmbotWindow(str(path))
    try:
        window.show()
        window.build_all_pages()
        window.show_page("Settings", "report")
        _pump(app)
        offered = {s.path: s for s in window.ai_settings()}
        assert "search.min_gold" in offered and "attack.placement" in offered
        assert offered["attack.placement"].choices["layout"] == "By the base"
        assert not any(p.startswith(("notify.", "device.", "ai.")) for p in offered)
        assert offered["schedule.active_hours"].needs == "schedule.enabled"
        window._show_ai_proposal(Proposal({"search.min_gold": "600,000", "schedule.active_hours": [18, 19]},
                                          "Raised the gold"), "")
        shown = window.ai_proposal.text()
        assert "At least this much gold: 300,000 → 600,000" in shown and "Raised the gold" in shown
        assert "no effect while" in shown  # (the schedule is off)
        assert window.ai_proposal_row.isVisibleTo(window)
        window.ai_apply.click()
        assert window.bindings["search.min_gold"].get() == "600,000"
        assert window.bindings["schedule.active_hours"].get() == [18, 19]
        assert "Applied 2 changes" in window.ai_proposal.text()
        window._show_ai_proposal(Proposal({"schedule.break_every_min": "400"}), "")  # (above its "to" number)
        window.ai_apply.click()
        assert window.ai_proposal.text().startswith("✗ Not applied")
        assert window.bindings["schedule.break_every_min"].get() != "400"
        window._show_ai_proposal(Proposal({"schedule.enabled": True, "schedule.active_hours": [20]}), "")
        assert "no effect" not in window.ai_proposal.text() and "Off → On" in window.ai_proposal.text()
        window._show_ai_proposal(None, "Ollama isn't answering")
        assert "Ollama isn't answering" in window.ai_proposal.text()
    finally:
        window.close()


def test_a_share_code_copied_from_the_window_loads_back_into_it(app, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication

    from farmbot import gui
    from farmbot.config import Config, load_config, save_config

    mine = Config()
    mine.attack.waves, mine.search.min_gold = 3, 444_000
    lines = dict(mine.attack.deploy_lines, nw=[1, 2, 3, 4])
    mine.attack.deploy_lines = lines  # (not on the window: kept in the file)
    mine.device.serial = "127.0.0.1:5555"
    save_config(mine, tmp_path / "farmbot.toml")
    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    window.share_part.setCurrentIndex(1)  # all settings
    window._copy_share_code()
    code = QApplication.clipboard().text()
    assert code.startswith("COCFARM1:") and "5555" not in code

    window._set_value("attack.waves", 1)
    window._set_value("search.min_gold", 9)
    window.config.attack.deploy_lines = Config().attack.deploy_lines
    window._set_value("device.serial", "127.0.0.1:16384")
    window._autosave()
    _review(monkeypatch)  # "load it?" yes
    window._paste_share_code()
    window._autosave()
    saved = load_config(tmp_path / "farmbot.toml")
    for cfg in (window.config, saved):
        assert (cfg.attack.waves, cfg.search.min_gold) == (3, 444_000)
        assert cfg.attack.deploy_lines == lines
        assert cfg.device.serial == "127.0.0.1:16384"  # this PC's own stays

    QApplication.clipboard().setText("COCFARM1:not a code")
    window._paste_share_code()  # (said it can't: nothing changes)
    window._autosave()
    assert (window.config.attack.waves, window.config.search.min_gold) == (3, 444_000)



def test_settings_that_mean_nothing_now_are_hidden_not_greyed(app, tmp_path):
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show_page("Home village", "attacking")
        cards = window.cards
        window.bindings["attack.league_bonus"].set(True)
        window._changed(save=False)
        assert cards["attack.end_at_damage"].isHidden() and cards["attack.end_at_stars"].isHidden()
        assert not cards["attack.league_bonus_damage"].isHidden()  # (its own damage instead)
        window.bindings["attack.league_bonus"].set(False)
        window._changed(save=False)
        assert not cards["attack.end_at_damage"].isHidden() and cards["attack.league_bonus_damage"].isHidden()
        window.show_page("Home village", "army")
        window.bindings["attack.spells"].set("bat")
        window._changed(save=False)
        assert cards["attack.quakes_per_spot"].isHidden() and cards["attack.push_lead"].isHidden()
        window.bindings["attack.spells"].set("auto")
        window._changed(save=False)
        assert not cards["attack.quakes_per_spot"].isHidden()
        window.bindings["schedule.breaks"].set(True)
        window.bindings["schedule.break_by"].set("minutes")
        window._changed(save=False)
        assert cards["schedule.break_every_min"].isHidden() and not cards["schedule.break_play_min"].isHidden()
    finally:
        window.close()


def test_resting_between_upgrades_is_one_choice(app, tmp_path, monkeypatch):
    from farmbot import wakeup
    from farmbot.gui import FarmbotWindow

    monkeypatch.setattr(wakeup, "cancel", lambda *a, **k: False)
    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show_page("Home village", "upgrades")
        pause, wake = window.bindings["upgrade.pause_when_idle"], window.bindings["upgrade.wake_up"]
        assert not pause.get() and not wake.get()  # Keep farming
        pause.set(True)
        assert pause.get() and not wake.get()
        wake.set(True)  # one or the other, never both
        assert wake.get() and not pause.get()
        pause.set(False)  # (not the one picked: nothing changes)
        assert wake.get()
        wake.set(False)
        assert not pause.get() and not wake.get()
        assert window.cards["upgrade.wake_up"] is window.cards["upgrade.pause_when_idle"]
    finally:
        window.close()


def test_discord_is_under_help_not_in_the_side_bar(app, tmp_path):
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        assert "discord" not in window.navigationInterface.panel.items
        window.show_page("Settings", "report")
        help_tab = window.pages["Settings"].tab_pages["report"]
        assert any(c.titleLabel.text() == "COCFARM on Discord" for c in help_tab.findChildren(type(window.cards["bot.theme"])))
        assert help_tab.isAncestorOf(window.see_button)  # the vision check, with the other troubleshooting
    finally:
        window.close()


def test_discord_sits_beside_the_title(app, tmp_path, monkeypatch):
    import webbrowser

    from farmbot.gui import DISCORD_URL, FarmbotWindow

    opened = []
    monkeypatch.setattr(webbrowser, "open", opened.append)
    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        layout = window.titleBar.hBoxLayout
        assert layout.indexOf(window.discord_button) == layout.indexOf(window.titleBar.titleLabel) + 1
        window.discord_button.click()
        assert opened == [DISCORD_URL]
    finally:
        window.close()


def _log_links() -> list[tuple[str, str]]:
    """Every (title, target) given to diag.links in the bot's code, and the
    end-of-battle reasons' (built when the battle ends)."""
    import ast
    from pathlib import Path

    from farmbot.config import Config
    from farmbot.tasks.attack import end_reason

    found = []
    for path in Path(__file__).parent.parent.joinpath("farmbot").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "links":
                for pair in node.args:
                    if isinstance(pair, ast.Tuple) and isinstance(pair.elts[0], ast.Constant):
                        target = pair.elts[1]
                        if isinstance(target, ast.Call):  # diag.page("Settings", "pictures")
                            target = ast.Constant("page:" + "/".join(a.value for a in target.args))
                        found.append((pair.elts[0].value, target.value))
    acfg = Config().attack
    for kw in ({"bonus": True, "damage": 70}, {"at_end_damage": True, "damage": 50}, {"at_stars": True, "stars": 2},
               {"full": True}, {"enough": True}, {"stalled": True}):
        found += end_reason(acfg, **kw)[1]
    assert len(found) > 15
    return found


def test_a_setting_named_in_the_log_is_a_link_that_opens_it(app, tmp_path):
    """slaying_beyond, 5 Dec: battles ended a few seconds in, and the log
    didn't say which setting did it. Now its title is a link to it."""
    import logging

    from farmbot.config import Config
    from farmbot.gui import FarmbotWindow, _folded_in, linked_log_line
    from farmbot.tasks.attack import end_reason

    why, links = end_reason(Config().attack, stalled=True, no_loot=15)
    html = linked_log_line("10:00:00  Ending battle: " + why, links)
    assert html.count('href="setting:') == 2 and 'href="setting:attack.no_loot_seconds">' not in html
    assert '<a href="setting:attack.no_loot_seconds" style=' in html and ">Leave after no loot for</a>" in html
    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window._append_log(logging.INFO, "10:00:00  Ending battle: " + why, links)
        doc = window.log_view.document().toHtml()
        assert "setting:attack.end_when_no_loot" in doc and "setting:attack.no_loot_seconds" in doc
        window.go_to_setting("attack.no_loot_seconds")
        card = window.cards["attack.no_loot_seconds"]
        page, tab = window._place_of(card)
        assert window.current_page() == page and not _folded_in(card)
        window.build_all_pages()
        for title, target in _log_links():  # each link opens what the window has, under the title it's linked by
            if target.startswith("page:"):
                name, _, tab = target[len("page:"):].partition("/")
                assert name in window.pages and (not tab or tab in window.pages[name].tab_pages), target
                window.go_to_setting(target)
                assert window.current_page() == name, target
                continue
            assert target in window.cards, target
            assert title in window.cards[target].titleLabel.text(), (title, target)
    finally:
        window.close()


def test_any_account_can_be_picked_to_change_its_settings(app, tmp_path, monkeypatch):
    from farmbot import accounts, gui
    from farmbot.config import Config, load_config

    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        for name, attacks in (("Ava", 5), ("Max", 9)):
            cfg = Config()
            cfg.bot.max_attacks = attacks
            window.profiles.create(name, cfg)
        shown = {}
        monkeypatch.setattr(gui.RoundMenu, "exec", lambda menu, *a, **k: shown.update(
            {a.text(): a.isEnabled() for a in menu.menuActions()}))
        window._profile_menu()
        assert shown == {"Ava": True, "Max": True, "Farms and accounts": True}
        window._pick_profile("Max")
        assert window.config.profiles.active == "Max" and window.config.bot.max_attacks == 9
        assert load_config(tmp_path / "farmbot.toml").profiles.active == "Max"  # (kept)
        assert accounts.load_active(tmp_path / "farmbot.toml").bot.max_attacks == 9
        window._profile_menu()
        assert shown["Max"] is False and shown["Ava"] is True  # (the one shown now)
        monkeypatch.setattr(window, "_running", lambda: True)  # a farm playing: the game's account rules
        window._profile_menu()
        assert shown["Ava"] is False and "Stop the farm to change another account's settings" in shown
        window._pick_profile("Ava")
        assert window.config.profiles.active == "Max"
    finally:
        window._closing = True
        window.close()


def _export(path, ids):
    import json

    path.write_text(json.dumps({"read_on": "2026-12-07", "export": {
        "units": [{"data": i, "lvl": 1} for i in ids], "spells": [], "siege_machines": [], "heroes": []}}),
        encoding="utf-8")


def test_loading_a_code_lists_what_the_account_lacks(app, tmp_path, monkeypatch):
    from datetime import date

    from PySide6.QtWidgets import QApplication

    from farmbot import armydata, gui, sharing
    from farmbot.config import Config

    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    _export(window.village_file(None), [4000000, 4000001])
    armydata.save(window.army_file(None), space={"troop": 300, "spell": 11, "siege": 3}, today=date(2026, 12, 7))
    asked = _review(monkeypatch, answer=False)  # Cancel
    theirs = Config()
    theirs.attack.army = [{"id": 4000059, "count": 2}, {"id": 4000000, "count": 10}]
    QApplication.clipboard().setText(sharing.make_code(theirs, "attack"))
    window._paste_share_code()
    assert asked[0]["problems"] == ["No Electro Dragon (troop)"]
    assert asked[0]["army"] == theirs.attack.army and asked[0]["short"] == {4000059}  # (View army: in red)
    assert window.config.attack.army == []  # cancelled: nothing loaded

    theirs.attack.army = [{"id": 4000000, "count": 10}]  # one it can take: nothing said
    QApplication.clipboard().setText(sharing.make_code(theirs, "attack"))
    window._paste_share_code()
    assert asked[1]["problems"] == [] and asked[1]["short"] == set()
    _review(monkeypatch)
    window._paste_share_code()
    assert window.config.attack.army == [{"id": 4000000, "count": 10}]
    assert "10 Barbarian" in window.army_card.contentLabel.text()


def test_the_read_army_fills_the_setting(app, tmp_path):
    import os
    from datetime import date

    from farmbot import armydata, gui
    from farmbot.army import describe
    from farmbot.config import load_config

    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    assert window.army_card.contentLabel.text().startswith("The army is left as it is")
    path = window.army_file(None)
    read = [{"id": 4000000, "count": 20}, {"id": 4000001, "count": 5}]
    armydata.save(path, army=read, space={"troop": 300}, today=date(2026, 12, 7))
    window._tick()
    assert window.config.attack.army == read
    assert describe(read) in window.army_card.contentLabel.text()

    window._clear_army()
    window._tick()
    assert window.config.attack.army == []  # Clear holds: the file's army is old news
    armydata.save(path, space={"troop": 310}, today=date(2026, 12, 7))  # (a build kept the space)
    later = path.stat().st_mtime_ns + 10_000_000
    os.utime(path, ns=(later, later))
    window._tick()
    assert window.config.attack.army == []
    window._autosave()
    assert load_config(tmp_path / "farmbot.toml").attack.army == []


def test_read_my_army_never_starts_anything(app, tmp_path, monkeypatch):
    from farmbot import gui, screens
    from farmbot.tasks import army as army_read, clan

    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    said = []
    monkeypatch.setattr(gui, "notice", lambda icon, title, text, **k: said.append(text))
    monkeypatch.setattr(window, "_spawn", lambda target, *a: target(*a))
    monkeypatch.setattr(window, "_army_device", lambda: None)  # not open, or not answering
    window._read_my_army()
    window._poll()
    assert said[-1] == "Start the game on this account first"

    game, done = object(), []
    monkeypatch.setattr(window, "_army_game", lambda: game)
    monkeypatch.setattr(screens, "identify", lambda g, refresh=True: screens.Screen.UNKNOWN)
    monkeypatch.setattr(clan, "_open_army", lambda g: pytest.fail("tapped off the village"))
    window._read_my_army()
    window._poll()
    assert said[-1] == "Start the game on this account first"

    read = [{"id": 4000001, "count": 7}]
    monkeypatch.setattr(screens, "identify", lambda g, refresh=True: screens.Screen.HOME)
    monkeypatch.setattr(clan, "_open_army", lambda g: done.append("open") or object())
    monkeypatch.setattr(clan, "_close_army", lambda g: done.append("close"))
    monkeypatch.setattr(army_read, "read_army", lambda g: (read, {"troop": 300}))
    window._read_my_army()
    window._poll()
    assert done == ["open", "close"] and window.config.attack.army == read
    assert said[-1] == "Read: it's in the list and picked now" and window.read_army_button.isEnabled()

    monkeypatch.setattr(window, "_running", lambda: True)  # a farm playing: its bot reads it
    window._read_my_army()
    assert window.read_army == {""} and said[-1] == "The bot reads it on its next visit home"


def test_read_my_army_only_connects_to_an_emulator_already_open(app, tmp_path, monkeypatch):
    from farmbot import bluestacks, device, gui, ldplayer, mumu, open_now, platform
    from farmbot.bot import _army_file
    from farmbot.device import DeviceError
    from farmbot.instances import Choice

    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    for profile in (None, "Ava"):
        assert window.army_file(profile) == _army_file(window.village_file(profile))
    window.config.device.mode, window.config.device.bluestacks_instance = "bluestacks", ""
    window.config.device.launch_emulator = True
    for module, name in ((platform, "open_device"), (bluestacks, "open_device"), (bluestacks, "open_device_retrying"),
                         (bluestacks, "launch"), (bluestacks, "stop_player"), (bluestacks, "apply_settings"),
                         (bluestacks, "turn_on_adb"), (ldplayer, "open_device"), (mumu, "open_device")):
        monkeypatch.setattr(module, name, lambda *a, n=name, **k: pytest.fail(f"{n}: the setup or start path"))
    monkeypatch.setattr(bluestacks, "find_install", lambda: None)
    monkeypatch.setattr(open_now, "open_choices", lambda: [])
    assert window._army_game() is None  # not open: nothing else is done

    made, answers = [], [True]

    class Adb:
        def __init__(self, serial, adb_path="adb", **k):
            made.append((serial, adb_path))

        def connect(self, afresh=False):
            if not answers[-1]:
                raise DeviceError("no answer")

        def shell(self, *args):
            return "ok"

        def screenshot(self):
            return np.zeros((672, 860, 3), np.uint8)

    monkeypatch.setattr(device, "AdbDevice", Adb)
    monkeypatch.setattr(open_now, "open_choices", lambda: [Choice("Nougat64", "BlueStacks", "bluestacks", "", 5555)])
    game = window._army_game()
    assert game is not None and [serial for serial, _ in made] == ["127.0.0.1:5555"]
    assert game.package == window.config.device.package
    answers.append(False)  # open, but its ADB doesn't answer
    assert window._army_game() is None


def test_read_my_army_checks_the_account_by_its_name_picture(app, tmp_path, monkeypatch):
    from farmbot import accounts, gui, screens
    from farmbot.tasks import army as army_read, clan

    monkeypatch.setattr(screens, "identify", lambda g, refresh=True: screens.Screen.HOME)
    done = []
    monkeypatch.setattr(clan, "_open_army", lambda g: done.append("open") or object())
    monkeypatch.setattr(clan, "_close_army", lambda g: done.append("close"))
    monkeypatch.setattr(army_read, "read_army", lambda g: ([{"id": 4000001, "count": 7}], {"troop": 300}))
    game = type("Game", (), {"screen": np.zeros((672, 860, 3), np.uint8)})()
    ava, kit = np.full((10, 40), 255, np.uint8), np.zeros((10, 40), np.uint8)
    monkeypatch.setattr(accounts, "name_mask", lambda screen: kit)  # the game is on Kit's account
    monkeypatch.setattr(accounts, "likeness", lambda a, b: 1.0 if a is b else 0.1)
    path = tmp_path / "Ava.army.json"
    said = gui.FarmbotWindow._read_army_in(game, path, "Ava", ava)
    assert said == "The game is on another account: switch it to Ava first" and done == [] and not path.exists()
    monkeypatch.setattr(accounts, "name_mask", lambda screen: ava)
    assert gui.FarmbotWindow._read_army_in(game, path, "Ava", ava) is None and done == ["open", "close"]

    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))  # a profile with no name picture: read, and said
    window.config.profiles.active = "Ava"
    shown = []
    monkeypatch.setattr(gui, "notice", lambda icon, title, text, **k: shown.append(text))
    monkeypatch.setattr(window, "_spawn", lambda target, *a: target(*a))
    monkeypatch.setattr(window.profiles, "mask", lambda name: None)
    monkeypatch.setattr(window, "_army_game", lambda: game)
    window._read_my_army()
    window._poll()
    assert "Read for profile Ava and kept" in shown[-1]
    assert window.config.attack.army == [{"id": 4000001, "count": 7}]


def test_a_running_farm_reads_the_army_for_the_profile_that_asked(app, tmp_path, monkeypatch):
    from farmbot import gui

    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    monkeypatch.setattr(gui, "notice", lambda *a, **k: None)
    monkeypatch.setattr(window, "_running", lambda: True)
    window.config.profiles.active = "Max"
    window._read_my_army()
    window.config.profiles.active = "Kit"
    window._read_my_army()
    assert window.read_army == {"Max", "Kit"}  # (each read at its own account's visit home)


def test_the_army_warning_lines_are_translated(app):
    from farmbot import gui, i18n

    before = i18n.current()
    try:
        i18n.use("de")
        assert gui._army_problem("No Electro Dragon (troop)") == "Kein Electro Dragon (Truppe)"
        assert gui._army_problem("The army needs 340 troop space; this account's camps hold 300") == (
            "Die Armee braucht 340 Truppenplatz; die Lager dieses Kontos fassen 300")
        assert gui._army_problem("Something new") == "Something new"
    finally:
        i18n.use(before)


def test_start_waits_while_the_army_is_read(app, tmp_path, monkeypatch):
    from farmbot import gui

    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    said = []
    monkeypatch.setattr(gui, "notice", lambda icon, title, text, **k: said.append(text))
    monkeypatch.setattr(window, "_spawn", lambda target, *a: None)  # the read still going
    window._read_my_army()
    window.start()
    assert window.thread is None and not window._running()  # the farm didn't start
    assert said[-1] == "Your army is being read from the game: press Start again once it's done."
    window._army_read(window.army_file(None), "", True, "Start the game on this account first")
    assert not window._army_reading and window.read_army_button.isEnabled()


def test_why_a_read_of_the_army_failed_goes_in_the_log(app, tmp_path, monkeypatch, caplog):
    """The window's notice is gone in seconds: the log keeps why."""
    import logging

    from farmbot import gui

    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    monkeypatch.setattr(gui, "notice", lambda *a, **k: None)
    with caplog.at_level(logging.WARNING, logger="farmbot.gui"):
        window._army_read(window.army_file(None), "Ava", True, "Couldn't read the army: the troop row reads 296 "
                          "used, its label says 246")
    assert "Read my army (profile Ava): Couldn't read the army: the troop row reads 296 used" in caplog.text


def test_a_setup_keeps_its_army(app, tmp_path, monkeypatch):
    from farmbot import gui, setups

    _review(monkeypatch)
    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    window.config.attack.army = [{"id": 4000000, "count": 20}]
    setups.save(window._setups_file(), "Kit", window.config.attack)
    window._clear_army()
    window.setup_name.setText("Kit")
    window._load_setup()
    assert window.config.attack.army == [{"id": 4000000, "count": 20}]
    assert "20 Barbarian" in window.army_card.contentLabel.text()


def test_loading_a_code_lists_what_the_bot_cant_pick(app, tmp_path, monkeypatch):
    from datetime import date

    from PySide6.QtWidgets import QApplication

    from farmbot import armydata, gui, sharing
    from farmbot.config import Config

    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    _export(window.village_file(None), [4000000, 4000030])
    armydata.save(window.army_file(None), space={"troop": 300, "spell": 11, "siege": 3}, today=date(2026, 12, 7))
    asked = _review(monkeypatch, answer=False)
    theirs = Config()
    theirs.attack.army = [{"id": 4000030, "count": 2}, {"id": 4000000, "count": 10}]  # Ice Wizard: no picture
    QApplication.clipboard().setText(sharing.make_code(theirs, "attack"))
    window._paste_share_code()
    assert asked[0]["problems"] == ["Ice Wizard: the bot can't pick it yet (add its picture under Settings → "
                                    "Pictures)"]


def test_a_read_the_running_bot_couldnt_do_is_said(app, tmp_path, monkeypatch):
    from datetime import date

    from farmbot import armydata, gui

    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    said = []
    monkeypatch.setattr(gui, "notice", lambda icon, title, text, **k: said.append(text))
    monkeypatch.setattr(window, "_running", lambda: True)
    window._read_my_army()
    window._tick()
    assert said == ["The bot reads it on its next visit home"]  # (still to be read)
    window.read_army.discard("")  # the bot gave up: nothing written
    window._tick()
    assert said[-1] == "The bot couldn't read your army: the log says why"
    window._tick()
    assert len(said) == 2  # (said once)

    window._read_my_army()  # asked again, then read while the farm is stopped: nothing to warn of
    path = window.army_file(None)
    armydata.save(path, army=[{"id": 4000001, "count": 7}], space={"troop": 300}, today=date(2026, 12, 7))
    window._army_read(path, "", True, None)
    window._tick()
    assert said[-1] == "Read: it's in the list and picked now"  # (and no warning after it)
    assert window.config.attack.army == [{"id": 4000001, "count": 7}]


def test_while_the_army_is_switched_off_the_army_card_shows_only_a_built_in_setups_army(app, tmp_path, monkeypatch):
    from farmbot import army, gui

    monkeypatch.setattr(army, "ENABLED", False)
    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show_page("Home village", "army")
        assert window.army_card.isHidden() and getattr(window, "read_army_button", None) is None
        window.config.attack.army = [{"id": 4000000, "count": 9}]  # (one read or shared: not built, so not shown)
        window._show_army()
        assert window.army_card.isHidden() and window.bindings["attack.recipe"].widgets[0].isEnabled()
        window.config.attack.army_name = "TH13-15 Farming: Barch"
        window._show_army()
        assert not window.army_card.isHidden() and not window.bindings["attack.recipe"].widgets[0].isEnabled()
        assert "TH13-15 Farming: Barch: 9 Barbarian" in window.army_card.contentLabel.text()
        window._clear_army()
        assert window.army_card.isHidden() and window.config.attack.army_name == ""
        assert "attack.recipe" in window.bindings  # (the saved recipe by its name stays)
        window._tick()  # (no army file watched)
    finally:
        window.close()


def test_the_plan_gives_way_to_what_is_happening_and_says_whats_wrong_with_it(app, tmp_path):
    from farmbot.gui import FarmbotWindow
    from farmbot.friendly import Status

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.bindings["search.min_gold"].set("10000000")
        window._changed(save=False)
        assert "No base offers" in window.big_detail.text() and not window.big_facts.isHidden()
        window.bindings["search.min_gold"].set("300000")
        window._changed(save=False)
        assert window.big_detail.isHidden() and not window.big_facts.isHidden()
        window._show_status(Status("running", "Looking for a base", "Skips the poor ones."))
        assert window.big_facts.isHidden() and window.big_hint.isHidden()
        assert window.big_detail.text() == "Skips the poor ones."
    finally:
        window.close()


def test_the_dashboard_fits_the_smallest_window_with_the_side_bar_open(app, tmp_path):
    """B.O.B's four tasks stood on one line, wider than the page: its right side was cut off."""
    from PySide6.QtWidgets import QLabel

    from farmbot import townhall
    from farmbot.gui import FarmbotWindow
    from test_village_data import _export

    townhall.save(tmp_path / "village.json", _export(th=12, huts=5, bob=2), "2026-11-05")
    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window._village_for = ()
        window._changed(save=False)
        window.resize(window.minimumSize())
        window.show()
        window.navigationInterface.panel.expand(useAni=False)
        for _ in range(5):
            app.processEvents()
        page = window.pages["Dashboard"]
        labels = [label.text() for label in window.upgrades_card.findChildren(QLabel)]
        assert any("Heroes' levels" in text for text in labels) and window.navigationInterface.width() >= 200
        assert page.widget().minimumSizeHint().width() <= page.viewport().width()
        assert page.horizontalScrollBar().maximum() == 0
    finally:
        window.close()


def test_the_army_window_shows_each_unit_and_marks_what_cant_be_taken(app):
    from pathlib import Path

    from farmbot import gui

    root = Path(__file__).resolve().parent.parent / "templates"
    parent = gui.QWidget()
    box = gui.ArmyDialog([{"id": 4000000, "count": 10}, {"id": 4000059, "count": 2}], {4000059}, root, parent)
    labels = {w.text(): w for w in box.findChildren(gui.QLabel)}
    assert "Barbarian" in labels and "×10" in labels and "×2" in labels
    assert gui.BAD.light in labels["Electro Dragon"].styleSheet() or gui.BAD.dark in labels["Electro Dragon"].styleSheet()
    assert labels["Electro Dragon"].toolTip() and not labels["Barbarian"].toolTip()
    assert box.pictures and all(not p.pixmap().isNull() for p in box.pictures)


def _review(monkeypatch, answer=True, meanwhile=None):
    """The Review window (gui.ReviewDialog) answered with ``answer``; what it was shown, each time.
    ``meanwhile()`` runs while it's open (something else changing settings)."""
    from farmbot import gui

    shown = []

    class Review:
        def __init__(self, title, rows, army, short, problems, root, parent, brings=None, recipe=""):
            shown.append({"title": title, "rows": rows, "army": army, "short": short, "problems": problems})

        def exec(self):
            if meanwhile is not None:
                meanwhile()
            return answer and bool(shown[-1]["rows"])

    monkeypatch.setattr(gui, "ReviewDialog", Review)
    return shown


def _theirs(window):
    """Settings to paste: the window's own, as saved (a first run's window fills a few in when it saves)."""
    import copy

    window._autosave()
    return copy.deepcopy(window.config)


def _paste(window, settings):
    from PySide6.QtWidgets import QApplication

    from farmbot import sharing

    QApplication.clipboard().setText(sharing.make_code(settings, "all", "Farm TH12"))
    window._paste_share_code()
    window._autosave()  # (the window's values into its settings)


def test_paste_shows_each_change_and_records_an_undo(app, tmp_path, monkeypatch):
    from farmbot import gui, snapshots
    from farmbot.config import Config

    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    shown = _review(monkeypatch)
    theirs = _theirs(window)
    theirs.search.min_gold = 444_000
    _paste(window, theirs)
    title = window.cards["search.min_gold"].titleLabel.text()
    old = f"{Config().search.min_gold:,}"
    assert shown[0]["title"] == "Load this share code?"
    assert shown[0]["rows"] == [("Search", title, old, "444,000")]
    assert window.config.search.min_gold == 444_000
    (snap,) = snapshots.load(snapshots.path_for(window.config_path), "")
    assert snap.label == 'Pasted code "Farm TH12"' and snap.values == {"search.min_gold": Config().search.min_gold}


def test_paste_cancelled_changes_nothing_and_records_nothing(app, tmp_path, monkeypatch):
    from farmbot import gui, snapshots
    from farmbot.config import Config

    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    _review(monkeypatch, answer=False)
    theirs = _theirs(window)
    theirs.search.min_gold = 444_000
    _paste(window, theirs)
    assert window.config.search.min_gold == Config().search.min_gold
    assert snapshots.load(snapshots.path_for(window.config_path), "") == []


def test_pasting_identical_settings_says_nothing_would_change(app, tmp_path, monkeypatch):
    from farmbot import gui, snapshots

    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    shown = _review(monkeypatch)
    _paste(window, _theirs(window))
    assert shown[0]["rows"] == []
    assert snapshots.load(snapshots.path_for(window.config_path), "") == []


def test_load_setup_is_reviewed_and_undoable(app, tmp_path, monkeypatch):
    from farmbot import gui, setups, snapshots

    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    shown = _review(monkeypatch)
    window.bindings["attack.waves"].set(3)
    window._autosave()
    setups.save(window._setups_file(), "Three", window.config.attack)
    window.bindings["attack.waves"].set(1)
    window._autosave()
    window.setup_name.setText("Three")
    window._load_setup()
    window._autosave()
    assert [row[0] for row in shown[0]["rows"]] == ["Attack"] and window.config.attack.waves == 3
    (snap,) = snapshots.load(snapshots.path_for(window.config_path), "")
    assert snap.label == 'Loaded setup "Three"' and snap.values == {"attack.waves": 1}


def test_an_unwritable_history_still_applies(app, tmp_path, monkeypatch):
    from farmbot import gui, snapshots
    from farmbot.config import Config

    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    _review(monkeypatch)
    said = []
    monkeypatch.setattr(gui, "notice", lambda icon, title, text, **k: said.append(title))

    def refused(*a, **k):
        raise PermissionError("the file is in use")

    monkeypatch.setattr(snapshots, "record", refused)
    theirs = _theirs(window)
    theirs.search.min_gold = 444_000
    _paste(window, theirs)
    assert window.config.search.min_gold == 444_000
    assert "No undo saved" in said


def test_profile_copy_is_reviewed_and_undoable(app, tmp_path, monkeypatch):
    from farmbot import accounts, gui, snapshots
    from farmbot.config import Config, load_config, save_config

    save_config(Config(), tmp_path / "farmbot.toml")
    profiles = accounts.Profiles.beside(tmp_path / "farmbot.toml")
    ava, max_ = Config(), Config()
    ava.search.min_gold, max_.search.min_gold = 100_000, 200_000
    profiles.create("Ava", ava)
    profiles.create("Max", max_)
    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    panel = window.farms_page.accounts
    history = snapshots.path_for(tmp_path / "farmbot.toml")

    shown = _review(monkeypatch, answer=False)
    panel._copy("Ava", "Max")
    assert shown[0]["title"] == "Copy Ava's settings to Max?"
    assert [row[2:] for row in shown[0]["rows"]] == [("200,000", "100,000")]
    assert load_config(profiles.path("Max")).search.min_gold == 200_000 and snapshots.load(history, "Max") == []

    _review(monkeypatch)
    panel._copy("Ava", "Max")
    assert load_config(profiles.path("Max")).search.min_gold == 100_000
    (snap,) = snapshots.load(history, "Max")
    assert snap.label == "Copied from Ava" and snap.values == {"search.min_gold": 200_000}


def test_a_profile_copy_keeps_what_changed_while_it_was_reviewed(app, tmp_path, monkeypatch):
    from farmbot import accounts, gui, snapshots
    from farmbot.config import Config, load_config, save_config

    save_config(Config(), tmp_path / "farmbot.toml")
    profiles = accounts.Profiles.beside(tmp_path / "farmbot.toml")
    ava, max_ = Config(), Config()
    ava.search.min_gold = 100_000
    profiles.create("Ava", ava)
    profiles.create("Max", max_)
    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))

    def storage_read():  # (Max's farm reads its storages while the window is open)
        fresh = load_config(profiles.path("Max"))
        fresh.storage.gold = 9_000_000
        profiles.save("Max", fresh)

    _review(monkeypatch, meanwhile=storage_read)
    window.farms_page.accounts._copy("Ava", "Max")
    saved = load_config(profiles.path("Max"))
    assert saved.search.min_gold == 100_000 and saved.storage.gold == 9_000_000


def test_naming_an_account_after_the_game_moves_its_history(app, tmp_path, monkeypatch):
    from farmbot import accounts, gui, snapshots
    from farmbot.config import Config, save_config

    save_config(Config(), tmp_path / "farmbot.toml")
    profiles = accounts.Profiles.beside(tmp_path / "farmbot.toml")
    profiles.create("Account 1", Config())
    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    history = snapshots.path_for(tmp_path / "farmbot.toml")
    snapshots.record(history, "Account 1", "Pasted code", [snapshots.Change("search.min_gold", 1, 2)])
    assert window._rename_profile("Account 1", "Kit") == "Kit"
    assert snapshots.load(history, "Account 1") == [] and len(snapshots.load(history, "Kit")) == 1


def test_restore_undoes_a_paste_but_keeps_later_edits(app, tmp_path, monkeypatch):
    from farmbot import gui, snapshots

    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    shown = _review(monkeypatch)
    before = window.config.search.min_gold
    theirs = _theirs(window)
    theirs.search.min_gold = 444_000
    _paste(window, theirs)
    window._set_value("attack.waves", 2)  # changed by hand since
    window._autosave()
    history = snapshots.path_for(window.config_path)
    (snap,) = snapshots.load(history, "")
    assert window._restore(snap)
    window._autosave()
    assert window.config.search.min_gold == before and window.config.attack.waves == 2
    assert shown[-1]["title"] == "Restore these settings?"
    assert [s.label for s in snapshots.load(history, "")] == ['Restored Pasted code "Farm TH12"',
                                                             'Pasted code "Farm TH12"']


def test_the_history_window_lists_newest_first(app, tmp_path):
    from farmbot import gui
    from farmbot.snapshots import Snapshot

    parent = gui.QWidget()
    box = gui.HistoryDialog([Snapshot(2e9, "Pasted code", {"a.b": 1, "a.c": 2}),
                             Snapshot(1.9e9, "Loaded setup \"Kit\"", {"a.b": 1})], parent)
    texts = [w.text() for w in box.findChildren(gui.QLabel)]
    assert texts.index("Pasted code") < texts.index("Loaded setup \"Kit\"")
    assert any("2 settings" in t for t in texts) and any("1 setting" in t for t in texts)
    box.restore_buttons[1].click()
    assert box.chosen.label == "Loaded setup \"Kit\""
    empty = gui.HistoryDialog([], parent)
    assert "No copies or pastes in the last 7 days." in [w.text() for w in empty.findChildren(gui.QLabel)]


def test_a_profile_switch_that_cant_be_saved_leaves_the_settings_as_they_were(app, tmp_path, monkeypatch):
    from farmbot import accounts, gui
    from farmbot.config import Config, save_config

    main = Config()
    main.profiles.active = "Ava"
    save_config(main, tmp_path / "farmbot.toml")
    profiles = accounts.Profiles.beside(tmp_path / "farmbot.toml")
    ava, max_ = Config(), Config()
    ava.builder.collect_every, max_.builder.collect_every = 3, 9
    profiles.create("Ava", ava)
    profiles.create("Max", max_)
    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window._use_profile("Ava")

        def full(*a):
            raise OSError("disk full")

        monkeypatch.setattr(accounts, "save_active", full)
        with pytest.raises(OSError):
            window._use_profile("Max")
        # (not Max's values under Ava's name: the next save would write them into Ava's profile)
        assert window.config.profiles.active == "Ava" and window.config.builder.collect_every == 3
    finally:
        monkeypatch.undo()
        window.close()


def test_a_save_that_fails_is_said_not_raised(app, tmp_path, monkeypatch):
    from farmbot import accounts
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        def locked(*a):
            raise PermissionError("the file is open in another program")

        monkeypatch.setattr(accounts, "save_active", locked)
        assert window._autosave() is False
        assert window.save_label.text() == "Couldn't save"
    finally:
        monkeypatch.undo()
        window.close()


def test_a_page_whose_build_failed_is_built_again_next_time(app, tmp_path, monkeypatch):
    window, _ = _lazy_window(tmp_path, monkeypatch)
    try:
        name = next(iter(window._lazy))
        real, tries = window._lazy[name], []

        def once_broken():
            tries.append(1)
            if len(tries) == 1:
                raise RuntimeError("a widget library hiccup")
            return real()

        window._lazy[name] = once_broken
        with pytest.raises(RuntimeError):
            window.build_page(name)
        window.build_page(name)
        assert len(tries) == 2 and name in window.pages and name not in window._lazy
    finally:
        window.close()


def test_a_tab_that_couldnt_be_made_says_so_and_can_be_tried_again(app, tmp_path, monkeypatch):
    from farmbot.gui import FarmbotWindow
    from qfluentwidgets import PushButton

    real, tries = FarmbotWindow._army_tab, []

    def once_broken(self, page):
        tries.append(1)
        steps = real(self, page)
        for _ in range(4):
            yield next(steps)
        if len(tries) == 1:
            raise RuntimeError("a widget library hiccup")
        yield from steps

    monkeypatch.setattr(FarmbotWindow, "_army_tab", once_broken)
    window, _ = _lazy_window(tmp_path, monkeypatch)
    try:
        window.show()
        window.show_page("Home village", "army")
        _made(app, window)
        body = window.pages["Home village"].tab_pages["army"]
        again = [b for b in body.findChildren(PushButton) if b.isVisible() and b.text() == "Try again"]
        assert len(again) == 1 and "attack.recipe" not in window.bindings  # nothing half made is left
        again[0].click()
        _made(app, window)
        assert len(tries) == 2 and window.cards["attack.recipe"].isVisible()
        assert not [b for b in body.findChildren(PushButton) if b.isVisible() and b.text() == "Try again"]
    finally:
        window.close()


def test_a_page_opened_by_a_click_answers_while_its_made(app, tmp_path, monkeypatch):
    """The click only opens the page: its settings are made after, a few at a
    time, so nothing holds the window up; the ones asked for last come first."""
    window, _ = _lazy_window(tmp_path, monkeypatch)
    try:
        window.show()
        _pump(app, 0.1)
        window.show_page("Home village", "upgrades")
        assert window.current_page() == "Home village" and "upgrade.enabled" not in window.bindings
        _pump(app, 0.02)
        window.pages["Home village"].tabs.items["clan"].click()
        _made(app, window)
        assert window.pages["Home village"].current == "clan" and window.cards["clan.donate"].isVisible()
        assert "upgrade.enabled" in window.bindings and window._autosave()
    finally:
        window.close()


def test_the_page_previews_match_the_real_pages(app, tmp_path, monkeypatch):
    """farmbot/assets/skeletons.json is measured from the window: run
    ``python tools/skeletons.py`` after changing a page."""
    import importlib.util
    import json
    from pathlib import Path

    from farmbot import army
    from farmbot.gui import FarmbotWindow

    monkeypatch.setattr(army, "ENABLED", False)  # (as released; the tests turn it on)
    root = Path(__file__).parent.parent
    spec = importlib.util.spec_from_file_location("skeletons", root / "tools" / "skeletons.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.build_all_pages()
        found = json.loads(json.dumps(tool.measure(window)))
    finally:
        window.close()
    saved = json.loads((root / "farmbot" / "assets" / "skeletons.json").read_text("utf-8"))
    assert tool.outline(found) == tool.outline(saved), "run python tools/skeletons.py"


def test_a_game_check_that_couldnt_finish_frees_the_test_button(app, tmp_path):
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.test_button.setEnabled(False)  # (the check running)
        window._show_game(True, None)  # installed, the village still being looked at
        assert not window.test_button.isEnabled()
        window._show_game(None, None)  # the check failed part-way
        assert window.test_button.isEnabled() and window.game_installed.text() == "Couldn't check"
    finally:
        window.close()


def test_a_farm_whose_folder_cant_be_removed_keeps_its_window(app, tmp_path, monkeypatch):
    from farmbot import instances
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    stopped = []
    farm = type("Farm", (), {"stop_now": lambda self: stopped.append(1), "close": lambda self: None,
                             "deleteLater": lambda self: None, "_closing": False})()
    try:
        window.children[2] = farm

        def in_use(n, root=None):
            raise OSError("a file in it is open")

        monkeypatch.setattr(instances, "remove", in_use)
        monkeypatch.setattr(window, "rebuild_farm_pages", lambda: None)
        window.remove_farm(2)
        assert window.children.get(2) is farm and not stopped  # (still there, still playing)
    finally:
        window.children.pop(2, None)
        window.close()


def test_closing_the_window_stops_its_bot_rather_than_pausing_it(app, tmp_path):
    import threading

    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    release = threading.Event()
    window.stop_event = threading.Event()
    window.thread = threading.Thread(target=release.wait, daemon=True)
    window.thread.start()
    try:
        window.close()
        # (a pause would wait for a Resume no one can press: the bot never let go of its emulator)
        assert window.stop_event.is_set()
    finally:
        release.set()


def test_likely_copies_of_a_profile_are_named_once_and_kept(app, tmp_path, monkeypatch):
    # Discord, 24 Dec: up to four profiles for one account. The one in use goes on; the others are
    # named, once, and nothing is deleted.
    import sys

    sys.path.insert(0, str(Path(__file__).parent))
    from test_accounts import village

    from farmbot import accounts, gui
    from farmbot.config import Config
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        mask, said = accounts.name_mask(village("Ava")), []
        for name in ("Ava", "Ava 2", "Kit"):
            window.profiles.create(name, Config(), mask if name != "Kit" else accounts.name_mask(village("Kit")))
        window._use_profile("Ava 2")
        monkeypatch.setattr(gui, "notice", lambda kind, title, text, **kw: said.append(text))
        for _ in range(2):
            assert window._account_seen(mask, None) == "Ava 2"
        assert len(said) == 1 and said[0].startswith("Ava may be the same account as Ava 2")
        assert window.profiles.names() == ["Ava", "Ava 2", "Kit"]
        assert window._account_seen(mask, None, card=("Ava", "Ava", "avaid", ("kitid",))) == "Ava"
    finally:
        window.close()


def test_the_bot_asks_the_window_for_an_account_by_its_player_tag(app, tmp_path):
    # Discord, 24 Dec: a name with emoji, read another way each time, got a profile each time.
    import sys
    import threading
    import time

    sys.path.insert(0, str(Path(__file__).parent))
    from test_accounts import village

    from farmbot import accounts
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    window.stop_event = threading.Event()

    def asked(*args, **kw):  # (from the bot's thread, as it does; the window's answers)
        got = []
        bot = threading.Thread(target=lambda: got.append(window._account_from_bot(*args, **kw)))
        bot.start()
        end = time.monotonic() + 30
        while bot.is_alive() and time.monotonic() < end:
            window._poll()
            time.sleep(0.01)
        return got[0]

    try:
        assert asked(None, None, card=(None, "AvaeKit", "avaid", ()), ask=True) == accounts.ASK
        assert window.profiles.names() == [] and window.config.profiles.active == ""  # (nothing made, nothing changed)
        assert asked(None, None, card=(None, "AvaeKit", "avaid", ()), tag="#2PP") == "AvaeKit"
        assert asked(accounts.name_mask(village("Ava vKit")), None, tag="#2PP") == "AvaeKit"
        assert asked(None, None, create=False, tag="#2PP") == "AvaeKit"  # (no name in view at all)
        assert asked(None, None, create=False, tag="#9QJ8") is None
        assert window.profiles.names() == ["AvaeKit"] and window.config.profiles.active == "AvaeKit"
    finally:
        window.stop_event = None
        window.close()


def test_the_window_picks_an_account_by_its_switch_id_card(app, tmp_path):
    # Names with emoji (Discord ticket, Dec): the bot switched with a card and couldn't read
    # the name in the village. The window picks the profile by the card, makes one once, and a
    # name read later that's no profile's doesn't make another.
    import sys

    sys.path.insert(0, str(Path(__file__).parent))
    from test_accounts import village

    from farmbot import accounts
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        ava = accounts.name_mask(village("Ava"))
        assert window._account_seen(ava, None) == "Ava" or window.profiles.names()  # (first profile, named by OCR)
        first = window.config.profiles.active
        assert window._account_seen(None, None, card=(None, "Kit", "kitid")) == "Kit"
        assert window.config.profiles.active == "Kit"
        assert window._account_seen(None, None, card=("Kit", "Ko -i eR a", "kitid")) == "Kit"
        assert window._account_seen(accounts.name_mask(village("Kxt")), None, create=False) is None
        assert sorted(window.profiles.names()) == sorted({first, "Kit"})
        assert window._account_seen(ava, None, create=False) == first
        assert window.config.profiles.active == first
    finally:
        window.close()


def test_a_whole_switch_row_turns_its_switch(app, tmp_path):
    from farmbot.gui import FarmbotWindow
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show()
        window.show_page("Home village", "army")
        card, siege = window.cards["attack.use_siege"], window.bindings["attack.use_siege"]
        before = siege.get()
        QTest.mouseClick(card, Qt.LeftButton, pos=QPoint(60, card.height() // 2))
        assert siege.get() != before
        siege.widgets[0].setEnabled(False)  # greyed out: nothing to turn
        QTest.mouseClick(card, Qt.LeftButton, pos=QPoint(60, card.height() // 2))
        assert siege.get() != before
        waves = window.cards["attack.recipe"]  # not a switch: a click beside its box does nothing
        QTest.mouseClick(waves, Qt.LeftButton, pos=QPoint(60, waves.height() // 2))
        assert window.bindings["attack.recipe"].get() == ""
    finally:
        window.close()


def test_a_closed_fold_says_whats_set_in_it(app, tmp_path):
    from farmbot.gui import FarmbotWindow
    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show()
        window.show_page("Home village", "attacking")
        fold = window.more_battle
        assert fold.card.contentLabel.text() == fold.help_text  # all as usual: what's in it
        window.bindings["attack.waves"].set("3")
        window._changed()
        said = fold.card.contentLabel.text()
        assert said.endswith(": 3") and window.cards["attack.waves"].titleLabel.text() in said
        window.bindings["attack.waves"].set(str(window._usual["attack.waves"]))
        window._changed()
        assert fold.card.contentLabel.text() == fold.help_text
    finally:
        window.close()


def test_clearing_the_storage_sizes_can_be_undone(app, tmp_path):
    from farmbot.gui import FarmbotWindow
    from qfluentwidgets import InfoBar, PushButton

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show()
        window.show_page("Home village", "village")
        gold = window.bindings["storage.gold"]
        gold.set("4,000,000")
        clear = next(b for b in window.pages["Home village"].tab_pages["village"].findChildren(PushButton)
                     if b.text() == "Clear")
        clear.click()
        assert gold.get() == ""
        undo = [b for bar in window.findChildren(InfoBar) for b in bar.findChildren(PushButton) if b.text() == "Undo"]
        undo[-1].click()
        assert gold.get() == "4,000,000"
    finally:
        window.close()


def _press_undo(window) -> None:
    from qfluentwidgets import InfoBar, PushButton

    [b for bar in window.findChildren(InfoBar) for b in bar.findChildren(PushButton) if b.text() == "Undo"][-1].click()


def test_deleting_a_setup_can_be_undone(app, tmp_path):
    from farmbot import setups
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show_page("Home village", "attacking")
        file = window._setups_file()
        window.config.attack.waves = 3
        setups.save(file, "Three", window.config.attack)
        before = file.read_text(encoding="utf-8")
        window.setup_name.setText("Three")
        window._delete_setup()
        assert "Three" not in setups.load_all(file)
        _press_undo(window)
        assert file.read_text(encoding="utf-8") == before
    finally:
        window.close()


def test_deleting_a_mode_can_be_undone(app, tmp_path):
    from farmbot import playmodes
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        file = window._modes_file()
        before = playmodes.load(file)
        name = next(n for n in before.modes if n != before.active)
        window._delete_mode(name)
        assert name not in playmodes.load(file).modes
        _press_undo(window)
        after = playmodes.load(file)
        assert list(after.modes) == list(before.modes) and after.modes[name] == before.modes[name]
        assert after.active == before.active
    finally:
        window.close()


def test_clearing_the_army_can_be_undone(app, tmp_path):
    from farmbot.config import clean_army
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show_page("Home village", "army")
        army = window.config.attack.army = clean_army([{"id": 4_000_008, "count": 10}])
        assert army
        window._clear_army()
        assert window.config.attack.army == []
        _press_undo(window)
        assert window.config.attack.army == army
    finally:
        window.close()


def test_removing_an_upgrade_plan_can_be_undone(app, tmp_path):
    from farmbot.gui import FarmbotWindow
    from qfluentwidgets import ComboBox, PushButton

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show_page("Home village", "upgrades")
        card = window.cards["upgrade.plans"]
        level = next(w for w in card.controls if isinstance(w, ComboBox))
        from farmbot import thplans

        number = str(level.currentIndex() + thplans.LEVELS.start)
        plans = thplans.with_plan({}, int(number), ["Cannon"], [])
        window.bindings["upgrade.plans"].set(plans)
        kept = window.bindings["upgrade.plans"].get()
        assert number in kept
        next(b for b in card.controls if isinstance(b, PushButton) and "Remove" in b.text()).click()
        assert number not in window.bindings["upgrade.plans"].get()
        _press_undo(window)
        assert window.bindings["upgrade.plans"].get() == kept
    finally:
        window.close()


def test_a_group_is_one_panel_its_cards_draw_no_box(app, tmp_path):
    from farmbot import look
    from farmbot.gui import FarmbotWindow
    from PySide6.QtCore import QPoint
    from qfluentwidgets import isDarkTheme

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.resize(1160, 860)
        window.show()
        window.show_page("Home village", "attacking")
        _pump(app, 0.2)
        first, second = window.cards["attack.sides"], window.cards["attack.placement"]
        group = first.parentWidget()
        assert group is second.parentWidget() and second.y() == first.geometry().bottom() + 1  # no gap
        seen = group.grab().toImage()
        scale = seen.devicePixelRatio()
        at = lambda x, y: seen.pixelColor(round(x * scale), round(y * scale)).name()  # noqa: E731
        dark = isDarkTheme()
        # the panel's own colour on both sides of the line between them, and the line
        middle = second.y()
        assert at(300, middle - 4) == at(300, middle + 4) == look.PANEL.of(dark).name()
        assert at(300, middle - 1) == look.DIVIDER.of(dark).name()
        assert at(8, middle - 1) == look.PANEL.of(dark).name()  # (it starts where the text does)
        assert group.mapTo(window, QPoint(0, 0)).x() > 0
    finally:
        window.close()


def test_controls_go_under_the_text_when_theres_no_room_beside_it(app):
    from farmbot.gui import Card
    from qfluentwidgets import FluentIcon, PushButton

    buttons = [PushButton(f"A long button {n}") for n in range(3)]
    card = Card(FluentIcon.SAVE, "Saved attacks", "What it does, in a sentence that takes some room.", *buttons)
    card.show()
    try:
        card.resize(900, card.height())
        _pump(app)
        beside, wide = card.height(), card.titleLabel.width()
        assert buttons[0].y() < card.contentLabel.geometry().bottom() and wide > 190
        card.resize(480, card.height())
        _pump(app)
        assert all(b.y() > card.contentLabel.geometry().bottom() and b.geometry().right() < 480 for b in buttons)
        assert card.titleLabel.width() > 190 and card.height() > beside
        card.resize(900, card.height())
        _pump(app)
        assert card.height() == beside and card.titleLabel.width() == wide
        assert [b.x() for b in buttons] == sorted(b.x() for b in buttons)
    finally:
        card.close()


def test_a_tabs_mistake_badge_is_whole(app, tmp_path):
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show()
        window.show_page("Home village", "bases")
        window.bindings["search.min_gold"].set("lots")
        window._changed(save=False)
        _pump(app)
        page = window.pages["Home village"]
        badge = next(b for b in window.error_badges if b.parentWidget() is page)
        assert badge.isVisible() and page.rect().contains(badge.geometry())
        corner = page.tabs.items["bases"].mapTo(page, page.tabs.items["bases"].rect().topRight())
        assert abs(badge.geometry().right() - corner.x()) < 8 and badge.y() < corner.y() < badge.geometry().bottom()
    finally:
        window.close()


def test_a_settings_icon_keeps_its_room_in_a_mirrored_window(app):
    from farmbot.gui import Card
    from PySide6.QtCore import Qt
    from qfluentwidgets import FluentIcon, PushButton

    app.setLayoutDirection(Qt.RightToLeft)
    try:
        card = Card(FluentIcon.SAVE, "Saved attacks", "What it does.", PushButton("Load"))
        card.resize(600, 70)
        card.show()
        _pump(app)
        assert card.width() - card.iconLabel.geometry().right() - 1 == 16  # as on the left, unmirrored
        card.close()
    finally:
        app.setLayoutDirection(Qt.LeftToRight)


def test_the_search_icon_keeps_its_room_in_a_mirrored_window(app, tmp_path):
    from farmbot.gui import FarmbotWindow
    from PySide6.QtCore import Qt

    app.setLayoutDirection(Qt.RightToLeft)
    try:
        window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
        margins = window.find_setting.box.textMargins()
        assert margins.right() >= 30 > margins.left()  # the icon's on the right there
        window.close()
    finally:
        app.setLayoutDirection(Qt.LeftToRight)


def test_wrapped_buttons_start_from_the_right_in_a_mirrored_window(app):
    from farmbot.gui import Wrapping
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QPushButton, QWidget

    def placed(direction) -> list[tuple[int, int, int]]:
        app.setLayoutDirection(direction)
        box = QWidget()
        flow = Wrapping(box)
        flow.setContentsMargins(0, 0, 0, 0)
        buttons = [QPushButton(str(n)) for n in range(3)]
        for b in buttons:
            b.setFixedSize(100, 30)
            flow.addWidget(b)
        box.resize(250, 80)
        box.show()
        _pump(app)
        at = [(b.x(), b.geometry().right(), b.y()) for b in buttons]
        box.close()
        return at

    try:
        left, right = placed(Qt.LeftToRight), placed(Qt.RightToLeft)
    finally:
        app.setLayoutDirection(Qt.LeftToRight)
    assert left[0][0] == 0 and left[2][2] > left[0][2]  # (the third goes on in a second row)
    assert [(249 - end, 249 - start, y) for start, end, y in right] == left


def test_history_says_when_theres_nothing_yet(app, tmp_path):
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show_page("History")
        assert not window.history_none.isHidden() and window.history_some.isHidden()
    finally:
        window.close()


def _attacks(path, ages, account="Ava", stars=2):
    """An attack logged each of ``ages`` days back from now."""
    from datetime import datetime, timedelta

    from farmbot import history
    from farmbot.tasks.search import Loot

    for age in ages:
        history.append(path, history.AttackRecord(
            datetime.now() - timedelta(days=age), Loot(800_000, 600_000, 5_848), Loot(0, 0, 0),
            Loot(465_361, 330_265, 4_862), searches=7, stars=stars, damage=83, account=account))


def test_history_shows_the_time_picked_everywhere_on_the_page(app, tmp_path, monkeypatch):
    from farmbot import history_view
    from farmbot.gui import FarmbotWindow

    monkeypatch.chdir(tmp_path)
    _attacks(tmp_path / "attacks.csv", [400, 20, 3, 1, 0])
    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show_page("History")
        table = window.history_table
        assert window.months_card.isHidden() and window.history_older.isHidden()  # (all time's only)

        def attacks():
            return [r for r in range(table.rowCount()) if table.item(r, 0).data(history_view.DAY) is None]

        for period, count, bars in (("today", 1, 1), ("week", 3, 7), ("month", 4, 30), ("all", 5, None)):
            window.history_period.set(period)
            window._pick_history_period()
            assert window.history_value["attacks"].text() == str(count)
            assert len(attacks()) == min(count, 4)  # (the one from last year is only added up)
            shown = window.history_bars["gold"]
            assert bars is None or len(shown.values) == bars
            assert sum(shown.values) == count * 465_361
            assert sum(window.history_bars["dark"].values) == count * 4_862
        assert table.item(0, 0).data(history_view.DAY)[0] == "Today"
        assert table.item(1, 2).data(history_view.LOOT)[:2] == ("465k", "of 800k")
        assert table.item(1, 4).data(history_view.LOOT)[:2] == ("4,862", "of 5,848")
        assert "465,361" in table.item(1, 2).toolTip() and table.isColumnHidden(1)  # (one account)
        assert window.compare_card.isHidden()
        assert not window.months_card.isHidden() and not window.history_older.isHidden()
        months = window.months_table
        assert sum(int(months.item(r, 1).text()) for r in range(months.rowCount())) == 5
        assert months.item(months.rowCount() - 1, 2).text() == "465k"
    finally:
        window.close()


def test_a_link_longer_than_its_box_shows_its_start(app, tmp_path):
    from PySide6.QtWidgets import QWidget
    from farmbot.gui import FarmbotWindow

    link = "https://discord.com/api/webhooks/123456/" + "a" * 90
    (tmp_path / "farmbot.toml").write_text(f'[notify]\ndiscord_webhook = "{link}"\n', encoding="utf-8")
    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.build_all_pages()
        for path in ("notify.discord_webhook", "notify.telegram_token"):
            box = window.bindings[path].widgets[0]
            if path.endswith("token"):
                assert box.cursorPosition() == 0
                box.setFocus()
                box.insert("1" * 90)  # pasted: the end is shown while it's typed in...
                assert box.cursorPosition() == 90
                QWidget.clearFocus(box)
                box.editingFinished.emit()  # ...and its start once it's left
            assert box.cursorPosition() == 0 and len(box.text()) >= 90
    finally:
        window.close()


def test_what_the_base_offered_is_said_in_the_windows_language(app, tmp_path, monkeypatch):
    from farmbot import gui_lang, history_view
    from farmbot.gui import FarmbotWindow

    monkeypatch.chdir(tmp_path)
    _attacks(tmp_path / "attacks.csv", [0])
    gui_lang.install(app, "de")
    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show_page("History")
        assert window.history_table.item(1, 2).data(history_view.LOOT)[:2] == ("465k", "von 800k")
    finally:
        window.close()
        gui_lang.uninstall(app)


def test_history_with_only_old_attacks_shows_what_they_add_up_to(app, tmp_path, monkeypatch):
    from farmbot.gui import FarmbotWindow

    monkeypatch.chdir(tmp_path)
    _attacks(tmp_path / "attacks.csv", [900, 899, 500])
    _attacks(tmp_path / "attacks.csv", [498], account="Max")
    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show_page("History")
        assert window.history_some.isHidden() and "longer" in window.history_none.text()
        window.history_period.set("all")
        window._pick_history_period()
        assert window.history_value["attacks"].text() == "4" and sum(window.history_bars["gold"].values) == 4 * 465_361
        assert window.history_table.isHidden() and not window.history_older.isHidden()
        assert window.compare_table.item(0, 1).text() == "3" and window.compare_table.item(1, 0).text() == "Max"
    finally:
        window.close()


def test_history_with_nothing_in_the_time_picked_says_so(app, tmp_path, monkeypatch):
    from farmbot.gui import FarmbotWindow

    monkeypatch.chdir(tmp_path)
    _attacks(tmp_path / "attacks.csv", [20])
    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show_page("History")
        assert window.history_some.isHidden() and "longer" in window.history_none.text()
        assert not window.history_top.isHidden()
        window.history_period.set("month")
        window._pick_history_period()
        assert not window.history_some.isHidden() and window.history_none.isHidden()
    finally:
        window.close()


def test_history_lists_more_attacks_when_asked_and_names_the_accounts(app, tmp_path, monkeypatch):
    from farmbot import history_view
    from farmbot.gui import FarmbotWindow

    monkeypatch.chdir(tmp_path)
    _attacks(tmp_path / "attacks.csv", [n / 10 for n in range(30)])
    _attacks(tmp_path / "attacks.csv", [1], account="Max")
    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show_page("History")
        table = window.history_table

        def listed():
            return sum(table.item(r, 0).data(history_view.DAY) is None for r in range(table.rowCount()))

        assert listed() == 25 and not window.history_more.isHidden() and not table.isColumnHidden(1)
        window.history_more.click()
        assert listed() == 31 and window.history_more.isHidden()
        assert not window.compare_card.isHidden() and window.compare_table.rowCount() == 2
    finally:
        window.close()


def test_pointing_at_a_bar_lights_the_same_day_up_in_all_three(app, tmp_path, monkeypatch):
    from farmbot.gui import FarmbotWindow
    from PySide6.QtCore import QPoint
    from PySide6.QtTest import QTest

    monkeypatch.chdir(tmp_path)
    _attacks(tmp_path / "attacks.csv", [0, 1])
    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show_page("History")
        window.show()
        app.processEvents()
        gold = window.history_bars["gold"]
        QTest.mouseMove(gold, QPoint(round(gold.bar(5).center().x()), 40))
        app.processEvents()
        assert {bars.at for bars in window.history_bars.values()} == {5}
        assert "Gold: 465,361" in gold.tips[5]
    finally:
        window.close()


def test_the_wheel_over_the_attack_list_turns_the_page(app, tmp_path, monkeypatch):
    from farmbot.gui import FarmbotWindow
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent

    monkeypatch.chdir(tmp_path)
    _attacks(tmp_path / "attacks.csv", [n / 10 for n in range(30)])
    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.resize(1000, 640)
        window.show()
        window.show_page("History")
        app.processEvents()
        table = window.history_table.viewport()
        assert window.history_table.verticalScrollBar().maximum() == 0  # (all its rows show: nothing to scroll in it)
        spot = QPoint(100, 60)
        turn = QWheelEvent(QPointF(spot), QPointF(table.mapToGlobal(spot)), QPoint(), QPoint(0, -120), Qt.NoButton,
                           Qt.NoModifier, Qt.NoScrollPhase, False)
        app.sendEvent(table, turn)
        assert not turn.isAccepted()  # (Qt hands it on to the page)
    finally:
        window.close()


def test_the_wheel_scrolls_the_page_and_never_changes_a_setting(app, tmp_path, monkeypatch):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QSlider

    from farmbot import motion
    from farmbot.gui import FarmbotWindow, _page_of

    monkeypatch.setattr(motion, "enabled", lambda: False)
    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))

    def turn(widget, by):
        spot = widget.rect().center()
        app.sendEvent(widget, QWheelEvent(QPointF(spot), QPointF(widget.mapToGlobal(spot)), QPoint(), QPoint(0, by),
                                          Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False))

    try:
        window.resize(1000, 640)
        window.show()
        window.build_all_pages()
        app.processEvents()
        sliders = 0
        for path, binding in window.bindings.items():
            for widget in binding.widgets:
                widget.setEnabled(True)
                if isinstance(widget, QSlider):
                    sliders += 1
                    if widget.maximum() < 2:  # (Builders to use, before the village data says how many there are)
                        widget.setRange(0, 5)
                    widget.setValue((widget.minimum() + widget.maximum()) // 2)  # (room both ways)
                    before = widget.value()
                    for by in (120, -120, -120):
                        turn(widget, by)
                        assert widget.value() == before, path
                else:
                    before = binding.get()
                    for by in (120, -120, -120):
                        turn(widget, by)
                        assert binding.get() == before, path
        assert sliders >= 4

        window.go_to_setting("attack.troop_speed")  # (in a fold: opened)
        _pump(app, 2)
        slider = window.bindings["attack.troop_speed"].widgets[0]
        bar, before = _page_of(slider).verticalScrollBar(), slider.value()
        for by in (-120, 120):  # sent as a mouse does: it reaches the page behind the slider
            middle = slider.mapTo(window, slider.rect().center())
            assert slider.isVisible() and window.childAt(middle) in (slider, *slider.children())
            at = bar.value()
            QTest.wheelEvent(window.windowHandle(), QPointF(middle), QPoint(0, by))
            _pump(app, 0.1)
            assert (bar.value() - at) * by < 0  # over a slider too, the page turns
            assert slider.value() == before
    finally:
        window.close()


@pytest.mark.parametrize("moving", [True, False])
def test_the_side_bar_opens_and_closes_gently_or_at_once(app, tmp_path, monkeypatch, moving):
    from farmbot import motion
    from farmbot.gui import FarmbotWindow

    monkeypatch.setattr(motion, "enabled", lambda: moving)
    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show()
        _pump(app, 0.3)
        panel = window.navigationInterface.panel
        item = panel.items["history"].widget
        button, full = panel.menuButton, item.width()
        assert panel.width() == 200 and full > 150

        button.click()
        if not moving:
            _pump(app, 0.05)
            assert panel.width() == 48 and item.isCompacted
            button.click()
            _pump(app, 0.05)
            assert panel.width() == 200 and item.width() == full and item.darkTextColor.alpha() == 255
            return
        ani = panel.expandAni
        ani.pause()  # (looked at where it is, however busy the PC)
        ani.setCurrentTime(ani.duration() // 10)
        assert 170 < panel.width() < 200  # setting off gently, not a third of the way at once
        ani.setCurrentTime(ani.duration() // 3)
        part_way = panel.width()
        assert 48 < part_way < 200 and item.width() < full and item.darkTextColor.alpha() < 255
        ani.resume()
        button.click()  # changed their mind: it opens again from where it is
        assert ani.property("expand") and abs(ani.startValue().width() - part_way) <= 20
        _pump(app, 0.8)
        assert panel.width() == 200 and item.width() == full and item.darkTextColor.alpha() == 255
        button.click()
        _pump(app, 0.8)
        assert panel.width() == 48 and item.isCompacted
        window._dock_side_bar()  # opened at once (Ctrl+F): its names are there
        assert panel.width() == 200 and item.width() == full and item.darkTextColor.alpha() == 255
    finally:
        window.close()


def test_open_sections_have_colours_of_their_own(app, tmp_path):
    from farmbot import gui, look
    from farmbot.gui import FarmbotWindow, FoldCard, _outer_fold, _page_of

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show()
        window.build_all_pages()
        beside = {}
        folds = window.findChildren(FoldCard)
        for fold in folds:
            fold.fill_now()
        for fold in sorted(folds, key=lambda f: _outer_fold(f) is not None):  # (an outer one is open first)
            fold.setExpand(True)
            outer = _outer_fold(fold)
            assert fold.inner == (outer is not None), gui.card_title(fold)
            beside.setdefault(outer or _page_of(fold), []).append(fold.colour % len(look.SECTIONS))
            if outer is not None:
                assert fold.colour % len(look.SECTIONS) != outer.colour % len(look.SECTIONS)
        assert any(isinstance(holder, FoldCard) for holder in beside)
        for colours in beside.values():
            assert len(set(colours)) == len(colours)
    finally:
        window.close()


def test_an_open_section_is_drawn_so_and_a_closed_one_is_not(app, tmp_path):
    from farmbot import look
    from farmbot.gui import FarmbotWindow

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))

    def title_row(fold):
        return fold.card.grab().toImage().pixelColor(fold.card.width() // 2, 8).name()

    try:
        window.show()
        window.show_page("Home village", "army")
        _pump(app, 0.3)
        body = window.pages["Home village"].tab_pages["army"]
        one, two = (f for f in body.findChildren(type(window.more_battle)) if f.isVisible())
        closed = title_row(one)
        for fold in (one, two):
            fold.setExpand(True)
        _pump(app, 0.8)
        assert len({closed, title_row(one), title_row(two)}) == 3
        side = one.viewport().grab().toImage().pixelColor(look.SECTION_IN + 1, 60)
        assert side.name() == look.SECTIONS[one.colour].of(_dark()).name()
        one.setExpand(False)
        _pump(app, 0.8)
        assert title_row(one) == closed
    finally:
        window.close()


def _dark():
    from qfluentwidgets import isDarkTheme

    return isDarkTheme()


@pytest.mark.parametrize("dark", [True, False])
def test_help_text_reads_well_on_an_open_sections_title(dark):
    from farmbot import look

    def light(colour):
        parts = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
                 for c in (colour.redF(), colour.greenF(), colour.blueF())]
        return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]

    for colour in range(len(look.SECTIONS)):
        for inner in (True, False):
            behind = look.section_title(colour, inner, dark)
            high, low = sorted((light(look.MUTED.of(dark)), light(behind)), reverse=True)
            assert (high + 0.05) / (low + 0.05) >= 4.5, (colour, inner)


@pytest.mark.parametrize("moving", [True, False])
def test_what_take_breaks_brings_in_is_centred(app, tmp_path, monkeypatch, moving):
    from PySide6.QtCore import QPoint

    from farmbot import motion
    from farmbot.gui import FarmbotWindow, _page_of

    monkeypatch.setattr(motion, "enabled", lambda: moving)
    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.resize(1000, 660)
        window.show()
        window.build_all_pages()
        window._set_value("schedule.enabled", True)  # (its hours show: the page is long enough to scroll)
        window.show_page("How it plays")
        _pump(app, 0.8)
        card = window.cards["schedule.breaks"]
        body = _page_of(card)
        body.verticalScrollBar().setValue(0)
        card.controls[0].setChecked(True)
        _pump(app, 1.0)
        last = window.cards["schedule.break_minutes_min"]
        top = card.mapTo(body.viewport(), QPoint(0, 0)).y()
        end = last.mapTo(body.viewport(), QPoint(0, last.height())).y()
        assert last.isVisible() and abs((top + end) / 2 - body.viewport().height() / 2) <= 2
    finally:
        window.close()


def test_whats_around_a_section_inside_another_moves_with_it(app, tmp_path):
    """At every step: its own title stays put, and the rows below are right
    under it. (They were placed frames later, and jumped about.)"""
    from farmbot.gui import FarmbotWindow, FoldCard, _outer_fold, _page_of

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.resize(1000, 660)
        window.show()
        window.build_all_pages()
        window._set_value("upgrade.enabled", True)
        window.show_page("Home village", "upgrades")
        _pump(app, 0.8)
        inner = next(f for f in window.findChildren(FoldCard) if _outer_fold(f) is not None and f.isEnabled())
        outer, body = _outer_fold(inner), _page_of(inner)
        outer.setExpand(True)
        _pump(app, 0.8)
        rows = outer.viewLayout
        below = next(w for n in range(rows.indexOf(inner) + 1, rows.count())
                     if (w := rows.itemAt(n).widget()) is not None and not w.isHidden())
        top, off, steps = inner.y(), [], []

        def look_at(*_) -> None:
            steps.append(inner.height())
            right = (inner.y() == top and below.y() == inner.y() + inner.height()
                     and outer.height() == outer.card.height() + outer.view.height()
                     and body.verticalScrollBar().maximum() == body.widget().height() - body.viewport().height())
            if not right:
                off.append((inner.y(), inner.height(), below.y(), outer.height(), outer.view.height()))

        inner.expandAni.valueChanged.connect(look_at)
        for opened in (True, False):
            steps.clear()
            inner.toggleExpand()
            _pump(app, 1.0)
            assert inner.isExpand is opened and len(steps) > 3
        assert not off
    finally:
        window.close()


def test_whats_below_take_breaks_doesnt_bounce_as_it_closes(app, tmp_path):
    """Scrolled to the page's end, what's below stays put until the page
    can't scroll any more, then goes up: never down and up again."""
    from PySide6.QtCore import QPoint

    from farmbot import gui
    from farmbot.gui import FarmbotWindow, Roll, _page_of

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    step = Roll.step
    try:
        window.resize(1000, 660)
        window.show()
        window.build_all_pages()
        window._set_value("schedule.enabled", True)
        window._set_value("schedule.breaks", True)
        window.show_page("How it plays")
        _pump(app, 1.0)
        card = window.cards["schedule.breaks"]
        body, group = _page_of(card), card.parentWidget()
        bar = body.verticalScrollBar()
        bar.setValue(bar.maximum())
        ends = []

        def stepped(self, x: float) -> None:
            step(self, x)
            ends.append((bar.value(), bar.maximum(), body.widget().height() - body.viewport().height(),
                         group.mapTo(body.viewport(), QPoint(0, group.height())).y()))

        gui.Roll.step = stepped
        card.controls[0].setChecked(False)
        _pump(app, 1.0)
        assert len(ends) > 3 and all(most == long for _, most, long, _ in ends)  # (its length, at once)
        still = [y for value, most, _, y in ends if most > body.END_ROOM]
        assert max(still, default=0) - min(still, default=0) <= 1
    finally:
        gui.Roll.step = step
        window.close()


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_what_moves_is_drawn_from_a_picture_that_looks_the_same(app, tmp_path, monkeypatch, theme):
    """Drawing the settings anew took too long for every frame. The page's
    picture stands in for them while a section or a switch's settings open
    and close, and is gone after."""
    from PySide6.QtCore import QEvent, QObject
    from PySide6.QtGui import QImage

    from farmbot.gui import FarmbotWindow, FoldCard, _outer_fold, _page_of

    from farmbot import onboarding

    (tmp_path / "farmbot.toml").write_text(f'[bot]\ntheme = "{theme}"\n', encoding="utf-8")
    # No pop-up: it dims the window, a little more in each picture taken.
    monkeypatch.setattr(onboarding, "start_if_new", lambda *_: False)
    monkeypatch.setattr(FarmbotWindow, "_whats_new", lambda self, *a, **k: None, raising=False)
    monkeypatch.setattr(FarmbotWindow, "_after_update", lambda self, *a, **k: None, raising=False)
    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))

    def pixels() -> tuple[QImage, list[bytes]]:
        image = window.grab().toImage().convertToFormat(QImage.Format_RGB32)
        size = image.bytesPerLine()
        raw = bytes(image.constBits())
        return image, [raw[y * size:(y + 1) * size] for y in range(image.height())]

    class Drawn(QObject):
        times = 0

        def eventFilter(self, _obj, event) -> bool:  # noqa: N802 (Qt's name)
            self.times += event.type() == QEvent.Paint
            return False

    def moves(body, click) -> None:
        """One movement: its rows of pixels that differ from the settings' own, when all of it shows."""
        click()
        slide = body.slide
        assert slide is not None and slide.isVisible()
        full = sum(cut.height for cut in slide.cuts)
        if sum(cut.showing() for cut in slide.cuts) == full:
            _, pictured = pixels()
            slide.hide()
            _, real = pixels()
            slide.show()
            assert sum(a != b for a, b in zip(pictured, real)) <= 2
        app.processEvents()
        other.times = 0
        while body.slide is not None:
            _pump(app, 0.01)
            assert body.slide is None or other.times == 0  # (nothing under the picture is drawn)
        assert body.widget().isVisible()

    try:
        window.resize(1000, 660)
        window.show()
        window.build_all_pages()
        window._set_value("upgrade.enabled", True)
        window._set_value("schedule.enabled", True)
        window.show_page("Home village", "upgrades")
        _pump(app, 0.8)
        inner = next(f for f in window.findChildren(FoldCard) if _outer_fold(f) is not None and f.isEnabled())
        outer, body = _outer_fold(inner), _page_of(inner)
        other = Drawn()
        for fold in (outer, inner, inner, outer):
            moves(body, fold.toggleExpand)
        window.show_page("How it plays")
        _pump(app, 0.5)
        card = window.cards["schedule.breaks"]
        body = _page_of(card)
        window.cards["schedule.enabled"].installEventFilter(other)
        for on in (True, False):
            moves(body, lambda on=on: card.controls[0].setChecked(on))
    finally:
        window.close()


def test_a_section_turned_back_part_way_keeps_its_picture(app, tmp_path):
    from farmbot.gui import FarmbotWindow, FoldCard, _page_of

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.resize(1000, 660)
        window.show()
        window.show_page("Home village", "army")
        _pump(app, 0.5)
        fold = next(f for f in window.findChildren(FoldCard) if f.isVisible() and f.isEnabled() and f.fill is None)
        body = _page_of(fold)
        fold.toggleExpand()
        _pump(app, 0.12)
        slide, tall = body.slide, fold.height()
        assert slide is not None
        fold.toggleExpand()
        assert body.slide is slide and abs(fold.height() - tall) <= 2
        _pump(app, 0.8)
        assert body.slide is None and fold.height() == fold.card.height()
        # Wheeled past what was pictured, or the window resized: the settings show themselves again.
        fold.toggleExpand()
        window.resize(1040, 700)
        _pump(app, 0.02)
        assert body.slide is None
        _pump(app, 0.8)
        assert fold.isExpand and fold.height() > fold.card.height()
    finally:
        window.close()


@pytest.mark.parametrize("part", [0.5, 1.0])
def test_closing_a_section_doesnt_make_the_scroll_bar_jump(app, tmp_path, part):
    """The page was thrown to its closed length at the click, then came back:
    the bar leapt up and slid down. It goes straight to its place."""
    from farmbot.gui import FarmbotWindow, FoldCard, _outer_fold, _page_of

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.resize(1000, 660)
        window.show()
        window.build_all_pages()
        window._set_value("upgrade.enabled", True)
        window.show_page("Home village", "upgrades")
        _pump(app, 0.8)
        inner = next(f for f in window.findChildren(FoldCard) if _outer_fold(f) is not None and f.isEnabled())
        outer, body = _outer_fold(inner), _page_of(inner)
        bar, handle = body.verticalScrollBar(), body.delegate.vScrollBar.handle
        for fold in (outer, inner):
            fold.toggleExpand()
            _pump(app, 0.8)
        for fold in (inner, outer):
            bar.setValue(round(bar.maximum() * part))
            _pump(app, 0.05)
            was, thumb = bar.value(), handle.y()
            fold.toggleExpand()
            assert bar.value() == was and abs(handle.y() - thumb) <= 1
            tops, seen = [thumb], 0
            while body.slide is not None:
                seen += 1
                tops.append(handle.y())
                _pump(app, 0.01)
            tops.append(handle.y())
            assert seen > 5  # (pictured all the way)
            moves = [b - a for a, b in zip(tops, tops[1:])]
            assert min(moves) >= 0 or max(moves) <= 0, tops
            assert abs(moves[-1]) <= 4  # (and it's at its place by then)
    finally:
        window.close()


def test_moving_with_the_keyboard_shows_where_it_is(app, tmp_path):
    from farmbot.gui import FarmbotWindow
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show()
        window.activateWindow()
        window.show_page("Home village", "army")
        _pump(app, 0.1)
        box = window.bindings["attack.recipe"].widgets[0]
        box.setFocus()
        assert window._ring is None  # not by the keyboard: nothing drawn
        QTest.keyClick(box, Qt.Key_Tab)
        ring = window._ring
        assert ring is not None and ring.isVisible() and ring.on is app.focusWidget()
        QTest.mouseClick(window.cards["attack.recipe"], Qt.LeftButton, pos=QPoint(60, 10))
        assert not ring.isVisible()
    finally:
        window.close()


def test_the_window_animates_unless_animations_are_off(app, monkeypatch):
    from farmbot import fluent, motion

    monkeypatch.setattr(motion, "enabled", lambda: False)
    seen, done = [], []
    motion.run(seen.append, motion.MOVE, lambda: done.append(1))
    assert seen[-1:] == [1.0] and done == [1]  # at its end at once
    knob = fluent._Animation()
    knob.setDuration(200)
    knob.start()
    assert knob.duration() == 1
    monkeypatch.setattr(motion, "enabled", lambda: True)
    knob.start()
    assert knob.duration() == 200


@pytest.mark.parametrize("moving", [True, False])
def test_the_wheel_and_folds_work_with_animations_on_or_off(app, tmp_path, monkeypatch, moving):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent

    from farmbot import motion
    from farmbot.gui import FarmbotWindow

    monkeypatch.setattr(motion, "enabled", lambda: moving)
    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show()
        window.show_page("Home village", "army")
        body = window.pages["Home village"].tab_pages["army"]
        fold = window.more_battle.__class__
        first = next(f for f in body.findChildren(fold) if f.isVisible())
        first.toggleExpand()
        first_inside = first.scrollWidget
        for _ in range(60):
            _pump(app, 0.01)
        assert first.isExpand and first.height() > first.card.height() + 100 and first_inside.isVisible()
        bar = body.verticalScrollBar()
        turn = QWheelEvent(QPointF(20, 20), QPointF(20, 20), QPoint(), QPoint(0, -120), Qt.NoButton, Qt.NoModifier,
                           Qt.NoScrollPhase, False)
        app.sendEvent(body.viewport(), turn)
        _pump(app, 0.4)
        assert bar.value() > 50
        first.toggleExpand()
        _pump(app, 0.02)
        first.toggleExpand()  # changed their mind part-way: it goes back from where it is
        _pump(app, 0.5)
        assert first.isExpand and first.height() > first.card.height() + 100
        first.toggleExpand()
        _pump(app, 0.5)
        assert not first.isExpand and first.height() == first.card.height()
    finally:
        window.close()


def _in_full_view(body, *widgets):
    """Whether all of them show, or (taller than the window) they do from their top on."""
    from PySide6.QtCore import QPoint

    tops = [w.mapTo(body.viewport(), QPoint(0, 0)).y() for w in widgets]
    ends = [w.mapTo(body.viewport(), QPoint(0, w.height())).y() for w in widgets]
    return min(tops) >= 0 and (max(ends) <= body.viewport().height() or min(tops) <= body.FOLLOW_ROOM)


def _at_the_bottom(body, card):
    """Scroll until ``card`` is the last thing in view."""
    from PySide6.QtCore import QPoint

    end = card.mapTo(body.widget(), QPoint(0, card.height())).y()
    body.verticalScrollBar().setValue(end - body.viewport().height() + 2)


@pytest.mark.parametrize("moving", [True, False])
def test_what_opens_at_the_bottom_of_a_page_is_scrolled_into_view(app, tmp_path, monkeypatch, moving):
    from farmbot import motion
    from farmbot.gui import FarmbotWindow, FoldCard, card_title

    monkeypatch.setattr(motion, "enabled", lambda: moving)
    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.resize(1000, 700)
        window.show()
        window.show_page("Home village", "village")
        body = window.pages["Home village"].tab_pages["village"]
        _pump(app, 0.2)
        fold = next(f for f in body.findChildren(FoldCard) if card_title(f) == "What it reads from the game")
        _at_the_bottom(body, fold)
        _pump(app, 0.05)
        fold.toggleExpand()
        _pump(app, 0.8)
        assert fold.isExpand and _in_full_view(body, fold)
        # A switch brings settings in: they do too, and the switch stays in view with them.
        window.show_page("Home village", "upgrades")
        body = window.pages["Home village"].tab_pages["upgrades"]
        switch, brought = window.cards["walls.enabled"], window.cards["walls.keep_elixir"]
        _pump(app, 0.2)
        _at_the_bottom(body, switch)
        switch.controls[0].setChecked(True)
        _pump(app, 0.8)
        assert not brought.isHidden() and brought.height() >= 70 and _in_full_view(body, switch, brought)
    finally:
        window.close()


def test_settings_a_switch_brings_in_unroll_and_turn_round_part_way(app, tmp_path, monkeypatch):
    from farmbot import motion
    from farmbot.gui import FarmbotWindow

    monkeypatch.setattr(motion, "enabled", lambda: True)
    monkeypatch.setattr(motion, "travel", lambda px: 400)  # (slow enough to catch on a busy PC)
    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show()
        window.show_page("Home village", "upgrades")
        _pump(app, 0.2)
        switch, card = window.cards["walls.enabled"].controls[0], window.cards["walls.keep_gold"]
        assert card.isHidden()
        switch.setChecked(True)
        assert not card.isHidden() and card.height() == 0  # (from nothing, not all there at once)
        for _ in range(100):  # (its first frame: a fixed wait missed it on a busy PC)
            _pump(app, 0.02)
            if card.height():
                break
        part_way = card.height()
        assert 0 < part_way
        switch.setChecked(False)
        assert card.height() <= part_way + 1 and not card.isHidden()  # from where it was
        _pump(app, 0.9)
        assert card.isHidden() and card.roll is None
        switch.setChecked(True)
        _pump(app, 0.9)
        assert not card.isHidden() and card.height() >= 70 and card.roll is None and card.layout().isEnabled()
    finally:
        window.close()


def test_the_wheel_stops_a_page_following_what_opens(app, tmp_path, monkeypatch):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent

    from farmbot import motion
    from farmbot.gui import FarmbotWindow

    monkeypatch.setattr(motion, "enabled", lambda: True)
    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.resize(1000, 700)
        window.show()
        window.show_page("Home village", "army")
        body = window.pages["Home village"].tab_pages["army"]
        _pump(app, 0.2)
        body.follow(window.more_battle)
        body.widget().setMinimumHeight(3000)
        _pump(app, 0.1)
        turn = QWheelEvent(QPointF(20, 20), QPointF(20, 20), QPoint(), QPoint(0, -120), Qt.NoButton, Qt.NoModifier,
                           Qt.NoScrollPhase, False)
        app.sendEvent(body.viewport(), turn)
        assert body._opening is None
    finally:
        window.close()


@pytest.mark.parametrize("moving", [True, False])
def test_another_time_in_the_history_fades_in_and_leaves_nothing_behind(app, tmp_path, monkeypatch, moving):
    from datetime import datetime, timedelta

    from farmbot import history, history_view, motion
    from farmbot.gui import FarmbotWindow
    from farmbot.tasks.search import Loot

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(motion, "enabled", lambda: moving)
    base = Loot(1_000_000, 1_000_000, 10_000)
    for days in (0, 3, 12):
        history.append(tmp_path / "attacks.csv", history.AttackRecord(
            datetime.now() - timedelta(days=days), Loot(500_000, 400_000, 3_000), base,
            Loot(1_300_000, 1_200_000, 12_000), 0.5, 3, 2, 80, "Ava"))
    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show()
        window.show_page("History")
        _pump(app, 0.3)
        view, bars = window.history_page.viewport(), window.history_bars["gold"]
        window.history_period.set("month")
        window._pick_history_period()
        assert window.history_value["attacks"].text() == "3"
        assert (bars.grown < 1) == moving and any(v.isVisible() for v in view.findChildren(history_view.Veil)) == moving
        _pump(app, 0.8)
        assert bars.grown == 1 and not any(v.isVisible() for v in view.findChildren(history_view.Veil))
    finally:
        window.close()


def test_the_browser_page_gets_every_account(app, tmp_path, monkeypatch):
    import json
    import time
    from datetime import datetime

    from farmbot import accounts, history, instances, townhall, web
    from farmbot.config import Config
    from farmbot.gui import FarmbotWindow
    from farmbot.tasks.search import Loot

    monkeypatch.setattr(instances, "ROOT", tmp_path)
    (tmp_path / "farmbot.toml").write_text('[profiles]\nactive = "Ava"\nswitch_list = ["Ava", "Max"]\n', encoding="utf-8")
    for name in ("Ava", "Max"):  # (an account whose settings are gone isn't the one in use)
        accounts.Profiles(tmp_path / "profiles").save(name, Config())
    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    window.config.bot.history = str(tmp_path / "attacks.csv")
    now = int(time.time())
    townhall.save(window.profiles.village_path("Max"), json.dumps({"timestamp": now, "buildings": [
        {"data": 1000001, "lvl": 9, "cnt": 1}, {"data": 1000015, "lvl": 1, "cnt": 5},
        {"data": 1000009, "lvl": 8, "cnt": 1, "timer": 7300}]}), "2026-12-23")
    for name, gold in (("Ava", 500_000), ("Max", 200_000)):
        history.append(instances.resolve(window.config, window.config.bot.history), history.AttackRecord(
            time=datetime.now(), target=Loot(gold, 1, 1), before=Loot(0, 0, 0), after=Loot(gold, 1, 1), account=name))
    snap = window._web_snapshot()
    ava, max_ = snap["people"]
    assert (ava["name"], ava["loot"]["gold"], ava["playing"], ava["village"]) == ("Ava", 500_000, [1], None)
    assert (max_["name"], max_["loot"]["gold"], max_["also"]) == ("Max", 200_000, [(1, "Ava")])
    assert snap["loot"]["gold"] == 700_000 and "version" not in snap
    assert max_["village"]["groups"][0]["jobs"][0]["name"] == "Archer Tower"
    page = web.render(json.loads(json.dumps(snap)), account="Max")  # (/api gives the same as JSON)
    assert "Archer Tower" in page and "1 of 5 busy" in page


def test_the_window_shows_what_it_learned_and_undoes_it(app, tmp_path, monkeypatch):
    from farmbot import gui, tuner
    from farmbot.tunerparts import words

    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show_page("Home village", "attacking")
        window.build_all_pages()
        assert window.learned_card.hidden_for  # (off: only the switch shows)
        window._set_value("bot.learn_attacks", True)
        assert window.config.bot.learn_attacks or window._autosave() and window.config.bot.learn_attacks
        assert not window.learned_card.hidden_for
        assert window.learned_card.contentLabel.text() == words.waiting()
        assert not window.unlearn_button.isEnabled()

        path, state = window._learned_file(), tuner.load(None)
        state.update(army={"units": {"dragon": 15}, "spells": {}, "heroes": [], "unknown": 0}, town_hall=13)
        setup = tuner._setup(state, window.config, "farm")
        setup["wins"] = [{"knob": "waves", "value": 2, "was": 1, "gain": 0.12, "at": 1.0}]
        setup["done"] = {"waves=2": {"outcome": "better", "battles": 200}}
        tuner._save(path, state)
        window._show_learned()
        assert "troops in 2 waves does better, about 12% more loot an hour" in window.learned_card.contentLabel.text()
        undo = []
        monkeypatch.setattr(gui, "undo_notice", lambda title, back, parent: undo.append(back))
        window.unlearn_button.click()
        assert "2 waves" not in window.learned_card.contentLabel.text() and not window.unlearn_button.isEnabled()
        undo[0]()
        assert window.unlearn_button.isEnabled()
        window._forget_learned()
        assert window.learned_card.contentLabel.text() == words.waiting()
    finally:
        window.close()
