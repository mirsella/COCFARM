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
from farmbot.botparts import wars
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
    bot._war_next = {}
    bot._war_after, bot._now = None, lambda: datetime(2026, 11, 29, 20)
    bot.session = {"war": 0}
    bot._war_misses, bot._armies_seen, bot._army_told, bot._castle_waits = 0, {}, set(), {}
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
    monkeypatch.setattr(wars.ready, "look", lambda game: None)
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
        assert names[:6] == ["Farm", "Dark elixir", "War", "Ranked", "Donate only", "Builder only"] and box.currentText() == "Farm"
        assert "war.strategy" not in window.mirrors and "ranked.strategy" not in window.mirrors  # (not on the Dashboard)
        for path in ("war.strategy", "ranked.strategy"):  # another mode can be picked with those attacks off
            assert window._value(path) == "off" and window.bindings[path].widgets[0].isEnabled()
        assert not window.config.war.enabled and window.cards["war.target"].isHidden()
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


BARB, ARCH, SQUAD, HEAL, RAGE, POISON = 4000000, 4000001, 4000195, 26000001, 26000002, 26000009


def _counts(entries):
    return {e["id"]: e["count"] for e in entries}


def test_a_farming_strategy_brings_an_army_that_fills_the_camps():
    from farmbot import army

    everything = {BARB, ARCH, SQUAD, HEAL, RAGE, POISON}
    for strategy in strategies.STRATEGIES:
        for troop in (70, 135, 200, 225, 300, 340):
            for spell in (0, 2, 4, 7, 11):
                have = army.Have(everything, {"troop": troop, "spell": spell, "siege": 1})
                entries = strategies.army_for(strategy, have)
                if strategy.kind == strategies.WAR:
                    continue  # (theirs: test_a_war_strategys_army_fills_the_camps_with_what_it_names)
                used = {"troop": 0, "spell": 0}
                for e in entries:
                    used[army.kind_of(e["id"])] += army.housing(e["id"]) * e["count"]
                assert used == {"troop": troop, "spell": spell if "spell" in strategy.parts else 0}
                assert army.fit(entries, have) == (entries, []) or SQUAD in _counts(entries)


def test_a_strategys_army_has_only_what_the_account_unlocked():
    from farmbot import army

    barch = strategies.named("TH13-15 Farming: Barch")
    space = {"troop": 300, "spell": 11, "siege": 3}
    full = strategies.army_for(barch, army.Have({BARB, ARCH, SQUAD, HEAL, RAGE, POISON}, space))
    assert _counts(full) == {BARB: 142, ARCH: 143, SQUAD: 1, RAGE: 3, HEAL: 2, POISON: 1}
    # No squad in the village data (read before squads came, say): its room goes to the troops.
    assert _counts(strategies.army_for(barch, army.Have({BARB, ARCH, HEAL}, space))) == {BARB: 150, ARCH: 150, HEAL: 5}
    assert strategies.army_for(barch, army.Have(None, None))  # nothing read yet: a usual size


@pytest.mark.parametrize("recipe, war_next", [("", True), ("My farm", False)])
def test_loading_a_farming_strategy_brings_its_army(tmp_path, monkeypatch, recipe, war_next):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("qfluentwidgets")
    from farmbot import army, gui, instances

    monkeypatch.setattr(army, "ENABLED", False)  # (as released)
    app = gui.create_app()
    monkeypatch.setattr(instances, "emulators", lambda: [])
    monkeypatch.setattr(instances, "choices", lambda cfg=None: [])
    monkeypatch.setattr(gui.FarmbotWindow, "LAZY_PAGES", False)
    shown = []
    monkeypatch.setattr(gui.ReviewDialog, "exec", lambda self: shown.append(self) or True)
    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.bindings["attack.recipe"].set(recipe)
        barch = strategies.named("TH13-15 Farming: Barch")
        window.setup_name.setText(barch.name)
        window._load_setup()
        assert shown[0].use_army.isChecked() is (recipe == "")  # (a saved recipe of theirs isn't dropped unasked)
        attack = window.config.attack
        assert (strategies.bringing(attack) is barch) is (recipe == "")
        assert attack.placement == "spread" and attack.recipe == recipe
        if war_next:
            assert not window.army_card.isHidden()
            assert window._autosave()
            from farmbot.config import load_config
            kept = load_config(tmp_path / "farmbot.toml").attack
            assert strategies.bringing(kept) is barch and kept.army == attack.army
            window.setup_name.setText("TH13-15 War: Queen walk and Yetis")
            window._load_setup()  # brings none while the army is off: the Barch army doesn't stay under it
            assert shown[1].use_army is None and window.config.attack.army == []
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()


DRAGON, EDRAG, BALLOON, YETI, HEALER, WITCH, RIDER = 4000008, 4000059, 4000005, 4000053, 4000007, 4000015, 4000110
GIANT, BREAKER, WIZARD, QUAKE, UNSEEN = 4000003, 4000004, 4000006, 26000010, 26000035
WAR_UNITS = {BARB, ARCH, GIANT, BREAKER, WIZARD, BALLOON, DRAGON, EDRAG, YETI, HEALER, WITCH, RIDER,
             HEAL, RAGE, POISON, QUAKE, UNSEEN}
# (made-up rooms, small to big: the armies are sized to whatever My Army shows)
ROOMS = [(troop, spell) for troop in (150, 200, 240, 300, 340, 352) for spell in (2, 6, 11)]


def _war():
    return [s for s in strategies.STRATEGIES if s.kind == strategies.WAR]


def _used(entries):
    from farmbot import army

    used = {"troop": 0, "spell": 0}
    for e in entries:
        used[army.kind_of(e["id"])] += army.housing(e["id"]) * e["count"]
    return used


@pytest.mark.parametrize("strategy", _war(), ids=lambda s: s.name)
def test_a_war_strategys_army_fills_the_camps_with_what_it_names(strategy):
    from farmbot import army
    from farmbot.tasks.army import has_picture

    for troop, spell in ROOMS:
        have = army.Have(WAR_UNITS, {"troop": troop, "spell": spell, "siege": 3})
        entries = strategies.army_for(strategy, have)
        assert _used(entries) == {"troop": troop, "spell": spell}, (troop, spell)
        assert army.fit(entries, have, has_picture) == (entries, [])  # (all of it unlocked, pictured and in the space)
        assert len({e["id"] for e in entries}) == len(entries) and all(e["count"] > 0 for e in entries)
        assert not any(e["id"] in army.UNCHECKABLE for e in entries)  # (never a super troop or a squad: costs, or can't be checked)


def test_the_war_armies_are_the_ones_the_strategies_describe():
    from farmbot import army

    def of(name, troop=300, spell=11, units=WAR_UNITS):
        return _counts(strategies.army_for(strategies.named(name), army.Have(units, {"troop": troop, "spell": spell})))

    dragons = of("TH7-9 War: Mass Dragons", 200, 6)
    assert dragons == {DRAGON: 10, RAGE: 3}
    electro = of("TH10-12 War: Electro Dragon spam", 280)
    assert electro == {EDRAG: 9, BALLOON: 2, RAGE: 5, POISON: 1}
    assert of("TH10-12 War: Electro Dragon spam", 240, units=WAR_UNITS - {EDRAG})[DRAGON] == 12  # (not unlocked yet)
    queen = of("TH13-15 War: Queen walk and Yetis")
    assert queen[HEALER] in (4, 5) and queen[QUAKE] == 4 and queen[UNSEEN] == 2 and queen[YETI] > queen[WITCH]
    champion = of("TH16-19 War: Champion charge Yetis", 320)
    assert champion[QUAKE] == 4 and champion[YETI] and champion[RIDER] and HEALER not in champion
    giants = of("TH3-6 War: Giants and Wall Breakers", 150, 2)
    assert giants[GIANT] * 5 >= 60 and giants[BREAKER] <= 6 and giants[HEAL] == 1


def test_a_war_strategy_whose_main_troop_isnt_unlocked_brings_no_army():
    from farmbot import army

    space = {"troop": 200, "spell": 6}
    dragons = strategies.named("TH7-9 War: Mass Dragons")
    assert strategies.army_for(dragons, army.Have(WAR_UNITS - {DRAGON}, space)) == []
    # Spells not unlocked: that row is left as it is, the troops still come.
    assert _counts(strategies.army_for(dragons, army.Have({DRAGON, BALLOON, ARCH}, space))) == {DRAGON: 10}
    assert strategies.army_for(dragons, army.Have(None, None))  # nothing read yet: a usual size, to look at


def test_war_strategies_bring_no_army_while_the_army_is_switched_off(monkeypatch):
    from farmbot import army

    dragons, barch = strategies.named("TH7-9 War: Mass Dragons"), strategies.named("TH7-9 Farming: Barch")
    attack = AttackConfig(army=[{"id": DRAGON, "count": 10}], army_name=dragons.name)
    assert dragons.brings and strategies.bringing(attack) is dragons
    assert "recipe" not in dragons.tip and "saved in the game" in dragons.by_hand
    monkeypatch.setattr(army, "ENABLED", False)
    assert not dragons.brings and strategies.bringing(attack) is None and strategies.army_in_use(attack) == []
    assert strategies.army_for(dragons, army.Have(WAR_UNITS, {"troop": 200, "spell": 6})) == []
    assert "Army recipe" in dragons.tip and barch.brings  # (the farming ones: as released)
