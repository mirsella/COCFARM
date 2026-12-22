"""Upgrade plans by Town Hall level (farmbot/thplans.py)."""

from dataclasses import dataclass, field

from farmbot import thplans
from farmbot.config import UpgradeConfig


@dataclass
class _Upgrade(UpgradeConfig):
    plans: dict = field(default_factory=dict)


PLANS = {"13": {"only": ["Eagle Artillery", "Scattershot"], "research_only": ["Electro Dragon"]},
         "14": {"only": ["Builder's Hut"], "research_only": []}}


def test_the_plan_for_the_level_takes_the_picks_place():
    u = _Upgrade(only=["Cannon"], research_only=["Barbarian"], plans=PLANS)
    at13 = thplans.applied(u, 13)
    assert at13.only == ["Eagle Artillery", "Scattershot"] and at13.research_only == ["Electro Dragon"]
    assert thplans.applied(u, 14).research_only == []  # (the plan's, not the picks set)
    assert u.only == ["Cannon"]  # (a copy: the settings keep what was set)


def test_no_plan_no_change():
    u = _Upgrade(only=["Cannon"], plans=PLANS)
    assert thplans.applied(u, 12) is u
    assert thplans.applied(u, None) is u  # (the village not read yet)
    assert thplans.applied(UpgradeConfig(only=["Cannon"]), 13).only == ["Cannon"]  # (an older settings file)


def test_plans_kept_clean():
    messy = {"13": {"only": ["Cannon", 3, ""], "research_only": "Barbarian"}, "x": {"only": ["A"]},
             "40": {"only": ["A"]}, "9": "no", "10": {"only": []}, "8": {"only": ["Mortar"]}}
    assert thplans.clean(messy) == {"8": {"only": ["Mortar"], "research_only": []},
                                    "13": {"only": ["Cannon"], "research_only": []}}
    assert thplans.clean(None) == {} and thplans.clean([1]) == {}


def test_a_plan_set_and_taken_away():
    plans = thplans.with_plan({}, 12, ["Cannon"], [])
    assert plans == {"12": {"only": ["Cannon"], "research_only": []}}
    assert thplans.with_plan(plans, 12, [], []) == {}
    assert thplans.describe(PLANS["13"]) == "Eagle Artillery, Scattershot; research: Electro Dragon"


def test_the_bot_upgrades_by_the_plan_for_its_town_hall(make_game):
    from datetime import datetime

    from farmbot.bot import Bot
    from farmbot.config import Config
    from farmbot.townhall import Village

    from conftest import blank_screen

    cfg = Config()
    cfg.upgrade.only, cfg.upgrade.plans = ["Cannon"], PLANS
    game, _ = make_game(lambda d: blank_screen())
    bot = Bot(game, cfg, now=lambda: datetime(2026, 11, 29, 12, 0))
    assert bot._planned_upgrade().only == ["Cannon"]  # (the village not read yet)
    bot.village = Village(town_hall=13)
    assert bot._planned_upgrade().only == ["Eagle Artillery", "Scattershot"]
    assert cfg.upgrade.only == ["Cannon"]
    bot.village = Village(town_hall=14)  # (the Town Hall's upgrade done)
    assert bot._planned_upgrade().only == ["Builder's Hut"]
