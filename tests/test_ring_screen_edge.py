"""The building ring is cut off where a base runs up to the top of the
screen: the cut is the screen's edge, not a place to send troops (or the
Grand Warden) to."""
import numpy as np

from farmbot import deployzone
from farmbot.config import ZoneConfig


def test_no_ring_points_on_the_screen_s_edge():
    screen = np.zeros((720, 1280, 3), np.uint8)
    hull = np.array([[[640, 10]], [[1000, 360]], [[640, 600]], [[280, 360]]], np.int32)  # near the top
    cfg = ZoneConfig(exclude=[], step_px=4)
    ring = deployzone._ring(screen, hull, 40, cfg, None, 0.0)
    points = [p for pts in ring.sides.values() for p in pts]
    assert points
    assert all(y >= deployzone.EDGE and x >= deployzone.EDGE for x, y in points)
    assert all(y < 720 - deployzone.EDGE and x < 1280 - deployzone.EDGE for x, y in points)
