"""The log line for ending a battle says what ended it and the setting
that did, so a player whose battles end a few seconds in can find it."""
from farmbot.config import Config
from farmbot.tasks.attack import end_reason as _end_reason


def end_reason(*args, **kw) -> str:
    return _end_reason(*args, **kw)[0]


def test_no_loot_names_the_setting_and_its_value():
    acfg = Config().attack
    why = end_reason(acfg, stalled=True, no_loot=acfg.no_loot_seconds)
    assert "no loot gained for 15s" in why
    assert "Leave when the loot stops" in why and "Leave after no loot for: 15s" in why
    assert "varied" not in why


def test_no_loot_says_when_the_wait_was_varied():
    acfg = Config().attack
    why = end_reason(acfg, stalled=True, no_loot=acfg.no_loot_seconds + 2)
    assert "for 17s" in why and "Leave after no loot for: 15s, varied a little" in why


def test_each_rule_points_at_its_setting():
    acfg = Config().attack
    acfg.end_at_damage, acfg.end_at_stars, acfg.end_at_loot_share = 0.5, 2, 0.8
    assert "End at this damage: 50%" in end_reason(acfg, at_end_damage=True, damage=52)
    assert "2 stars earned" in end_reason(acfg, at_stars=True, stars=2)
    assert "End at this many stars: 2" in end_reason(acfg, at_stars=True, stars=2)
    assert "End when storages are full" in end_reason(acfg, full=True)
    assert "Leave once this much loot is taken: 80%" in end_reason(acfg, enough=True, share=0.81)
    assert "League bonus farming" in end_reason(acfg, bonus=True, damage=70)
    assert "time limit" in end_reason(acfg, elapsed=180)


def test_the_settings_named_come_with_their_paths():
    acfg = Config().attack
    why, links = _end_reason(acfg, stalled=True, no_loot=15)
    assert links == (("Leave when the loot stops", "attack.end_when_no_loot"), ("Leave after no loot for", "attack.no_loot_seconds"))
    for title, _ in links:
        assert title in why
    assert _end_reason(acfg, elapsed=180)[1] == ()


def test_leaving_after_the_drills_names_its_switch():
    why, links = _end_reason(Config().attack, leave=True, stalled=True)
    assert "Leave after the drills" in why and links == (("Leave after the drills", "attack.dark_leave"),)


def test_the_reason_names_dark_elixir():
    acfg = Config().attack
    assert "no dark elixir gained for 15s" in end_reason(acfg, stalled=True, no_loot=15, dark=True)
    assert "92% of the base's dark elixir taken" in end_reason(acfg, enough=True, share=0.92, dark=True)
    assert "the dark elixir storage is full" in end_reason(acfg, full=True, dark=True)


def test_a_dark_runs_reasons_name_the_same_settings():
    acfg = Config().attack
    for rule in ("stalled", "enough", "full"):
        why, links = _end_reason(acfg, **{rule: True}, dark=True)
        assert links and links == _end_reason(acfg, **{rule: True})[1]
        for title, _ in links:
            assert title in why
