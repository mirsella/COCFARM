from datetime import datetime
from types import SimpleNamespace

import numpy as np
import pytest

from farmbot import panel, phone
from farmbot.config import UpgradeConfig, load_config
from farmbot.game import T
from farmbot.history import AttackRecord
from farmbot.mobile import alchemist as a
from farmbot.mobile.session import Reading, Session
from farmbot.tasks.search import Loot
from farmbot.townhall import Village

SIZES = dict(gold=20_000_000, elixir=24_000_000, dark=360_000)


@pytest.mark.parametrize(
    "bank,pair,quote",
    [
        (Loot(18_000_000, 20_000_000, 50_000), ("gold", "dark"), (1_500_000, 10_100)),
        (Loot(0, 10_000_000, 310_000), ("dark", "gold"), (10_000, 1_515_000)),
        (
            Loot(13_000_000, 23_000_000, 300_000),
            ("elixir", "gold"),
            (1_500_000, 1_515_000),
        ),
    ],
)
def test_fullness_uses_each_storage_capacity(bank, pair, quote):
    option = a.choose(bank, SIZES, 1, UpgradeConfig())
    assert (option.source, option.target) == pair
    assert option.valid(*quote)
    assert not option.valid(quote[0], quote[1] // 10)
    assert not option.valid(quote[0] * 2, quote[1] * 2)


def test_close_to_even_or_full_limits_the_amount_and_unknown_means_skip():
    cfg = UpgradeConfig()
    bank = Loot(20_000_000, 23_760_000, 359_000)
    choice = a.choose(bank, SIZES, 1, cfg)
    assert 0 < choice.limit < 240_000
    assert (bank.gold - choice.limit) / SIZES["gold"] >= (
        bank.elixir + choice.limit * 1.01
    ) / SIZES["elixir"]
    cfg.reserve_gold = 19_990_000
    assert a.choose(bank, SIZES, 1, cfg).limit == 10_000
    assert not a.choose(Loot(21_000_000, 24_000_000, 360_000), SIZES, 1, cfg)
    assert not a.choose(None, SIZES, 1, cfg)
    assert not a.choose(bank, {}, 1, cfg)
    assert not a.choose(bank, SIZES, 0, cfg)
    assert a.choose(Loot(20_000_000, 8_000_000, 0), SIZES, 1, cfg).target == "dark"


class WindowGame:
    size = 1200, 675
    paid = False

    def __init__(self):
        self.screen = np.zeros((675, 1200, 3), dtype=np.uint8)
        self.screen[311:330, 801:827] = (20, 200, 125)
        self.screen[298:346, 653:701] = (230, 15, 235)
        self.screen[298:346, 930:978] = (85, 44, 71)
        self.screen[477:506, 925:1050] = (25, 202, 125)
        self.taps = []
        self.words = [
            ((600, 46), "alchemistlevel1"),
            ((988, 489), "convert"),
            ((675, 414), "1500000"),
            ((953, 414), "10100"),
        ]

    def find(self, name, region=None):
        return SimpleNamespace(x=1053, y=51)

    def read_number(self, box, font):
        return 1_500_000 if box.x < 800 else 10_100

    def has(self, name):
        return name == T.GEM

    def find_any_size(self, name, *args, **kwargs):
        assert name == T.GEM
        return [object()] if self.paid else []

    def wait(self, seconds):
        pass

    def refresh(self):
        return self.screen

    def tap_once(self, x, y):
        self.taps.append((x, y))


@pytest.mark.parametrize(
    "reason", ["free", "gem", "grey", "price", "touch", "cooldown", "wrong title"]
)
def test_only_verified_exchange_gets_one_tap(monkeypatch, reason):
    game = WindowGame()
    monkeypatch.setattr(a, "_words", lambda image: game.words)
    if reason == "gem":
        game.paid = True
    if reason == "grey":
        game.screen[477:506, 925:1050] = 180
    if reason == "price":
        game.words[-1] = ((953, 414), "1010")
    if reason == "cooldown":
        game.words.append(((990, 550), "availablein:"))
    if reason == "wrong title":
        game.words.pop(0)
    active = iter([True, True, reason != "touch"])
    choice = a.Exchange("elixir", "dark", 1_500_000, 100_000, 1)
    paid = a._convert(game, 1, choice, lambda: next(active))
    assert game.taps == ([(988, 491)] if reason == "free" else [])
    assert bool(paid) == (reason == "free")


@pytest.mark.parametrize("interrupted", [False, True])
def test_visit_and_totals_include_only_observed_changes(
    tmp_path, monkeypatch, interrupted
):
    cfg = load_config("android/phone.toml")
    cfg.home = tmp_path
    assert not cfg.upgrade.enabled
    panel.change(cfg, "upgrade.enabled", "true")
    assert cfg.upgrade.alchemist
    village = Village(15, tag="#DEMO", helpers={a.HELPER: (1, 0)})
    before = Loot(18_000_000, 20_000_000, 50_000)
    after = Loot(16_500_000, 20_000_000, 60_100)
    readings = iter([before, after])
    game = WindowGame()
    game.device = SimpleNamespace(player_touch=0)
    game.click = lambda *a, **k: False
    game.deselect = lambda always: None
    bot = SimpleNamespace(
        config=cfg,
        village=village,
        game=game,
        _settled_resources=lambda: next(readings),
        _storage_sizes=lambda: SIZES,
        _no_battle=lambda: None,
        _centred=lambda: None,
        games_score=lambda: (None, None),
        session_fields=lambda: [],
    )
    mobile = game.mobile = Session(bot)
    mobile.sync()
    mobile.spent(
        "army",
        "Lightning Spell",
        SimpleNamespace(kind="elixir", price=4_000_000),
        before,
    )
    empty = Reading(mobile.key, 0, Loot(0, 0, 0))
    mobile.transfer("Treasury", empty, Loot(0, 600, 500))
    mobile.transfer("Elixir cart", empty, Loot(0, 80, 999), builder=True)
    mobile.transfer("Collectors", Reading(mobile.key, -1, before), after)
    monkeypatch.setattr(a, "_open", lambda *args: True)

    def convert(game, level, exchange, active):
        assert active() and exchange.valid(1_500_000, 10_100)
        if interrupted:
            game.device.player_touch += 1
        return 1_500_000, 10_100

    monkeypatch.setattr(a, "_convert", convert)
    a.visit(bot)
    a.visit(bot)  # second call does not read or pay again
    tally = phone.Tally()
    tally.home.append(
        AttackRecord(
            datetime.now(),
            before,
            before,
            Loot(18_000_000, 20_000_100, 50_000),
            search_cost=1400,
            detail={"player": mobile.key},
        )
    )
    totals = tally.did(bot, mobile.snapshot())["totals"]
    for total in totals:
        assert total.pop("accounts") == {
            mobile.key: {k: v for k, v in total.items() if k != "name"}
        }
    assert totals[0] == dict(
        name="Home village",
        gold=1400 if interrupted else -1_498_600,
        elixir=700,
        dark=500 if interrupted else 10_600,
        excluded=1 + interrupted,
    )
    assert totals[1] == dict(name="Builder Base", gold=0, elixir=80, dark=0, excluded=0)
    assert mobile.balance == (None if interrupted else after)


def test_choose_reels_and_reduce_amount_before_accepting(monkeypatch):
    game = WindowGame()
    game.screen[481:499, 877:894] = 250
    win = a.Window(600, 51, 1)
    pairs = iter([("gold", "elixir"), ("elixir", "gold"), *[("elixir", "dark")] * 3])
    amounts = iter([(1_500_000, 10_100), (750_000, 5_050), (750_000, 5_050)])
    monkeypatch.setattr(a, "_inspect", lambda *args: (win, next(pairs), []))
    monkeypatch.setattr(a, "_quote", lambda *args: next(amounts))
    gestures = []
    game.swipe = lambda *args: gestures.append(args)
    choice = a.Exchange("elixir", "dark", 800_000, 5400, 1)
    assert a._convert(game, 1, choice, lambda: True) == (750_000, 5050)
    assert [g[0] for g in gestures] == [677, 954, 885]
    assert game.taps == [(988, 491)]


def test_saved_job_and_transfers_survive_switch_without_pooling_player_totals(tmp_path):
    cfg = load_config("android/phone.toml")
    cfg.home = tmp_path
    bot = SimpleNamespace(
        config=cfg,
        village=Village(15, tag="#ONE"),
        game=SimpleNamespace(device=SimpleNamespace(player_touch=0)),
        read_resources=lambda: Loot(0, 0, 0),
        games_score=lambda: (None, None),
        session_fields=lambda: [],
    )
    session = Session(bot)
    tally = phone.Tally()
    zero = Loot(0, 0, 0)
    keys = []
    for i, tag in enumerate(("#ONE", "#TWO"), 1):
        bot.village = Village(15, tag=tag)
        session.sync()
        keys.append(session.key)
        session.transfer("Treasury", session.before_collection(), Loot(i, i, 0))
        session.spent(
            "army", "Lightning", SimpleNamespace(kind="elixir", price=i * 100), zero
        )
        tally.builder_done(
            dict(gained=Loot(i * 500, 0, 0), stages=1, stars=i, player=session.key)
        )
        tally.home.append(
            AttackRecord(
                datetime.now(),
                zero,
                zero,
                Loot(i * 200, 0, 0),
                detail={"player": session.key, "seconds": 61},
                stars=i,
            )
        )
        if i == 1:
            tally.home.append(AttackRecord(datetime.now(), zero, zero))
            tally.builder_done(dict(gained=None))
    progress = session.snapshot()
    assert [job["cost"] for job in progress["started"]] == [100, 200]
    result = tally.did(bot, progress)
    home, builder = result["villages"]
    assert [r["credited"] for r in home["results"]] == [[200, 0, 0], None, [400, 0, 0]]
    assert [r["stars"] for r in builder["results"]] == [1, None, 2]
    assert [r["player"] for r in builder["results"]] == [keys[0], None, keys[1]]
    home, builder = result["totals"]
    assert home["gold"] == 603 and home["excluded"] == 1
    assert builder["gold"] == 1500 and builder["excluded"] == 1
    assert [home["accounts"][k]["gold"] for k in keys] == [201, 402]
    assert [builder["accounts"][k]["gold"] for k in keys] == [500, 1000]


def test_stopping_before_results_does_not_train_on_the_previous_battle(tmp_path):
    cfg = load_config("android/phone.toml")
    cfg.home = tmp_path
    session = Session(SimpleNamespace(config=cfg, village=Village(15, tag="#ONE")))
    session.sync()
    calls = []
    session.search = SimpleNamespace(done=lambda *args: calls.append(args))
    session.result = SimpleNamespace(stars=3)
    session.settled(SimpleNamespace(detail={"player": session.key}))
    assert calls == [()]
    assert not session.snapshot()["samples"]


@pytest.mark.parametrize(
    "balance,touched",
    [(None, False), (10, False), (19, False), (20, True), (20, False)],
)
def test_only_exact_uninterrupted_debits_are_upgrade_spending(
    tmp_path, monkeypatch, balance, touched
):
    from farmbot.tasks import build_list, upgrade

    cfg = load_config("android/phone.toml")
    cfg.home = tmp_path
    game = WindowGame()
    game.device = SimpleNamespace(player_touch=0, phone_name="phone")
    game.list_tab = (False, "buildings")
    cfg.upgrade.enabled = True
    session = game.mobile = Session(
        SimpleNamespace(config=cfg, village=Village(15, tag="#ONE"))
    )
    session.sync()
    session.balance = Loot(100, 100, 1)
    row = build_list.Row("gold", 80, 100, 100, 20)
    monkeypatch.setattr(upgrade, "_phone_job", lambda *args: "Spell Tower")
    monkeypatch.setattr(upgrade.hud, "inset", lambda *args, **kw: 0)
    monkeypatch.setattr(upgrade, "tab_scale", lambda *args: 1.0)
    attempts = []
    monkeypatch.setattr(
        upgrade,
        "upgrade_row",
        lambda *args: attempts.append(row) or build_list.UPGRADED,
    )

    def read(shift):
        game.device.player_touch = int(touched)
        return None if balance is None else Loot(balance, 100, 1)

    budget = upgrade.Budget({"gold": 90}, {"gold": 10})
    args = game, row, budget, read, "building", build_list.HOME
    if balance == 20 and not touched:
        assert upgrade._spend(*args) == build_list.UPGRADED
        assert budget["gold"] == 10
        assert session.started == [("builders", "Spell Tower", "gold", 80)]
    else:
        for _ in range(2):
            with pytest.raises(upgrade.UnverifiedPayment):
                upgrade._spend(*args)
        assert session.snapshot()["unverified"] == ["Spell Tower"]
        assert session.balance is None and not session.started
    assert attempts == [row]
