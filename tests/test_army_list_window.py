"""The Army tab's list of armies in the real window, offscreen (farmbot/guiparts/army_list.py)."""

import json
import os
from datetime import date

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")
pytest.importorskip("qfluentwidgets")

from farmbot import army, armydata, armylist, instances, sharing, strategies  # noqa: E402
from farmbot.config import Config, load_config, save_config  # noqa: E402

BARB, ARCH, GIANT, DRAGON, EDRAG, RAGE = 4000000, 4000001, 4000003, 4000008, 4000059, 26000002
MINE, OTHER = [{"id": ARCH, "count": 20}], [{"id": GIANT, "count": 4}, {"id": RAGE, "count": 1}]
NONE = "None: leave the army as it is"


@pytest.fixture(scope="module")
def app():
    from farmbot.gui import create_app

    return create_app()


@pytest.fixture
def said(monkeypatch):
    """What the window's notices said."""
    from farmbot import gui

    out = []
    monkeypatch.setattr(gui, "notice", lambda icon, title, text, **k: out.append(f"{title}: {text}"))
    return out


@pytest.fixture
def make(app, tmp_path, monkeypatch, said):
    """The window made on ``tmp_path``'s settings, every page built."""
    from PySide6.QtCore import QEvent

    from farmbot.gui import FarmbotWindow

    monkeypatch.setattr(instances, "emulators", lambda: [])
    monkeypatch.setattr(instances, "choices", lambda cfg=None: [])
    monkeypatch.setattr(FarmbotWindow, "LAZY_PAGES", False)
    windows = []

    def made():
        windows.append(FarmbotWindow(str(tmp_path / "farmbot.toml")))
        return windows[-1]

    yield made
    for window in windows:
        window._closing = True
        window.close()
        window.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _items(window):
    return [window.army_choice.itemText(i) for i in range(window.army_choice.count())]


def _pick(window, label):
    window.army_choice.setCurrentIndex(_items(window).index(label))


def _list(tmp_path, armies=None, recipes=None):
    data = armylist.load(tmp_path / "armies.json")
    for name, entries in (armies or {}).items():
        armylist.add_army(data, name, entries)
    for profile, read in (recipes or {}).items():
        armylist.set_recipes(data, profile, read, [], date(2026, 12, 8))
    armylist.save(tmp_path / "armies.json", data)


def _village(window, town_hall, ids, space=None):
    """The account's village data: its Town Hall and what it has unlocked."""
    window.village_file(None).write_text(json.dumps({"read_on": "2026-12-07", "export": {
        "buildings": [{"data": 1000001, "lvl": town_hall}], "units": [{"data": i, "lvl": 1} for i in ids],
        "spells": [{"data": RAGE, "lvl": 1}], "siege_machines": [], "heroes": []}}), encoding="utf-8")
    if space:
        armydata.save(window.army_file(None), space=space, today=date(2026, 12, 7))
    window._village_for = ()
    window._show_army()


def _confirm(monkeypatch, answer=True):
    from farmbot import gui

    asked = []

    class Button:
        def setText(self, text):
            asked[-1]["yes"] = text

    class Box:
        def __init__(self, title, text, parent):
            asked.append({"title": title, "text": text})
            self.yesButton = Button()

        def exec(self):
            return answer

    monkeypatch.setattr(gui, "Confirm", Box)
    return asked


def test_the_list_has_the_armies_the_recipes_and_the_built_in_ones(make, tmp_path):
    _list(tmp_path, {"Max": OTHER, "ava": MINE}, {"": [("Army 1", MINE, False), ("Army 2", None, True)],
                                                  "Kit": [("Kit's own", MINE, False)]})
    window = make()
    items = _items(window)
    assert items[:5] == [NONE, "ava", "Max", "Army 1 (in the game)", "Army 2 (in the game)"]
    assert all(item.endswith("(built-in)") for item in items[5:]) and len(items) == 5 + len(strategies.STRATEGIES)
    assert window.army_choice.currentIndex() == 0 and "left as it is" in window.army_card.contentLabel.text()
    assert window.rename_army_button.isHidden() and window.save_army_button.isHidden()


def test_picking_an_army_shows_whats_in_it_and_the_bot_uses_it(make, tmp_path):
    _list(tmp_path, {"Max": OTHER}, {"": [("Army 1", MINE, False), ("Army 2", None, True), ("Army 3", None, False)]})
    window = make()
    _pick(window, "Max")
    attack = window.config.attack
    assert (attack.army, attack.army_name, attack.recipe) == (OTHER, "Max", "")
    assert window.army_card.contentLabel.text() == "4 Giant; 1 Rage Spell"
    assert not window.rename_army_button.isHidden() and not window.delete_army_button.isHidden()
    assert "Built for you: Max" in window.army_row.contentLabel.text()
    _pick(window, "Army 1 (in the game)")
    assert window._autosave()
    kept = load_config(tmp_path / "farmbot.toml").attack
    assert (kept.army, kept.army_name, kept.recipe) == ([], "", "Army 1")
    assert window.army_card.contentLabel.text() == "20 Archer" and window.rename_army_button.isHidden()
    _pick(window, "Army 2 (in the game)")
    assert "couldn't be read" in window.army_card.contentLabel.text()
    _pick(window, "Army 3 (in the game)")
    assert "Not read yet" in window.army_card.contentLabel.text()
    _pick(window, NONE)
    assert window._autosave()
    kept = load_config(tmp_path / "farmbot.toml").attack
    assert (kept.army, kept.army_name, kept.recipe) == ([], "", "")


def test_a_built_in_strategys_army_is_picked_from_the_list_for_your_town_hall(make):
    window = make()
    _village(window, 9, [BARB, ARCH, GIANT, DRAGON], {"troop": 220, "spell": 6, "siege": 0})
    built_in = [item for item in _items(window) if item.endswith("(built-in)")]
    assert built_in == ["TH7-9 Farming: Barch (built-in)", "TH7-9 War: Mass Dragons (built-in)"]
    before = window.config.attack.placement
    _pick(window, built_in[1])
    attack = window.config.attack
    assert attack.army == [{"id": DRAGON, "count": 11}, {"id": RAGE, "count": 3}]
    assert strategies.bringing(attack).name == "TH7-9 War: Mass Dragons" and attack.placement == before  # (the army only)
    text = window.army_card.contentLabel.text()
    assert text.startswith("11 Dragon; 3 Rage Spell") and "Sized to your camps" in text
    _village(window, 9, [BARB, ARCH, GIANT])  # its Dragons not unlocked: not offered (and picked already: still shown)
    _pick(window, NONE)
    assert [i for i in _items(window) if "Mass Dragons" in i] == []


def test_the_army_you_had_can_be_picked_again(make):
    window = make()
    armydata.about_to_change(window.army_file(None), MINE, date(2026, 12, 7))
    window._show_army()
    assert _items(window)[1] == "The army you had before"
    _pick(window, "The army you had before")
    assert window.config.attack.army == MINE and window._autosave()
    assert window.army_choice.currentText() == "The army you had before"


def test_an_army_the_account_cant_take_is_said_and_stays_picked(make, tmp_path, said):
    _list(tmp_path, {"Max": [{"id": EDRAG, "count": 2}, {"id": ARCH, "count": 5}]})
    window = make()
    _pick(window, "Max")  # nothing known of the account yet: nothing to warn of
    assert said == []
    _pick(window, NONE)
    _village(window, 9, [ARCH], {"troop": 220, "spell": 6, "siege": 0})
    _pick(window, "Max")
    assert len(said) == 1 and "No Electro Dragon (troop)" in said[0]
    assert window.config.attack.army_name == "Max"
    _pick(window, NONE)
    window.army_file(None).unlink()  # its army space not seen yet: only what's known to be wrong is said
    _pick(window, "Max")
    assert "No Electro Dragon" in said[-1] and "hasn't" not in said[-1]


def test_switching_account_shows_only_its_own_recipes(make, tmp_path):
    _list(tmp_path, {"Farm": MINE}, {"Max": [("Army 1", MINE, False)], "Kit": [("Hogs", MINE, False)]})
    window = make()
    for name in ("Max", "Kit"):
        window.profiles.create(name, load_config(window.config_path))
    window._use_profile("Max")
    assert _items(window)[1:3] == ["Farm", "Army 1 (in the game)"] and "Hogs (in the game)" not in _items(window)
    _pick(window, "Army 1 (in the game)")
    window._use_profile("Kit")
    assert "Hogs (in the game)" in _items(window) and "Army 1 (in the game)" not in _items(window)
    assert window.army_choice.currentText() == NONE
    window._use_profile("Max")
    assert window.army_choice.currentText() == "Army 1 (in the game)"


def test_settings_from_before_the_list_show_picked(make, tmp_path):
    cfg = Config()
    cfg.attack.recipe = "Hogs"
    save_config(cfg, tmp_path / "farmbot.toml")
    window = make()
    assert window.army_choice.currentText() == "Hogs (in the game)" and window._autosave()
    assert load_config(tmp_path / "farmbot.toml").attack.recipe == "Hogs"
    cfg.attack.army = list(MINE)
    save_config(cfg, tmp_path / "farmbot.toml")
    window = make()
    assert window.army_choice.currentText() == "My army" and "Hogs (in the game)" in _items(window)
    assert window.config.attack.army == MINE


def test_pasting_an_army_code_adds_and_picks_it_under_a_free_name(make, tmp_path, monkeypatch, said):
    from PySide6.QtWidgets import QApplication

    _list(tmp_path, {"Kit's army": MINE})
    window = make()
    theirs = Config()
    theirs.attack.army, theirs.attack.waves = OTHER, 3
    mine = window.config.attack.waves
    for part in ("army", "attack"):  # (of an attack code too: its army alone)
        _pick(window, NONE)
        QApplication.clipboard().setText(sharing.make_code(theirs, part, "Kit's army"))
        asked = _confirm(monkeypatch, answer=False)
        window._paste_army_code()
        assert "4 Giant" in asked[0]["text"] and window.config.attack.army == []  # cancelled: nothing added
        asked = _confirm(monkeypatch)
        window._paste_army_code()
        assert asked[0]["title"] == 'Use the army "Kit\'s army"?'
        assert window.army_choice.currentText() == "Kit's army 2" and window.config.attack.army == OTHER
        assert window.config.attack.waves == mine
    assert set(armylist.load(tmp_path / "armies.json")["armies"]) == {"Kit's army", "Kit's army 2"}  # (once)
    for text, why in (("hello", "isn't a COCFARM share code"), (sharing.make_code(Config(), "attack"), "no army in it")):
        QApplication.clipboard().setText(text)
        window._paste_army_code()
        assert why in said[-1]


def test_copying_an_army_code_takes_the_picked_army_of_either_kind(make, tmp_path, said):
    from PySide6.QtWidgets import QApplication

    _list(tmp_path, {"Max": OTHER}, {"": [("Army 1", MINE, False), ("Army 3", None, False)]})
    window = make()
    for label, name, entries in (("Max", "Max", OTHER), ("Army 1 (in the game)", "Army 1", MINE)):
        _pick(window, label)
        window._copy_army_code()
        shared = sharing.read_code(QApplication.clipboard().text())
        assert shared.part == "army" and sharing.army_of(shared) == (name, entries)
    QApplication.clipboard().setText("kept")
    _pick(window, "Army 3 (in the game)")
    window._copy_army_code()
    assert "Read my saved recipes first" in said[-1]
    _pick(window, NONE)
    window._copy_army_code()
    assert "Pick an army first" in said[-1] and QApplication.clipboard().text() == "kept"


def test_an_army_in_a_loaded_attack_code_is_listed(make, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QApplication

    from farmbot import gui

    monkeypatch.setattr(gui.ReviewDialog, "exec", lambda self: True)
    window = make()
    theirs = Config()
    theirs.attack.army = OTHER
    QApplication.clipboard().setText(sharing.make_code(theirs, "attack", "Kit's hogs"))
    window._paste_share_code()
    assert window.army_choice.currentText() == "Kit's hogs" and window.config.attack.army == OTHER
    theirs.attack.army, theirs.attack.recipe = [], "Army 9"
    QApplication.clipboard().setText(sharing.make_code(theirs, "attack"))
    window._paste_share_code()
    assert window.army_choice.currentText() == "Army 9 (in the game)"


def test_an_unsaved_army_can_be_saved_renamed_deleted_and_brought_back(make, tmp_path, monkeypatch):
    from farmbot import gui

    undo = []
    monkeypatch.setattr(gui, "undo_notice", lambda title, back, parent: undo.append(back))
    window = make()
    window.config.attack.army, window.config.attack.army_name = list(OTHER), "Kit"  # (from a setup, say)
    window._show_army()
    assert window.army_choice.currentText() == "Unsaved army: Kit" and not window.save_army_button.isHidden()
    window._save_army()
    assert window.army_choice.currentText() == "Kit" and window.save_army_button.isHidden()

    class Name:
        def __init__(self, title, name, parent):
            from types import SimpleNamespace

            self.edit = SimpleNamespace(text=lambda: " War  hogs ")

        def exec(self):
            return True

    monkeypatch.setattr(gui, "NameDialog", Name)
    window._rename_army()
    assert window.army_choice.currentText() == "War hogs" and window.config.attack.army_name == "War hogs"
    window._delete_army()
    assert armylist.load(tmp_path / "armies.json")["armies"] == {}
    assert window.config.attack.army == OTHER and window.army_choice.currentText() == "Unsaved army: War hogs"
    undo[0]()
    assert window.army_choice.currentText() == "War hogs"


def test_reading_my_army_adds_it_once(make, tmp_path):
    window = make()
    window._take_army(list(MINE))
    window._take_army(list(MINE))
    assert window.army_choice.currentText() == "My army"
    window._take_army(list(OTHER))
    assert set(armylist.load(tmp_path / "armies.json")["armies"]) == {"My army", "My army 2"}


def _reads(window, monkeypatch, read, screen="HOME"):
    from farmbot import screens
    from farmbot.tasks import recipes

    monkeypatch.setattr(window, "_spawn", lambda target, *a: target(*a))
    monkeypatch.setattr(window, "_army_game", lambda: object())
    monkeypatch.setattr(screens, "identify", lambda g, refresh=True: screens.Screen[screen])
    monkeypatch.setattr(recipes, "read_recipes", read)


def test_reading_the_saved_recipes_lists_them_for_this_account(make, tmp_path, monkeypatch, said):
    _list(tmp_path, None, {"": [("Old", MINE, False)], "Kit": [("Kit's own", MINE, False)]})
    window = make()
    _pick(window, "Old (in the game)")
    _reads(window, monkeypatch, lambda game: [("Army 1", OTHER, False), ("Army 2", None, True)])
    window._read_my_recipes()
    window._poll()
    items = _items(window)
    assert items[1:4] == ["Army 1 (in the game)", "Army 2 (in the game)", "Old (in the game)"]
    assert window.army_choice.currentText() == "Old (in the game)"  # (still picked, though not found)
    assert "2 saved recipes" in said[-1] and "The troops of 1 couldn't be read" in said[-1]
    assert window.read_recipes_button.isEnabled() and not window._army_reading
    assert armylist.load(tmp_path / "armies.json")["recipes"]["Kit"]["list"] == [["Kit's own", MINE, False]]


def test_a_read_of_the_recipes_that_fails_changes_nothing(make, tmp_path, monkeypatch, said):
    _list(tmp_path, None, {"": [("Old", MINE, False)]})
    window = make()
    before = (tmp_path / "armies.json").read_bytes()
    _reads(window, monkeypatch, lambda game: None)
    window._read_my_recipes()
    window._poll()
    assert "couldn't be read" in said[-1]
    _reads(window, monkeypatch, lambda game: pytest.fail("read off the village"), screen="UNKNOWN")
    window._read_my_recipes()
    window._poll()
    assert "Start the game on this account first" in said[-1]
    assert (tmp_path / "armies.json").read_bytes() == before and window.read_recipes_button.isEnabled()


def test_reading_recipes_while_the_farm_runs_says_stop_it_first(make, monkeypatch, said):
    window = make()
    monkeypatch.setattr(window, "_running", lambda: True)
    monkeypatch.setattr(window, "_army_game", lambda: pytest.fail("the game is the farm's"))
    window._read_my_recipes()
    assert "Stop the farm first" in said[-1] and window.read_recipes_button.isEnabled()


def test_recipes_are_read_only_on_their_own_account(monkeypatch):
    from types import SimpleNamespace

    from farmbot import accounts, gui, screens
    from farmbot.tasks import recipes

    monkeypatch.setattr(screens, "identify", lambda g, refresh=True: screens.Screen.HOME)
    monkeypatch.setattr(recipes, "read_recipes", lambda g: pytest.fail("another account's recipes"))
    monkeypatch.setattr(accounts, "name_mask", lambda screen: np.zeros((10, 40), np.uint8))
    monkeypatch.setattr(accounts, "likeness", lambda a, b: 0.1)
    read, said = gui.FarmbotWindow._read_recipes_in(SimpleNamespace(screen=None), "Ava", np.zeros((10, 40), np.uint8))
    assert read is None and said == "The game is on another account: switch it to Ava first"


def test_loading_a_war_strategy_brings_its_army_but_never_over_one_you_picked(make, tmp_path, monkeypatch, said):
    from farmbot import gui

    shown = []
    monkeypatch.setattr(gui.ReviewDialog, "exec", lambda self: shown.append(self) or True)
    _list(tmp_path, {"Max": MINE})
    window = make()
    _village(window, 16, [BARB, ARCH, 4000053, 4000110], {"troop": 320, "spell": 11, "siege": 3})
    champion = "TH16-19 War: Champion charge Yetis"
    window.setup_name.setText(champion)
    window._load_setup()
    assert shown[0].use_army.isChecked() and window.config.attack.army_name == champion and window._autosave()
    assert window.config.attack.hero_walk == "champion" and window.army_choice.currentText() == f"{champion} (built-in)"
    assert "Make it in the game" not in said[-1]
    _pick(window, "Max")
    window._load_setup()
    assert not shown[1].use_army.isChecked() and window.config.attack.army == MINE
    # Its main troop not unlocked: its settings load, and the player is told to make the army.
    _village(window, 16, [BARB, ARCH], {"troop": 320, "spell": 11, "siege": 3})
    window.setup_name.setText("TH13-15 War: Queen walk and Yetis")
    window._load_setup()
    assert shown[2].use_army is None and "Make it in the game" in said[-1]


def test_switched_off_the_tab_is_as_it_was(make, tmp_path, monkeypatch):
    monkeypatch.setattr(army, "ENABLED", False)
    cfg = Config()
    cfg.attack.recipe, cfg.attack.army = "Hogs", list(MINE)
    save_config(cfg, tmp_path / "farmbot.toml")
    window = make()
    assert not hasattr(window, "army_choice") and window.bindings["attack.recipe"].get() == "Hogs"
    assert window.config.attack.army_name == "" and not (tmp_path / "armies.json").exists()
