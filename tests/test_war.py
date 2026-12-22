"""Clan war attacks: which enemy base is picked."""

from farmbot.config import Config
from farmbot.tasks.war import Base, pick_target


def bases(*stars):
    return [Base(i, s) for i, s in enumerate(stars, 1)]


def test_the_mirror_is_taken_then_the_nearest_to_it():
    war = bases(3, 0, 0, 0, 0, 0, 0)
    assert pick_target(war, mine=4).number == 4
    war = bases(0, 0, 0, 2, 0, 0, 0)  # the mirror already has stars: the one below, then the one above
    assert pick_target(war, mine=4).number == 5
    war = bases(0, 0, 0, 2, 1, 0, 0)
    assert pick_target(war, mine=4).number == 3
    war = bases(0, 1, 1, 2, 1, 1, 1)
    assert pick_target(war, mine=4).number == 1


def test_bottom_takes_the_lowest_base_that_qualifies():
    war = bases(0, 0, 0, 0, 0, 0, 3)
    assert pick_target(war, mine=1, target="bottom").number == 6
    assert pick_target(bases(0, 0, 0), mine=1, target="bottom").number == 3


def test_only_bases_with_few_enough_stars_are_attacked():
    war = bases(3, 2, 1, 0)
    assert pick_target(war, mine=1, max_stars=0).number == 4  # the default: ones not starred yet
    assert pick_target(war, mine=1, max_stars=1).number == 3
    assert pick_target(war, mine=1, max_stars=2).number == 2
    assert pick_target(war, mine=1, max_stars=3).number == 1
    assert pick_target(bases(3, 2, 1), mine=1, max_stars=0) is None  # nothing left to attack


def test_a_base_this_account_attacked_is_never_picked_again():
    war = bases(1, 1, 1)
    assert pick_target(war, mine=2, max_stars=2, attacked={2}).number == 3
    assert pick_target(war, mine=2, max_stars=2, attacked={1, 2, 3}) is None


def test_war_is_off_by_default_on_the_mirror_and_unstarred_bases():
    war = Config().war
    assert (war.enabled, war.target, war.max_stars) == (False, "mirror", 0)


# -- "gain": the base where the most new stars are likely ---------------------
def test_gain_counts_stars_by_place_on_the_map():
    from farmbot.tasks.war import likely_stars
    assert [likely_stars(n, mine=10) for n in (6, 7, 8, 10, 12, 13, 20)] == [1, 1, 2, 2, 2, 3, 3]


def test_gain_goes_below_the_mirror_on_a_fresh_war():
    war = bases(*[0] * 15)
    assert pick_target(war, mine=8, target="gain").number in (11, 12, 13, 14, 15)  # 3 likely below


def test_gain_prefers_a_three_star_below_to_a_two_star_near():
    war = bases(*[0] * 15)
    assert pick_target(war, mine=8, target="gain").number == 11  # the nearest of the likely 3-stars


def test_gain_cleans_up_where_stars_are_left():
    # Everything below the mirror is already tripled; the mirror was taken for 1.
    stars = [0] * 7 + [1] + [0, 0] + [3] * 5
    war = bases(*stars)
    assert pick_target(war, mine=8, target="gain").number == 9  # 2 likely, none taken yet
    stars = [1] * 6 + [2, 1, 2, 2] + [3] * 5
    assert pick_target(bases(*stars), mine=8, target="gain").number == 8  # 2 likely, 1 taken


def test_gain_ignores_max_stars_and_skips_what_was_attacked():
    war = bases(*([3] * 10 + [1] * 5))
    assert pick_target(war, mine=8, target="gain", max_stars=0).number == 11
    assert pick_target(war, mine=8, target="gain", attacked={11}).number == 12


def test_gain_finds_nothing_once_no_star_is_likely():
    assert pick_target(bases(3, 3, 3, 3), mine=2, target="gain") is None
    assert pick_target(bases(1, 1, 3, 3, 3, 3, 3, 3), mine=7, target="gain") is None  # 1 likely up there, taken


def test_war_target_must_be_known(tmp_path):
    import pytest
    from farmbot.config import load_config
    path = tmp_path / "farmbot.toml"
    path.write_text('[war]\ntarget = "weakest"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="war.target"):
        load_config(path)
