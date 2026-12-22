"""MuMu draws the game's windows about 0.95x the size the HUD gives: the
battle menu's Find a Match is still found, and so are later window buttons."""

import pytest

from farmbot.game import T

from conftest import fixture
from test_login import _bot

LOW_TOWN_HALL = "low_town_hall"  # a second look of Find a Match (1.5.1), which fits this screen at full size


@pytest.fixture
def regular_only(real_vision, monkeypatch):
    """The regular Find a Match picture alone: the low Town Hall one matches
    the small window as it is, and would leave nothing to measure."""
    library = real_vision.library
    paths = library.paths
    monkeypatch.setattr(library, "paths", lambda name: [p for p in paths(name) if p.stem != LOW_TOWN_HALL])
    return real_vision


def test_find_a_match_is_found_on_a_smaller_window(regular_only, caplog):
    _, game, _, _ = _bot(regular_only, fixture("battle_menu_small.png"))
    with caplog.at_level("INFO"):
        found = game.find_all(T.FIND_MATCH)
    assert found
    assert min(m.x for m in found) < 400  # the regular one, on the left, among them
    assert 0.9 <= game.window_scale <= 1.0
    assert "Windows on this screen are" in caplog.text
    assert game.find(T.FIND_MATCH)  # from then on at once


def test_a_window_size_set_in_the_config_is_kept(regular_only):
    _, game, _, _ = _bot(regular_only, fixture("battle_menu_small.png"))
    game.window_scale = 1.0
    assert not game.find_all(T.FIND_MATCH)
    assert game.window_scale == 1.0


def test_the_low_town_hall_picture_finds_it_without_measuring(real_vision):
    _, game, _, _ = _bot(real_vision, fixture("battle_menu_small.png"))
    found = game.find_all(T.FIND_MATCH)
    assert found and all(m.name.endswith(LOW_TOWN_HALL) for m in found)
    assert game.window_scale == 0.0  # nothing to work out
