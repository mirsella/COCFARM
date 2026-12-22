"""Activating super troops on the army screen: dark elixir only, never a
Super Potion or gems."""

import cv2

from farmbot.game import Game
from farmbot.tasks import super_troops

from conftest import REPO_TEMPLATES, FakeClock, FakeDevice, fixture, paste

ACTIVATE = (562, 383)  # under the Sneaky Goblins' card (super_army.png)
PAY_DARK = (712, 638)  # the Boost window's green 25,000 dark elixir button (super_boost.png)
SUPER_POTION = (453, 640)
BOOST_CLOSE = (895, 222)


def near(tap, point, d=45):
    return abs(tap[0] - point[0]) <= d and abs(tap[1] - point[1]) <= d


def _boosted(army):
    """The army screen once boosted: no Activate under the card."""
    out = army.copy()
    out[368:398, 520:602] = out[360, 560]
    return out


def _flow(real_vision, boost=None, pays=True):
    army, window = fixture("super_army.png"), fixture("super_boost.png") if boost is None else boost
    state = {"screen": army}

    def on_tap(x, y):
        if state["screen"] is army and near((x, y), ACTIVATE, 30):
            state["screen"] = window
        elif state["screen"] is window and pays and abs(x - 712) < 110 and abs(y - 638) < 45:
            state["screen"] = _boosted(army)
        elif state["screen"] is window and near((x, y), BOOST_CLOSE, 30):
            state["screen"] = army

    device, clock = FakeDevice(lambda d: state["screen"], on_tap=on_tap), FakeClock()
    return Game(device, real_vision, sleep=clock.sleep, clock=clock), device, state


def test_a_super_troop_showing_activate_is_boosted_with_dark_elixir(real_vision):
    game, device, _ = _flow(real_vision)
    assert super_troops.activate_super_troops(game, 82_251) == 1
    assert near(device.taps[0], ACTIVATE, 30)
    assert any(abs(x - 712) < 110 and abs(y - 638) < 45 for x, y in device.taps[1:])
    assert not any(near(t, SUPER_POTION, 60) for t in device.taps)  # never the Super Potion


def test_not_enough_or_unknown_dark_elixir_boosts_nothing(real_vision):
    for dark in (24_999, None):
        game, device, _ = _flow(real_vision)
        assert super_troops.activate_super_troops(game, dark) == 0
        assert device.taps == []


def test_a_boost_asking_for_gems_is_closed_unpaid(real_vision):
    gem = cv2.resize(cv2.imread(str(REPO_TEMPLATES / "icons" / "gem.png")), None, fx=0.85, fy=0.85)
    window = fixture("super_boost.png").copy()
    paste(window, gem, 640, 622)  # a gem price on the green button
    game, device, state = _flow(real_vision, boost=window)
    assert super_troops.activate_super_troops(game, 82_251) == 0
    assert not any(abs(x - 712) < 110 and abs(y - 638) < 45 for x, y in device.taps)
    assert near(device.taps[-1], BOOST_CLOSE, 30)  # the Boost window's X, not the army screen's
    assert state["screen"] is not window


def test_a_boost_that_doesnt_go_through_is_left(real_vision):
    game, device, state = _flow(real_vision, pays=False)
    assert super_troops.activate_super_troops(game, 82_251) == 0
    assert near(device.taps[-1], BOOST_CLOSE, 30)
    assert len([t for t in device.taps if near(t, ACTIVATE, 30)]) == 1  # not tried again and again


def test_no_super_troop_to_activate_no_taps(real_vision):
    army = _boosted(fixture("super_army.png"))
    device, clock = FakeDevice(lambda d: army), FakeClock()
    game = Game(device, real_vision, sleep=clock.sleep, clock=clock)
    assert super_troops.activate_super_troops(game, 82_251) == 0
    assert device.taps == []
