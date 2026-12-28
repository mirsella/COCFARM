"""Settings changed by a sentence (farmbot/aicommand.py): the model faked."""

import json

import pytest

from farmbot import ai, aicommand
from farmbot.aicommand import Setting

SETTINGS = [
    Setting("search.min_gold", "At least this much gold", "amount", "300,000"),
    Setting("search.max_searches", "Searches at most", "int", "50", 1, 1000),
    Setting("attack.placement", "Troops go", "text", "spread",
            choices={"spread": "Spread", "loot": "Toward the loot", "layout": "By the base"}),
    Setting("schedule.breaks", "Take breaks", "bool", False),
    Setting("schedule.break_play_min", "Every", "int", "30", 1, 1440, help="Minutes of play",
            needs="schedule.breaks"),
    Setting("schedule.break_every_min", "Every", "int", "15", 1, 500, help="Attacks"),
    Setting("schedule.active_hours", "Hours", "hours", [9, 10]),
    Setting("notify.discord_webhook", "Discord webhook", "text", "https://example.invalid/x"),
]


def _answer(changes, note="ok"):
    return json.dumps({"changes": [{"setting": k, "value": v} for k, v in changes], "note": note})


def test_changes_checked_and_shown_as_the_window_shows_them():
    got = aicommand.read_answer(_answer([("search.min_gold", 600000), ("attack.placement", "loot"),
                                         ("schedule.breaks", "true"), ("schedule.active_hours", [18, 19])]),
                                SETTINGS)
    assert got.changes == {"search.min_gold": "600,000", "attack.placement": "loot", "schedule.breaks": True,
                           "schedule.active_hours": [18, 19]}
    assert not got.refused and got.note == "ok"


def test_what_cant_be_set_is_refused():
    got = aicommand.read_answer(_answer([("search.max_searches", 5000), ("attack.placement", "center"),
                                         ("notify.discord_webhook", "https://elsewhere.invalid"),
                                         ("bot.no_such_thing", 1), ("schedule.breaks", "maybe")]), SETTINGS)
    assert got.changes == {}
    assert len(got.refused) == 5
    assert any("1 to 1000" in r for r in got.refused) and any("choices" in r for r in got.refused)
    assert any(r.startswith("notify.discord_webhook") for r in got.refused)  # (personal: never)


def test_unchanged_values_arent_proposed():
    got = aicommand.read_answer(_answer([("search.min_gold", "300k"), ("search.max_searches", 50)]), SETTINGS)
    assert got.changes == {}


def test_a_dict_of_changes_and_words_around_the_json_are_taken():
    text = 'Sure! {"changes": {"search.min_gold": "1.2m"}, "note": "done"} Hope that helps.'
    assert aicommand.read_answer(text, SETTINGS).changes == {"search.min_gold": "1,200,000"}


def test_an_answer_not_json_is_told():
    with pytest.raises(ai.AIError):
        aicommand.read_answer("I would set the gold higher.", SETTINGS)


def test_the_prompt_leaves_out_personal_settings_and_explains_shared_titles():
    text = aicommand.prompt(SETTINGS)
    assert "discord" not in text.lower() and "example.invalid" not in text
    assert "Break after this many minutes of play (lowest)" in text and "Break after this many attacks" in text 
    assert "Where troops go (text, choices: spread=Spread; loot=Toward the loot" in text
    assert "Attack only bases with at least this much gold (amount)" in text  # (said more plainly than its title)
    assert aicommand.label(SETTINGS[4], SETTINGS) == "Every (lowest) - Minutes of play"


def test_ask_goes_through_the_model(monkeypatch):
    seen = {}

    def chat(base, model, messages, timeout, json_answer=False, context=0, temperature=0.1):
        seen.update(model=model, messages=messages, json_answer=json_answer)
        return _answer([("attack.placement", "layout")])

    monkeypatch.setattr(ai, "chat", chat)
    got = aicommand.ask("http://localhost:11434", "qwen3", "troops by the base", SETTINGS)
    assert got.changes == {"attack.placement": "layout"}
    asked = seen["messages"][-1]["content"]
    assert asked.endswith("The player says: troops by the base") and "Where troops go" in asked
    kinds = seen["json_answer"]["properties"]["changes"]["items"]["anyOf"]
    offered = {p: k["properties"]["value"] for k in kinds for p in k["properties"]["setting"]["enum"]}
    assert offered["attack.placement"]["enum"] == ["spread", "loot", "layout"]
    assert "notify.discord_webhook" not in offered


def test_what_an_answer_missed_is_asked_about_once(monkeypatch):
    dark = Setting("search.min_dark", "At least this much dark elixir", "amount", "0")
    answers, asked = [_answer([("search.min_gold", 600000)]),
                      _answer([("search.min_gold", 600000), ("search.min_dark", 5000)])], []

    def chat(base, model, messages, *a, **k):
        asked.append(messages[-1]["content"])
        return answers[len(asked) - 1]

    monkeypatch.setattr(ai, "chat", chat)
    got = aicommand.ask("", "qwen3", "at least 600k gold and 5k dark", [*SETTINGS, dark])
    assert got.changes == {"search.min_gold": "600,000", "search.min_dark": "5,000"}
    assert len(asked) == 2 and "nothing was set to 5k" in asked[1]
    asked.clear()
    answers[1] = _answer([])  # (worse than the first: the first is kept)
    assert aicommand.ask("", "qwen3", "at least 600k gold and 5k dark", [*SETTINGS, dark]).changes == {
        "search.min_gold": "600,000"}
    asked.clear()
    aicommand.ask("", "qwen3", "at least 600k gold", SETTINGS)
    assert len(asked) == 1  # (nothing left over)


def test_a_question_changes_nothing_and_asks_no_model(monkeypatch):
    monkeypatch.setattr(ai, "chat", lambda *a, **k: pytest.fail("asked"))
    got = aicommand.ask("", "qwen3", "Why did my last attack fail?", SETTINGS)
    assert not got.changes and "question" in got.note


@pytest.mark.parametrize("said, question", [
    ("why does it skip so many bases", True), ("Is 400k gold a good minimum?", True), ("how many builders do I have", True),
    ("can you stop attacking?", False), ("when gold is full stop attacking", False), ("what a day, take a break", False),
])
def test_questions_are_told_from_orders(said, question):
    assert bool(aicommand.QUESTION.match(said)) == question


def test_a_number_nobody_said_is_refused():
    read = lambda said, path, value: aicommand.read_answer(_answer([(path, value)]), SETTINGS, said).changes  # noqa: E731
    assert read("at least 600k gold", "search.min_gold", 600000) == {"search.min_gold": "600,000"}
    assert read("at least 600k gold", "search.min_gold", 60000) == {}
    assert read("mindestens 600k für Gold", "search.min_gold", 50000)  # (not English: numbers may be spelled out)
    for said, value in (("1.2m gold", 1200000), ("1,200,000 gold", 1200000), ("1.200.000 gold", 1200000),
                        ("2 million gold", 2000000), ("no gold minimum", 0)):
        assert float(value) in aicommand.numbers(said), said
    assert {30.0, 120.0} <= aicommand.numbers("half an hour after 2 hours") and 15.0 in aicommand.numbers("fifteen")


def test_a_range_gets_both_ends_and_a_setting_its_switch():
    breaks = [Setting("schedule.breaks", "Take breaks", "bool", False),
              Setting("schedule.break_play_min", "Every", "int", "30", 1, 1440, needs="schedule.breaks"),
              Setting("schedule.break_play_max", "Every", "int", "60", 1, 1440)]
    got = aicommand.read_answer(_answer([("schedule.break_play_min", 45)]), breaks, "break every 45 minutes")
    assert got.changes == {"schedule.break_play_min": "45", "schedule.break_play_max": "45", "schedule.breaks": True}
    both = aicommand.read_answer(_answer([("schedule.break_play_min", 45), ("schedule.break_play_max", 60)]), breaks,
                                 "break every 45 to 60 minutes")
    assert both.changes == {"schedule.break_play_min": "45", "schedule.breaks": True}  # (60 it is already)


def test_attack_bases_is_told_and_set_the_way_the_window_shows_it():
    """The window's "Attack bases" is search.maintain_only the other way round: the model was told it was off."""
    s = Setting("search.maintain_only", "Attack bases", "bool", False, backwards=True)
    assert "now true" in aicommand.line(s)
    got = aicommand.read_answer(_answer([("search.maintain_only", False)]), [s])
    assert got.changes == {"search.maintain_only": True} and s.told(True) is False
    assert aicommand.read_answer(_answer([("search.maintain_only", True)]), [s]).changes == {}


def test_the_short_list_holds_what_the_sentence_is_about():
    few = aicommand.shortlist("take a break every hour", SETTINGS)
    assert {"schedule.breaks", "schedule.break_play_min"} <= {s.path for s in few}
    assert "attack.placement" not in {s.path for s in few}
    everything = [s for s in SETTINGS if aicommand.allowed(s.path)]
    assert aicommand.shortlist("金币至少六十万", SETTINGS) == everything  # (words it can't match: all of them)


def test_first_sentence():
    assert aicommand.first_sentence("Bases offering less are skipped. More text.") == "Bases offering less are skipped"
    assert len(aicommand.first_sentence("word " * 60)) <= aicommand.HELP_LENGTH


def test_personal_device_and_network_settings_are_never_offered():
    for path in ("notify.discord_webhook", "device.serial", "ai.model", "web.lan", "web.port", "web.enabled"):
        assert not aicommand.allowed(path), path
    assert aicommand.allowed("search.min_gold")


@pytest.mark.parametrize("said, found", [
    ("take a break every hour for 10 minutes", {"break_by": "minutes", "break_play_min": 60, "break_play_max": 60,
                                                "break_minutes_min": 10, "break_minutes_max": 10}),
    ("Pause between 5 and 10 minutes after every 15 to 25 attacks",
     {"break_by": "attacks", "break_every_min": 15, "break_every_max": 25, "break_minutes_min": 5,
      "break_minutes_max": 10}),
    ("rest for half an hour every two hours", {"break_by": "minutes", "break_play_min": 120, "break_play_max": 120,
                                               "break_minutes_min": 30, "break_minutes_max": 30}),
])
def test_breaks_are_read_without_a_model(said, found):
    assert aicommand.sure(said) == ({"schedule.breaks": True, **{f"schedule.{k}": v for k, v in found.items()}}, True)


@pytest.mark.parametrize("said, hours", [
    ("only play between 6pm and 11pm", [18, 19, 20, 21, 22]),
    ("play from 9 to 5pm", [9, 10, 11, 12, 13, 14, 15, 16]),
    ("farm from 22:00 to 6:30", [0, 1, 2, 3, 4, 5, 6, 22, 23]),
    ("don't play between 1am and 8am", [0, *range(8, 24)]),
    ("dont play between 1am and 8am", [0, *range(8, 24)]),
])
def test_play_hours_are_read_without_a_model(said, hours):
    assert aicommand.sure(said) == ({"schedule.enabled": True, "schedule.active_hours": hours}, True)


@pytest.mark.parametrize("said", [
    "don't attack at night", "no more than 50 attacks a day", "stop taking breaks", "keep between 5 and 10 builders",
    "pause while I play", "stop attacking bases under 300k", "look for bases between 500k and 600k",
])
def test_what_a_rule_isnt_sure_of_is_left_to_the_model(said):
    assert aicommand.sure(said) == ({}, False)


def test_a_rule_answers_alone_or_puts_right_what_the_model_said(monkeypatch):
    breaks = [Setting("schedule.breaks", "Take breaks", "bool", False),
              Setting("schedule.break_by", "Break after", "text", "attacks",
                      choices={"attacks": "Attacks", "minutes": "Minutes"}, needs="schedule.breaks"),
              Setting("schedule.break_play_min", "Break every", "int", "30", 1, 1440, needs="schedule.breaks"),
              Setting("schedule.break_play_max", "Break every", "int", "60", 1, 1440)]
    monkeypatch.setattr(ai, "chat", lambda *a, **k: pytest.fail("asked"))
    want = {"schedule.breaks": True, "schedule.break_by": "minutes", "schedule.break_play_min": "120",
            "schedule.break_play_max": "120"}
    assert aicommand.ask("", "", "take a break every 2 hours", breaks).changes == want
    wrong = _answer([("schedule.break_play_min", 2), ("search.min_gold", 600000)])
    got = aicommand.read_answer(wrong, [*SETTINGS[:1], *breaks], "break every 2 hours and at least 600k gold")
    assert got.changes == {"search.min_gold": "600,000", **want}
    # (the model gives the minutes alone, in words no rule reads: breaks are counted by them)
    alone = aicommand.read_answer(_answer([("schedule.break_play_min", 45)]), breaks, "breathe each 45 min")
    assert alone.changes["schedule.break_by"] == "minutes" and alone.changes["schedule.breaks"] is True


def test_attacks_off_needs_no_model():
    attacks = Setting("search.maintain_only", "Attack bases", "bool", False, backwards=True)
    assert aicommand.ask("", "", "Stop attacking", [attacks]).changes == {"search.maintain_only": True}
    attacks.current = True
    assert aicommand.ask("", "", "Stop attacking", [attacks]).changes == {}  # (off already)


def test_each_thing_asked_for_is_asked_about_on_its_own(monkeypatch):
    """A small model answered the first half of "a and b" and left the other."""
    asked = []

    def chat(base, model, messages, *a, json_answer=None, **k):
        asked.append(messages[-1]["content"])
        return _answer([("search.min_gold", 700000)] if "this part of it" in asked[-1] and "700k" in asked[-1].rsplit(":")[-1]
                       else [("attack.placement", "loot")])

    monkeypatch.setattr(ai, "chat", chat)
    got = aicommand.ask("", "m", "Only bases with 700k gold and send the troops toward the loot, take a break every hour",
                        SETTINGS)
    assert got.changes["search.min_gold"] == "700,000" and got.changes["attack.placement"] == "loot"
    assert [q.rsplit(": ", 1)[-1] for q in asked] == ["only bases with 700k gold", "send the troops toward the loot"]
    assert got.changes["schedule.breaks"] is True  # (read by a rule: never asked about)


def test_only_numbers_that_were_said_can_be_picked():
    kinds = aicommand.schema(SETTINGS[:2], {0.0, 600000.0})["properties"]["changes"]["items"]["anyOf"]
    by_path = {p: k["properties"]["value"] for k in kinds for p in k["properties"]["setting"]["enum"]}
    assert by_path["search.min_gold"]["enum"] == [0, 600000]
    assert by_path.get("search.max_searches", {}).get("enum", [0]) == [0]  # (600,000 isn't in its range)
    assert aicommand._offered("put them down as fast as possible") is None


def test_a_range_that_was_said_gives_both_ends():
    cart = [Setting("builder.cart_every_min", "Every", "int", "5", 1, 100),
            Setting("builder.cart_every_max", "Every", "int", "10", 1, 100)]
    for said in (8, 12):  # (whichever end the model gives, under whichever name)
        got = aicommand.read_answer(_answer([("builder.cart_every_min", said)]), cart, "the cart every 8 to 12 battles")
        assert got.changes == {"builder.cart_every_min": "8", "builder.cart_every_max": "12"}


def test_a_setting_the_sentence_never_speaks_of_is_refused(monkeypatch):
    """Asked for the Warden's walk, a small model turned Raid Weekend on too."""
    offered = [*SETTINGS, Setting("capital.raid", "Play Raid Weekend", "bool", False)]
    monkeypatch.setattr(ai, "chat", lambda *a, **k: _answer([("search.min_gold", 700000), ("capital.raid", True)]))
    got = aicommand.ask("", "m", "only attack bases with 700k gold", offered)
    assert got.changes == {"search.min_gold": "700,000"}
    assert got.refused == ["Play Raid Weekend: doesn't seem to be what you asked for"]
    # (in another language its words tell nothing: the model is believed)
    assert aicommand.unasked(["solo bases con 700k de oro"], ["capital.raid"], offered) == set()


def test_attacks_a_day_are_read_without_a_model():
    for said, low, high in (("I want between 50 and 80 attacks a day", 50, 80), ("do 40 attacks per day", 40, 40)):
        assert aicommand.sure(said) == ({"schedule.daily_attacks_min": low, "schedule.daily_attacks_max": high}, True)


def test_a_wait_for_the_other_device_turns_waiting_on():
    device = [Setting("bot.other_device", "Another device", "choice", "reload", choices={"reload": "Reload", "wait": "Wait"}),
              Setting("bot.other_device_wait", "Wait", "int", "30", 1, 600)]
    got = aicommand.read_answer(_answer([("bot.other_device_wait", 120)]), device, "wait 120 minutes before you take it back")
    assert got.changes == {"bot.other_device_wait": "120", "bot.other_device": "wait"}


def test_changes_a_small_model_adds_are_refused():
    """Each of these was made by a model with 3 to 4 billion parameters."""
    offered = [Setting("search.match_any", "One minimum is enough", "bool", False, help="gold or elixir"),
               Setting("upgrade.wait_for_town_hall", "Wait for the Town Hall", "bool", True, help="Lower upgrades wait"),
               Setting("upgrade.enabled", "Upgrade buildings", "bool", False),
               Setting("builder.upgrade", "Upgrade buildings", "bool", False),
               Setting("builder.end_at_damage", "End at damage", "percent", "0"),
               Setting("attack.end_at_damage", "End at damage", "percent", "0"),
               Setting("human.waits", "Pauses like a person's", "bool", True, help="never always the same")]
    extra = lambda said: aicommand.unasked([said], [s.path for s in offered], offered)  # noqa: E731
    assert "search.match_any" in extra("only attack bases with 750k gold and 750k elixir or more")
    assert "search.match_any" not in extra("attack when either the gold or the elixir minimum is met")
    assert "upgrade.wait_for_town_hall" in extra("upgrade my buildings but never touch the town hall")
    assert "upgrade.wait_for_town_hall" not in extra("don't wait for the town hall with my upgrades")
    assert "builder.end_at_damage" in extra("end home village battles at 55% damage")
    assert "attack.end_at_damage" not in extra("end home village battles at 55% damage")
    assert "upgrade.enabled" in extra("turn on upgrades of the buildings in the builder base")
    assert "builder.upgrade" not in extra("turn on upgrades of the buildings in the builder base")
    assert "human.waits" in extra("the grand warden should always walk, never fly")


def test_zero_only_counts_when_something_means_it():
    assert aicommand.numbers("use an ability when the health is at 40%") == {40.0}
    assert 0.0 in aicommand.numbers("i dont care about elixir")
    assert 0.0 in aicommand.numbers("solo 700k oro")  # (another language: not known)
    # (only number settings fit and no number was said: there is nothing to change)
    none = aicommand.schema([Setting("search.min_gold", "Gold", "amount", "5", 1)], set())["properties"]["changes"]
    assert none["maxItems"] == 0 and none["items"]["anyOf"]


def test_both_villages_need_no_model():
    assert aicommand.sure("switch between both villages automatically") == ({"bot.mode": "auto"}, True)
    assert aicommand.sure("farm both villages") == ({"bot.mode": "auto"}, True)
