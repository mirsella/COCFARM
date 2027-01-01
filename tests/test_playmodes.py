"""Modes: how an account plays (Farm, Dark elixir, War, Donate only...), saved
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
from farmbot.botparts import wars
from farmbot.config import Config

from conftest import SimulatedBattle
from test_flow import scout_screen


def _config() -> Config:
    cfg = Config()
    cfg.attack.recipe, cfg.attack.troop_speed = "Farm army", 3
    cfg.search.min_gold = 400_000
    cfg.bot.stop_when_full = ["gold", "elixir"]
    return cfg


def test_the_modes_an_account_starts_with(tmp_path):
    path = tmp_path / "Ava.modes.json"
    store = playmodes.ensure(path, _config())
    assert store.names() == ["Farm", "Dark elixir", "War", "Ranked", "Donate only", "Builder only",
                             "Both villages"]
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
    before = playmodes.load(path).modes["Push"]
    store = playmodes.ensure(path, Config())
    assert store.names() == ["Push", "Dark elixir"] and store.active == "Push"  # (the new one beside it)
    assert store.modes["Push"] == before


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
    bot._war_next = {}
    bot._war_after, bot._now = None, lambda: datetime(2026, 11, 29, 20)
    bot.session = {"war": 0}
    bot._war_misses, bot._armies_seen, bot._army_told, bot._castle_waits = 0, {}, set(), {}
    bot.notifier = Mock()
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
    monkeypatch.setattr(wars.ready, "look", lambda game: None)
    monkeypatch.setattr(botmodule.war, "attacks", lambda game, cfg: fought.append(cfg) or 1)
    bot.war_attacks()
    used = fought[0].attack
    if builtin:  # the mode fights with the built-in war strategy: over its own settings
        assert used == strategies.applied(war_mode.attack, strategies.for_level(16, strategies.WAR))
    else:
        assert used.troop_speed == 8 and used.recipe == "War army"
    assert made == ["War army"] and bot.config.attack.recipe == "Farm army"  # (farming's own left alone)


@pytest.mark.parametrize("builds", ["yes", "breaks"])
def test_a_modes_army_from_the_list_is_built_before_war_battles_and_farmings_after(monkeypatch, tmp_path, builds):
    """Its army picked in the list (not a recipe) was left unbuilt: the war was fought with farming's."""
    from farmbot import screens
    from farmbot.tasks import army_build

    war_army, farm_army = [{"id": 4000008, "count": 5}], [{"id": 4000001, "count": 60}]
    war_mode = Config()
    war_mode.attack.army, war_mode.attack.army_name = war_army, "Ava's dragons"
    playmodes.save_as(tmp_path / "Ava.modes.json", "Clan war", war_mode)
    bot = _war_bot(tmp_path, "Clan war", war_on=False)
    bot.config.attack.recipe, bot.config.attack.army = "", farm_army
    bot._recipe_done, bot._army_done, bot._army_tries = None, ((4000001, 60),), 0
    bot.read_army = {"Ava"}  # (asked for meanwhile: it waits for the next visit home)
    done = []

    def build_army(game, wanted, **k):
        done.append(wanted)
        if builds == "breaks" and wanted == war_army:
            raise RuntimeError("a card's edge off the screen")
        return True, None

    monkeypatch.setattr(army_build, "build_army", build_army)
    monkeypatch.setattr(screens, "settle", lambda game: done.append("settled"))
    monkeypatch.setattr(botmodule.war, "attacks_to_make", lambda game: True)
    monkeypatch.setattr(wars.ready, "look", lambda game: None)
    monkeypatch.setattr(botmodule.war, "attacks", lambda game, cfg: done.append("war") or 1)
    bot.war_attacks()
    assert done == ([war_army, "war"] if builds == "yes" else [war_army, "settled", "war"])
    bot.read_army.clear()
    bot._army()  # (the next visit home)
    assert done[-1] == farm_army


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
                        lambda game, cfg, prepare=None, back=None: fought.append(cfg) or 0)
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


# ---- the Dark elixir mode, added to the modes an account already has


def _on_disk(path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_the_dark_elixir_mode_looks_for_dark_elixir_only():
    own = _config()
    own.search.match_any, own.search.min_loot_reach, own.search.maintain_only = True, 0.4, True
    own.search.lower_after, own.attack.league_bonus, own.bot.mode = 20, True, "builder"
    cfg = playmodes.apply(Config(), playmodes.starting(own)["Dark elixir"])
    assert cfg.attack.dark_run and not cfg.attack.star_bonus and not cfg.attack.league_bonus
    assert (cfg.search.min_gold, cfg.search.min_elixir, cfg.search.min_dark) == (0, 0, 3_000)
    assert cfg.search.minimums_by_hand and not cfg.search.match_any and cfg.search.min_loot_reach == 0
    assert not cfg.search.maintain_only and cfg.bot.mode == "home"
    assert cfg.attack.recipe == "Farm army"  # (the account's own army: the player picks one with Lightning)


def test_a_higher_dark_elixir_minimum_of_your_own_is_kept():
    own = _config()
    for mine, kept in ((6_000, 6_000), (1_000, 3_000)):
        own.search.min_dark = mine
        assert playmodes.starting(own)["Dark elixir"]["search"]["min_dark"] == kept


def test_no_base_under_the_dark_elixir_minimum_is_attacked():
    from farmbot.tasks import search

    own = _config()
    own.search.match_any, own.search.lower_after, own.search.lower_by = True, 1, 0.5
    wants = playmodes.apply(Config(), playmodes.starting(own)["Dark elixir"]).search
    for count in (1, 2, 150):  # (however long the search)
        now = search.eased(wants, count)
        assert not search.is_worth_attacking(search.Loot(2_000_000, 2_000_000, 2_999), now)
        assert search.is_worth_attacking(search.Loot(0, 0, 3_000), now)


def _without_dark(path, config=None) -> None:
    """An account's modes as the version before the Dark elixir mode left them, War in use."""
    playmodes.ensure(path, config or _config())
    data = _on_disk(path)
    data["modes"].pop("Dark elixir")
    data.pop("given")
    data["active"] = "War"
    path.write_text(json.dumps(data), encoding="utf-8")


def test_an_account_with_modes_gets_the_new_one_once(tmp_path):
    path = tmp_path / "Ava.modes.json"
    _without_dark(path)
    before = playmodes.load(path)
    assert before.given == []  # (a file without it)
    store = playmodes.ensure(path, _config())
    assert store.names() == before.names() + ["Dark elixir"]
    assert store.active == "War" and {n: store.modes[n] for n in before.names()} == before.modes
    assert _on_disk(path) == {"active": "War", "modes": store.modes, "given": ["Dark elixir"]}  # (written)
    written = path.read_bytes()
    other = _config()
    other.search.min_dark = 9_000
    playmodes.ensure(path, other)
    assert path.read_bytes() == written  # (once: not made again, nor written every time it's shown)


@pytest.mark.parametrize("farm", ["Farm", "gone", "broken switch", "broken minimum", "broken army name"])
def test_the_new_mode_is_made_from_farm_whatever_mode_is_in_use(tmp_path, farm):
    path = tmp_path / "Ava.modes.json"
    _without_dark(path)
    war = _config()  # War in use, with its own army and settings
    war.attack.recipe, war.attack.troop_speed, war.search.min_dark = "War army", 9, 8_000
    war.war.enabled, war.war.strategy, war.search.maintain_only = True, "auto", True
    playmodes.capture(war, path)
    data = _on_disk(path)
    if farm == "gone":
        del data["modes"]["Farm"]
    elif farm == "broken switch":
        data["modes"]["Farm"]["set"]["war.enabled"] = "yes"
    elif farm == "broken minimum":
        data["modes"]["Farm"]["search"]["min_dark"] = "lots"
    elif farm == "broken army name":
        data["modes"]["Farm"]["attack"]["army_name"] = 5
    path.write_text(json.dumps(data), encoding="utf-8")
    store = playmodes.ensure(path, war)
    dark = playmodes.apply(Config(), store.modes["Dark elixir"])
    assert dark.attack.dark_run and not dark.search.maintain_only
    if farm == "Farm":
        assert (dark.attack.recipe, dark.attack.troop_speed, dark.search.min_dark) == ("Farm army", 3, 3_000)
        assert not dark.war.enabled and dark.war.strategy == Config().war.strategy
    else:  # (no Farm mode to go by: the settings in use)
        assert (dark.attack.recipe, dark.attack.troop_speed, dark.search.min_dark) == ("War army", 9, 8_000)
    assert store.active == "War" and store.modes["War"] == data["modes"]["War"]
    assert store.modes.get("Farm") == data["modes"].get("Farm")


@pytest.mark.parametrize("old", [False, True])
def test_deleted_it_stays_deleted(tmp_path, old):
    path = tmp_path / "Ava.modes.json"
    if old:
        _without_dark(path)
    playmodes.ensure(path, _config())  # (its starting modes, or the new one added to those it had)
    playmodes.delete(path, "Dark elixir")
    assert "Dark elixir" not in playmodes.ensure(path, _config()).names()
    assert "Dark elixir" not in playmodes.load(path).names()


def test_renamed_it_isnt_given_again(tmp_path):
    path = tmp_path / "Ava.modes.json"
    playmodes.ensure(path, _config())
    playmodes.rename(path, "Dark elixir", "Drills")
    assert "Dark elixir" not in playmodes.ensure(path, _config()).names()


def test_your_own_mode_of_that_name_is_left_alone(tmp_path):
    path = tmp_path / "Ava.modes.json"
    playmodes.save_as(path, "Farm", _config())
    playmodes.save_as(path, "Dark elixir", _config())  # yours, made before there was a built-in one
    mine = playmodes.load(path).modes["Dark elixir"]
    store = playmodes.ensure(path, Config())
    assert store.modes["Dark elixir"] == mine and not mine["attack"]["dark_run"]
    assert store.names() == ["Farm", "Dark elixir"] and store.active == "Dark elixir"
    playmodes.use(path, "Farm", _config())
    playmodes.delete(path, "Dark elixir")  # (it counted as given)
    assert playmodes.ensure(path, Config()).names() == ["Farm"]


def test_every_other_change_to_the_modes_keeps_what_was_given(tmp_path):
    path, other = tmp_path / "Ava.modes.json", tmp_path / "Max.modes.json"
    playmodes.ensure(path, _config())
    playmodes.save_as(other, "Push", _config())  # (Max's: nothing given there yet)
    changed = _config()
    changed.attack.troop_speed = 9
    for change in (lambda: playmodes.capture(changed, path),
                   lambda: playmodes.save_as(path, "Push", changed),
                   lambda: playmodes.use(path, "Farm", changed),
                   lambda: playmodes.rename(path, "Push", "Trophies"),
                   lambda: playmodes.copy_to(other, "Push", path),
                   lambda: playmodes.delete(path, "Dark elixir")):
        before = path.read_bytes()
        change()
        assert path.read_bytes() != before and _on_disk(path)["given"] == ["Dark elixir"]
    playmodes.copy_to(path, "Farm", other)
    assert _on_disk(other)["given"] == []  # (what was given to Ava isn't Max's)


@pytest.mark.parametrize("damage", [{"active": "Gone"}, {"active": 3}, {"modes": {"Farm": {}, "War": "cut off"}},
                                    {"modes": {"Farm": {}, "War": None}, "active": "War"}])
def test_a_damaged_modes_file_isnt_written_over_to_add_a_mode(tmp_path, damage):
    # Reading leaves out what it can't use: adding a mode then would lose that for good.
    path = tmp_path / "modes.json"
    path.write_text(json.dumps({"active": "Farm", "modes": {"Farm": {}}} | damage), encoding="utf-8")
    before = path.read_bytes()
    assert playmodes.ensure(path, _config()).names() == ["Farm"]
    assert path.read_bytes() == before


def test_an_odd_list_of_given_modes_reads_as_none(tmp_path):
    path = tmp_path / "modes.json"
    for given, read in (("Dark elixir", []), (None, []), ({"Dark elixir": 1}, []), (["Dark elixir", 3], ["Dark elixir"])):
        path.write_text(json.dumps({"active": "Farm", "modes": {"Farm": {}}, "given": given}), encoding="utf-8")
        assert playmodes.load(path).given == read


def test_a_new_mode_that_cant_be_written_isnt_offered(tmp_path, monkeypatch):
    # Picked, it would be looked up in a file that doesn't have it.
    path = tmp_path / "modes.json"
    _without_dark(path)

    def full_disk(self):
        raise OSError("no space")

    monkeypatch.setattr(playmodes.Store, "save", full_disk)
    store = playmodes.ensure(path, _config())
    assert "Dark elixir" not in store.names() and store.active == "War"


@pytest.mark.parametrize("who", ["War", "Ranked"])
def test_war_and_ranked_battles_fought_with_the_dark_elixir_mode_are_ordinary_ones(monkeypatch, tmp_path, make_game, who):
    from farmbot.tasks import attack, darkrun

    path = tmp_path / "Ava.modes.json"
    playmodes.ensure(path, _config())
    bot = _war_bot(tmp_path, "off", war_on=False)
    cfg = bot._fight_config(who, "Dark elixir")
    assert cfg.attack.dark_run and cfg.search == bot.config.search  # (its attack settings, no search ones)
    ended = []
    monkeypatch.setattr(darkrun, "look", lambda *a, **k: pytest.fail("no drills are looked for"))
    monkeypatch.setattr(darkrun, "zap", lambda *a, **k: pytest.fail("no Lightning on drills"))
    monkeypatch.setattr(attack, "finish_battle", lambda *a, dark=False, **k: ended.append(dark))
    battle = SimulatedBattle([("troop", 6), ("spell", 2)])
    game, _ = make_game(lambda device: scout_screen((1, 1), battle), on_tap=battle.tap)
    attack.attack(game, cfg, for_stars=True, war_map=who == "War")  # (as tasks/war.py and tasks/ranked.py do)
    assert ended == [False] and battle.cards[0]["count"] == 0


def test_the_dark_elixir_mode_is_picked_in_the_window_and_left_again(tmp_path, monkeypatch):
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("qfluentwidgets")
    from farmbot import gui, instances

    app = gui.create_app()
    monkeypatch.setattr(instances, "emulators", lambda: [])
    monkeypatch.setattr(instances, "choices", lambda cfg=None: [])
    monkeypatch.setattr(gui.FarmbotWindow, "LAZY_PAGES", False)
    window = gui.FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        def pick(name):
            window.mode_box.setCurrentIndex(playmodes.load(window._modes_file()).names().index(name))
            assert playmodes.load(window._modes_file()).active == name

        was = window.config.search.min_gold
        assert window._value("attack.dark_run") is False
        pick("Dark elixir")
        window._fit_search_minimums()  # (the Town Hall's amounts never take the place of a mode's own)
        assert window._autosave()
        kept = playmodes.load(window._modes_file()).modes["Dark elixir"]
        for search in (kept["search"], vars(window.config.search)):
            assert (search["min_gold"], search["min_elixir"], search["min_dark"]) == (0, 0, 3_000)
            assert search["minimums_by_hand"]
        assert window._value("attack.dark_run") is True and kept["attack"]["dark_run"]
        pick("Farm")
        assert window._value("attack.dark_run") is False and window.config.search.min_gold == was
        assert not window.config.search.minimums_by_hand  # (they follow the Town Hall again)
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()
