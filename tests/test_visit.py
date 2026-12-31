"""The quick visit for the upgrades: what a run keeps for it, and when it may go by that."""

import json
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from farmbot import accounts, screens, townhall
from farmbot.config import load_config
from farmbot.mobile import bonus, jobs, visit
from farmbot.mobile.session import Session
from farmbot.starbonus import Stars
from farmbot.tasks import upgrade
from farmbot.tasks.search import Loot
from test_accounts import village as screen_with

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
    assert not accounts.still_shows(written("Notch 77", 250), known)
    for longer in ("Herobrine 2", "Herobrine2", "Herobrine_2", "Herobrine-2"):  # another account's
        assert not accounts.still_shows(written(longer, 90), known)
