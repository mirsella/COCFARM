"""Android's additions to the shared engine, without a device."""

import json
from datetime import datetime
from types import SimpleNamespace

import numpy as np
import pytest

from farmbot import armydata, gameslearn, history, phone, recovery, searchlog, update
from farmbot.config import Config, load_config
from farmbot.mobile import learning, progress, screens
from farmbot.mobile.session import Reading, Session, protect
from farmbot.tasks.search import DailyTargets, Loot
from farmbot.townhall import Village


def session(tmp_path):
    cfg = load_config("android/phone.toml")
    cfg.home = tmp_path
    game = SimpleNamespace(device=SimpleNamespace(player_touch=0))
    return Session(
        SimpleNamespace(config=cfg, village=Village(15, tag="#TEST"), game=game)
    )


def test_what_is_learned_belongs_to_one_player_and_needs_the_history(tmp_path):
    run = session(tmp_path)
    run.sync()
    first = run.folder
    assert first and "TEST" not in run.key
    run.bot.village = Village(15, tag="#OTHER")
    run.sync()
    assert run.folder and run.folder != first
    run.bot.config.bot.history = ""
    run.sync()
    assert run.folder is None
    assert learning.account_key(None) is None


def test_search_learning_needs_measured_comparable_offers_and_usable_space(tmp_path):
    path = tmp_path / "searches.jsonl"
    room = Loot(0, 3_000_000, 0)
    row = dict(
        player="one",
        kind="stars",
        any=False,
        fills=False,
        battle_s=100,
        first_s=6,
        looking_s=5,
        credited=[500_000, 1_000_000, 0],
        bases=[[500_000, 800_000, 0], [700_000, 1_200_000, 0]],
    )
    saved = [row] * 23 + [
        dict(row, **other)
        for other in (
            {"player": "two"},
            {"kind": "games"},
            {"credited": None},
            {"fills": True},
        )
    ]
    path.write_text("bad\n" + "".join(json.dumps(r) + "\n" for r in saved))
    assert learning.search_rate(path, "one", "stars", room) is None
    searchlog._append(path, row)
    rate = learning.search_rate(path, "one", "stars", room)
    assert rate.worth(0, 1_200_000, 5) and not rate.worth(0, 300_000, 5)
    assert rate.capture == pytest.approx(1_000_000 / 1_200_000)


@pytest.mark.parametrize("excluded", ["games", "dark", "commander", "manual"])
def test_other_kinds_of_attack_keep_their_own_search(tmp_path, excluded):
    run = session(tmp_path)
    cfg = run.bot.config
    if excluded == "commander":
        cfg.ai.commander, cfg.ai.commander_farming = "plan", True
    search = searchlog.Search(None, lambda: 0, datetime.now(), cfg.search, "stars")
    targets = DailyTargets(Loot(100, 100, 100), 4, lambda: 200)
    wanted = None if excluded == "manual" else targets
    assert run.matchmaking(search, wanted, excluded == "dark", excluded == "games") is wanted
    assert "player" not in search.line  # (so no later search is judged by this one)


def test_search_time_and_loot_are_fixed_at_different_points(tmp_path):
    run = session(tmp_path)
    clock = 0
    target = Loot(2_000_000, 1_500_000, 5000)
    path = tmp_path / "history"
    kept = searchlog.Search(
        path, lambda: clock, datetime.now(), run.bot.config.search, "stars"
    )
    run.matchmaking(kept, DailyTargets(target, 3, lambda: None), False, False)
    clock = 15
    kept.base(target)
    kept.battle()
    run.home["event"] = 0
    clock += 110
    record = history.AttackRecord(
        datetime.now(),
        target,
        Loot(50_000, 0, 0),
        search_cost=1400,
        stars=3,
        damage=100,
    )
    run.fought(record, SimpleNamespace(stars=3))
    clock += 25
    record.after = Loot(48_600, 1_400_000, 6000)
    run.settled(record)
    line = json.loads(path.read_text())
    assert line["battle_s"] == 110 and line["first_s"] == record.detail["search"] == 15
    assert line["credited"] == [0, 1_400_000, 6000]
    run.transfer("Treasury", Reading(run.key, -1, record.after), target)
    assert run.snapshot()["transfers"] == [
        {"source": "Treasury", "credited": None, "player": run.key}
    ]
    assert run.balance is None


def test_tally_preserves_unknown_stars_and_interrupted_builder_damage():
    tally = phone.Tally()
    for stars, damage, interrupted in [(None, 178, False), (6, 200, True)]:
        tally.builder_done(
            dict(
                gained=Loot(146_000, 0, 0),
                stars=stars,
                damage=damage,
                seconds=125,
                stages=2,
                strategy=[dict(entry="right")],
                interrupted=interrupted,
            )
        )
    run = tally.did(
        SimpleNamespace(games_score=lambda: (None, None), session_fields=lambda: [])
    )
    (village,) = run["villages"]
    assert (village["stars"], village["damage"], village["gold"]) == (6, 189, 146_000)
    first, second = village["results"]
    assert first["stars"] is None and first["strategy"][0]["entry"] == "right"
    assert second["credited"] is None
    assert second["seconds"] == 125 and second["stages"] == 2


def test_matchmaking_gold_is_released_only_after_the_home_bonus(tmp_path):
    from farmbot import starbonus
    from farmbot.tasks import upgrade

    run = session(tmp_path)
    bot, cfg = run.bot, run.bot.config
    bot._bonus_only = cfg.upgrade.enabled = True
    run.sync()
    run.available = {"builders": 1}
    run.prices = {("builders", "Spell Tower", "gold", 5_000_000)}
    run.balance = Loot(5_100_000, 0, 0)
    for capacity, stars, minimum in [
        (0, starbonus.Stars(4, 5), run.balance.gold),
        (20_000_000, None, 200_000),
        (20_000_000, starbonus.Stars(4, 5), 200_000),
        (20_000_000, starbonus.Stars(5, 5), 0),
    ]:
        cfg.storage.gold = capacity
        bot._daily_stars = lambda where: stars
        run.check_bonus()
        kept = upgrade.reserve(run.spending(cfg.upgrade), {"gold": run.balance.gold})
        assert kept["gold"] == minimum and cfg.upgrade.reserve_gold == 0
        assert run.snapshot()["plan"][0]["missing"] == max(0, minimum - 100_000)


def test_plan_has_no_extra_workers_or_double_spending(tmp_path):
    run = session(tmp_path)
    cfg = run.bot.config.upgrade
    cfg.enabled = True
    village = Village(
        15,
        finishing={1000001: (86410,), 4000059: (172810,)},
        builder_finishing={"builders": (31,)},
    )
    options = {
        ("builders", "Clan Castle", "elixir", 120),
        ("builders", "Spell Tower", "gold", 110),
        ("lab", "Lightning Spell", "elixir", 90),
    }
    events = progress.plan(
        village, cfg, 10, {"builders": 1}, options, Loot(120, 150, 0), []
    )
    assert sorted(e["at"] for e in events if "cost" not in e) == [31, 86410, 172810]
    choices = [(e["at"], e["missing"]) for e in events if "cost" in e]
    assert choices == [(10, 0), (86410, 0), (172810, 60)]
    assert not any(
        "cost" in e for e in progress.plan(village, cfg, 10, {}, options, None, [])
    )


def test_clan_games_uses_army_specific_success_and_failure_time():
    learned = learning.Challenges()
    learned.army = "dragons"
    for army in ("dragons", "dragons", "other", "dragons"):
        learned.rows.append(
            dict(
                key="stars",
                town_hall=15,
                army=army,
                minutes=2,
                points=200,
                result=gameslearn.TIMED_OUT if army == "other" else gameslearn.DONE,
            )
        )
    assert len(learned.of("stars", 15)) == 3 and not learned.of("stars", 16)


def test_cart_transfers_never_change_home_budget_or_count_gems(tmp_path):
    run = session(tmp_path)
    run.sync()
    home = Loot(12_000_000, 900_000, 75_000)
    run.transfer("Treasury", Reading(run.key, 0, Loot(0, 0, 0)), home)
    run.transfer(
        "Elixir cart",
        Reading(run.key, 0, Loot(100, 10, 666)),
        Loot(100, 180, 667),
        builder=True,
    )
    run.transfer(
        "Builder collectors",
        Reading(run.key, 0, None),
        Loot(200, 200, 667),
        builder=True,
    )
    assert run.balance == home
    assert [t["credited"] for t in run.snapshot()["transfers"]] == [
        [home.gold, home.elixir, home.dark],
        [0, 170, 0],
        None,
    ]


def test_a_missing_dark_reading_cannot_turn_the_whole_bar_into_loot(monkeypatch):
    from farmbot.tasks import search

    game = SimpleNamespace(mobile=True)
    values = {"own_gold": 100, "own_elixir": 200, "own_dark": None}
    monkeypatch.setattr(search, "has_dark", lambda *args: True)
    monkeypatch.setattr(search, "_own", lambda game, regions, name, shift: values[name])
    assert search.own_resources(game, None) is None
    values["own_dark"] = 0
    assert search.own_resources(game, None) == Loot(100, 200, 0)


def test_account_change_during_collection_excludes_the_delta(tmp_path):
    run = session(tmp_path)
    run.bot.read_resources = lambda: Loot(10, 20, 30)
    before = run.before_collection()
    run.bot.village = Village(15, tag="#OTHER")
    run.sync()  # A status update can run while the counters are settling.
    run.transfer("Treasury", before, Loot(8_000_000, 1_000_000, 20_000))
    assert run.balance is None
    assert run.snapshot()["transfers"] == [
        {"source": "Treasury", "credited": None, "player": None}
    ]


def test_observed_free_worker_replaces_a_stale_timer_and_honours_the_plan(tmp_path):
    cfg = session(tmp_path).bot.config.upgrade
    cfg.enabled = True
    cfg.reserve_gold = 20
    cfg.plans = {"15": {"only": ["Spell Tower", "Archer Tower"], "research_only": []}}
    village = Village(15, builders=1, finishing={1000001: (1000,)})
    offers = {
        ("builders", "Archer Tower", "gold", 95),
        ("builders", "Spell Tower", "gold", 90),
        ("builders", "Clan Castle", "elixir", 120),
    }
    events = progress.plan(
        village, cfg, 1, {"builders": 1}, offers, Loot(100, 200, 0), []
    )
    assert [(e["at"], e["name"], e["missing"]) for e in events if "cost" in e] == [
        (1, "Spell Tower", 10)
    ]


def test_an_unconfirmed_opening_says_nothing_about_the_loot(tmp_path):
    run = session(tmp_path)
    cfg = run.bot.config
    kept = searchlog.Search(None, lambda: 10, datetime.now(), cfg.search, "stars")
    target = Loot(1_200_000, 1_200_000, 9000)
    run.matchmaking(kept, DailyTargets(target, 3, lambda: None), False, False)
    kept.fighting = 1
    run.home.update(event=0, unconfirmed=True)
    record = history.AttackRecord(
        datetime.now(), target, Loot(0, 0, 0), target, stars=3, damage=100
    )
    run.fought(record, SimpleNamespace(stars=3))
    run.settled(record)
    assert record.detail["unconfirmed"]
    assert "credited" not in kept.line


def test_imported_profile_cannot_enable_excluded_payments_or_upstream_downloads(
    tmp_path,
):
    path = tmp_path / "farmbot.toml"
    path.write_text('[bot]\nupdate_repo = "BilinP/COCFARM"\ncheck_updates = true\n')
    cfg = load_config(path)
    assert not cfg.bot.update_repo and not cfg.bot.check_updates
    assert not recovery.repository(path)
    assert not recovery.releases(
        "bilinp/cocfarm", lambda *_: pytest.fail("upstream request")
    )
    assert not update.check(
        "BilinP/COCFARM", get=lambda *_: pytest.fail("upstream request")
    ).release
    cfg.upgrade.enabled = cfg.upgrade.equipment = cfg.walls.enabled = (
        cfg.builder.upgrade_heroes
    ) = cfg.builder.toward_bob = True
    cfg.bot.remove_obstacles = cfg.clan.donate = cfg.war.donate = True
    protect(cfg)
    assert cfg.upgrade.enabled and cfg.upgrade.buildings
    assert not any(
        [
            cfg.upgrade.heroes,
            cfg.upgrade.town_hall,
            cfg.upgrade.new_buildings,
            cfg.upgrade.equipment,
            cfg.walls.enabled,
            cfg.builder.upgrade_heroes,
            cfg.builder.toward_bob,
            cfg.bot.remove_obstacles,
            cfg.clan.donate,
            cfg.war.donate,
        ]
    )
    army = tmp_path / "army.json"
    pairs = [[4000059, 10], [26000000, 11], [4000062, 3]]
    army.write_text(json.dumps({"own": pairs}))
    armydata.save(army, space={"units": 300}, today=datetime.now().date())
    assert armydata.load(army)["restored"] == pairs and not armydata.own(army)


def test_phone_calibration_is_scoped_to_screen_and_scale(tmp_path):
    game = SimpleNamespace(ui_scale=1.19, vision=SimpleNamespace(scales={}))
    path = tmp_path / "sizes.json"
    path.write_text(json.dumps({"2400x1080": {"ui_scale": 1.19, "inset": 54}}))
    phone.Sizes(path, game, (1080, 2400))
    assert game._hud_insets == {(1718, 773): 54}
    assert screens.restore_inset(game, {"ui_scale": 1, "inset": 54}) is None
    assert screens.restore_inset(game, {"ui_scale": 1.19, "inset": -5}) is None
    cfg = Config().builder
    for width, height in ((960, 720), (1280, 720), (1718, 773), (2048, 920)):
        scale = screens.align_bar(width, height, cfg.hero_x, cfg.card_step, 1177)
        assert 0 < scale <= 1.05
        assert width / 2 + scale * (cfg.hero_x - 1177 / 2) >= cfg.card_step / 2


def test_mobile_long_waits_reduce_reward_checks_but_short_polls_are_unchanged(
    make_game,
):
    def counts(mobile, seconds):
        game, _ = make_game([])
        game.mobile = mobile
        observed = []
        game.during_wait = lambda: observed.append(game.clock())
        game.wait(seconds, exact=True)
        assert game.clock() >= seconds
        return len(observed)

    assert 0 < counts(True, 6) < counts(False, 6)
    assert counts(True, 1.7) == counts(False, 1.7)


def test_chain_uses_shared_budget_in_time_order(tmp_path):
    cfg = session(tmp_path).bot.config.upgrade
    cfg.enabled = True
    first = ("builders", "Clan Castle", "elixir", 120)
    second = ("builders", "Spell Tower", "gold", 110)
    third = ("builders", "Gold Storage", "elixir", 70)
    research = ("lab", "Healer", "elixir", 80)
    timers = {first: 86400, second: 3600, third: 60, research: 7200}
    village = Village(15, builders=1, finishing={4000059: (86410,)})
    plan = progress.plan(
        village, cfg, 10, {"builders": 1}, timers, Loot(110, 230, 0), [], timers
    )
    assert [
        (e["name"], e["at"], e.get("finish"), e["missing"]) for e in plan if "cost" in e
    ] == [
        ("Clan Castle", 10, 86410, 0),
        ("Spell Tower", 86410, 90010, 0),
        ("Healer", 86410, 93610, 0),
        ("Gold Storage", 90010, None, 40),
    ]


def test_new_payment_replaces_stale_timer_until_fresh_export(tmp_path, monkeypatch):
    run = session(tmp_path)
    run.bot.config.upgrade.enabled = True
    monkeypatch.setattr("farmbot.mobile.session.time.time", lambda: 100)
    run.bot.village = Village(
        15, tag="#A", builders=1, timestamp=60, finishing={1000001: (400,)}
    )
    run.sync()
    run.available["builders"] = 1
    paid = ("builders", "Spell Tower", "gold", 100)
    future = ("builders", "Gold Storage", "elixir", 20)
    run.prices.update([paid, future])
    run.durations[paid] = 900
    run.spent(
        "buildings",
        "Spell Tower",
        SimpleNamespace(kind="gold", price=100),
        Loot(0, 20, 0),
    )
    finishes, choice = run.snapshot()["plan"]
    assert finishes["paid"] and finishes["at"] == choice["at"] == 1000
    assert choice["name"] == "Gold Storage" and not choice["missing"]
    run.bot.village = Village(
        15, tag="#A", builders=1, timestamp=110, finishing={1000001: (950,)}
    )
    finishes, choice = run.snapshot()["plan"]
    assert "paid" not in finishes and finishes["at"] == choice["at"] == 950
    run.bot.village = Village(15, tag="#B", builders=1)
    assert not run.snapshot()["plan"]
    assert not run.prices and not run.durations and not run.started


def test_uncertain_duration_does_not_release_a_worker(tmp_path):
    cfg = session(tmp_path).bot.config.upgrade
    cfg.enabled = True
    pending = ("builders", "Spell Tower", "gold", 40)
    offers = [("builders", "Mortar", "gold", 30), ("builders", "Mine", "gold", 20)]
    args = Village(15, builders=1), cfg, 10, {"builders": 1}, offers, Loot(100, 0, 0)
    (first,) = progress.plan(*args, [])
    assert first["name"] == "Mortar" and "finish" not in first
    assert not progress.plan(*args, [pending], pending=[(pending, 8, None)])


def test_only_unique_timers_belonging_to_the_price_row_are_used(monkeypatch):
    from farmbot import redact
    from farmbot.geometry import Rect
    from farmbot.mobile import jobs
    from farmbot.tasks.build_list import Row

    assert jobs.duration(" 7d 12H ") == 648000
    assert jobs.duration("1h 2m 3s") == 3723
    assert jobs.duration("Sd") == 5 * 86400 and jobs.duration("16H 5IM") == 16 * 3600 + 51 * 60  # as read on a phone
    assert jobs.duration("3OM OS") == jobs.duration("30M Os") == 1800
    for bad in ("", "0s", "1 2h", "1 Oh", "3 OS", "3d 25h", "3d 1", "8h 1d", "O H", "4m 99s"):
        assert jobs.duration(bad) is None
    image = np.zeros((300, 240, 3), dtype=np.uint8)
    row = Row("gold", 5500, 210, 180, 20)
    lines = [(Rect(5, 151, 60, 16), "1d12H")]
    monkeypatch.setattr(redact, "read_text", lambda *_: lines)
    assert jobs.durations(image, [row]) == {row: 129600}
    lines.append((Rect(70, 153, 10, 16), "8"))
    assert jobs.durations(image, [row]) == {}


def _paying(run, monkeypatch, says):
    """Start research on ``run`` whose window reads ``says``; the timer kept for it."""
    from farmbot import redact
    from farmbot.geometry import Rect
    from farmbot.mobile import jobs
    from farmbot.tasks.search import Loot

    monkeypatch.setattr(redact, "read_text", lambda *_: [(Rect(5, 5, 60, 16), line) for line in says])
    confirm = SimpleNamespace(x=1135, y=645, w=101, h=23)
    run.sync()
    run.window_time = jobs.window_duration(np.zeros((773, 1718, 3), np.uint8), confirm)
    run.spent("army", "Healer", SimpleNamespace(kind="elixir", price=11_000_000), Loot(0, 0, 0))
    return run.payments[run.key][-1][2]


def test_a_payments_timer_is_the_one_in_its_window(tmp_path, monkeypatch):
    assert _paying(session(tmp_path), monkeypatch, ["Upgrade time", "7d 12H"]) == 648_000
    assert _paying(session(tmp_path), monkeypatch, ["Upgrade time"]) is None  # unknown, not guessed


@pytest.mark.parametrize("quick, recalled, cleared", [(False, False, 1), (True, False, 1), (True, True, 0)])
def test_a_filter_left_on_doesnt_hide_what_the_builders_can_start(tmp_path, monkeypatch, quick, recalled, cleared):
    """The game keeps the list's filter: this bot's own, from the last upgrade it paid for."""
    from farmbot.mobile import jobs
    from farmbot.tasks import upgrade

    run = session(tmp_path)
    run.bot.queue_only = quick
    offer = ("builders", "Pet House", "elixir", 9_000_000)
    if recalled:
        run.prices.add(offer)
    game = SimpleNamespace(mobile=run)
    shown, filters = [], []
    monkeypatch.setattr(upgrade, "tab_open", lambda *_: True)
    monkeypatch.setattr(upgrade, "set_filter", lambda g, *to, lst: filters.append(to) or shown.append(offer) or True)
    monkeypatch.setattr(run, "observe_tab", lambda *_: run.prices.update(shown))
    for _ in range(2):  # a second look in the same run leaves the filter alone
        jobs.observe_builders(game, upgrade.HOME)
    assert filters == [()] * cleared and run.prices == {offer}


def test_busy_queue_observation_skips_unknown_slots_and_never_opens_a_price(
    tmp_path, monkeypatch
):
    from farmbot.tasks import upgrade
    from farmbot.mobile import jobs

    game = SimpleNamespace(mobile=session(tmp_path))
    opened = []
    monkeypatch.setattr(upgrade, "list_shown", lambda g: True)
    monkeypatch.setattr(
        upgrade, "tab_free", lambda g, tab, lst: 0 if tab == "army" else None
    )
    monkeypatch.setattr(upgrade, "open_tab", lambda g, tab, lst: opened.append(tab))
    jobs.observe_busy(game, upgrade.HOME, ["pets", "research"])
    game.mobile.observed_at["lab"] = 10
    jobs.observe_busy(game, upgrade.HOME, ["pets", "research"])
    assert opened == ["army"]


def test_slow_reward_checks_still_interrupt_before_the_next_capture(make_game):
    from farmbot.game import Stopped

    game, _ = make_game([])
    game.mobile = True
    game.during_wait = lambda: pytest.fail("captured a frame after Stop")
    game._sleep = lambda seconds: game.stop_event.set()
    with pytest.raises(Stopped):
        game.wait(30, exact=True)
