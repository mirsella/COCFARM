"""What to do next, suggested by the AI (farmbot/aiadvice.py): the model faked."""

import json
from datetime import datetime

import pytest

from farmbot import ai, aiadvice
from farmbot.history import Row
from farmbot.tasks.search import Loot


def test_how_things_stand_is_described_with_numbers():
    recent = [Row(datetime(2026, 11, 29, 14, 0), Loot(500_000, 500_000, 3000), Loot(420_000, 380_000, 2500),
                  searches=12, stars=1),
              Row(datetime(2026, 11, 29, 14, 6), Loot(400_000, 400_000, 0), None, searches=30)]
    text = aiadvice.describe(datetime(2026, 11, 29, 14, 10), Loot(9_500_000, 4_000_000, 100_000),
                             {"gold": 10_000_000, "elixir": 10_000_000, "dark": 200_000}, (4, 5), 1500, recent,
                             attacks=7, today=31, limit=60, since_break=7, settings={"upgrades": "on"})
    assert "Sunday 14:10" in text and "today: 31 of at most 60" in text
    assert "gold 9,500,000 of 10,000,000 (95% full)" in text and "dark 100,000 of 200,000 (50% full)" in text
    assert "Builders busy: 4 of 5; the next free in 25 min." in text
    assert "- 14:00: gained gold 420,000, elixir 380,000, dark 2,500; 12 searches; 1 stars" in text
    assert "- 14:06: gained not read; 30 searches" in text and "upgrades: on" in text


def test_the_answer_is_one_of_the_steps():
    got = aiadvice.read_answer('{"action": "spend", "why": "Gold is 95% full."}')
    assert got.action == "spend" and got.text().startswith("Spend: storages are full")
    with pytest.raises(ai.AIError):
        aiadvice.read_answer('{"action": "attack_harder"}')
    with pytest.raises(ai.AIError):
        aiadvice.read_answer("Keep going!")


def test_asked_off_the_bots_thread_once_due_one_at_a_time():
    started, shown, asked = [], [], []

    def asker(base, model, state, sensible):
        asked.append(state)
        return aiadvice.Suggestion("take_break", "40 attacks without one.")

    adviser = aiadvice.Adviser(shown.append, asker=asker, start=started.append)
    assert not adviser.due(0, 10)  # (off)
    assert adviser.due(5, 5)
    adviser.ask_now("http://x", "", "state", 5)
    assert not adviser.due(5, 20)  # (one still being asked)
    started.pop()()  # (the thread runs)
    assert shown[0].action == "take_break" and asked == ["state"]
    assert not adviser.due(5, 9) and adviser.due(5, 10)


def test_a_failed_ask_is_only_logged():
    def asker(base, model, state, sensible):
        raise ai.AIError("Ollama isn't answering")

    shown, started = [], []
    adviser = aiadvice.Adviser(shown.append, asker=asker, start=started.append)
    adviser.ask_now("http://x", "", "state", 3)
    started.pop()()
    assert shown == [] and not adviser.busy


def test_the_bot_asks_every_n_attacks(make_game, monkeypatch, tmp_path):
    from farmbot.bot import Bot
    from farmbot.config import Config

    from conftest import blank_screen

    cfg = Config()
    cfg.ai.enabled, cfg.ai.suggest_every = True, 2
    cfg.bot.history = str(tmp_path / "attacks.csv")
    game, _ = make_game(lambda d: blank_screen())
    bot = Bot(game, cfg, now=lambda: datetime(2026, 11, 29, 12, 0))
    states = []
    monkeypatch.setattr(bot._adviser, "ask_now", lambda base, model, state, attacks, sensible: states.append(attacks))
    for n in range(1, 6):
        bot.attacks = n
        bot._ai_suggest()
        bot._adviser.asked_at = states[-1] if states else 0
    assert states == [2, 4]
    cfg.ai.enabled = False
    bot.attacks = 10
    bot._ai_suggest()
    assert states == [2, 4]


def test_ask_goes_through_the_model(monkeypatch):
    monkeypatch.setattr(ai, "chat", lambda *a, **k: json.dumps({"action": "keep_farming", "why": "Loot is good."}))
    assert aiadvice.ask("http://x", "qwen3", "state").action == "keep_farming"


HALF = Loot(5_000_000, 5_000_000, 100_000)
ROOM = {"gold": 10_000_000, "elixir": 10_000_000, "dark": 200_000}


def _steps(resources=HALF, storage=ROOM, builders=(3, 5), searches=(8,) * 6, today=20, limit=None, since_break=10,
           breaks=True, minimums=True):
    recent = [Row(datetime(2026, 12, 24, 9, n), HALF, None, searches=s) for n, s in enumerate(searches)]
    return aiadvice.steps(resources, storage, builders, recent, today, limit, since_break, breaks, minimums)


def test_only_steps_the_numbers_speak_for_are_offered():
    assert list(_steps()) == ["keep_farming"]
    assert _steps(Loot(9_500_000, 1, 1)) == {"spend": "Gold is 95% full."}
    assert list(_steps(Loot(9_500_000, 9_900_000, 200_000), builders=(5, 5))) == ["stop_today", "spend"]
    assert _steps(searches=(30, 25, 40, 3, 28)) == {
        "lower_minimums": "The last 5 attacks took about 28 searches each."}
    assert list(_steps(searches=(1, 2, 1, 2))) == ["raise_minimums"]
    assert list(_steps(searches=(30, 40))) == ["keep_farming"]  # (too few to say)
    assert list(_steps(searches=(30,) * 6, minimums=False)) == ["keep_farming"]  # (nothing to lower)
    assert _steps(since_break=55, breaks=False) == {"take_break": "55 attacks without a break."}
    assert list(_steps(since_break=55)) == ["keep_farming"]  # (it takes them by itself)
    assert list(_steps(today=130)) == ["stop_today"] and list(_steps(today=130, limit=150)) == ["keep_farming"]
    assert list(_steps(None, {}, None, ())) == ["keep_farming"]  # (nothing read yet)


def test_the_model_is_asked_only_to_choose(monkeypatch):
    monkeypatch.setattr(ai, "pick_model", lambda *a: pytest.fail("asked"))
    assert aiadvice.ask("", "", "state", {"spend": "Gold is 95% full."}).why == "Gold is 95% full."
    monkeypatch.setattr(ai, "pick_model", lambda base, model: "m")
    two, said = {"spend": "Gold is 95% full.", "take_break": "55 attacks without a break."}, []

    def chat(base, model, messages, timeout, json_answer=False, context=0, temperature=0.1):
        said.append((messages[-1]["content"], json_answer["properties"]["action"]["enum"]))
        return answers.pop(0)

    monkeypatch.setattr(ai, "chat", chat)
    answers = ['{"action": "take_break", "why": "You made 55 attacks in a row."}',
               '{"action": "take_break", "why": "You made 70 attacks in a row."}',  # (nobody said 70)
               '{"action": "raise_minimums", "why": "More loot."}']
    assert aiadvice.ask("", "", "state", two).why == "You made 55 attacks in a row."
    assert said[0][1] == ["spend", "take_break"] and "Gold is 95% full." in said[0][0]
    assert aiadvice.ask("", "", "state", two).why == "55 attacks without a break."
    assert aiadvice.ask("", "", "state", two).action == "spend"  # (not a step offered: the most pressing)
