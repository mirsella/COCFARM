"""What each search saw and what its battle brought (farmbot/searchlog.py):
kept per account, small, and never worth a round."""

import json
from datetime import datetime

import pytest

from farmbot import accounts, searchlog
from farmbot.config import Config, SearchConfig
from farmbot.result import Result
from farmbot.tasks import search as search_tasks
from farmbot.tasks.search import Loot, NextNotFound
from test_tuner import _farming_bot

POOR, RICH = Loot(200_000, 100_000, 500), Loot(900_000, 1_000_000, 4_000)
NOON = datetime(2026, 1, 2, 12, 0, 0)


def lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


class Clock:
    now = 50.0

    def __call__(self):
        return self.now


def test_a_search_and_its_battle_make_one_line(tmp_path):
    path, clock = tmp_path / "Ava.searches.jsonl", Clock()
    seen = searchlog.Search(path, clock, NOON, SearchConfig(min_gold=300_000, min_elixir=300_000), "farm")
    for loot, wait in ((POOR, 12), (POOR, 5), (Loot(0, 0, 0), 5), (RICH, 5)):  # (the first shown twice: Next didn't take)
        clock.now += wait
        seen.base(loot)
    clock.now += 1
    seen.battle()
    clock.now += 80
    seen.done(0.61234, Result(2, 70))
    line, = lines(path)
    assert line["bases"] == [[200_000, 100_000, 500], [0, 0, 0], [900_000, 1_000_000, 4_000]]
    assert (line["first_s"], line["looking_s"], line["battle_s"]) == (12, 15, 80)
    assert (line["taken"], line["stars"], line["kind"], line["time"]) == (0.612, 2, "farm", "2026-01-02T12:00:00")
    assert line["wanted"] == {"gold": 300_000, "elixir": 300_000} and line["any"] is False


def test_the_file_stays_small_and_keeps_the_newest(tmp_path, monkeypatch):
    monkeypatch.setattr(searchlog, "MOST_BYTES", 5_000)
    path = tmp_path / "Ava.searches.jsonl"
    for n in range(200):
        seen = searchlog.Search(path, Clock(), NOON, SearchConfig(), "farm")
        seen.base(Loot(n, 0, 0))
        seen.done(0.5, None)
        assert path.stat().st_size <= 5_000
    kept = [line["bases"][0][0] for line in lines(path)]
    assert kept == list(range(200 - len(kept), 200)) and len(kept) > 5


def test_nothing_is_kept_without_a_file_or_a_base(tmp_path):
    seen = searchlog.Search(None, Clock(), NOON, SearchConfig(), "farm")
    seen.base(RICH)
    seen.done(0.5, None)
    searchlog.Search(tmp_path / "x.jsonl", Clock(), NOON, SearchConfig(), "farm").done(None, None)
    assert not list(tmp_path.iterdir())


def test_a_file_that_cant_be_written_is_no_reason_to_stop(tmp_path):
    (tmp_path / "taken").mkdir()
    seen = searchlog.Search(tmp_path / "taken", Clock(), NOON, SearchConfig(), "farm")
    seen.base(RICH)
    seen.done(0.5, None)


def test_what_the_battle_was_for():
    cfg = Config()
    assert searchlog.kind_of(cfg, stars=False, dark=False, games=False) == "farm"
    assert searchlog.kind_of(cfg, stars=True, dark=False, games=False) == "stars"
    assert searchlog.kind_of(cfg, stars=True, dark=True, games=False) == "dark"
    assert searchlog.kind_of(cfg, stars=False, dark=False, games=True) == "games"
    cfg.attack.league_bonus = True
    assert searchlog.kind_of(cfg, stars=False, dark=False, games=False) == "league"


def test_it_is_the_accounts_own_file(tmp_path):
    assert searchlog.path_for(tmp_path / "Max.village.json").name == "Max.searches.jsonl"
    assert searchlog.path_for(tmp_path / "village.json").name == "searches.jsonl"
    assert searchlog.path_for(None) is None
    profiles = accounts.Profiles(tmp_path)
    profiles.create("Ava", Config())
    profiles.searches_path("Ava").write_text("{}\n", encoding="utf-8")
    profiles.rename("Ava", "Max")
    assert profiles.searches_path("Max").exists() and not profiles.searches_path("Ava").exists()
    profiles.delete("Max")
    assert not profiles.searches_path("Max").exists()


def _bot(make_game, monkeypatch, tmp_path, search):
    def fight(game, cfg, target, **how):
        game.wait(90, exact=True)
        game.last_result = Result(1, 55)
        return 0.6

    bot = _farming_bot(make_game, monkeypatch, tmp_path, fight)
    bot.config.bot.learn_attacks = False
    monkeypatch.setattr(search_tasks, "search", search)
    return bot


def _two_bases(game, wants, regions, on_base, **how):
    on_base(POOR, False)
    game.wait(5, exact=True)
    on_base(RICH, True)
    return RICH


def test_the_bot_keeps_what_its_searches_saw(make_game, monkeypatch, tmp_path):
    bot = _bot(make_game, monkeypatch, tmp_path, _two_bases)
    for _ in range(2):
        assert bot.cycle()
    first, second = lines(tmp_path / "Ava.searches.jsonl")
    assert first["bases"] == second["bases"] == [[200_000, 100_000, 500], [900_000, 1_000_000, 4_000]]
    assert (first["kind"], first["taken"], first["stars"]) == ("farm", 0.6, 1)
    assert first["battle_s"] >= 90 and first["looking_s"] >= 5
    assert bot.searched == 4


def test_a_search_that_found_nothing_is_kept_too(make_game, monkeypatch, tmp_path):
    def search(game, wants, regions, on_base, **how):
        on_base(POOR, False)
        raise NextNotFound("next button disappeared")

    bot = _bot(make_game, monkeypatch, tmp_path, search)
    with pytest.raises(NextNotFound):
        bot.cycle()
    line, = lines(tmp_path / "Ava.searches.jsonl")
    assert line["bases"] == [[200_000, 100_000, 500]] and line["battle_s"] is None and line["taken"] is None


def test_no_history_no_searches_kept(make_game, monkeypatch, tmp_path):
    bot = _bot(make_game, monkeypatch, tmp_path, _two_bases)
    bot.config.bot.history = ""
    assert bot.cycle()
    assert not (tmp_path / "Ava.searches.jsonl").exists()


def test_a_base_that_fills_the_storages_is_marked(make_game, monkeypatch, tmp_path):
    bot = _bot(make_game, monkeypatch, tmp_path, _two_bases)
    monkeypatch.setattr(bot, "_room", lambda before, wanted: {"gold": 100_000, "elixir": 100_000})
    monkeypatch.setattr(bot, "full_storages", lambda loot=None: {"gold"})
    assert bot.cycle()
    line, = lines(tmp_path / "Ava.searches.jsonl")
    assert line["fills"] is True and line["full"] == ["gold"]
