"""What one round found out isn't held against a later one: a laboratory that was busy before a wait, another
account's village, and raid results kept in another unit."""

import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from farmbot.tasks import capital_army, upgrade
from farmbot.tasks.build_list import PLACED
from farmbot.tasks.search import Loot


@pytest.mark.parametrize("minutes", [5, 20])
def test_research_starts_after_waiting_for_the_laboratory(tmp_path, monkeypatch, minutes):
    """Its last look, under 10 minutes ago, was taken for now: it paused till the next builder, days later."""
    import test_wakeup as wakeup_tests

    clock = [datetime(2026, 11, 12, 12)]
    bot, _, rests = wakeup_tests._bot(tmp_path, None)
    u = bot.config.upgrade
    u.wake_up, u.pause_when_idle = False, True
    u.pets = u.equipment = u.new_buildings = u.town_hall = u.apprentice = u.lab_assistant = False
    start = clock[0].timestamp()
    research_done, builders_done = start + minutes * 60, start + 3 * 86400
    started = []
    game = bot.game
    game.has = lambda name: True
    game.deselect = lambda **k: None
    game.zoom_out = game.refresh = lambda: None
    game.clock = lambda: clock[0].timestamp() - start + 1000
    game.free_rest_until = game.built_new = 0
    for name, stand_in in {
            "goblins": lambda g: (), "free_builders": lambda g: 0, "_open_list": lambda g: True,
            "_list_open": lambda g, lst: True, "close_all_windows": lambda g: None, "deselect": lambda g: None,
            "open_tab": lambda *a: None, "busy": lambda g: False, "list_shown": lambda g: True,
            "set_filter": lambda *a, **k: True,
            "tab_free": lambda g, tab, *a: int(tab == "army" and not started
                                               and clock[0].timestamp() >= research_done),
            "first_affordable": lambda *a, **k: SimpleNamespace(price=1, kind="elixir"),
            "_spend": lambda *a: started.append(clock[0]) or PLACED, "started": lambda o: True}.items():
        monkeypatch.setattr(upgrade, name, stand_in)
    bot._now = lambda: clock[0]
    bot.read_resources = lambda *a: Loot(9_000_000, 9_000_000, 300_000)
    bot._upgrade_survey = lambda: None
    bot.full_storages = lambda *a, **k: set()
    wakeup_tests._reads(bot, monkeypatch, lambda: wakeup_tests._busy_village(
        builders_done, research_done, clock[0].timestamp()))
    bot.village = wakeup_tests._busy_village(builders_done, research_done, start)

    def rest(seconds):
        rests.append(seconds)
        clock[0] += timedelta(seconds=seconds)

    bot._rest = rest
    for _ in range(2):
        bot._home_upgrades({"gold", "elixir", "dark"}, ["hero", "research", "building"], False, None)
        bot._leave_for_upgrades()
    assert len(started) == 1
    assert rests[0] < 3600


def test_another_accounts_village_starts_afresh(tmp_path):
    import test_wakeup as wakeup_tests

    bot, *_ = wakeup_tests._bot(tmp_path, None)
    bot._claim = lambda name: None
    bot._account = "Ava"
    bot.game.free_rest_until = 5000.0
    bot.game.unupgradable, bot.game.none_picked = {("gold", 1): 9.0}, {("hero",): 1}
    bot._lab_looks, bot._lab_spent = 2, ("x",)
    bot._became("Max")
    assert (bot.game.free_rest_until, bot.game.unupgradable, bot.game.none_picked) == (0.0, {}, {})
    assert (bot._lab_looks, bot._lab_spent) == (0, None)


def test_raid_results_of_before_are_left_out(tmp_path):
    """Up to 1.15 the points gained were kept: finishing a district from 85% counted as 15."""
    path = tmp_path / "Ava.raids.json"
    every = {unit for plan in capital_army.PLANS.values() for unit, _ in (*plan.troops, *plan.spells)}
    path.write_text(json.dumps({"Capital Peak": {"miners": [70, 30, 15]}}))
    assert capital_army.load_history(path) == {}
    for before, after in ((0, 70), (70, 100), (85, 100)):
        capital_army.note_result(path, "Capital Peak", "miners", capital_army.share_of_left(before, after))
    history = capital_army.load_history(path)
    assert history == {"Capital Peak": {"miners": [70, 100, 100]}}
    assert capital_army.choose("Capital Peak", every, history).name == "miners"
