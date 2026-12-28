"""Learn from my battles (farmbot/tuner.py): one small change at a time, half
the battles with it and half without, and only a real gain is kept."""

import json
import random
from dataclasses import asdict, fields
from types import SimpleNamespace

import numpy as np
import pytest

from farmbot import commander, tuner
from farmbot.config import AttackConfig, Config
from farmbot.form import BY_PATH
from farmbot.result import Result
from farmbot.tasks.search import Loot
from farmbot.tunerparts import judge, knobs, words
from farmbot.tunerparts.judge import NEW, OWN
from farmbot.tunerparts.knobs import FARM, STARS

DRAGONS = {"units": {"dragon": 15}, "spells": {"rage_spell": 5}, "heroes": ["barbarian_king", "archer_queen"],
           "unknown": 0}
BARCH = {"units": {"barbarian": 100, "archer": 100}, "spells": {"rage_spell": 5}, "heroes": ["barbarian_king"],
         "unknown": 0}
SEEN = {"scrolls": False, "far_quakes": False}


class Farm:
    """An account's battles, fought without a game: each is begun, "fought"
    (the commander's line written, a result put on the game) and taken in."""

    def __init__(self, folder, kind=STARS, army=DRAGONS):
        self.cfg = Config()
        self.cfg.bot.learn_attacks = True
        self.cfg.bot.history = str(folder / "attacks.csv")
        self.path = folder / "Ava.tuner.json"
        self.kind, self.army, self.town_hall = kind, army, 13
        self.game = SimpleNamespace(clock=lambda: self.now, last_result=None, bar_page=0, quake_screen=0,
                                    connection_drops=0, deploy_failed=None, commander_battle="")
        self.now, self.count = 1000.0, 0
        self.rng = random.Random(4)

    def begin(self, **how):
        return tuner.begin(self.game, self.cfg, self.path, self.kind, self.town_hall, rng=self.rng, **how)

    def fight(self, battle, damage=60, stars=2, taken=0.7, seconds=100.0, settings=None, record=True):
        self.now += seconds
        self.count += 1
        self.game.commander_battle = f"battle-{self.count}-"
        self.game.last_result = None if damage is None else Result(stars, damage)
        if record:
            commander.write(self.cfg, {
                "what": "result", "battle": self.game.commander_battle, "army": self.army,
                "settings": {k: getattr(settings or battle.cfg.attack, k) for k in commander.FOUGHT_WITH}})
        battle.done(taken)
        self.now += 60

    def play(self, **how):
        battle = self.begin()
        self.fight(battle, **how)
        return battle

    @property
    def state(self):
        return tuner.load(self.path)

    @property
    def setup(self):
        state = self.state
        return next(s for s in state["setups"] if s["id"] == state["current"][self.kind])

    @property
    def trial(self):
        return self.setup["trial"]


@pytest.fixture
def farm(tmp_path):
    return Farm(tmp_path)


def _begun(farm):
    """``farm`` with its army seen and the first change under trial."""
    farm.play()
    farm.play()
    return farm


# ------------------------------------------------- which battles
def test_it_is_off_until_switched_on():
    assert Config().bot.learn_attacks is False
    assert tuner.kind_of(Config(), for_bonus=False, dark=False, games=False) is None


def test_only_farming_and_star_bonus_battles_are_learned_from():
    cfg = Config()
    cfg.bot.learn_attacks = True
    ask = {"for_bonus": False, "dark": False, "games": False}
    assert tuner.kind_of(cfg, **ask) == FARM
    assert tuner.kind_of(cfg, **{**ask, "for_bonus": True}) == STARS
    assert tuner.kind_of(cfg, **{**ask, "dark": True}) is None  # a dark elixir run
    assert tuner.kind_of(cfg, **{**ask, "games": True}) is None  # a Clan Games challenge going
    assert tuner.kind_of(cfg, **{**ask, "for_bonus": True, "games": True}) is None
    cfg.attack.league_bonus = True
    assert tuner.kind_of(cfg, **ask) is None


@pytest.mark.parametrize("how, held", [("off", False), ("suggest", False), ("plan", True), ("full", True)])
def test_it_waits_while_the_commander_plans_farming_battles(how, held, tmp_path):
    cfg = Config()
    cfg.bot.learn_attacks, cfg.ai.commander, cfg.ai.commander_farming = True, how, True
    assert (tuner.kind_of(cfg, False, False, False) is None) is held
    assert (tuner.status(tmp_path / "x.tuner.json", cfg) == [words.on_hold()]) is held


def test_any_other_battle_is_fought_with_the_settings_themselves(farm):
    battle = tuner.begin(farm.game, farm.cfg, farm.path, None)
    assert battle.cfg is farm.cfg
    battle.done(0.5)
    assert not farm.path.exists()


def test_with_no_history_kept_nothing_is_tried(farm):
    farm.cfg.bot.history = ""
    assert farm.begin().cfg is farm.cfg


# ------------------------------------------------- the trial
def test_the_first_battle_only_shows_the_army(farm):
    battle = farm.play()
    assert asdict(battle.cfg.attack) == asdict(farm.cfg.attack)
    assert farm.state["army"]["units"] == DRAGONS["units"] and farm.state["setups"] == []
    farm.play()
    assert len(farm.trial["rows"]) == 1


def test_a_trial_changes_one_setting_and_never_the_users_own(farm):
    before = asdict(farm.cfg)
    _begun(farm)
    trial, sides = farm.trial, []
    for _ in range(12):
        battle = farm.play()
        changed = {f.name for f in fields(AttackConfig)
                   if getattr(battle.cfg.attack, f.name) != getattr(farm.cfg.attack, f.name)}
        assert changed == ({trial["knob"]} if battle.side == NEW else set())
        sides.append(battle.side)
    assert set(sides) == {OWN, NEW}
    assert asdict(farm.cfg) == before


def test_the_sides_are_shuffled_two_by_two(farm):
    farm.play()
    sides = [farm.play().side for _ in range(40)]
    pairs = [tuple(sides[i:i + 2]) for i in range(0, 40, 2)]
    assert set(pairs) == {(OWN, NEW), (NEW, OWN)}


def test_the_farms_folder_stays_on_the_copied_settings(farm):
    farm.cfg.home = "somewhere"
    farm.play()
    assert farm.begin().cfg.home == "somewhere"


@pytest.mark.parametrize("spoil", ["no result", "no damage", "no record", "connection", "not down", "too long",
                                   "other settings"])
def test_a_battle_that_went_wrong_is_fought_again_on_the_same_side(farm, spoil):
    farm.cfg.attack.sides = ["nw", "ne"]  # (the first change tried is then one the battle's log tells)
    _begun(farm)
    rows, battle = len(farm.trial["rows"]), farm.begin()
    how = {}
    if spoil == "no result":
        how["damage"] = None
    elif spoil == "no damage":
        how = {"damage": 1}
    elif spoil == "no record":
        how["record"] = False
    elif spoil == "connection":
        farm.game.connection_drops += 1
    elif spoil == "not down":
        farm.game.deploy_failed = "refused"
    elif spoil == "too long":
        how["seconds"] = 5000.0
    elif spoil == "other settings":
        value = 99.0 if isinstance(battle.value, float) else "?"
        assert battle.knob in commander.FOUGHT_WITH
        how["settings"] = tuner.replace(battle.cfg.attack, **{battle.knob: value})
    if spoil == "no damage":
        farm.game.last_result = None
        farm.now += 100
        farm.game.commander_battle = "odd"
        commander.write(farm.cfg, {"what": "result", "battle": "odd", "army": farm.army, "settings": {}})
        farm.game.last_result = Result(1, None)
        battle.done(0.5)
    else:
        farm.fight(battle, **how)
    assert len(farm.trial["rows"]) == rows and farm.trial["lost"][battle.side] == 1
    farm.game.deploy_failed = None
    assert farm.begin().side == battle.side


def test_a_battle_that_never_came_back_is_fought_again(farm):
    """Failed, stopped, or you took over: ``attack.attack`` raised."""
    _begun(farm)
    rows, battle = len(farm.trial["rows"]), farm.begin()
    again = farm.begin()
    assert again.side == battle.side and len(farm.trial["rows"]) == rows
    assert farm.trial["lost"][battle.side] == 1


def test_a_change_that_loses_battles_is_given_up(farm):
    _begun(farm)
    first = farm.trial
    for _ in range(200):
        battle = farm.begin()
        if (farm.trial or {}).get("id") != first["id"]:
            break
        if battle.side == OWN:
            farm.fight(battle)
    assert farm.setup["done"][f"{first['knob']}={first['value']}"]["outcome"] == "worse"


def test_farming_battles_need_their_loot_read(tmp_path):
    farm = _begun(Farm(tmp_path, FARM))
    rows = len(farm.trial["rows"])
    farm.play(taken=None)
    assert len(farm.trial["rows"]) == rows


def test_a_base_that_fills_the_storages_isnt_counted(tmp_path):
    farm = _begun(Farm(tmp_path, FARM))
    rows, base = len(farm.trial["rows"]), Loot(500_000, 500_000, 5_000)
    battle = farm.begin(target=base, room={"gold": 100_000, "elixir": 100_000})
    assert battle.side == "" and asdict(battle.cfg.attack) == asdict(farm.cfg.attack)
    farm.fight(battle)
    assert len(farm.trial["rows"]) == rows
    assert farm.begin(target=base, room={"gold": 100_000, "elixir": 900_000}).side  # (not both: left as usual)


def test_a_broken_file_or_battle_never_stops_the_farm(farm, monkeypatch):
    farm.path.write_text("{", encoding="utf-8")
    battle = farm.begin()
    farm.fight(battle)
    monkeypatch.setattr(tuner, "_begin", lambda *a: 1 / 0)
    assert farm.begin().cfg is farm.cfg
    monkeypatch.setattr(tuner, "load", lambda *a: 1 / 0)
    battle.done(0.5)


# ------------------------------------------------- the army and the settings it belongs to
def test_another_army_starts_afresh_and_the_first_comes_back(farm):
    _begun(farm)
    first, rows = farm.setup["id"], len(farm.trial["rows"])
    farm.army = BARCH
    farm.play()  # (one battle may be a misread)
    assert farm.setup["id"] == first and farm.state["maybe"]
    assert farm.play().side == ""  # fought with the settings themselves, and shows the same army
    farm.play()
    assert farm.setup["id"] != first and len(farm.trial["rows"]) == 1
    farm.army = DRAGONS
    farm.play(), farm.play(), farm.play()
    assert farm.setup["id"] == first and len(farm.trial["rows"]) == rows + 1


def test_a_misread_army_is_only_one_battle_lost(farm):
    _begun(farm)
    setup, rows = farm.setup["id"], len(farm.trial["rows"])
    farm.army = BARCH
    farm.play()
    farm.army = DRAGONS
    farm.play()
    farm.play()
    assert farm.setup["id"] == setup and len(farm.trial["rows"]) == rows + 1


@pytest.mark.parametrize("change", ["town hall", "attack setting", "red line", "habit"])
def test_a_related_change_starts_afresh(farm, change):
    _begun(farm)
    first = farm.setup["id"]
    if change == "town hall":
        farm.town_hall += 1
    elif change == "attack setting":
        farm.cfg.attack.unit_roles = not farm.cfg.attack.unit_roles
    elif change == "red line":
        farm.cfg.redline.enabled = False
    else:
        farm.cfg.human.few_sides = True
    farm.play()
    assert farm.setup["id"] != first and len(farm.trial["rows"]) == 1


def test_settings_that_change_nothing_here_keep_the_trial(farm):
    _begun(farm)
    first = farm.setup["id"]
    farm.cfg.attack.star_spell_delay = 12.0  # (war and ranked only)
    farm.cfg.attack.super_troops = True
    farm.cfg.attack.no_loot_seconds = 40.0  # (a Star Bonus battle isn't left over loot)
    farm.town_hall = None  # (not read this time)
    farm.play()
    assert farm.setup["id"] == first


def test_counts_a_little_off_are_the_same_army():
    army = {**DRAGONS, **SEEN}
    assert tuner.same_army(army, {**army, "units": {"dragon": 14}, "heroes": []})
    assert tuner.same_army(army, {**army, "units": {"dragon": None}})
    assert not tuner.same_army(army, {**army, "units": {"dragon": 5}})
    assert not tuner.same_army(army, {**army, "spells": {}})


# ------------------------------------------------- what it may change
def _applies(name, army=None, kind=None, **settings):
    knob = knobs.BY_NAME[name]
    return knob.applies(tuner.replace(AttackConfig(), **settings), {**DRAGONS, **SEEN, **(army or {})})


def test_every_value_tried_is_one_the_window_allows():
    for knob in knobs.KNOBS:
        for value in knob.tries:
            cfg = Config()
            setattr(cfg.attack, knob.name, value)
            cfg.validate()
            field = BY_PATH.get(f"attack.{knob.name}")
            if field is not None and field.low is not None:
                shown = value * 100 if field.kind == "percent" else value
                assert field.low <= shown <= field.high
            assert not words.say(knob.name, value).startswith(knob.name)


def test_nothing_that_spends_or_changes_the_army_is_tried():
    assert not {k.name for k in knobs.KNOBS} & {"army", "recipe", "super_troops", "use_siege", "zap_air_defenses",
                                               "dark_run", "revive_heroes"}


def test_changes_that_would_do_nothing_are_skipped():
    quakes = {"spells": {"earthquake_spell": 4, "rage_spell": 2}}
    for name in ("push_lead", "funnel", "rage_ahead"):  # they need Earthquakes that open the way in
        assert not _applies(name)
        assert not _applies(name, {"spells": {"earthquake_spell": 3, "rage_spell": 1}})
        assert not _applies(name, quakes, quake_aim="spots")
        assert not _applies(name, quakes, spells="bat")
        assert _applies(name, quakes)
    assert not _applies("rage_ahead", {"spells": {"earthquake_spell": 8}})  # no Rage or Haste brought
    assert not _applies("rage_ahead", {**quakes, "scrolls": True})
    assert not _applies("funnel", quakes, push_lead="heroes")
    assert not _applies("hero_ability_delay", {"heroes": []})
    assert not _applies("hero_ability_delay", hero_abilities=False)
    assert not _applies("hero_ability_delay", ability_health=0.5)  # (they go by health)
    assert not _applies("waves", {"scrolls": True})
    assert not _applies("waves", {"units": {"barch_squad": 1}})
    assert not _applies("pair_sides", quakes)  # (from one side anyway)
    assert not _applies("pair_sides", hero_walk="queen")
    assert not _applies("pair_sides", sides=["nw", "ne"])
    assert not _applies("no_loot_seconds", end_when_no_loot=False)


def test_leaving_the_battle_is_only_tried_when_farming(tmp_path):
    for name in ("no_loot_seconds", "end_at_loot_share"):
        assert knobs.BY_NAME[name].kinds == (FARM,)


def test_war_only_settings_are_never_tried():
    """A battle for the Star Bonus isn't sent in from one side (bot.py: push=False), so these do nothing there."""
    assert not {k.name for k in knobs.KNOBS} & {"star_spell_delay", "star_spell_depth", "star_focus"}


def test_a_change_that_stops_mattering_makes_way(farm):
    farm.army = {**DRAGONS, "units": {"barch_squad": 1}}
    farm.cfg.attack.sides = ["nw", "ne"]
    _begun(farm)
    assert farm.trial["knob"] == "hero_ability_delay"
    farm.army = {**farm.army, "heroes": []}
    farm.play()  # (its heroes seen gone after this one: not counted)
    rows = len(farm.trial["rows"])
    for _ in range(tuner.OUT_OF_USE - 1):
        assert farm.play().side == ""
    assert farm.trial["knob"] == "hero_ability_delay" and len(farm.trial["rows"]) == rows
    farm.play()
    assert farm.trial["knob"] == "placement"


# ------------------------------------------------- the end of a trial
def _run(farm, better: float, battles=400, stars=lambda new: 2):
    """Battles until the first trial is over, its change worth ``better`` points of damage."""
    farm.play()
    noise = np.random.default_rng(3)
    first = None
    for _ in range(battles):
        battle = farm.begin()
        first = first or farm.trial
        if farm.trial is None or farm.trial["id"] != first["id"]:
            break
        new = battle.side == NEW
        farm.fight(battle, damage=int(np.clip(noise.normal(55 + better * new, 8), 0, 100)), stars=stars(new))
        if farm.trial is None or farm.trial["id"] != first["id"]:
            break
    return first


def test_a_winner_is_used_from_then_on_and_shown(farm):
    saved = asdict(farm.cfg.attack)
    first = _run(farm, 12)
    win = farm.setup["wins"][0]
    assert (win["knob"], win["value"]) == (first["knob"], first["value"]) and win["battles"] == 2 * judge.PLAN[STARS]
    battle = farm.begin()
    assert getattr(battle.cfg.attack, first["knob"]) == first["value"]  # on both sides of the next trial
    assert asdict(farm.cfg.attack) == saved
    assert any("does better" in line for line in tuner.status(farm.path, farm.cfg))


def test_no_clear_winner_keeps_the_users_setting(farm):
    first = _run(farm, 0)
    assert farm.setup["wins"] == []
    assert farm.setup["done"][f"{first['knob']}={first['value']}"]["outcome"] in ("same", "worse")
    farm.play()
    assert (farm.trial["knob"], farm.trial["value"]) != (first["knob"], first["value"])


def test_a_gain_that_costs_stars_isnt_taken(farm):
    _run(farm, 12, stars=lambda new: 1 if new else 2)
    assert farm.setup["wins"] == []


def test_undo_stops_using_it_and_doesnt_try_it_again(farm):
    first = _run(farm, 12)
    put_back = tuner.undo_last(farm.path, farm.cfg)
    assert farm.setup["wins"] == [] and tuner.wins(farm.path, farm.cfg) == []
    farm.play()
    assert (farm.trial["knob"], farm.trial["value"]) != (first["knob"], first["value"])
    put_back()
    assert len(tuner.wins(farm.path, farm.cfg)) == 1
    tuner.forget(farm.path)
    assert tuner.undo_last(farm.path, farm.cfg) is None


def test_forget_starts_again_and_a_battle_under_way_isnt_counted(farm):
    _begun(farm)
    battle = farm.begin()
    tuner.forget(farm.path)
    farm.fight(battle)
    assert farm.state["setups"] == []
    farm.play()
    assert len(farm.trial["rows"]) == 1


def test_everything_tried_leaves_the_settings_alone(farm):
    _begun(farm)
    state = farm.state
    setup = state["setups"][-1]
    setup["trial"], setup["done"] = None, {f"{k.name}={v}": {"outcome": "same", "battles": 90}
                                           for k in knobs.KNOBS for v in k.tries}
    farm.path.write_text(json.dumps(state), encoding="utf-8")
    battle = farm.play()
    assert battle.side == "" and asdict(battle.cfg.attack) == asdict(farm.cfg.attack)
    assert "everything that fits" in tuner.status(farm.path, farm.cfg)[0]


def test_the_status_says_how_far_it_is(farm):
    assert tuner.status(farm.path, farm.cfg) == [words.waiting()]
    _begun(farm)
    assert tuner.status(farm.path, farm.cfg) == [
        "Star Bonus battles: trying troops from two opposite sides against troops from all your sides. 1 of 90 battles."]
    farm.cfg.attack.unit_roles = not farm.cfg.attack.unit_roles  # (other settings: nothing learned for them yet)
    assert tuner.status(farm.path, farm.cfg) == [words.waiting()]


def test_the_file_sits_beside_the_village_data(tmp_path):
    assert tuner.path_for(tmp_path / "Max.village.json").name == "Max.tuner.json"
    assert tuner.path_for(tmp_path / "village.json").name == "tuner.json"
    assert tuner.path_for(None) is None


# ------------------------------------------------- the measure, on made-up battles
def _damage(rng, n, better=0.0):
    """Damage as seen by hand: about 24 points of spread, never past 100."""
    return np.clip(np.round(rng.normal(62 + better, 26, n)), 0, 100)


def _loot(rng, n, more=0.0, quicker=0.0):
    """Share taken and battle time: 0.24 and 35 s of spread, more loot taking longer."""
    share = np.clip(rng.normal(0.68, 0.27, n) * (1 + more), 0, 0.97)
    seconds = np.clip(rng.normal(115, 35, n) + 40 * (share - 0.68), 45, 210) * (1 - quicker)
    return share, seconds


def trials(kind, times, seed=1, **change):
    """The share of ``times`` trials won by a change worth ``change``, and the battles each took."""
    rng, won, fought = np.random.default_rng(seed), 0, 0
    plan = judge.PLAN[kind]
    for _ in range(times):
        rows = []
        if kind == STARS:
            pairs = zip(_damage(rng, plan), _damage(rng, plan, **change))
            for own, new in pairs:
                rows += [{"side": side, "damage": d, "stars": 3 if d == 100 else 2 if d >= 65 else d >= 45}
                         for side, d in ((OWN, own), (NEW, new))]
        else:
            own, new = _loot(rng, plan), _loot(rng, plan, **change)
            gaps = np.clip(rng.lognormal(np.log(75), 0.5, 2 * plan), 20, 500)
            for i in range(plan):
                rows += [{"side": side, "share": s[0][i], "seconds": s[1][i], "gap": gaps[2 * i + k]}
                         for k, (side, s) in enumerate(((OWN, own), (NEW, new)))]
        for n in (plan // 4, plan // 2, plan):
            over = judge.verdict(kind, rows[:2 * n])
            if over is not None:
                won += over.outcome == "better"
                fought += 2 * n
                break
    return won / times, fought / times


def test_no_real_difference_is_seldom_taken_for_one():
    assert trials(STARS, 1500)[0] < 0.07
    assert trials(FARM, 1500)[0] < 0.07


def test_a_worse_change_is_almost_never_taken():
    assert trials(STARS, 800, better=-5.0)[0] < 0.02
    assert trials(FARM, 800, more=-0.08)[0] < 0.02


def test_a_real_gain_is_found_often_enough():
    assert trials(STARS, 800, better=8.0)[0] > 0.3
    assert trials(STARS, 800, better=15.0)[0] > 0.8
    assert trials(FARM, 800, quicker=0.17)[0] > 0.45  # (about 10% more loot an hour)


def test_a_verdict_waits_for_the_battles_planned():
    rng = np.random.default_rng(2)
    rows = [{"side": side, "damage": d + 30 * (side == NEW), "stars": 2}
            for d in rng.normal(50, 5, judge.PLAN[STARS]) for side in (OWN, NEW)]
    assert all(judge.verdict(STARS, rows[:n]) is None for n in range(1, len(rows)))  # (however far ahead)
    assert judge.verdict(STARS, rows).outcome == "better"


def test_a_side_that_takes_no_loot_is_no_reason_to_change():
    rows = [{"side": side, "share": 0.0, "seconds": 90, "gap": 60} for _ in range(100) for side in (OWN, NEW)]
    assert judge.verdict(FARM, rows).outcome == "same"


# ------------------------------------------------- in the farm and the window
def _farming_bot(make_game, monkeypatch, tmp_path, fight, stars=None):
    from conftest import blank_screen
    from farmbot import screens, starbonus
    from farmbot.bot import Bot
    from farmbot.tasks import attack
    from farmbot.tasks import search as search_tasks

    game, _ = make_game(lambda d: blank_screen())
    cfg = Config()
    cfg.search.min_own_gold_share, cfg.bot.learn_attacks = 0, True
    cfg.bot.history = str(tmp_path / "attacks.csv")
    bot = Bot(game, cfg, village_path=lambda name: tmp_path / "Ava.village.json")
    monkeypatch.setattr(screens, "settle", lambda g, steps=None: screens.Screen.HOME)
    monkeypatch.setattr(bot, "check_account", lambda: False)
    monkeypatch.setattr(bot, "maintain_village", lambda: None)
    monkeypatch.setattr(bot, "read_resources", lambda shift=0: Loot(1_000_000, 1_000_000, 10_000))
    monkeypatch.setattr(starbonus, "read", lambda g: starbonus.Stars(*stars) if stars else None)
    monkeypatch.setattr(search_tasks, "start_search", lambda g, on, dark: 0)
    monkeypatch.setattr(search_tasks, "search", lambda *a, **k: Loot(500_000, 500_000, 3_000))
    monkeypatch.setattr(game, "wait_for", lambda *a, **k: False)
    monkeypatch.setattr(attack, "attack", fight)
    return bot


@pytest.mark.parametrize("stars, kind", [(None, FARM), ((2, 5), STARS)])
def test_the_bot_learns_from_its_own_battles(make_game, monkeypatch, tmp_path, stars, kind):
    used = []

    def fight(game, cfg, target, **how):
        used.append(cfg)
        game.commander_battle = f"battle-{len(used)}-"
        game.wait(90, exact=True)
        game.last_result = Result(2, 70)
        commander.write(cfg, {"what": "result", "battle": game.commander_battle, "army": DRAGONS,
                              "settings": {k: getattr(cfg.attack, k) for k in commander.FOUGHT_WITH}})
        return 0.6

    bot = _farming_bot(make_game, monkeypatch, tmp_path, fight, stars)
    for _ in range(3):
        assert bot.cycle()
    setup, = tuner.load(tmp_path / "Ava.tuner.json")["setups"]
    assert setup["kind"] == kind and sorted(r["side"] for r in setup["trial"]["rows"]) == [NEW, OWN]
    assert all(r["seconds"] >= 90 and r["share"] == 0.6 for r in setup["trial"]["rows"])
    assert asdict(bot.config.attack) == asdict(Config().attack)  # the settings themselves: untouched
    assert used[0] is not bot.config or asdict(used[0].attack) == asdict(Config().attack)

    bot.config.clan_games.enabled, bot._games_going = True, ("Some challenge", "loot")
    assert bot.cycle()
    assert used[-1] is bot.config  # a Clan Games challenge going: left alone


def test_a_failed_battle_isnt_counted(make_game, monkeypatch, tmp_path):
    def fight(game, cfg, target, **how):
        raise RuntimeError("the game closed")

    bot = _farming_bot(make_game, monkeypatch, tmp_path, fight)
    state = tuner.load(None)
    state["army"] = {**DRAGONS, **SEEN}
    tuner._save(tmp_path / "Ava.tuner.json", state)
    for _ in range(2):
        with pytest.raises(RuntimeError):
            bot.cycle()
    trial = tuner.load(tmp_path / "Ava.tuner.json")["setups"][0]["trial"]
    assert trial["rows"] == [] and sum(trial["lost"].values()) == 1  # (the second is still open)


def test_wars_ranked_battles_and_raids_never_ask_it():
    """Only the bot's own home round does (bot.py), never what fights the others."""
    from pathlib import Path

    root = Path(tuner.__file__).parent
    asking = {p.name for p in root.rglob("*.py") if "tuner.begin(" in p.read_text(encoding="utf-8")}
    assert asking == {"bot.py"}


def test_a_real_battle_tells_its_army_and_settings(make_game, tmp_path):
    """The battle code's own log line is what the tuner reads: its shape is checked against the real one."""
    from conftest import SimulatedBattle, draw_button
    from farmbot.tasks import attack
    from test_flow import scout_screen

    simulated = SimulatedBattle([("troop", 9), ("troop", 5), ("single", 1)])

    def screens(device):
        screen = scout_screen((1, 1), simulated)
        draw_button(screen, "buttons/return_home", 900, 300)
        return screen

    game, _ = make_game(screens, on_tap=simulated.tap)
    cfg = Config()
    cfg.bot.learn_attacks, cfg.bot.history = True, str(tmp_path / "attacks.csv")
    battle = tuner.begin(game, cfg, tmp_path / "Ava.tuner.json", FARM)
    battle.done(attack.attack(game, battle.cfg))
    record = tuner.last_record(cfg, game.commander_battle)
    assert record["settings"]["waves"] == 1
    army = tuner.load(tmp_path / "Ava.tuner.json")["army"]
    assert army["unknown"] == 2 and army["units"] == {}  # (made-up cards: no picture tells them)


def test_a_lost_connection_is_counted_on_the_game(make_game, monkeypatch):
    from conftest import blank_screen
    from farmbot.game import T

    game, _ = make_game(lambda d: blank_screen())
    monkeypatch.setattr(game, "find_all", lambda *a, **k: [SimpleNamespace(x=5, y=5, w=9, h=9, point=(5, 5), score=1.0)])
    assert game.click(T.TRY_AGAIN) and game.click(T.RELOAD) and game.click(T.OKAY)
    assert game.connection_drops == 2


def test_a_profile_takes_what_was_learned_along(tmp_path):
    from farmbot.accounts import Profiles

    profiles = Profiles(tmp_path)
    profiles.create("Max", Config())
    tuner._save(profiles.learned_path("Max"), tuner.load(None))
    assert profiles.learned_path("Max") == tuner.path_for(profiles.village_path("Max"))
    profiles.rename("Max", "Kit")
    assert profiles.learned_path("Kit").exists() and not profiles.learned_path("Max").exists()
    profiles.delete("Kit")
    assert not profiles.learned_path("Kit").exists()


def test_a_farming_change_that_gives_up_wins_for_speed_isnt_better():
    # A won battle pays a loot bonus on top of the loot taken: leaving sooner, before the star, costs it.
    from farmbot.tunerparts import judge

    def rows(new_stars):
        return [{"side": side, "share": share + 0.02 * (i % 5 - 2), "seconds": seconds, "gap": 20,
                 "stars": 1 if side == judge.OWN else new_stars, "damage": 50}
                for i in range(100) for side, share, seconds in ((judge.OWN, 0.52, 100), (judge.NEW, 0.52, 85))]

    assert judge.compare(judge.FARM, rows(1))[0] > 0.1
    assert judge.compare(judge.FARM, rows(0))[0] < -0.1
