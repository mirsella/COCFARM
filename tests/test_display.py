"""The display Android uses, put back to the standard, and the upgrade
window's Confirm found when the window is drawn at another size."""

import cv2
import numpy as np
import pytest

from farmbot import display
from farmbot.tasks import build_list
from conftest import FakeClock, FakeDevice, fixture
from farmbot.game import Game


class Shell:
    def __init__(self, size: str, density: str):
        self.out = {"size": size, "density": density}
        self.calls: list[tuple[str, ...]] = []

    def shell(self, *args: str) -> str:
        if len(args) == 2:
            return self.out[args[1]]
        self.calls.append(args)
        return ""


def test_the_standard_display_is_left_alone():
    dev = Shell("Physical size: 672x860\n", "Physical density: 240\n")
    assert display.check(dev, fix=True) == []
    assert dev.calls == []


def test_an_override_is_reset():
    dev = Shell("Physical size: 672x860\nOverride size: 1080x1920\n",
                "Physical density: 240\nOverride density: 320\n")
    wrong = display.check(dev, fix=True)
    assert dev.calls == [("wm", "size", "reset"), ("wm", "density", "reset")]
    assert len(wrong) == 2


def test_a_wrong_own_density_is_set():
    dev = Shell("Physical size: 860x672\n", "Physical density: 10\n")
    assert display.check(dev, fix=True) == ["density 10: set to 240"]
    assert dev.calls == [("wm", "density", "240")]


def test_manual_devices_are_only_warned_about():
    dev = Shell("Physical size: 1080x2400\n", "Physical density: 420\n")
    wrong = display.check(dev, fix=False)
    assert len(wrong) == 2 and dev.calls == []


def test_a_device_that_cant_say_is_left_alone():
    class Broken:
        def shell(self, *args):
            raise OSError("gone")
    assert display.check(Broken(), fix=True) == []
    assert display.check(object(), fix=True) == []


def _zoomed(screen: np.ndarray, k: float) -> np.ndarray:
    """The screen drawn ``k`` times bigger (or smaller) about its middle."""
    h, w = screen.shape[:2]
    m = np.float32([[k, 0, (1 - k) * w / 2], [0, k, (1 - k) * h / 2]])
    return cv2.warpAffine(screen, m, (w, h), borderMode=cv2.BORDER_REPLICATE)


@pytest.mark.parametrize("k", [0.87, 1.15])
def test_confirm_found_on_a_window_of_another_size(real_vision, k):
    screen = _zoomed(fixture("upgrade_window.png"), k)
    clock = FakeClock()
    game = Game(FakeDevice(lambda d: screen), real_vision, sleep=clock.sleep, clock=clock, ui_scale=1.0)
    game.refresh()
    assert build_list.green_confirm(game) is None  # the usual look misses it
    m = build_list.green_confirm(game, any_size=True)
    assert m is not None
    # Confirm 9,000,000 gold at (860, 714) on the picture's own size.
    want = ((860 - 1177 / 2) * k + 1177 / 2, (714 - 920 / 2) * k + 920 / 2)
    assert abs(m.x - want[0]) < 6 and abs(m.y - want[1]) < 6
    assert build_list.green_confirm(game) is not None  # the size is kept: quick from then on
