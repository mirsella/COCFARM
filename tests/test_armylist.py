"""The army list: saved armies and read recipes behind one dropdown (farmbot/armylist.py)."""

import json
from datetime import date

from farmbot import armylist
from farmbot.config import AttackConfig

E1 = [{"id": 1, "count": 10}]
E2 = [{"id": 2, "count": 5}]


def test_a_missing_file_is_an_empty_list(tmp_path):
    data = armylist.load(tmp_path / "armies.json")
    assert data["armies"] == {} and data["recipes"] == {} and data["version"] == 1


def test_a_corrupt_file_is_kept_aside_and_the_list_starts_empty(tmp_path):
    p = tmp_path / "armies.json"
    p.write_text("{nope", encoding="utf-8")
    data = armylist.load(p)
    assert data["armies"] == {} and data["recipes"] == {}
    assert (tmp_path / "armies.json.bad").exists() and not p.exists()


def test_a_taken_name_gets_a_number():
    d = armylist.empty()
    assert armylist.add_army(d, "Ava's army", E1) == "Ava's army"
    assert armylist.add_army(d, "Ava's army", E2) == "Ava's army 2"
    assert d["armies"]["Ava's army"] == E1


def test_saved_and_loaded_the_list_is_the_same(tmp_path):
    p = tmp_path / "armies.json"
    d = armylist.load(p)
    armylist.add_army(d, "Max", E1)
    armylist.set_recipes(d, "Kit", [("Army 1", E2, False), ("Army 2", None, True)], [], date(2026, 12, 8))
    armylist.save(p, d)
    assert armylist.load(p) == d
    assert json.loads(p.read_text(encoding="utf-8"))["recipes"]["Kit"]["read"] == "2026-12-08"


def test_the_dropdown_lists_none_then_armies_a_to_z_then_this_profiles_recipes(tmp_path):
    d = armylist.load(tmp_path / "armies.json")
    armylist.add_army(d, "zed", E1)
    armylist.add_army(d, "Alpha", E2)
    armylist.set_recipes(d, "Max", [("Army 1", E1, False), ("Army 2", None, False)], [], date(2026, 12, 8))
    armylist.set_recipes(d, "Kit", [("Other", E2, False)], [], date(2026, 12, 8))
    got = [(c.kind, c.name) for c in armylist.choices(d, "Max")]
    assert got == [("none", ""), ("army", "Alpha"), ("army", "zed"), ("recipe", "Army 1"), ("recipe", "Army 2")]
    assert ("recipe", "Other") not in got


def test_a_picked_army_shows_as_its_entry():
    d = armylist.empty()
    armylist.add_army(d, "Ava", E1)
    a = AttackConfig(army=list(E1), army_name="Ava")
    assert armylist.picked(d, "Max", a).kind == "army"
    a.army = list(E2)
    c = armylist.picked(d, "Max", a)
    assert c.kind == "unsaved" and c.name == "Ava" and c.army == E2


def test_a_recipe_named_in_the_settings_but_not_read_shows_as_not_read():
    d = armylist.empty()
    c = armylist.picked(d, "Max", AttackConfig(recipe="Army 9"))
    assert c.kind == "recipe" and c.name == "Army 9" and c.army is None
    assert armylist.picked(d, "Max", AttackConfig()).kind == "none"


def test_reading_the_recipes_keeps_a_picked_name_that_wasnt_found():
    d = armylist.empty()
    armylist.set_recipes(d, "Max", [("Army 1", E1, False)], ["army  1", "Army 7"], date(2026, 12, 8))
    names = [c.name for c in armylist.choices(d, "Max") if c.kind == "recipe"]
    assert names == ["Army 1", "Army 7"]
    assert [c.army for c in armylist.choices(d, "Max") if c.name == "Army 7"] == [None]


def test_upgrading_a_typed_recipe_and_a_read_army_keeps_both_and_picks_the_army():
    d = armylist.empty()
    a = AttackConfig(recipe="Army 3", army=list(E1))
    assert armylist.adopt(d, "Max", a) is True
    assert a.army_name == "My army" and d["armies"]["My army"] == E1
    assert [c.name for c in armylist.choices(d, "Max") if c.kind == "recipe"] == ["Army 3"]
    assert armylist.picked(d, "Max", a).kind == "army"
    assert armylist.adopt(d, "Max", a) is False


def test_apply_sets_exactly_one_of_army_and_recipe():
    a = AttackConfig(recipe="Old")
    armylist.apply(a, armylist.Choice("army", "Ava", E1))
    assert (a.army, a.army_name, a.recipe) == (E1, "Ava", "")
    armylist.apply(a, armylist.Choice("recipe", "Army 2", None))
    assert (a.army, a.army_name, a.recipe) == ([], "", "Army 2")
    armylist.apply(a, armylist.Choice("unsaved", "Kit", E2))
    assert (a.army, a.army_name, a.recipe) == (E2, "Kit", "")
    armylist.apply(a, armylist.Choice("none", "", None))
    assert (a.army, a.army_name, a.recipe) == ([], "", "")


BARCH = "TH7-9 Farming: Barch"


def test_the_built_in_armies_and_the_one_you_had_are_listed_and_picked_too():
    d = armylist.empty()
    armylist.add_army(d, "Ava", E1)
    got = armylist.choices(d, "Max", builtin=[(BARCH, E2)], own=E1)
    assert [(c.kind, c.name) for c in got] == [("none", ""), ("own", armylist.OWN_NAME), ("army", "Ava"),
                                              ("builtin", BARCH)]
    a = AttackConfig()
    armylist.apply(a, got[3])
    assert (a.army, a.army_name, a.recipe) == (E2, BARCH, "")
    a.army = list(E1)  # (sized for another account, say: still that strategy's)
    assert armylist.picked(d, "Max", a) == armylist.Choice("builtin", BARCH, E1)
    armylist.apply(a, got[1])
    assert armylist.picked(d, "Max", a) == armylist.Choice("own", armylist.OWN_NAME, E1)


def test_an_army_never_takes_the_name_of_a_built_in_one_or_of_the_one_you_had():
    d = armylist.empty()
    assert armylist.add_army(d, BARCH, E1) == BARCH + " 2"
    assert armylist.add_army(d, armylist.OWN_NAME, E1) == armylist.OWN_NAME + " 2"
    assert armylist.rename(d, BARCH + " 2", BARCH) == BARCH + " 2"


def test_the_same_army_taken_again_isnt_listed_twice():
    d = armylist.empty()
    assert armylist.keep(d, "My army", E1) == "My army"
    assert armylist.keep(d, "My army", list(reversed(E1))) == "My army"
    armylist.rename(d, "My army", "Farm")
    assert armylist.keep(d, "My army", E1) == "Farm"  # (it's in the list, under the name it was given)
    assert armylist.keep(d, "My army", E2) == "My army" and list(d["armies"]) == ["Farm", "My army"]
    a = AttackConfig(army=list(E1))
    assert armylist.adopt(d, "Max", a) is False and a.army_name == "Farm"


def test_deleting_an_army_takes_it_off_the_list():
    d = armylist.empty()
    armylist.add_army(d, "Ava", E1)
    armylist.delete(d, "Ava")
    armylist.delete(d, "Ava")
    assert d["armies"] == {}
