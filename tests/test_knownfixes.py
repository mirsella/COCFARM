"""Problems the log names for certain (farmbot/knownfixes.py)."""

import re
from pathlib import Path

import pytest

from farmbot import ai, knownfixes

FARMBOT = Path(knownfixes.__file__).parent
LINES = [
    "The Play Store isn't signed in, so the game can't update: sign in to Google Play in the emulator",
    "The game's update didn't finish in 20 minutes",
    "Farm 2 is already playing Ava: closing the game here so it keeps the account",
    "This device's display isn't the one COCFARM's pictures were made on: 1280x720. Buttons may be missed",
    "The emulator's Android is in French (fr). COCFARM needs Clash of Clans in English: if the game shows French",
    "Cycle failed (1 in a row): DeviceError: adb not found: 'adb'. Install Android platform-tools.",
    "Cycle failed (1 in a row): DeviceError: adb timed out: adb -s 127.0.0.1:16384 shell",
    "Zooming out didn't zoom: the village is still 1.30x its zoomed-out size",
    "The donate window is set to pay with gems: not donating (switch it back to elixir)",
    "Upgrades: couldn't read the names in the list (Windows' text reading isn't working): only what's picked",
    "Leaving donations alone for 6 hours: it failed 3 rounds in a row (the chat didn't open)",
]


def test_every_known_problem_is_found_by_its_own_line():
    assert [knownfixes.find(line) for line in LINES] == [[k] for k in knownfixes.KNOWN]
    assert knownfixes.find("Base 1: gold 600,000 -> attack\nResult: 3 stars, 100% damage") == []


def test_the_log_still_says_what_is_looked_for():
    """A message reworded in the code would never be found again."""
    code = "\n".join(p.read_text(encoding="utf-8") for p in FARMBOT.rglob("*.py") if p.name != "knownfixes.py")
    code = re.sub(r"%s's|%s|%d|%g|\{[^{}]*\}", "X", code)
    for part in ("The Play Store isn't signed in", "The game's update didn't finish in", "is already playing",
                 "This device's display isn't the one COCFARM's pictures were made on", "adb not found",
                 "COCFARM needs Clash of Clans in English", "adb timed out", "adb failed (", "could not connect to X",
                 "Android wasn't ready after", "Zooming out didn't zoom", "Zooming out still moves the view",
                 "Zooming out stopped working", "The donate window is set to pay with gems",
                 "Windows' text reading isn't working", "Leaving X alone for X hours: it failed"):
        assert part in code, part


def test_known_problems_are_told_first_and_without_the_ai_too(monkeypatch):
    asked = []
    monkeypatch.setattr(ai, "pick_model", lambda base, model: "m")
    monkeypatch.setattr(ai, "chat", lambda base, model, messages, *a, **k: asked.append(messages[-1]["content"])
                        or "Nothing else.")
    answer = ai.explain("", "", LINES[8])
    assert answer.startswith("Your donate window is set to pay with gems") and answer.endswith("Nothing else.")
    assert "Don't repeat it" in asked[0] and "switch it back to elixir" in asked[0]
    assert ai.explain("", "", "Result: 3 stars") == "Nothing else." and "certain" not in asked[1]

    def gone(*a):
        raise ai.AIError("Ollama isn't answering")

    monkeypatch.setattr(ai, "pick_model", gone)
    assert "switch it back to elixir" in ai.explain("", "", LINES[8])
    with pytest.raises(ai.AIError):
        ai.explain("", "", "Result: 3 stars")
