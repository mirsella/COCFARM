"""The Farms page's limit field, in the real window offscreen."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("qfluentwidgets")


def test_the_limit_field_saves_checks_and_is_shared(tmp_path, monkeypatch):
    from farmbot import gui, instances
    from farmbot.config import Config, save_config

    monkeypatch.setattr(instances, "emulators", lambda: [])
    monkeypatch.setattr(instances, "choices", lambda cfg=None: [])
    app = gui.create_app()
    save_config(Config(), tmp_path / "farmbot.toml")
    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        page = window.farms_page
        assert page.maximum.text() == "0" and window.farm_queue.limit == 0
        page.maximum.setText("2")
        assert window.farm_queue.limit == 2 and instances.active_limit(tmp_path) == 2
        for bad in ["13", "", "-1", "two", "9" * 50]:
            page.maximum.setText(bad)
            assert window.farm_queue.limit == 2 and instances.active_limit(tmp_path) == 2
        window.farm_queue.set_limit(3)  # set in another farm's window
        page.refresh()
        assert page.maximum.text() == "3"
    finally:
        window.close()
        app.processEvents()


def test_switch_every_saves_checks_and_follows_the_switch(tmp_path, monkeypatch):
    from farmbot import gui, instances
    from farmbot.config import Config, save_config

    monkeypatch.setattr(instances, "emulators", lambda: [])
    monkeypatch.setattr(instances, "choices", lambda cfg=None: [])
    app = gui.create_app()
    save_config(Config(), tmp_path / "farmbot.toml")
    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        page = window.farms_page
        assert page.every.text() == "0" and page.every_card.isHidden()  # (switching off)
        page.switching.setChecked(True)
        assert not page.every_card.isHidden()
        page.every.setText("25")
        assert instances.switch_every(tmp_path) == 25
        for bad in ["1000", "-1", "ten"]:
            page.every.setText(bad)
            assert instances.switch_every(tmp_path) == 25
        instances.save_switch_every(7, tmp_path)  # set in another farm's window
        page.refresh()
        assert page.every.text() == "7"
        assert not page.every_builder_card.isHidden() and page.every_builder.text() == "0"
        page.every_builder.setText("4")
        page.every_builder.setText("-1")
        assert instances.switch_every_builder(tmp_path) == 4 and instances.switch_every(tmp_path) == 7
        page.switching.setChecked(False)
        assert page.every_builder_card.isHidden()
    finally:
        window.close()
        app.processEvents()


def test_accounts_can_be_left_to_you_with_profiles_made_by_hand(tmp_path, monkeypatch):
    # Discord suggestion: turn off telling accounts apart by name, and make profiles by hand.
    from farmbot import accounts, gui, instances
    from farmbot.config import Config, load_config, save_config

    monkeypatch.setattr(instances, "emulators", lambda: [])
    monkeypatch.setattr(instances, "choices", lambda cfg=None: [])
    app = gui.create_app()
    main = Config()
    main.profiles.default = "Ava"
    save_config(main, tmp_path / "farmbot.toml")
    ava = Config()
    ava.builder.collect_every = 7
    accounts.Profiles.beside(tmp_path / "farmbot.toml").create("Ava", ava)
    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        page = window.farms_page
        assert page.detect.isChecked() and instances.detect_accounts(tmp_path)  # on unless switched off
        page.switching.setChecked(True)
        page.detect.setChecked(False)
        assert not instances.detect_accounts(tmp_path)
        assert not page.switch_card.isEnabled() and page.every_card.isHidden()  # (switching needs it)
        monkeypatch.setattr(gui.NameDialog, "exec", lambda self: self.edit.setText("Max") or True)
        assert window.new_profile() == "Max"
        made = load_config(window.profiles.path("Max"))
        assert made.builder.collect_every == 7  # from the starred profile's settings
        assert window.new_profile() is None and window.profiles.names() == ["Ava", "Max"]  # (a name taken)
        page.detect.setChecked(True)
        assert page.switch_card.isEnabled() and not page.every_card.isHidden()
    finally:
        window.close()
        app.processEvents()


def test_telling_accounts_apart_is_kept_beside_the_farms(tmp_path):
    from farmbot import instances

    instances.save_detect_accounts(False, tmp_path)
    assert not instances.detect_accounts(tmp_path)
    instances.save_detect_accounts(True, tmp_path)
    assert instances.detect_accounts(tmp_path)
