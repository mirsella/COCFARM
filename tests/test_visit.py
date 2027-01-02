"""The quick visit for the upgrades: what a run keeps for it, and when it may go by that."""

import json
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from farmbot import accounts, screens, townhall
from farmbot.config import load_config
from farmbot.mobile import base, bonus, jobs, progress, visit
from farmbot.mobile import session as session_module
from farmbot.mobile.session import Session
from farmbot.starbonus import Stars
from farmbot.tasks import build_list, upgrade
from farmbot.tasks.search import Loot
from test_accounts import village as screen_with

HOUR = 3600
NOW = 1_800_000_000
PET_HOUSE = ("builders", "Pet House", "elixir", 9_000_000)
OWL = ("pets", "Electro Owl", "dark", 105_000)


@pytest.fixture
def start(tmp_path, monkeypatch):
    """A run on the phone, begun ``after`` seconds on, in the village of ``name``."""
    monkeypatch.setattr(accounts, "hud_height", None)
    export = {"tag": "#2PP", "timestamp": NOW, "buildings": [
        {"data": 1000001, "lvl": 15, "cnt": 1}, {"data": 1000008, "lvl": 9, "timer": 5000, "cnt": 1}]}

    def begin(after=60, name="Herobrine"):
        monkeypatch.setattr("time.time", lambda: NOW + after)
        cfg = load_config("android/phone.toml")
        cfg.home = tmp_path
        game = SimpleNamespace(device=SimpleNamespace(player_touch=0), screen=screen_with(name))
        bot = SimpleNamespace(config=cfg, village=None, game=game, queue_only=True, _account=None,
                              _village_path=lambda account: tmp_path / "village.json")
        return Session(bot)

    townhall.save(tmp_path / "village.json", json.dumps(export), "2027-01-15")
    first = begin()
    name = visit.look(first)
    first.bot.village = townhall.load(tmp_path / "village.json")
    first.sync()
    first.name = name
    first.bot.config.storage.set("home", {"gold": 21_500_000, "elixir": 21_500_000})
    first.prices.update([PET_HOUSE, OWL])
    first.durations[PET_HOUSE] = 86_400
    first.spent("buildings", "Pet House", SimpleNamespace(kind="elixir", price=9_000_000), Loot(0, 0, 0))
    return begin


def test_the_last_runs_village_is_taken_up_without_reading_it(start):
    run = start(after=3600)
    assert visit.recall(run)
    assert run.key and run.bot.village.town_hall == 15
    assert run.bot.config.storage.gold == 21_500_000  # what's kept for searching is a share of it
    assert run.prices == {OWL}  # the Pet House is under way
    assert [item for item, _, _ in run.carried] == [PET_HOUSE]
    ends = [job["at"] for job in run.snapshot()["plan"] if job["name"] == "Pet House"]
    assert ends == [NOW + 60 + 86_400] and not run.snapshot()["started"]


def test_upgrades_tell_how_long_they_take_in_all(start):
    run = start()
    assert visit.recall(run)
    full = {job["name"]: job.get("full") for job in run.snapshot()["plan"] if "cost" not in job}
    assert full == {"Cannon → 10": 4 * 3600, "Pet House": 86_400}  # by the game's tables, and by the list


def test_a_star_bonus_is_kept_until_the_game_has_the_next(start, monkeypatch):
    waits = iter([1410, None])
    monkeypatch.setattr(bonus, "next_in", lambda game, where: next(waits))
    run = start()
    assert visit.recall(run)
    run.saw_bonus("home", Stars(2, 5))
    for _ in range(2):  # (the countdown is read once)
        run.saw_bonus("builder", Stars(1, 1))
    visit.remember(run)

    later = start(after=600)
    assert visit.recall(later)
    later.saw_bonus("home", Stars(4, 5))
    assert later.snapshot()["bonus"] == {"home": NOW + 60, "builder": NOW + 60 + 1410}
    later.saw_bonus("home", Stars(5, 5))  # no countdown read: no sooner than it's sure to be there
    later.saw_bonus("builder", Stars(0, 9))  # there sooner than the countdown said
    assert later.bonus == {"home": NOW + 600 + 86_400, "builder": NOW + 600}


@pytest.mark.parametrize("read, left, sooner", [
    (0, 3 * HOUR, 3 * HOUR * 9 // 10),  # done within the boost
    (0, 10 * HOUR, 32 * 60 * 9),
    (100 + 22 * 60, 10 * HOUR, 10 * 60 * 9),  # exported with 10 min of the boost to go
    (100 + 32 * 60, 10 * HOUR, 0),  # and after it
])
def test_a_clock_tower_boost_brings_the_builder_bases_upgrades_forward(read, left, sooner):
    boost = 100, 100 + progress.clock_seconds(10)
    ends = max(read, boost[0]) + left
    assert progress.boosted(ends, read, [boost]) == ends - sooner
    assert progress.boosted(ends, read, []) == ends


def test_every_clock_tower_boost_since_the_export_counts_for_the_next_visit_too(start):
    for day in range(1, 3):
        run = start(after=day * 22 * HOUR)
        assert visit.recall(run)
        run.bot.village.bb_levels[progress.CLOCK_TOWER] = 10
        run.bot.village.bb_rising[1000048] = (9, NOW + 60 * HOUR),
        run.clock_boosted()  # (kept at once: a touch would make the run forget it)
        boosted = [e["at"] for e in run.snapshot()["plan"] if e["place"] == "builder"]
        assert boosted == [NOW + 60 * HOUR - day * 32 * 60 * 9]


def test_the_clock_towers_next_free_boost_is_known(start, monkeypatch):
    def at(after, clock=NOW + 10 * HOUR, **village):
        run = start(after=after)
        assert visit.recall(run)
        _with_base(run, 90 * HOUR, 90 * HOUR, 90 * HOUR)
        run.bot.village.bb_levels[progress.CLOCK_TOWER] = 10
        run.bot.village.clock_at = clock
        vars(run.bot.village).update(village)
        return run

    assert "clock" not in at(HOUR, clock=0).snapshot()  # (no tower, or an export without it)
    assert at(HOUR).snapshot()["clock"] == NOW + 10 * HOUR and not at(HOUR).base_due()
    run = at(11 * HOUR)
    assert run.base_due()  # everybody is busy, but the boost is there
    run.bot.config.builder.clock_tower = False
    assert not run.base_due()
    run = at(11 * HOUR)
    for seconds, ready in ((5 * HOUR, NOW + 16 * HOUR), (None, None)):  # being upgraded, maybe for who knows how long
        run.payments[run.key] = [(("builder base", "Clock Tower", "gold", 1), NOW + 11 * HOUR, seconds)]
        assert run.snapshot().get("clock") == ready and not run.base_due()

    at(11 * HOUR).clock_boosted()
    again = NOW + 11 * HOUR + 32 * 60 + 22 * HOUR
    run = at(12 * HOUR)
    assert run.snapshot()["clock"] == again and not run.base_due()
    run.clock_missing()  # (not due yet: nothing learnt)
    assert run.snapshot()["clock"] == again

    late = again - NOW + HOUR
    at(late, clock=NOW + late - 60, timestamp=NOW + late - 60).clock_missing()  # just read as there: not believed
    assert at(late + HOUR).base_due()
    at(late).clock_missing()  # started by hand meanwhile: one look is enough
    run = at(late + HOUR)
    assert run.snapshot()["clock"] == NOW + late + 32 * 60 + 22 * HOUR and not run.base_due()
    run.bot.village.timestamp, run.bot.village.clock_at = NOW + late + HOUR, NOW + late + 5 * HOUR
    assert run.snapshot()["clock"] == NOW + late + 5 * HOUR  # a newer export knows better
    run.bot.config.bot.mode = "home"
    assert "clock" not in run.snapshot()


def test_a_free_boost_that_waits_keeps_the_time_it_got_ready(start):
    run = start(after=11 * HOUR)
    assert visit.recall(run)
    run.bot.village.bb_levels[progress.CLOCK_TOWER] = 10
    run.bot.village.clock_at = NOW + 10 * HOUR
    visit.remember(run)
    run = start(after=12 * HOUR)
    assert visit.recall(run)
    run.bot.village.bb_levels[progress.CLOCK_TOWER] = 10
    run.bot.village.timestamp = run.bot.village.clock_at = NOW + 12 * HOUR  # exported again, still there
    assert run.snapshot()["clock"] == NOW + 10 * HOUR  # (so the app doesn't tell it twice)


def test_a_look_at_the_countdown_that_fails_isnt_made_again(start, monkeypatch):
    looks = []

    def stuck(game, where):
        looks.append(where)
        raise screens.StuckError("the menu stays")

    monkeypatch.setattr(bonus, "next_in", stuck)
    run = start()
    with pytest.raises(screens.StuckError):
        run.saw_bonus("builder", Stars(1, 1))
    run.saw_bonus("builder", Stars(1, 1))
    assert visit.recall(run)  # the player is known only now
    assert looks == ["builder"] and run.bonus["builder"] == NOW + 60 + 86_400


@pytest.mark.parametrize("texts, seconds", [
    (["Star Bonus", "Next in: 5h 3m"], 18_180), (["NeXt iN:", "1h 2m"], 3720),
    (["Star Bonus available in: 23m 30s"], 1410), (["Star Bonus"], None), ([], None), (["2h 49m", "8h 32m"], None)])
def test_the_countdown_to_the_next_star_bonus(texts, seconds):
    assert bonus.countdown(texts) == seconds


@pytest.mark.parametrize("why", ["name", "account", "old", "broken", "several"])
def test_anything_doubtful_is_read_again(start, why):
    run = start(after=4 * 86_400 if why == "old" else 60, name="Notch 77" if why == "name" else "Herobrine")
    path = run.root / visit.FILE
    kept = json.loads(path.read_text())
    if why == "account":
        kept["player"] = "somebody else"
    elif why == "broken":
        kept["offers"] = [["builders"]]
    elif why == "several":
        kept["players"].append("another")
        run.bot.game.screen = screen_with("Herobrine 2")
    path.write_text(json.dumps(kept))
    assert not visit.recall(run) and run.bot.village is None and not run.prices


def test_the_village_is_exported_again_only_for_timers_nothing_else_tells(start):
    run = start()
    visit.recall(run)
    run.bot.village.builders = 6
    run.available = {"builders": 4, "lab": 1}  # the export's one and the Pet House are the two at work
    assert visit.timers_known(run)
    run.available["builders"] = 3  # somebody started one by hand
    assert not visit.timers_known(run)
    run.available["builders"] = 5  # a boost ended one early
    assert visit.timers_known(run)
    run.carried = [(PET_HOUSE, NOW + 60, None)]  # its time couldn't be read
    assert not visit.timers_known(run)
    run.bot.village = None  # nor could the village
    assert not visit.timers_known(run)


def test_workers_left_free_stay_in_the_plan_after_the_last_export(start):
    run = start()
    visit.recall(run)
    run.bot.config.upgrade.enabled = True
    run.available, run.observed_at, run.balance = {"pets": 1}, {"pets": NOW + 60}, Loot(0, 0, 200_000)
    run.bot.village.timestamp = NOW + 90  # read again at the end of the run
    free = [job for job in run.snapshot()["plan"] if job["slot"] == "pets"]
    run.still_free()
    kept = [job for job in run.snapshot()["plan"] if job["slot"] == "pets"]
    assert not free and [job["name"] for job in kept] == ["Electro Owl"]


def test_a_busy_queue_is_not_opened_for_what_is_known(start, monkeypatch):
    run = start()
    visit.recall(run)
    game = SimpleNamespace(mobile=run)
    opened = []
    monkeypatch.setattr(upgrade, "list_shown", lambda game: True)
    monkeypatch.setattr(upgrade, "tab_free", lambda *args: 0)
    monkeypatch.setattr(upgrade, "open_tab", lambda game, tab, lst: opened.append(tab))
    jobs.observe_busy(game, None, ["building", "research", "pets"])
    assert opened == ["army"] and run.available["pets"] == 0


def written(name, behind):
    letters = np.zeros((920, 1600), np.uint8)
    cv2.putText(letters, name, (130, 75), cv2.FONT_HERSHEY_DUPLEX, 0.9, 255, 2)
    screen = np.full((920, 1600, 3), behind, np.uint8)
    screen[cv2.dilate(letters, np.ones((7, 7), np.uint8)) > 0] = 0  # the game's dark rim
    screen[letters > 128] = 255
    return screen


def test_a_name_is_found_again_over_snow(monkeypatch):
    monkeypatch.setattr(accounts, "hud_height", None)
    known = accounts.name_mask(written("Herobrine", 90))
    snowy = written("Herobrine", 250)
    assert accounts.name_mask(snowy) is None
    assert accounts.still_shows(snowy, known)
    assert accounts.still_shows(np.roll(snowy, 2, axis=1), known)  # as the Builder Base places it
    assert not accounts.still_shows(written("Notch 77", 250), known)
    for longer in ("Herobrine 2", "Herobrine2", "Herobrine_2", "Herobrine-2"):  # another account's
        assert not accounts.still_shows(written(longer, 90), known)


def _with_base(run, *busy):
    """Three builders in the Builder Base, ``busy`` seconds left on their upgrades; its laboratory busy for long."""
    village = run.bot.village
    village.builder_base_builders = 3
    village.bb_rising = {1000044: tuple((8, NOW + left) for left in busy), 4000042: ((16, NOW + 90 * HOUR),)}
    village.builder_finishing = {"builders": tuple(NOW + left for left in busy), "lab": (NOW + 90 * HOUR,)}
    run.bot.config.builder.upgrade = True


CROSSBOW = ("bb_builders", "X-Bow", "gold", 6_000_000)
BARRACKS = ("bb_builders", "Builder Barracks", "elixir", 3_000_000)


def test_the_builder_bases_free_builders_are_told_with_what_they_can_start(start):
    run = start()
    assert visit.recall(run)
    _with_base(run, 2 * HOUR)
    run.prices.update([CROSSBOW, BARRACKS, ("bb_builders", "Battle Copter", "elixir", 2_700_000)])
    run.base_balance = Loot(7_000_000, 1_000_000, 0)
    base = [job for job in run.snapshot()["plan"] if job["place"] == "builder" and job["slot"] == "builders"]
    assert [(job["name"], job["at"] - NOW, job.get("missing")) for job in base] == [
        ("X-Bow", 60, 0), ("Builder Barracks", 60, 2_000_000), ("Cannon → 9", 2 * HOUR, None)]
    assert run.balance is None or run.snapshot()["plan"]  # (the home village's loot is its own)

    run.prices = {offer for offer in run.prices if not offer[0].startswith("bb_")}
    free = [job for job in run.snapshot()["plan"] if job["at"] == NOW + 60 and job["place"] == "builder"]
    assert free == [dict(place="builder", slot="builders", name="", at=NOW + 60)] * 2  # nothing seen: just free


def test_the_builder_base_is_sailed_to_only_for_somebody_new_to_give_work(start, monkeypatch):
    run = start()
    assert visit.recall(run)
    _with_base(run, 2 * HOUR, 3 * HOUR, 4 * HOUR)
    assert not run.base_due()  # everybody is busy
    monkeypatch.setattr("time.time", lambda: NOW + 2 * HOUR + 1)
    assert run.base_due()
    run.base_look = NOW + 2 * HOUR + 1  # tried: too little loot
    run.counted("bb_builders", 1)
    run.counted("bb_lab", 0)
    visit.remember(run)
    later = start(after=2 * HOUR + 600)
    assert visit.recall(later)
    _with_base(later, 2 * HOUR, 3 * HOUR, 4 * HOUR)
    assert not later.base_due()
    monkeypatch.setattr("time.time", lambda: NOW + 3 * HOUR + 1)
    assert later.base_due()  # one more is free
    for off in ("upgrade", "mode"):
        cfg = later.bot.config.builder if off == "upgrade" else later.bot.config.bot
        before = getattr(cfg, off)
        setattr(cfg, off, False if off == "upgrade" else "home")
        assert not later.base_due()
        setattr(cfg, off, before)
    later.base_look = NOW + 3 * HOUR
    later.payments[later.key].append((CROSSBOW, NOW + 3 * HOUR, 10 * HOUR))
    monkeypatch.setattr("time.time", lambda: NOW + 3 * HOUR + 60)
    assert not later.base_due()
    monkeypatch.setattr("time.time", lambda: NOW + 3 * HOUR + session_module.BASE_AGAIN + 1)
    assert later.base_due()


def test_a_builder_base_payment_is_its_own_and_boosted(start, monkeypatch):
    run = start()
    assert visit.recall(run)
    _with_base(run)
    run.base_balance = Loot(7_000_000, 0, 0)
    run.prices.add(CROSSBOW)
    run.durations[CROSSBOW] = 10 * HOUR
    run.available["bb_builders"] = 3
    before = run.balance
    run.spent("buildings", "X-Bow", SimpleNamespace(kind="gold", price=6_000_000), Loot(1_000_000, 0, 0), builder=True)
    assert run.balance == before and run.base_balance.gold == 1_000_000 and run.available["bb_builders"] == 2
    assert run.snapshot()["started"][-1]["builder"]
    assert visit.timers_known(run)
    ends = {job["name"]: job["at"] for job in run.snapshot()["plan"] if job["place"] == "builder"}
    assert ends["X-Bow"] == NOW + 60 + 10 * HOUR
    run.boosts = [(NOW + 60, NOW + 60 + 1800)]
    ends = {job["name"]: job["at"] for job in run.snapshot()["plan"] if job["place"] == "builder"}
    assert ends["X-Bow"] == NOW + 60 + 10 * HOUR - 9 * 1800


@pytest.fixture
def base_list(start, monkeypatch):
    """The Builder Base on screen, its list with an X-Bow and a Builder Barracks in it, and three builders free."""
    run = start()
    assert visit.recall(run)
    _with_base(run)
    see = SimpleNamespace(run=run, loot=[7_000_000, 3_500_000], late=0, paid=[], free=3, listed=0, game=run.bot.game)
    shop = {"gold": ("X-Bow", 6_000_000), "elixir": ("Builder Barracks", 3_000_000)}
    row = {kind: build_list.Row(kind, price, 1400, 330, 23) for kind, (_, price) in shop.items()}
    game = see.game
    game.mobile, game.size, game.list_tab = run, (1718, 773), (True, "buildings")
    game.device.phone_name, game.wait, game.refresh = "POCO", lambda _: None, lambda: None
    shown = []  # the balances still to be read before the payment shows

    def read(shift=0):
        return Loot(*(shown.pop(0) if shown else see.loot), 0)

    def pay(game, row, lst):
        shown[:] = [list(see.loot)] * see.late
        see.loot[row.kind == "elixir"] -= row.price
        see.paid.append(shop[row.kind][0])
        see.free -= 1
        return build_list.UPGRADED

    def open_list(game):
        see.listed += 1
        return True

    def picked(game, budget, *_, **__):
        return [(0, row[kind], shop[kind][0]) for kind, most in budget.items()
                if row[kind].price <= most and shop[kind][0] not in see.paid]

    for name, does in dict(
        _open_list=open_list, _list_open=lambda *_: True, list_shown=lambda _: True, _leave=lambda _: None,
        open_tab=lambda *_: None, tab_open=lambda *_: True, tab_free=lambda *_: see.free, tab_scale=lambda *_: 1.0,
        set_filter=lambda *_, **__: True, picked_rows=picked, upgrade_row=pay,
        find_row=lambda game, kind, *_: row[kind], _none_picked_lately=lambda *_: False,
        _none_picked=lambda *_: None, _passed_over=lambda _: set(), _pass_over=lambda *_: None,
    ).items():
        monkeypatch.setattr(upgrade, name, does)
    for name, does in dict(free_builders=lambda _: see.free, free_lab=lambda _: 0, open_tab=lambda *_: None,
                           forget_filters=lambda _: None, tab_free=lambda *_: see.free).items():
        monkeypatch.setattr(build_list, name, does)
    monkeypatch.setattr(base, "observe_builders", lambda *_: None)
    monkeypatch.setattr(base, "close_all_windows", lambda _: None)
    monkeypatch.setattr(jobs, "durations", lambda screen, rows: {rows[0]: 12 * 24 * HOUR})
    monkeypatch.setattr(jobs, "eligible_names", lambda game, tab, rows, lst: {r: shop[r.kind][0] for r in rows})
    see.start = lambda: base.start(game, run.bot.config.builder, read, 3)
    return see


@pytest.mark.parametrize("late", [0, 2])  # (the new balance can take a moment to show)
def test_the_builder_bases_free_builders_are_put_to_work(base_list, late):
    base_list.late = late
    assert base_list.start() == 2 and sorted(base_list.paid) == ["Builder Barracks", "X-Bow"]
    run = base_list.run
    assert {(item[1], seconds) for item, _, seconds in run.payments[run.key] if item[0] == "bb_builders"} == {
        ("X-Bow", 12 * 24 * HOUR), ("Builder Barracks", 12 * 24 * HOUR)}
    assert not run.unverified and run.base_balance == Loot(1_000_000, 500_000, 0)
    assert run.base_look and not run.base_due()  # one builder is left, with too little loot


def test_a_builder_base_payment_that_never_shows_ends_the_payments(base_list):
    base_list.late = jobs.DEBIT_LOOKS
    assert base_list.start() == 0 and len(base_list.paid) == 1
    assert base_list.run.unverified and not base_list.run.base_due()
    base_list.listed = 0
    assert base_list.start() == 0 and not base_list.listed


def test_with_nobody_free_the_builder_bases_list_is_opened_once(base_list):
    base_list.free = 0
    for _ in range(3):
        assert base_list.start() == 0
    assert base_list.listed == 1 and not base_list.paid
    assert base_list.run.available["bb_builders"] == 0


def test_a_builder_base_time_that_wasnt_read_is_looked_up_on_the_next_visit(base_list, start, monkeypatch):
    monkeypatch.setattr(jobs, "durations", lambda *_: {})
    assert base_list.start() == 2
    assert visit.timers_known(base_list.run)  # (from there, the village can't be exported)
    visit.remember(base_list.run)
    later = start(after=600)
    assert visit.recall(later) and not visit.timers_known(later)


def test_upgrades_started_by_hand_in_the_builder_base_are_looked_up_on_the_next_visit(base_list, monkeypatch):
    run = base_list.run
    base_list.free = 0
    assert base_list.start() == 0
    assert visit.timers_known(run)  # (so soon after an export, another one won't tell either)
    monkeypatch.setattr("time.time", lambda: NOW + HOUR)
    assert base_list.start() == 0
    assert not visit.timers_known(run)  # three at work there, and none the export or a payment tells of
    _with_base(run, 2 * HOUR, 3 * HOUR, 4 * HOUR)
    assert visit.timers_known(run)
    run.available.update(bb_builders=None)
    assert visit.timers_known(run)  # (not read)


def test_nothing_is_tried_in_the_builder_base_of_a_player_not_known(base_list):
    base_list.run.key = None
    base_list.run.sync = lambda: None
    assert base_list.start() == 0 and not base_list.listed


def test_collectors_are_left_to_fill_between_quick_passes(start):
    run = start()
    assert visit.recall(run) and run.collectors_due("home") and run.collectors_due("builder")
    run.emptied("home")
    visit.remember(run)
    soon = start(after=60 + 19 * HOUR)
    assert visit.recall(soon) and not soon.collectors_due("home") and soon.collectors_due("builder")
    visit.remember(soon)
    later = start(after=60 + 20 * HOUR)
    assert visit.recall(later) and later.collectors_due("home")
