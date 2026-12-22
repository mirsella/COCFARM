"""Every detector still says what it said before the refactor, on every saved
screenshot (``tests/detection_baseline.py``).

Opt in: it takes minutes, and the screenshots and the recording are kept
locally only. Set ``COCFARM_BASELINE=1`` to run it.
"""

import json
import os

import pytest

import detection_baseline as baseline

pytestmark = pytest.mark.skipif(os.environ.get("COCFARM_BASELINE") != "1",
                                reason="opt in: set COCFARM_BASELINE=1")


def _recorded() -> dict:
    if not baseline.BASELINE.is_file():
        pytest.skip("no detection baseline recorded (python tests/detection_baseline.py --record)")
    return json.loads(baseline.BASELINE.read_text(encoding="utf-8"))


def test_every_screenshot_was_recorded():
    assert sorted(_recorded()) == baseline.screenshots()


@pytest.mark.parametrize("name", baseline.screenshots() or ["(none)"])
def test_detectors_say_the_same(name):
    recorded = _recorded()
    if name not in recorded:
        pytest.skip(f"{name} isn't in the baseline")
    now = baseline.detect(name)
    for key in sorted(set(recorded[name]) | set(now)):
        assert now.get(key) == recorded[name].get(key), key
