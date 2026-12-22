"""The Build list's end: only its panel is compared (the village beside it
keeps moving)."""
import numpy as np

from farmbot.tasks.build_list import LIST_PANEL_W, list_still


def _screens():
    rng = np.random.default_rng(1)
    a = rng.integers(0, 255, (672, 860, 3), dtype=np.uint8)
    return a, a.copy()


def test_a_list_at_its_end_is_still_while_the_village_moves():
    before, after = _screens()
    after[:, : 860 - LIST_PANEL_W] = 255 - after[:, : 860 - LIST_PANEL_W]  # the village, all changed
    after[100:110, 600:700] = 0  # a little shimmer in the list
    assert list_still(before, after)


def test_a_scrolled_list_is_not_still():
    before, after = _screens()
    after[70:562, 860 - LIST_PANEL_W:] = np.roll(before[70:562, 860 - LIST_PANEL_W:], -60, axis=0)
    assert not list_still(before, after)


def test_no_screenshot_is_not_still():
    before, _ = _screens()
    assert not list_still(None, before) and not list_still(before, None)
