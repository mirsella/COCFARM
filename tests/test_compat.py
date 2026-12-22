"""After a game update: the first home screen gets a look (farmbot/compat.py)."""

from datetime import datetime

from farmbot import compat
from farmbot.bot import Bot
from farmbot.config import Config
from farmbot.notify import Notifier

from farmbot.game import Game

from conftest import FakeClock, FakeDevice, blank_screen, fixture


def _game(vision, screen):
    clock = FakeClock()
    return Game(FakeDevice(lambda d: screen), vision, sleep=clock.sleep, clock=clock)


def test_the_version_is_kept_and_a_change_told(tmp_path):
    assert compat.changed(tmp_path, "19.32.4") is None  # (the first run: nothing to compare with)
    assert compat.changed(tmp_path, "19.32.4") is None
    assert compat.changed(tmp_path, "19.40.1") == "19.32.4"
    assert compat.changed(tmp_path, "19.40.1") == "19.32.4"  # (not kept until the home screen's looked at)
    compat.keep(tmp_path, "19.40.1")
    assert compat.changed(tmp_path, "19.40.1") is None
    assert compat.changed(tmp_path, None) is None
    (tmp_path / compat.FILE).write_text("not json", encoding="utf-8")
    assert compat.changed(tmp_path, "19.41.0") is None  # (a spoilt file: kept afresh)


def test_the_home_screen_looked_over(real_vision):
    assert compat.check_home(_game(real_vision, fixture("home.webp")), Config().regions) == []
    problems = compat.check_home(_game(real_vision, blank_screen()), Config().regions)
    assert any("Battle" in p for p in problems) and any("read" in p for p in problems)


def test_a_bad_look_is_told(real_vision):
    cfg = Config()
    cfg.notify.desktop, cfg.notify.on_critical_error = True, True
    shown = []
    game = _game(real_vision, blank_screen())
    bot = Bot(game, cfg, now=lambda: datetime(2026, 11, 29, 12, 0),
              notifier=Notifier(cfg.notify, background=False, desktop=lambda *a: shown.append(a)))
    bot._look_after_update()  # (no update: nothing looked at)
    assert shown == []
    bot._updated_from = ("19.32.4", "19.40.1")
    bot._look_after_update(home=False)  # (a news window open: next round)
    assert shown == []
    bot._look_after_update()
    assert shown and shown[0][0] == "The game updated: check COCFARM" and "19.40.1" in shown[0][1]
    bot._look_after_update()
    assert len(shown) == 1  # (once per update)


def test_the_version_kept_once_looked_at(real_vision, tmp_path):
    bot = Bot(_game(real_vision, fixture("home.webp")), Config(), now=lambda: datetime(2026, 11, 29, 12, 0))
    compat.keep(tmp_path, "19.32.4")
    bot._updated_from, bot._version_folder = ("19.32.4", "19.40.1"), tmp_path
    assert compat.changed(tmp_path, "19.40.1") == "19.32.4"
    bot._look_after_update()
    assert compat.changed(tmp_path, "19.40.1") is None
