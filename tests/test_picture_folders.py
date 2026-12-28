"""Names with many pictures (each level of a building): looked for side by side,
with the answers and the learned sizes of looking for them one by one."""

import threading

import cv2
import numpy as np

from farmbot import vision as V
from farmbot.vision import TemplateLibrary, Vision


def pictures(root, count=6):
    """A name of ``count`` textured pictures, and a screen holding one of each, some at 0.94 of their size."""
    rng = np.random.default_rng(5)
    folder = root / "buildings" / "tower"
    folder.mkdir(parents=True)
    screen = cv2.resize(rng.integers(60, 120, (90, 120, 3), np.uint8), (1200, 900), interpolation=cv2.INTER_CUBIC)
    for i in range(count):
        picture = cv2.resize(rng.integers(0, 255, (10, 9, 3), np.uint8), (36, 40), interpolation=cv2.INTER_CUBIC)
        cv2.imwrite(str(folder / f"l{i}.png"), picture)
        shown = V._resized(picture, 0.94) if i % 2 else picture
        x, y = 100 + 150 * i, 200 + 60 * (i % 3)
        screen[y:y + shown.shape[0], x:x + shown.shape[1]] = shown
    return screen


def looked(root, screen, monkeypatch, at_once):
    monkeypatch.setattr(V, "SIDE_BY_SIDE", 2 if at_once else 10 ** 6)
    vision = Vision(TemplateLibrary(root))
    vision.window_scale = 0.94
    answers = [vision.find_all(screen, "buildings/tower", t) for t in (None, 0.65, None)]
    return answers, dict(vision.scales), dict(vision._rest), set(vision._nearly)


def test_side_by_side_answers_as_one_by_one_does(tmp_path, monkeypatch):
    screen = pictures(tmp_path)
    one_by_one = looked(tmp_path, screen, monkeypatch, at_once=False)
    assert len(one_by_one[0][0]) == 6
    assert looked(tmp_path, screen, monkeypatch, at_once=True) == one_by_one


def test_many_looks_at_once_dont_wait_for_each_other(tmp_path, monkeypatch):
    # Game looks for several names from threads of its own: more of them than the pictures have.
    screen = pictures(tmp_path)
    expected = looked(tmp_path, screen, monkeypatch, at_once=False)[0][0]
    monkeypatch.setattr(V, "SIDE_BY_SIDE", 2)
    out = []

    def look():
        vision = Vision(TemplateLibrary(tmp_path))
        vision.window_scale = 0.94
        out.append(vision.find_all(screen, "buildings/tower"))

    threads = [threading.Thread(target=look, daemon=True) for _ in range(3 * V.SCALE_THREADS)]
    [t.start() for t in threads]
    [t.join(60) for t in threads]
    assert not any(t.is_alive() for t in threads)
    assert out == [expected] * len(threads)
