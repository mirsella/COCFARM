"""A settings tab left half made (they're made ahead a piece at a time, and wait while the mouse moves) when the
account or mode changes: the new one's settings are kept, not the ones the tab was begun with."""

import pytest

pytest.importorskip("PySide6")

from farmbot.config import Config, load_config, save_config  # noqa: E402


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def half_make(w, path):
    """The tab holding ``path`` left half made."""
    from farmbot import skeleton

    w._maker.stop()
    name, tab = skeleton.measured()["where"][path]
    w._page_frame(name)
    page = w.pages[name]
    making = w._making_tab(page, tab)
    with w._half_made():
        while path not in w.bindings:
            w._step(making)
    assert path in w._pending
    return making


def window(monkeypatch, tmp_path, config):
    from farmbot.gui import FarmbotWindow

    monkeypatch.setattr(FarmbotWindow, "LAZY_PAGES", True)
    save_config(config, tmp_path / "farmbot.toml")
    return FarmbotWindow(str(tmp_path / "farmbot.toml"))


@pytest.mark.parametrize("path, first, then", [("attack.troop_speed", 2, 8), ("search.max_searches", 11, 77)])
def test_another_accounts_settings_arent_overwritten(app, tmp_path, monkeypatch, path, first, then):
    section, key = path.split(".")

    def having(value):
        config = Config()
        setattr(getattr(config, section), key, value)
        return config

    w = window(monkeypatch, tmp_path, having(first))
    w.profiles.save("Ava", having(first))
    w.profiles.save("Max", having(then))
    w._use_profile("Ava")
    making = half_make(w, path)
    w._use_profile("Max")
    assert w._value(path) == w.collect()[path] != str(first)
    w._make_all(making)
    w._changed()
    w.save_timer.stop()
    assert w._autosave()
    assert getattr(getattr(load_config(w.profiles.path("Max")), section), key) == then
    w._closing = True
    w.close()


def test_another_modes_settings_arent_overwritten(app, tmp_path, monkeypatch):
    config = Config()
    config.search.min_gold = 900_000
    w = window(monkeypatch, tmp_path, config)
    making = half_make(w, "search.min_dark")
    w._use_mode("Dark elixir")
    w._make_all(making)
    assert (w.config.search.min_dark, w.config.search.min_gold) == (3000, 0)
    w._closing = True
    w.close()
