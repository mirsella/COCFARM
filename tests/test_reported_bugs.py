"""Bugs from a list a player sent in (December 2026), each checked against the code first."""

import json
from datetime import datetime
from types import SimpleNamespace

import numpy as np
import pytest

from farmbot import accounts, advice, ai, aiadvice, armybar, history, instances, lootspots, playmodes, result, townhall
from farmbot import upgradable
from farmbot.armybar import Card
from farmbot.config import Config
from farmbot.tasks import attack
from farmbot.tasks import donate as D

NOW = 1_800_000_000


def test_what_an_account_had_nothing_of_isnt_held_against_the_next(tmp_path):
    import test_wakeup as wakeup_tests

    bot, *_ = wakeup_tests._bot(tmp_path, None)
    bot._claim = lambda name: None
    bot._account = "Ava"
    bot.game.empty_filters = {("home", "gold", "building"): 9e9}
    bot.game.equipment_next, bot.game.equipment_passed = 9e9, {"Giant Gauntlet": 9e9}
    bot._became("Max")
    assert (bot.game.empty_filters, bot.game.equipment_next, bot.game.equipment_passed) == ({}, 0.0, {})


def test_league_bonus_battles_go_round_the_whole_base():
    cfg = Config()
    cfg.attack.pair_sides = True
    assert attack.league_settings(cfg).attack.pair_sides is False and cfg.attack.pair_sides is True


# -- a troop bar of several screens ------------------------------------------
def _bar(monkeypatch, pages, at):
    """A bar whose screens show the heroes ``pages``, on screen ``at``; where it is, and the swipes made."""
    game = SimpleNamespace(bar_page=at)
    swipes = []

    def scroll(game, cfg, forward=True):
        swipes.append(forward)
        to = game.bar_page + (1 if forward else -1)
        if not 0 <= to < len(pages):
            return False
        game.bar_page = to
        return True

    monkeypatch.setattr(attack, "scroll_bar", scroll)
    monkeypatch.setattr(attack, "_placed_on_show", lambda game, cfg: list(pages[game.bar_page]))
    return game, swipes


@pytest.mark.parametrize("pages, at, swipes", [
    (["KQW", "", ""], 0, [False, False]),  # all three on the first of three screens (never looked at before)
    (["K", "QW", ""], 1, [False, False, True]),  # most on the second: back on to it
    (["", "KQW"], 1, []),  # all on show already
    (["KQ", "W"], 0, [False])])
def test_the_screen_with_the_most_heroes_is_found(monkeypatch, pages, at, swipes):
    game, made = _bar(monkeypatch, pages, len(pages) - 1)
    assert attack.heroes_on_show(game, Config(), 3) == list(pages[at])
    assert game.bar_page == at and made == swipes  # (their cards are tapped where they show now)


def test_filling_waits_until_every_unit_picked_was_looked_for(monkeypatch):
    """A picked unit that reached its number went out again as filling, before the others were paged to."""
    first = [SimpleNamespace(name="Giant", available=True, housing=5, x=0, y=0, center=(0, 0))]
    second = [SimpleNamespace(name="Wizard", available=True, housing=4, x=0, y=0, center=(1, 0))]
    game = SimpleNamespace(page=0, screen="s", taps=[], refresh=lambda: "s", wait=lambda *a, **k: None)
    game.tap = lambda x, y: game.taps.append(["Giant", "Wizard"][x])

    def on(game, rows, dy, to_end=False, back=False, win=None):
        if game.page:
            return None
        game.page = 1
        return "s"

    monkeypatch.setattr(D, "_title_on", lambda game, screen, win=None: 0)
    monkeypatch.setattr(D, "_uncovered", lambda game, screen, win=None: screen)
    monkeypatch.setattr(D, "went_through", lambda *a, **k: True)
    monkeypatch.setattr(D, "read_cards", lambda *a, **k: second if game.page else first)
    monkeypatch.setattr(D, "scroll_row", on)
    assert D._give(game, D.TROOP_ROWS, ["Giant", "Wizard"], True, None, 2, {"Giant": 1, "Wizard": 1}) == 2
    assert game.taps == ["Giant", "Wizard"]


# -- the village data ---------------------------------------------------------
def _village(*buildings):
    return townhall.parse(json.dumps({"timestamp": NOW, "buildings": [{"data": 1000001, "lvl": 14}, *buildings]}))


def test_an_upgrade_that_ended_leaves_the_building_to_upgrade_again(tmp_path):
    v = _village({"data": 1000008, "lvl": 15, "timer": 600}, {"data": 1000008, "lvl": 15, "timer": 90_000})
    path = tmp_path / "x.upgradable.json"
    upgradable.save(path, "buildings", v, {"Cannon"}, "2027-01-15")
    assert upgradable.left_to_start(path, v, "buildings", None, NOW + 60) == set()  # both under way
    assert upgradable.left_to_start(path, v, "buildings", None, NOW + 700) == {"Cannon"}  # one is done
    assert upgradable.left_to_start(path, v, "buildings", None, NOW + 99_000) == {"Cannon"}  # both are


def test_a_new_building_under_construction_hides_none_thats_behind():
    v = _village({"data": 1000008, "lvl": 17}, {"data": 1000008, "lvl": 15}, {"data": 1000008, "lvl": 0, "timer": 600})
    assert [(name, n) for name, n, _, _ in advice.behind(v, NOW)] == [("Cannon", 1)]


# -- files --------------------------------------------------------------------
def test_a_profiles_modes_go_with_it(tmp_path):
    kept = accounts.Profiles(tmp_path)
    kept.path("Ava").write_text("", encoding="utf-8")
    kept.modes_path("Ava").write_text("{}", encoding="utf-8")
    assert kept.modes_path("Ava").name == f"Ava.{playmodes.FILE}"
    kept.rename("Ava", "Max")
    assert kept.modes_path("Max").exists() and not kept.modes_path("Ava").exists()
    kept.delete("Max")
    assert not kept.modes_path("Max").exists()


def test_a_log_whose_header_cant_be_rewritten_is_kept_whole(tmp_path, monkeypatch):
    path = tmp_path / "attacks.csv"
    old = ",".join(history.COLUMNS[:5]) + "\r\n1,2,3,4,5\r\n"
    path.write_text(old, encoding="utf-8", newline="")

    def fails(*a):
        raise OSError("full")

    with monkeypatch.context() as m:
        m.setattr(history.os, "replace", fails)
        history._upgrade_header(path)
    assert path.read_text(encoding="utf-8").replace("\r", "") == old.replace("\r", "")
    assert [p.name for p in tmp_path.iterdir()] == ["attacks.csv"]
    history._upgrade_header(path)
    assert path.read_text(encoding="utf-8").splitlines() == [",".join(history.COLUMNS), "1,2,3,4,5"]


def test_a_garbled_number_in_the_log_isnt_loot():
    assert history._loot({"gained_gold": "--5", "gained_elixir": "2", "gained_dark": "0"}, "gained_") is None
    row = {"gained_gold": "-5", "gained_elixir": "2", "gained_dark": "0"}
    assert history._loot(row, "gained_").gold == -5


def test_ldplayers_settings_survive_a_write_that_fails(tmp_path, monkeypatch):
    from farmbot import ldplayer

    path = tmp_path / "leidian0.config"
    path.write_text('{"a": 1}', encoding="utf-8")
    install = SimpleNamespace(console="c", name="LDPlayer", config_file=lambda index: path)

    def fails(*a):
        raise OSError("in use")

    with monkeypatch.context() as m:
        m.setattr(ldplayer.os, "replace", fails)
        with pytest.raises(ldplayer.DeviceError):
            ldplayer._write(install, SimpleNamespace(index=0), {"b": 2}, lambda cmd: "")
    assert json.loads(path.read_text(encoding="utf-8")) == {"a": 1} and len(list(tmp_path.iterdir())) == 1
    ldplayer._write(install, SimpleNamespace(index=0), {"b": 2}, lambda cmd: "")
    assert json.loads(path.read_text(encoding="utf-8")) == {"a": 1, "b": 2}


# -- farms, and the AI ---------------------------------------------------------
def test_two_farms_never_claim_one_account_in_other_letters(monkeypatch):
    monkeypatch.setattr(instances, "accounts_playing", {2: "Main"})
    monkeypatch.setattr(instances, "current", lambda: 1)
    assert instances.claim_account("main") == 2


def test_a_model_that_couldnt_be_asked_about_is_asked_about_again(monkeypatch):
    monkeypatch.setattr(ai, "_THINKERS", {})
    answers = [ai.AIError("busy"), {"capabilities": ["thinking"]}]

    def call(*a, **k):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(ai, "_call", call)
    assert [ai.thinks("b", "m"), ai.thinks("b", "m"), ai.thinks("b", "m")] == [False, True, True]


def test_an_advisor_that_couldnt_start_isnt_busy_for_good():
    def fails(work):
        raise RuntimeError("can't start new thread")

    asked = SimpleNamespace(busy=False, asked_at=0, start=fails, asker=None, on_suggestion=None)
    with pytest.raises(RuntimeError):
        aiadvice.Adviser.ask_now(asked, "b", "m", "s", 1)
    assert asked.busy is False


# -- pictures too small, or points beside them ---------------------------------
def test_a_hero_with_a_sliver_of_health_isnt_down(monkeypatch):
    card = Card(0, 90, 0, 100, "single", 5.0)
    screen = np.zeros((200, 200, 3), np.uint8)
    monkeypatch.setattr(armybar, "is_spent", lambda *a: True)
    monkeypatch.setattr(armybar, "hero_bar", lambda *a: None)
    monkeypatch.setattr(armybar, "empty_bar", lambda *a: True)
    assert armybar.ability_state(screen, card, Config().bar) == "used"
    monkeypatch.setattr(armybar, "empty_bar", lambda *a: False)
    assert armybar.ability_state(screen, card, Config().bar) == "down"


def test_a_card_off_the_picture_has_no_bar():
    card, screen = Card(300, 390, 0, 100, "single", 5.0), np.zeros((200, 200, 3), np.uint8)
    assert armybar.hero_bar(screen, card) is None and armybar.empty_bar(screen, card) is False


def test_a_taught_spot_off_the_screen_is_left_out(monkeypatch):
    screen = np.zeros((100, 100, 3), np.uint8)
    monkeypatch.setattr(lootspots, "base_mask", lambda shape, outline: np.ones(shape[:2], np.uint8))
    found = lootspots.find(screen, [], taught=[(50, 50), (500, 50), (-3, 5)])
    assert [s.point for s in found if s.kind == "taught"] == [(50, 50)]


def test_no_stars_on_a_picture_too_small_for_them(monkeypatch):
    monkeypatch.setattr(result, "_overall_label", lambda screen, scale, inset: True)
    assert result.battle_stars(np.zeros((0, 860, 3), np.uint8)) is None


def test_the_rest_for_the_town_hall_ends_with_another_builders_job(tmp_path):
    """What that builder made can be upgraded further, or something new can be."""
    import test_village_data as village_tests

    data = json.loads(village_tests._upgrading(left=5 * 3600))
    data["buildings"].append({"data": 1000008, "lvl": 5, "timer": 1200})
    bot, cfg, round_, rests, *_ = village_tests._resting_bot(tmp_path, json.dumps(data))
    assert [round_(), round_(), round_()] == [False, False, True]
    assert rests == [1200 + 60]
    assert datetime.fromtimestamp(bot.village.town_hall_until) > bot._now()


@pytest.mark.parametrize("theme", ["LIGHT", "DARK"])
def test_account_names_follow_cocfarms_theme_not_windows(theme):
    """They took Windows' text colour: black on COCFARM's dark window with Windows on light."""
    from PySide6.QtGui import QColor, QPalette
    from PySide6.QtWidgets import QApplication
    from qfluentwidgets import StrongBodyLabel, Theme, setTheme

    from farmbot import gui, instances

    app = QApplication.instance() or gui.create_app()
    palette, windows = app.palette(), QPalette(app.palette())
    other = "#000000" if theme == "DARK" else "#ffffff"  # (Windows on the other one)
    windows.setColor(QPalette.WindowText, QColor(other))
    app.setPalette(windows)
    try:
        setTheme(Theme[theme])
        panel = SimpleNamespace(main=SimpleNamespace(config=Config()), _fold_button=gui.QWidget)
        header = gui.AccountsPanel._header(panel, "...", "Other accounts", 2, "account", "Accounts no farm plays now")
        spare = gui.SpareRow(SimpleNamespace(hub=None), instances.Choice("2", "2: Spare", "mumu"))
        for card in (header, spare):
            title = card.findChild(StrongBodyLabel)
            title.ensurePolished()
            assert title.palette().windowText().color().name() == ("#ffffff" if theme == "DARK" else "#000000")
            assert title.font().pixelSize() == 15
    finally:
        app.setPalette(palette)
        setTheme(Theme.LIGHT)
