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

    def asker(base, model, state):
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
    def asker(base, model, state):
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
    monkeypatch.setattr(bot._adviser, "ask_now", lambda base, model, state, attacks: states.append(attacks))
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
