"""COCFARM left running for days: what must not grow, or be done again, with each battle."""

import os
from datetime import datetime, timedelta

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("qfluentwidgets")

from farmbot import history
from farmbot.history import AttackRecord
from farmbot.tasks.search import Loot


@pytest.fixture(scope="module")
def app():
    from farmbot.gui import create_app

    return create_app()


@pytest.fixture(autouse=True)
def _no_emulators(monkeypatch):
    from farmbot import instances

    monkeypatch.setattr(instances, "emulators", lambda: [])
    monkeypatch.setattr(instances, "choices", lambda cfg=None: [])


def attack(when: datetime, account: str = "Ava", gold: int = 100) -> AttackRecord:
    before = Loot(1_000_000, 1_000_000, 10_000)
    after = Loot(before.gold + gold, before.elixir, before.dark)
    return AttackRecord(when, Loot(500_000, 400_000, 2_000), before, after,
                        searches=3, stars=2, damage=70, account=account)


def test_deleted_widgets_colours_are_let_go(app, monkeypatch):
    # The Builders card makes its rows again each minute: they piled up here, some 100 MB a day.
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QLabel, QWidget

    from farmbot.guiparts import looks

    monkeypatch.setattr(looks, "_TINTED", {})
    stays = looks.tint(QLabel("stays"), "#112233")
    for _ in range(400):
        box = QWidget()
        for _ in range(20):
            looks.tint(QLabel("row", box), "#445566")
        box.deleteLater()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert len(looks._TINTED) < 1100  # (of the 8,001 made)
    looks.tint(stays, "#abcdef")
    looks.retint()
    assert "#abcdef" in stays.styleSheet() and id(stays) in looks._TINTED  # (the ones in use are still coloured)


def test_after_an_attack_only_its_line_is_read(tmp_path, monkeypatch):
    path = tmp_path / "attacks.csv"
    now = datetime.now().replace(microsecond=0)
    for i in range(200, 0, -1):
        history.append(path, attack(now - timedelta(hours=8 * i), "Max" if i % 3 else "Ava", i))
    before = history.book(path)
    assert before.past.attacks and before.rows  # (some added up, some listed)
    parsed = []
    parse = history._parse
    monkeypatch.setattr(history, "_parse", lambda header, data: parsed.append(len(data)) or parse(header, data))
    counted = before.attacks
    for i in range(5):
        history.append(path, attack(now + timedelta(minutes=i), gold=1000 + i))
        book = history.book(path)
        assert book.attacks == counted + i + 1 and book.rows[-1].gained.gold == 1000 + i
    assert len(parsed) == 5 and max(parsed) < 200  # a line each time
    assert before.attacks == counted  # (what was given out before isn't changed)
    grown = history.book(path)
    history._BOOKS.clear()
    assert history.book(path) == grown  # the same as reading it all


def test_a_log_changed_by_hand_is_read_again(tmp_path):
    path = tmp_path / "attacks.csv"
    now = datetime.now().replace(microsecond=0)
    for i in range(20, 0, -1):
        history.append(path, attack(now - timedelta(minutes=i)))
    assert history.book(path).attacks == 20
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    more = [lines[-1]] * 9
    path.write_text("".join(lines[:5] + lines[8:] + more), encoding="utf-8", newline="")  # three out, nine in: longer
    assert history.book(path).attacks == 26
    with path.open("a", encoding="utf-8", newline="") as f:
        f.write(lines[-1].rstrip("\r\n"))  # (a line without its end yet)
    assert history.book(path).attacks == 27
    with path.open("a", encoding="utf-8", newline="") as f:
        f.write("\r\n" + lines[-1])
    assert history.book(path).attacks == 28
    history.append(path, attack(now - timedelta(days=200)))  # (the PC's clock was off)
    after = history.book(path)
    history._BOOKS.clear()
    assert after.attacks == 29 and after == history.book(path)


def test_a_days_total_counts_old_and_new_attacks(tmp_path):
    path = tmp_path / "attacks.csv"
    now = datetime.now().replace(microsecond=0, hour=12)
    old = now - timedelta(days=100)
    for when in (old, old, now, now, now):
        history.append(path, attack(when))
    assert history.totals_for(path, old.date()) == (2, Loot(200, 0, 0))
    assert history.totals_for(path, now.date()) == (3, Loot(300, 0, 0))
    assert history.totals_for(path, now.date() - timedelta(days=1)) == (0, Loot(0, 0, 0))


def test_the_history_page_is_filled_in_when_its_looked_at(app, tmp_path, monkeypatch):
    # With a year of attacks each filling-in takes a moment: not after every battle, unseen.
    from farmbot import instances
    from farmbot.gui import FarmbotWindow

    path = tmp_path / "farmbot.toml"
    path.write_text(f'[bot]\ncheck_updates = false\nhistory = "{(tmp_path / "attacks.csv").as_posix()}"\n',
                    encoding="utf-8")
    window = FarmbotWindow(str(path))
    try:
        window.show()
        window.show_page("Dashboard")
        app.processEvents()
        filled = []
        show = window._show_history
        monkeypatch.setattr(window, "_show_history", lambda: filled.append(1) or show())
        log = instances.resolve(window.config, window.config.bot.history)

        def one() -> None:
            record = attack(datetime.now())
            history.append(log, record)
            window.events.put(("attack", record))
            window._poll()

        one()
        one()
        assert not filled and window.stat_note["attacks"].text() == "Today: 2"  # (the Dashboard is kept up)
        window.show_page("History")
        app.processEvents()
        assert filled == [1] and window.history_value["attacks"].text() == "2"
        one()  # in view: at once
        assert len(filled) == 2 and window.history_value["attacks"].text() == "3"
        window.show_page("Dashboard")
        window.show_page("History")
        app.processEvents()
        assert len(filled) == 2  # nothing new: not again
    finally:
        window.close()


def test_the_rewards_pictures_dont_pile_up(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from farmbot.clangamesparts import rewards

    monkeypatch.setattr(rewards, "LOGS", tmp_path)
    mine = tmp_path / "clan_games_notes.png"  # (not one of the bot's: left alone)
    mine.write_bytes(b"x")
    for day in range(1, 29):
        (tmp_path / f"clan_games_202601{day:02}-120000_rewards.png").write_bytes(b"x")
    game = SimpleNamespace(refresh=lambda: np.zeros((4, 4, 3), np.uint8))
    rewards._save(game, "rewards")
    kept = sorted(p.name for p in tmp_path.glob("clan_games_2*.png"))
    assert len(kept) == 20 and mine.exists()
    assert kept[0] == "clan_games_20260110-120000_rewards.png" and "20260110" not in kept[-1]  # the oldest went


def test_the_log_report_skips_the_lines_that_say_nothing(monkeypatch):
    from types import SimpleNamespace

    from farmbot import logshare

    looked = []
    record = logshare._RECORD
    monkeypatch.setattr(logshare, "_RECORD",
                        SimpleNamespace(match=lambda line: looked.append(line) or record.match(line)))
    quiet = [f"2026-12-01 10:00:{i % 60:02},000 INFO    farmbot.bot: Attack #{i} done" for i in range(500)]
    assert logshare.names_in_log(quiet) == (set(), set())
    logshare.problems_section(quiet)
    assert len(looked) < 5  # (weeks of logs are a million lines)


def test_every_line_that_says_a_name_is_looked_at():
    # The log report skips the lines with none of these words: a pattern without one would let a name through.
    from farmbot import logshare

    for pattern in (*logshare._SAYS_NAMES, *logshare._SAYS_TITLES):
        assert any(word in pattern.pattern for word in logshare._SAYING), pattern.pattern
    quiet = [f"2026-12-01 10:00:{i % 60:02},000 INFO    farmbot.bot: Attack #{i} done" for i in range(50)]
    said = ["2026-12-01 10:01:00,000 INFO    farmbot.bot: Made profile Kit",
            "2026-12-02 10:01:00,000 ERROR   [farm 2] farmbot.bot: Cycle failed",
            "2026-12-02 10:02:00,000 INFO    farmbot.device: Connected to Blue at 127.0.0.1:5555"]
    assert logshare.names_in_log(quiet + said) == ({"Kit"}, {"Blue"})
    found = "\n".join(logshare.problems_section(quiet + said))
    assert "12-01 to 12-02" in found and "1x Cycle failed (12-02 10:01, farm 2)" in found


def test_the_ai_is_told_the_recent_attacks_without_reading_them_all(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from farmbot import aiadvice
    from farmbot.bot import Bot
    from farmbot.config import Config

    path = tmp_path / "attacks.csv"
    now = datetime.now().replace(microsecond=0)
    for i in range(60, 0, -1):
        history.append(path, attack(now - timedelta(days=5 * i)))
    history.append(path, attack(now, gold=777))
    monkeypatch.setattr(history, "read_all", lambda p: pytest.fail("the whole log was read"))
    cfg = Config()
    cfg.bot.history, cfg.profiles.active = str(path), "Ava"
    told = []
    monkeypatch.setattr(aiadvice, "describe", lambda *a: told.extend(a[5]) or "")
    bot = SimpleNamespace(config=cfg, village=None, _now=lambda: now, attacks=1, resources=None, attacks_today=1,
                          _daily_limit=0, _since_break=0)
    Bot._ai_state(bot)
    assert len(told) >= 5 and told[-1].gained.gold == 777


def test_a_window_closed_before_its_log_was_fitted_says_no_error(app, tmp_path, monkeypatch):
    """Changing the language in the tour makes the window again: the old
    one's waiting call found its log deleted."""
    import sys

    import shiboken6

    from farmbot.gui import FarmbotWindow

    path = tmp_path / "farmbot.toml"
    path.write_text("[bot]\ncheck_updates = false\n", encoding="utf-8")
    window = FarmbotWindow(str(path))
    app.processEvents()
    said = []
    monkeypatch.setattr(sys, "excepthook", lambda *exc: said.append(exc[1]))
    monkeypatch.setattr(sys, "unraisablehook", lambda u: said.append(u.exc_value))
    window._log_fit_due = False
    window._fit_log_soon()
    shiboken6.delete(window.log_view)
    app.processEvents()
    said_then = list(said)
    window.close()
    assert said_then == []
