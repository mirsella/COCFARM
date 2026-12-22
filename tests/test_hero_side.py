"""`hero_side` "troops": the heroes and siege machine go with the troops
(where most of them went out), not each to the next side round the base."""
import pytest

from farmbot.config import Config
from farmbot.tasks import attack

EDGES = {"nw": [(100 + 60 * i, 100) for i in range(10)], "se": [(500 + 60 * i, 600) for i in range(10)]}


def _points():
    points = attack.DeployPoints(EDGES, ["nw", "se"])
    points.went("nw", [(100, 100)], 2)
    points.went("se", [(560, 600), (620, 600)], 8)
    return points


def test_every_hero_goes_on_the_side_the_troops_went():
    king, champion, siege, warden = object(), object(), object(), object()
    his = iter([(1, 1)])
    own = attack.troop_side_points([king, champion, siege, warden], _points(), {warden: his})
    assert own[warden] is his  # the Warden keeps where he was to go
    first = next(own[king])
    assert first in [(560, 600), (620, 600)]  # where the troops were thickest
    for card in (champion, siege):
        assert next(own[card]) in EDGES["se"]


def test_with_no_troops_seen_the_heroes_go_as_before():
    points = attack.DeployPoints(EDGES, ["nw", "se"])
    king = object()
    assert attack.troop_side_points([king], points, {}) == {}


def test_with_the_troops_is_the_default_and_the_setting_is_checked():
    assert Config().attack.hero_side == "troops"
    cfg = Config()
    cfg.attack.hero_side = "middle"
    with pytest.raises(ValueError):
        cfg.validate()
