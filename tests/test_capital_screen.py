"""The game left (or reopened) in the Clan Capital: the bot goes home
instead of restarting the game over and over."""

from farmbot import screens

from conftest import fixture
from test_login import _bot


def test_the_raid_map_is_recognised(real_vision):
    _, game, _, _ = _bot(real_vision, fixture("capital_raid_map.png"))
    assert screens.identify(game) is screens.Screen.CAPITAL


def test_settle_leaves_the_raid_map(real_vision):
    """The airship's Map leads out of the raid map, then home."""
    from conftest import FakeClock, FakeDevice
    from farmbot.game import Game

    raid, home = fixture("capital_raid_map.png"), fixture("home.webp")
    device = FakeDevice(lambda d: home if d.taps else raid)
    clock = FakeClock()
    game = Game(device, real_vision, sleep=clock.sleep, clock=clock, ui_scale=1.0)
    assert screens.settle(game) is screens.Screen.HOME
    x, y = device.taps[0]
    assert x < 200 and y > 750  # the airship's Map, bottom left


def test_other_screens_arent_the_capital(real_vision):
    for name in ("home.webp", "scout.webp", "army.webp", "battle_menu.webp"):
        _, game, _, _ = _bot(real_vision, fixture(name))
        assert screens.identify(game) is not screens.Screen.CAPITAL, name
