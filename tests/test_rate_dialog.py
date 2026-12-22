"""Google Play's "Rate Clash of Clans" dialog over the Star Bonus window: the
game's Okay doesn't answer under it, so NEVER is pressed instead."""

from farmbot import screens
from farmbot.tasks import village

from conftest import fixture
from test_login import _bot


def test_the_rate_dialog_is_a_popup(real_vision):
    _, game, _, _ = _bot(real_vision, fixture("rate_dialog.jpg"))
    assert screens.identify(game) is screens.Screen.POPUP


def test_never_is_pressed_not_okay(real_vision):
    _, game, device, _ = _bot(real_vision, fixture("rate_dialog.jpg"))
    assert village.close_rate_dialog(game)
    (x, y), = device.taps
    # NEVER sits at about (505, 420) on the 860 x 672 screen; the game's Okay lower down, at y 538
    assert abs(x - 505) < 30 and abs(y - 420) < 20
