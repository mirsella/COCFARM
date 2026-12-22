"""Built-in attack strategies: a farming and a war one for each group of
Town Hall levels, setting only the attack settings their army needs, and
war battles fought with the war one when ``war.strategy`` is "auto"."""

import os
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from farmbot import bot as botmodule, setups, strategies
from farmbot.bot import Bot
from farmbot.config import AttackConfig, Config
from farmbot.form import form_values


@pytest.mark.parametrize("strategy", strategies.STRATEGIES, ids=lambda s: s.name)
def test_each_strategy_is_valid_and_sets_only_its_own_settings(strategy):
    mine = AttackConfig(troop_speed=3, sides=["nw", "ne"], battle_timeout=150.0, star_lure_wait=4.0)
    cfg = Config()
    cfg.attack = strategies.applied(mine, strategy)
    cfg.validate()
    for name, value in vars(cfg.attack).items():
        assert value == (strategy.settings[name] if name in strategy.settings else getattr(mine, name)), name
    assert mine == AttackConfig(troop_speed=3, sides=["nw", "ne"], battle_timeout=150.0, star_lure_wait=4.0)
    assert strategy.army and strategy.how and len(strategy.name) <= setups.MAX_NAME


def test_every_town_hall_with_an_army_has_a_farming_and_a_war_strategy():
    for level in range(3, 20):
        farm, war = strategies.for_level(level, strategies.FARM), strategies.for_level(level, strategies.WAR)
        assert farm.kind == strategies.FARM and war.kind == strategies.WAR and level in farm.levels
    assert strategies.for_level(2, strategies.FARM) is None and strategies.for_level(None, strategies.WAR) is None
    assert len({s.name for s in strategies.STRATEGIES}) == len(strategies.STRATEGIES)


def test_farming_is_barch_round_the_base_at_every_town_hall():
    for level in range(3, 20):
        farm = strategies.for_level(level, strategies.FARM)
        assert farm.army.startswith("Barbarians and Archers"), farm.name
        assert farm.settings["placement"] == "spread" and farm.settings["waves"] == 2
        assert ("Barch Squad" in farm.army) is (level >= 8 or farm.levels.stop > 8), farm.name


def test_every_strategy_plays_its_troops_and_spells_by_role():
    assert all(s.settings.get("unit_roles") is True for s in strategies.STRATEGIES)
    assert AttackConfig().unit_roles is False  # (the Attack tab's own: off until turned on)


def test_the_list_puts_your_town_halls_strategies_first():
    first = strategies.ordered(11)[:2]
    assert {s.kind for s in first} == {strategies.FARM, strategies.WAR} and all(11 in s.levels for s in first)
    assert strategies.ordered(None) == list(strategies.STRATEGIES)


def test_no_strategy_aims_a_spell_the_bot_cant_aim():
    # (A Lightning on the Air Defenses, a timed Freeze: the bot casts where the army goes, not on a building.)
    for s in strategies.STRATEGIES:
        assert "Lightning on" not in s.army and "Freeze" not in s.army, s.name


def test_a_saved_setup_cant_take_a_built_in_name(tmp_path):
    name = strategies.STRATEGIES[0].name
    with pytest.raises(ValueError, match="built-in"):
        setups.save(tmp_path / "attack_setups.json", f"  {name} ", AttackConfig())
    assert setups.load_all(tmp_path / "attack_setups.json") == {}


def test_war_strategy_is_off_auto_or_a_setup_name():
    cfg = Config()
    cfg.war.strategy = "  my   dragons "
    cfg.validate()
    assert cfg.war.strategy == "my dragons"  # (a setup's name, tidied as setups.clean_name does)
    cfg.ranked.strategy = "x" * 41
    with pytest.raises(ValueError, match="ranked.strategy"):
        cfg.validate()
    assert form_values(Config())["war.strategy"] == form_values(Config())["ranked.strategy"] == "off"


def _war_bot(strategy, town_hall):
    cfg = Config()
    cfg.war.enabled, cfg.war.strategy = True, strategy
    cfg.attack.hero_walk, cfg.attack.star_focus = "off", "spread"
    bot = Bot.__new__(Bot)
    bot.config = cfg
    bot.village = SimpleNamespace(town_hall=town_hall) if town_hall else None
    bot._war_after, bot._now = None, lambda: datetime(2026, 11, 29, 20)
    bot.session = {"war": 0}
    bot._recipe_done = None
    bot.game = SimpleNamespace(ledger=Mock(), zoom_out=Mock())
    bot.checkpoint = bot.status = lambda *a: None
    return bot


def test_war_battles_are_fought_with_the_war_strategy_for_the_town_hall(monkeypatch):
    bot = _war_bot("auto", 16)
    fought = []
    monkeypatch.setattr(botmodule.war, "attacks", lambda game, cfg: fought.append(cfg) or 1)
    monkeypatch.setattr(botmodule.war, "attacks_to_make", lambda game: False)
    bot.war_attacks()
    used = fought[0].attack
    assert used.hero_walk == "champion" and used.star_focus == "side" and used.quake_aim == "path"
    # Farming keeps the Attack tab's settings.
    assert bot.config.attack.hero_walk == "off" and bot.config.attack.star_focus == "spread"


@pytest.mark.parametrize("strategy, town_hall", [("off", 16), ("auto", None), ("auto", 2)],
                         ids=["off", "level-unread", "no-strategy-for-it"])
def test_otherwise_war_battles_use_the_attack_tab(monkeypatch, strategy, town_hall):
    bot = _war_bot(strategy, town_hall)
    fought = []
    monkeypatch.setattr(botmodule.war, "attacks", lambda game, cfg: fought.append(cfg) or 0)
    monkeypatch.setattr(botmodule.war, "attacks_to_make", lambda game: False)
    bot.war_attacks()
    assert fought[0] is bot.config


def test_the_window_loads_a_built_in_strategy(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("qfluentwidgets")
    from farmbot import instances
    from farmbot.gui import FarmbotWindow, create_app

    app = create_app()
    instances_emulators, instances_choices = instances.emulators, instances.choices
    instances.emulators, instances.choices = (lambda: []), (lambda cfg=None: [])
    FarmbotWindow.LAZY_PAGES, lazy = False, FarmbotWindow.LAZY_PAGES
    try:
        window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
        names = [window.setup_name.itemText(i) for i in range(window.setup_name.count())]
        assert all(s.name in names for s in strategies.STRATEGIES)
        window.bindings["attack.troop_speed"].set(2)
        dragons = strategies.named("TH7-9 War: Mass Dragons")
        window.setup_name.setText(dragons.name)
        import farmbot.gui as gui

        review, gui.ReviewDialog.exec = gui.ReviewDialog.exec, lambda self: True
        try:
            window._load_setup()
        finally:
            gui.ReviewDialog.exec = review
        assert window._autosave()
        attack = window.config.attack
        assert attack.troop_speed == 2  # (not the strategy's: left as it was)
        assert attack.star_focus == "side" and attack.star_spell_delay == 8.0  # (not on the window: set all the same)
        assert attack.spells == "auto" and attack.hero_walk == "off"
        assert setups.load_all(window._setups_file()) == {}  # (built in: never written to the file)
        window.close()
        window.deleteLater()
        app.processEvents()
    finally:
        instances.emulators, instances.choices = instances_emulators, instances_choices
        FarmbotWindow.LAZY_PAGES = lazy


@pytest.mark.parametrize("waiting", [True, False])
def test_war_is_fought_with_a_saved_setup_its_army_made_first(monkeypatch, tmp_path, waiting):
    # Discord suggestion: separate armies for clan war and ranked.
    from farmbot import setups
    from farmbot.config import AttackConfig
    from farmbot.tasks import recipes

    war_setup = AttackConfig()
    war_setup.recipe, war_setup.hero_walk = "War army", "champion"
    setups.save(tmp_path / setups.FILE, "Ava's war", war_setup)
    bot = _war_bot("Ava's war", 16)
    bot.config.home = tmp_path
    bot.config.attack.recipe = "Farm army"
    bot._recipe_done = "Farm army"
    made, fought = [], []
    monkeypatch.setattr(recipes, "use_recipe", lambda game, name: made.append(name) or True)
    monkeypatch.setattr(botmodule.war, "attacks_to_make", lambda game: waiting)
    monkeypatch.setattr(botmodule.war, "attacks", lambda game, cfg: fought.append(cfg) or int(waiting))
    bot.war_attacks()
    assert fought[0].attack.hero_walk == "champion" and bot.config.attack.hero_walk == "off"
    assert made == (["War army"] if waiting else [])  # (no war attack to make: the farming army is kept)
    assert bot._recipe_done == ("War army" if waiting else "Farm army")  # (farming's made again at home)


def test_a_setup_no_longer_saved_falls_back_to_the_attack_tab(tmp_path, monkeypatch):
    bot = _war_bot("Gone", 16)
    bot.config.home = tmp_path
    fought = []
    monkeypatch.setattr(botmodule.war, "attacks_to_make", lambda game: False)
    monkeypatch.setattr(botmodule.war, "attacks", lambda game, cfg: fought.append(cfg) or 0)
    bot.war_attacks()
    assert fought[0] is bot.config


def test_a_built_in_strategy_can_be_picked_by_name(monkeypatch):
    dragons = strategies.named("TH7-9 War: Mass Dragons")
    bot = _war_bot(dragons.name, 16)  # (picked by name: whatever the Town Hall)
    fought = []
    monkeypatch.setattr(botmodule.war, "attacks_to_make", lambda game: False)
    monkeypatch.setattr(botmodule.war, "attacks", lambda game, cfg: fought.append(cfg) or 0)
    bot.war_attacks()
    assert fought[0].attack == strategies.applied(bot.config.attack, dragons)


def test_the_dashboard_picks_the_mode_and_wars_and_raids_what_its_battles_are_fought_with(tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("qfluentwidgets")
    from farmbot import instances, playmodes
    from farmbot.gui import FarmbotWindow, create_app

    app = create_app()
    monkeypatch.setattr(instances, "emulators", lambda: [])
    monkeypatch.setattr(instances, "choices", lambda cfg=None: [])
    monkeypatch.setattr(FarmbotWindow, "LAZY_PAGES", False)
    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        box = window.mode_box
        names = [box.itemText(i) for i in range(box.count())]
        assert names[:5] == ["Farm", "War", "Ranked", "Donate only", "Builder only"] and box.currentText() == "Farm"
        assert "war.strategy" not in window.mirrors and "ranked.strategy" not in window.mirrors  # (not on the Dashboard)
        for path in ("war.strategy", "ranked.strategy"):  # another mode can be picked with those attacks off
            assert window._value(path) == "off" and window.bindings[path].widgets[0].isEnabled()
        assert not window.config.war.enabled and not window.bindings["war.target"].widgets[0].isEnabled()
        war_box = window.bindings["war.strategy"].widgets[0]
        listed = [war_box.itemText(i) for i in range(war_box.count())]
        assert "War" in listed  # (the account's modes)
        war_box.setCurrentIndex(listed.index("War"))
        assert window._value("war.strategy") == "War"
        window.bindings["search.min_gold"].set("123456")
        assert window._autosave()
        box.setCurrentIndex(names.index("Donate only"))  # picked: its settings put in place
        assert window.config.search.maintain_only and window.config.clan.donate
        assert window._value("search.maintain_only") is True  # (shown on the window too)
        store = playmodes.load(window._modes_file())
        assert store.active == "Donate only" and store.modes["Farm"]["search"]["min_gold"] == 123456
        assert store.modes["Farm"]["set"]["war.strategy"] == "War"
        box.setCurrentIndex(names.index("Farm"))  # and back: as it was left
        assert not window.config.search.maintain_only and window.config.search.min_gold == 123456
        assert window.config.war.strategy == "War"
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()
