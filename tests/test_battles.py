"""The phone's battle records, and what decides a dragon attack: the guards round the Town Hall and the Tome."""

import json
import random
from types import SimpleNamespace

import numpy as np
import pytest

from farmbot import buildings
from farmbot.armybar import Card
from farmbot.config import load_config
from farmbot.mobile import battles, guards, tome
from farmbot.result import Result
from farmbot.tasks import attack
from tests.test_daily_targets import AUTO, SPACE
from farmbot.tasks.search import DailyTargets, Loot

HALL = (800, 400)


def test_guards_count_each_building_once_and_only_near_the_hall(monkeypatch):
    places = {
        "inferno_tower": [(0.9, (850, 400)), (0.8, (800, 300))],
        "inferno_tower_dark": [(0.95, (855, 402))],  # the first one again
        "monolith": [(0.9, (800, 590))],  # 190 px down the picture is 253 px of flight
    }
    monkeypatch.setattr(
        buildings, "_at", lambda v, s, name, *_: places.get(name.split("/")[1], [])
    )
    found = guards.around(
        SimpleNamespace(building_size=None), np.zeros((773, 1718, 3), np.uint8), HALL
    )
    assert sorted(at for _, at in found) == [(800, 300), (850, 400)]


@pytest.mark.parametrize(
    "stars, count, packed, taken",
    [(3, 1, True, False), (3, 1, False, True), (1, 1, True, True), (3, 8, True, True)],
)
def test_a_daily_search_passes_a_packed_hall_while_it_is_worth_it(stars, count, packed, taken):
    daily = DailyTargets(SPACE, stars, lambda: None, packed=lambda: packed)
    assert daily.accepts(Loot(1_600_000, 1_600_000, 10_000), AUTO, count) is taken


def scene(hall=90, dragons=False):
    screen = np.full((773, 1718, 3), 90, np.uint8)
    x, y = HALL
    screen[y - 55 : y + 55, x - 55 : x + 55] = hall
    if dragons:
        screen[y - 120 : y - 90, x - 20 : x + 20] = (255, 200, 40)
    return screen


def test_the_hall_is_awake_once_it_differs_from_both_pictures_for_a_few_looks():
    hall = tome.Hall(scene(), HALL)
    hall.settle(scene(hall=200), [(300, 400)])  # (smoke)
    assert not any(hall.look(scene(hall=200), t) for t in range(5))
    assert [hall.look(scene(hall=150), t) for t in (5, 6)] == [False, False]
    assert not hall.look(scene(), 7)  # a flash
    assert [hall.look(scene(hall=150), t) for t in (8, 9, 10)] == [False, False, True]
    assert hall.woke == 10
    assert not any(hall.look(scene(), t) for t in (11, 12, 13)) and hall.woke is None  # only a spell hid it
    assert hall.dragons(scene(dragons=True)) and not hall.dragons(scene())
    assert not tome.Hall(scene(dragons=True), HALL).dragons(scene(dragons=True))


def test_lightning_beside_the_hall_leaves_only_the_picture_from_before_it():
    hall = tome.Hall(scene(), HALL)
    hall.settle(scene(hall=150), [(860, 420)])  # it woke
    assert [hall.look(scene(hall=150), t) for t in range(3)][-1]


WARDEN, QUEEN = (Card(x, x + 90, 640, 760, "single", 100.0) for x in (500, 600))


@pytest.mark.parametrize(
    "wakes, near, health, popup, when",
    [
        (15, 20, 1.0, False, 20),  # waits for the dragons too
        (99, 0, 0.4, False, 0),
        (99, 0, 1.0, False, tome.LATEST),
        (99, 0, None, False, tome.LATEST),
        (99, 0, 1.0, True, tome.LATEST),  # a reward popup that stays
    ],
)
def test_the_tome_waits_for_the_hall_and_the_others_do_not(monkeypatch, wakes, near, health, popup, when):
    clock, taps = [0.0], []
    cfg = load_config("android/phone.toml")
    game = SimpleNamespace(
        rng=random.Random(1),
        clock=lambda: clock[0],
        refresh=lambda: scene(150 if clock[0] >= wakes else 90, clock[0] >= near),
        wait=lambda s, exact=False: clock.__setitem__(0, clock[0] + s),
        tap=lambda *at: taps.append((at, clock[0])),
        has=lambda name: False,
    )
    for name in ("battle_over", "cast_due", "ability_again", "watch_ability"):
        monkeypatch.setattr(attack, name, lambda *_: False)
    monkeypatch.setattr(attack, "took_reward", lambda *_: clock.__setitem__(0, clock[0] + 0.3) or popup)
    monkeypatch.setattr(tome.armybar, "hero_health", lambda *_: health)
    fired = tome.fire(game, cfg, [WARDEN, QUEEN], WARDEN, tome.Hall(scene(), HALL), 0.0)
    at = dict(taps)
    assert when <= fired <= when + 2 and at[WARDEN.center] == pytest.approx(fired, abs=0.5)
    assert at[QUEEN.center] == pytest.approx(cfg.attack.hero_ability_delay, rel=0.45)
    assert len(taps) == 2


def test_the_abilities_stop_waiting_once_the_connection_is_lost(monkeypatch):
    game = SimpleNamespace(rng=random.Random(1), clock=lambda: 1.0, refresh=scene,
                           has=lambda name: name == attack.T.TRY_AGAIN, find=lambda name: (9, 9))
    for name in ("took_reward", "battle_over"):
        monkeypatch.setattr(attack, name, lambda *_: False)
    cfg = load_config("android/phone.toml")
    assert tome.fire(game, cfg, [WARDEN, QUEEN], WARDEN, tome.Hall(scene(), HALL), 0.0) is None


def test_a_battle_is_kept_with_its_pictures_and_why_it_fell_short(tmp_path, monkeypatch):
    clock = [100.0]
    mobile = SimpleNamespace(
        bot=SimpleNamespace(config=SimpleNamespace(home=tmp_path)), battles=[]
    )
    game = SimpleNamespace(
        mobile=mobile, clock=lambda: clock[0], screen=scene(), last_result=Result(1, 58)
    )
    monkeypatch.setattr("farmbot.attackparts.ending.damage_font", lambda game: None)
    monkeypatch.setattr(battles, "KEPT", 2)
    for old in ("1", "2"):
        (tmp_path / battles.FOLDER / old).mkdir(parents=True)
    battles.begin(game, "Daily")
    battles.note(game, air=4, air_left=1)
    battles.plan(game, "nw", HALL, (300, 200), [(250, 250)], [(700, 300)], [("monolith", (850, 400))] * 5)
    battles.abilities(game, 101.0, 102.0, tome.Hall(scene(), HALL))
    for wakes in (False, False, True, True, True, True):
        clock[0] += 3
        game.screen = scene(150 if wakes else 90)
        battles.look(game)
    unfinished = json.loads(next((tmp_path / battles.FOLDER).glob("*/battle.json")).read_text())
    assert len(unfinished["pictures"]) == 5 and "stars" not in unfinished
    assert mobile.battles[0]["stars"] is None
    clock[0] += 6
    battles.end(game)
    battles.look(game)  # (over: nothing more)

    kept = sorted((tmp_path / battles.FOLDER).iterdir(), key=lambda p: int(p.name))
    assert [p.name for p in kept][0] == "2" and len(kept) == 2
    facts = json.loads((kept[1] / battles.FILE).read_text())
    assert [p["shows"] for p in facts["pictures"]] == ["Base", "Plan", "Battle", "Battle", "Battle", "Result"]
    assert all((kept[1] / p["file"]).stat().st_size for p in facts["pictures"])
    assert facts["why"] == [
        "The Town Hall stood.",
        "5 strong defenses surrounded the Town Hall.",
        "1 Air Defense survived the Lightning.",
        "The Warden's Tome went before the Town Hall woke.",
    ]
    assert mobile.battles == [dict(start=facts["start"], mode="Daily", stars=1, damage=58)]


def test_a_record_that_fails_does_not_stop_the_battle():
    game = SimpleNamespace(mobile=SimpleNamespace(), clock=lambda: 0.0, screen=None)
    battles.begin(game, "Daily")
    battles.look(game)
    battles.end(game)
    battles.end(SimpleNamespace(mobile=None))
