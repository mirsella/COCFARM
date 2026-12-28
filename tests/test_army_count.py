"""A count of My Army read with a digit too many (the card's art beside it) is told by its row's label."""

import pytest

from farmbot.tasks import army

LIGHTNING, HEAL, RAGE = 26000000, 26000001, 26000002


def row(*units):
    return [{"id": i, "count": n} for i, n in units]


def test_a_streak_of_the_art_read_as_a_digit_is_dropped():
    read = army._without_art(row((LIGHTNING, 72), (RAGE, 2)), 11)  # (live on a real account, 26 Dec 2026)
    assert read == row((LIGHTNING, 7), (RAGE, 2))
    army._check_row("spell", read, 11)


def test_a_right_reading_is_left_as_it_is():
    entries = row((LIGHTNING, 11))
    assert army._without_art(entries, 11) == entries


@pytest.mark.parametrize("entries, used", [
    (row((LIGHTNING, 72), (RAGE, 2)), 10),  # nothing makes it add up
    (row((HEAL, 12), (RAGE, 12)), 26),  # either one would: not known which
    (row((LIGHTNING, 3), (RAGE, 2)), 11),  # too little: a card was missed
    (row((LIGHTNING, 72), (999, 2)), 11),  # a unit whose room isn't known
])
def test_a_row_that_cant_be_told_still_fails_or_stays(entries, used):
    assert army._without_art(entries, used) == entries
