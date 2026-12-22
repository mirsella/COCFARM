"""Modes: how an account plays (Farm, War, Ranked, Donate only...), saved
per account with its army, attack and search settings and what it does,
picked on the Dashboard; war and ranked battles can be fought with one."""

import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from farmbot import accounts, playmodes, strategies
from farmbot import bot as botmodule
from farmbot.bot import Bot
from farmbot.config import Config


def _config() -> Config:
    cfg = Config()
    cfg.attack.recipe, cfg.attack.troop_speed = "Farm army", 3
    cfg.search.min_gold = 400_000
    cfg.bot.stop_when_full = ["gold", "elixir"]
    return cfg


def test_an_account_starts_with_farm_war_ranked_donate_builder_and_both(tmp_path):
    path = tmp_path / "Ava.modes.json"
    store = playmodes.ensure(path, _config())
    assert store.names() == ["Farm", "War", "Ranked", "Donate only", "Builder only", "Both villages"]
    assert store.active == "Farm" and playmodes.load(path).active == "Farm"  # (written)
    war = playmodes.apply(Config(), store.modes["War"])
    assert war.war.enabled and war.war.strategy == "auto" and war.search.maintain_only and not war.ranked.enabled
    assert war.attack.recipe == "Farm army" and war.search.min_gold == 400_000  # (made from the account's own)
    ranked = playmodes.apply(Config(), store.modes["Ranked"])
    assert ranked.ranked.enabled and ranked.ranked.strategy == "auto" and ranked.search.maintain_only
    donate = playmodes.apply(Config(), store.modes["Donate only"])
    assert donate.clan.donate and donate.search.maintain_only and not donate.war.enabled
    assert playmodes.apply(Config(), store.modes["Builder only"]).bot.mode == "builder"
    assert playmodes.apply(_config(), store.modes["Both villages"]).bot.mode == "auto"
    farm = playmodes.apply(Config(), store.modes["Farm"])
    assert not farm.search.maintain_only and farm.bot.mode == "home" and farm.attack.troop_speed == 3


def test_both_villages_only_once_full_storages_are_picked(tmp_path):
    assert playmodes.BOTH not in playmodes.starting(Config())  # (Auto switch needs them: see When to play)


def test_ensure_leaves_saved_modes_alone(tmp_path):
    path = tmp_path / "modes.json"
    playmodes.save_as(path, "Push", _config())
    store = playmodes.ensure(path, Config())
    assert store.names() == ["Push"] and store.active == "Push"


def test_switching_keeps_the_settings_in_the_mode_left_and_brings_the_others_back(tmp_path):
    path = tmp_path / "Ava.modes.json"
    cfg = _config()
    playmodes.ensure(path, cfg)
    cfg.search.min_gold = 650_000  # changed while farming
    war = playmodes.use(path, "War", cfg)
    assert war.war.enabled and war.search.min_gold == 400_000  # (War was made before the change)
    assert playmodes.load(path).active == "War"
    back = playmodes.use(path, "Farm", war)
    assert back.search.min_gold == 650_000 and not back.war.enabled and not back.search.maintain_only
    with pytest.raises(KeyError):
        playmodes.use(path, "Nope", cfg)


def test_saving_the_settings_keeps_them_in_the_mode_in_use(tmp_path):
    settings = tmp_path / "farmbot.toml"
    cfg = _config()
    accounts.save_active(cfg, settings)  # (the main file first)
    cfg.profiles.active = "Ava"
    accounts.save_active(cfg, settings)
    path = playmodes.path_for(settings, "Ava")
    assert path == tmp_path / "profiles" / "Ava.modes.json"
    playmodes.ensure(path, cfg)
    cfg.attack.troop_speed = 7
    cfg.walls.enabled = True  # (not a mode's: the account's whatever its mode)
    accounts.save_active(cfg, settings)
    kept = playmodes.load(path).modes["Farm"]
    assert kept["attack"]["troop_speed"] == 7 and "walls" not in kept
    assert playmodes.load(path).modes["War"]["attack"]["troop_speed"] == 3  # (only the mode in use)


def test_no_modes_yet_nothing_is_written_on_save(tmp_path):
    settings = tmp_path / "farmbot.toml"
    accounts.save_active(_config(), settings)
    assert not (tmp_path / playmodes.FILE).exists()


def test_save_as_rename_delete(tmp_path):
    path = tmp_path / "modes.json"
    playmodes.ensure(path, _config())
    assert playmodes.save_as(path, "  Trophy   push ", _config()) == "Trophy push"
    assert playmodes.load(path).active == "Trophy push"
    with pytest.raises(ValueError):
        playmodes.save_as(path, "   ", _config())
    assert playmodes.rename(path, "Trophy push", "Push") == "Push"
    assert playmodes.load(path).active == "Push"
    with pytest.raises(ValueError):
        playmodes.rename(path, "Push", "War")  # (taken)
    with pytest.raises(ValueError):
        playmodes.delete(path, "Push")  # (in use)
    playmodes.delete(path, "Both villages")
    assert "Both villages" not in playmodes.load(path).names()


def test_a_mode_is_copied_to_another_account(tmp_path):
    mine, theirs = tmp_path / "Ava.modes.json", tmp_path / "Max.modes.json"
    playmodes.save_as(mine, "Push", _config())
    other = Config()
    playmodes.ensure(theirs, other)
    assert playmodes.copy_to(mine, "Push", theirs) is False
    store = playmodes.load(theirs)
    assert "Push" in store.names() and store.active == "Farm"  # (its own mode in use kept)
    assert playmodes.apply(other, store.modes["Push"]).search.min_gold == 400_000
    assert playmodes.copy_to(mine, "Push", theirs) is True  # (replaced)


def test_an_older_or_broken_mode(tmp_path):
    old = {"attack": {"troop_speed": 2, "gone_setting": 1}, "search": {"min_gold": 5}, "set": {"bot.mode": "home",
                                                                                              "bot.theme": "dark"}}
    cfg = playmodes.apply(Config(), old)
    assert cfg.attack.troop_speed == 2 and cfg.search.min_gold == 5 and cfg.bot.theme == Config().bot.theme
    with pytest.raises(ValueError):
        playmodes.apply(Config(), {"set": {"war.enabled": "yes"}})
    path = tmp_path / "modes.json"
    path.write_text("not json", encoding="utf-8")
    assert playmodes.load(path).names() == []
    path.write_text(json.dumps({"active": "Gone", "modes": {"Farm": {}}}), encoding="utf-8")
    assert playmodes.load(path).active == ""  # (no such mode)


def _war_bot(tmp_path, strategy: str, war_on: bool) -> Bot:
    cfg = Config()
    cfg.war.enabled, cfg.war.strategy = war_on, strategy
    cfg.attack.recipe, cfg.attack.hero_walk = "Farm army", "off"
    bot = Bot.__new__(Bot)
    bot.config = cfg
    bot.village = SimpleNamespace(town_hall=16)
    bot._war_after, bot._now = None, lambda: datetime(2026, 11, 29, 20)
    bot.session = {"war": 0}
    bot._recipe_done = "Farm army"
    bot._account = "Ava"
    bot._village_path = lambda name: tmp_path / f"{name}.village.json"
    bot.game = SimpleNamespace(ledger=Mock(), zoom_out=Mock())
    bot.checkpoint = bot.status = lambda *a: None
    return bot


@pytest.mark.parametrize("builtin", [False, True])
def test_war_battles_switch_to_a_mode_even_with_war_attacks_off(monkeypatch, tmp_path, builtin):
    from farmbot.tasks import recipes

    war_mode = Config()
    war_mode.attack.recipe, war_mode.attack.troop_speed = "War army", 8
    war_mode.war.enabled, war_mode.war.strategy = True, "auto" if builtin else "off"
    playmodes.save_as(tmp_path / "Ava.modes.json", "Clan war", war_mode)
    bot = _war_bot(tmp_path, "Clan war", war_on=False)  # (farming: war attacks off in it)
    made, fought = [], []
    monkeypatch.setattr(recipes, "use_recipe", lambda game, name: made.append(name) or True)
    monkeypatch.setattr(botmodule.war, "attacks_to_make", lambda game: True)
    monkeypatch.setattr(botmodule.war, "attacks", lambda game, cfg: fought.append(cfg) or 1)
    bot.war_attacks()
    used = fought[0].attack
    if builtin:  # the mode fights with the built-in war strategy: over its own settings
        assert used == strategies.applied(war_mode.attack, strategies.for_level(16, strategies.WAR))
    else:
        assert used.troop_speed == 8 and used.recipe == "War army"
    assert made == ["War army"] and bot.config.attack.recipe == "Farm army"  # (farming's own left alone)


def test_war_attacks_off_and_no_mode_picked_makes_none(monkeypatch, tmp_path):
    bot = _war_bot(tmp_path, "Gone", war_on=False)
    monkeypatch.setattr(botmodule.war, "attacks", lambda game, cfg: pytest.fail("no war attacks"))
    bot.war_attacks()
    bot = _war_bot(tmp_path, "off", war_on=False)
    bot.war_attacks()


def test_ranked_battles_switch_to_a_mode(monkeypatch, tmp_path):
    ranked_mode = Config()
    ranked_mode.attack.troop_speed = 6
    playmodes.save_as(tmp_path / "Ava.modes.json", "Ranked", ranked_mode)
    bot = _war_bot(tmp_path, "off", war_on=False)
    bot.config.ranked.strategy = "Ranked"
    bot._ranked_after = None
    bot.session["ranked"] = 0
    bot._recipe_done = ranked_mode.attack.recipe  # (no army to make)
    fought = []
    from farmbot.tasks import ranked as ranked_task

    monkeypatch.setattr(ranked_task, "attacks",
                        lambda game, cfg, prepare=None: fought.append(cfg) or 0)
    bot.ranked_attacks()
    assert fought[0].attack.troop_speed == 6


def test_a_mode_is_picked_with_the_window_in_another_language(tmp_path, monkeypatch):
    # The dropdown shows "Rangliste" for "Ranked": the name shown isn't the mode's.
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("qfluentwidgets")
    from farmbot import gui, gui_lang, i18n, instances

    assert set(gui.MODE_NAMES) == set(playmodes.starting(_config()))  # (what the languages translate)
    app = gui.create_app()
    monkeypatch.setattr(instances, "emulators", lambda: [])
    monkeypatch.setattr(instances, "choices", lambda cfg=None: [])
    monkeypatch.setattr(gui.FarmbotWindow, "LAZY_PAGES", False)
    gui_lang.install(app, "de")
    try:
        window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
        box = window.mode_box
        ranked = playmodes.load(window._modes_file()).names().index("Ranked")
        assert box.itemText(ranked) == "Rangliste"
        box.setCurrentIndex(ranked)
        assert playmodes.load(window._modes_file()).active == "Ranked"
        assert window.config.ranked.enabled and window.config.search.maintain_only
        window.close()
        window.deleteLater()
        app.processEvents()
    finally:
        gui_lang.uninstall(app)
        i18n.use("en")
