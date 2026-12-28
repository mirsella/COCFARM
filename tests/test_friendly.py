"""Plain words for what the bot is doing and what went wrong."""

from datetime import datetime

import pytest

from farmbot.friendly import describe_status, explain

NOON = datetime(2026, 1, 1, 12, 0)


@pytest.mark.parametrize("line, state, headline", [
    ("Searching for a base", "running", "Looking for a base worth attacking"),
    ("Attacking", "attacking", "Attacking a base"),
    ("Attacking (builder base): base 2", "attacking", "Builder battle: base 2 of 2"),
    ("Paused by you: press Resume to carry on", "paused", "Paused by you"),
    ("Paused: outside active hours (resumes 17:00)", "waiting", "Waiting until 17:00"),
    ("Paused: daily limit of 40 attacks reached", "waiting", "Waiting until midnight"),
    ("Taking a break: 15 min", "waiting", "On a break until 12:15"),
    ("Saving up: 20,000 gold is below 50,000", "waiting", "Saving up gold"),
    ("Stopped: storage full (gold, elixir)", "stopped", "Storage full"),
    ("Stopped", "stopped", "Stopped"),
    ("Stopped: all 25 attacks played", "stopped", "All 25 attacks played"),
    ("Storage full: switching to the builder base", "running", "Storage full: on to the builder base"),
    ("Storage full: switching to the home village", "running", "Storage full: on to the home village"),
    ("Stopped: storage full in both villages", "stopped", "Storage full in both villages"),
    ("Attack 3 done", "running", "Attack 3 done"),
    ("Restarting the emulator", "running", "Restarting the emulator"),
])
def test_status_lines_become_a_state_and_plain_words(line, state, headline):
    status = describe_status(line, NOON)
    assert (status.state, status.headline) == (state, headline)
    assert status.word and status.symbol  # a word and a symbol, not colour alone


def test_storage_full_says_what_to_do():
    assert "press Start" in describe_status("Stopped: storage full (gold)").detail


@pytest.mark.parametrize("message, title, action", [
    ("BlueStacks 5 was not found. Install it, or pick another emulator in Setup.",
     "COCFARM can't find BlueStacks", "setup"),
    ("LDPlayer was not found. Install LDPlayer 9 or newer, or pick another emulator in Setup.",
     "COCFARM can't find BlueStacks", "setup"),
    ("BlueStacks instance 'Pie 2' not found (have: Pie).", "The emulator instance picked doesn't exist",
     "setup"),
    ("BlueStacks is not running. Start it, or turn on 'Open the emulator automatically' in Setup.",
     "BlueStacks isn't open",
     "autostart"),
    ("could not connect to 127.0.0.1:5555: failed to connect", "Can't connect to BlueStacks", "retry"),
    ("adb not found: 'adb'. Install Android platform-tools.",
     "A part COCFARM needs to talk to the emulator is missing", "setup"),
    ("adb failed (1): error: device unauthorized.", "Android didn't let COCFARM in", "retry"),
    ("BlueStacks' settings couldn't be changed: [Errno 13] Permission denied",
     "COCFARM can't change BlueStacks's settings", "retry"),
    ("BlueStacks couldn't be started: [WinError 740] The requested operation requires elevation",
     "BlueStacks is set to run as administrator", "retry"),
    ("can't tell which account's village this is, so it isn't farmed with another one's settings",
     "COCFARM can't tell whose village this is", "retry"),
    ("couldn't get back to a village (saw: unknown, unknown)",
     "The game is stuck on a screen COCFARM doesn't recognise", "retry"),
    ("find-a-match button did not appear", "COCFARM lost its way in the game", "retry"),
    ("the BlueStacks window has no size; is it minimised?", "Can't see the emulator's screen", "retry"),
    ("adb timed out: HD-Adb.exe -s 127.0.0.1:5555 exec-out screencap", "BlueStacks took too long to answer", "retry"),
    ("division by zero", "Something went wrong", "logs"),
    ("BlueStacks did not close", "BlueStacks didn't close", "retry"),
    ("the BlueStacks window Pie did not open within 90s", "BlueStacks took too long to open", "retry"),
    ("MuMu Player's virtual machine hung while starting (still starting after 120s)",
     "BlueStacks didn't finish starting", "retry"),
    ("ldconsole failed: [WinError 2]", "BlueStacks didn't respond to COCFARM", "retry"),
    ("com.android.launcher is in front instead of the game (it crashed or closed); not tapping",
     "Clash of Clans closed", "retry"),
    ("no base matched after 3 searches", "No base had enough loot", "retry"),
    ("no cards found in the troop bar", "No army to attack with", "retry"),
    ("no deploy points on any side", "COCFARM couldn't find where to drop troops", "retry"),
    ("builder base didn't load", "COCFARM lost its way in the game", "retry"),
    ("joined the clan after the Raid Weekend began", "This account can't raid this weekend", "retry"),
])

def test_errors_get_plain_words_and_a_next_step(message, title, action):
    problem = explain(message, "BlueStacks")
    assert (problem.title, problem.action) == (title, action)
    assert problem.why and problem.action_text and problem.details == message
    assert "Traceback" not in problem.title + problem.why


def test_failed_rounds_are_explained_by_what_made_them_fail():
    failed = "3 rounds in a row failed, though the game was restarted after each: "
    problem = explain(failed + "no cards found in the troop bar", "MuMu Player")
    assert problem.title == "No army to attack with" and "Train an army" in problem.why
    assert problem.details == failed + "no cards found in the troop bar"
    assert explain(failed + "division by zero").title == "The bot kept getting stuck"  # nothing better to say


@pytest.mark.parametrize("title, sentence", [
    ("The game is stuck", "the game is stuck"), ("No army to attack with", "no army to attack with"),
    ("BlueStacks isn't open", "BlueStacks isn't open"), ("Clash of Clans closed", "Clash of Clans closed"),
    ("COCFARM lost its way in the game", "COCFARM lost its way in the game"),
])
def test_a_title_inside_a_sentence_keeps_names_capitalised(title, sentence):
    from farmbot.friendly import in_sentence
    assert in_sentence(title) == sentence
