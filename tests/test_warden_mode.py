"""The Grand Warden walks or flies as the army does (30 Nov: he walked
behind an air army of Electro Dragons). The green button on his card opens a
picker of two Wardens, a boot on the one who walks and a cloud on the one who
flies; the bot picks the one the army needs."""
import os

import cv2
import numpy as np

from farmbot.armybar import Card
from farmbot.config import Config
from farmbot.game import T
from farmbot.tasks import attack

CARDS = os.path.join(os.path.dirname(__file__), "..", "templates", "cards")
BOOT = cv2.imread(os.path.join(CARDS, "warden_ground.png"))
CLOUD = cv2.imread(os.path.join(CARDS, "warden_air.png"))
WARDEN = Card(448, 538, 790, 900, "single", 0.5)
DRAGON = Card(147, 238, 790, 900, "troop", 0.5)
WALKS_AT, FLIES_AT = (516, 659), (615, 659)  # the icons' top left corners in the picker, over his card


class _Library:
    def __init__(self, names):
        self.names = names

    def has(self, name):
        return name in self.names

    def get(self, name):
        return [(name, self.names[name])]


class _Game:
    """Shows the picker once the green button on the Warden's card is tapped."""

    def __init__(self, names=None):
        self.vision = type("V", (), {"library": _Library(
            {T.WARDEN_GROUND: BOOT, T.WARDEN_AIR: CLOUD} if names is None else names)})()
        self.screen = np.full((920, 1177, 3), (40, 90, 60), np.uint8)
        self.taps = []

    def tap(self, x, y, jitter=0):
        self.taps.append((x, y))
        if WARDEN.left < x < WARDEN.right and WARDEN.top < y < WARDEN.bottom:
            for (left, top), icon in ((WALKS_AT, BOOT), (FLIES_AT, CLOUD)):
                self.screen[top:top + icon.shape[0], left:left + icon.shape[1]] = icon

    def refresh(self):
        return self.screen


def _middle(corner, icon):
    return corner[0] + icon.shape[1] // 2, corner[1] + icon.shape[0] // 2


def _set(monkeypatch, kind, how="auto", names=None):
    game = _Game(names)
    monkeypatch.setattr(attack, "warden_card", lambda g, singles: WARDEN)
    monkeypatch.setattr(attack, "army_kind", lambda g, cards, counts: kind)
    monkeypatch.setattr(attack, "read_count", lambda *a: None)
    monkeypatch.setattr(attack, "_wait", lambda *a, **k: None)
    cfg = Config()
    cfg.attack.warden_mode = how
    attack.set_warden_mode(game, cfg, [DRAGON, WARDEN], [WARDEN])
    return game.taps


def test_with_an_air_army_he_is_picked_to_fly(monkeypatch):
    taps = _set(monkeypatch, "air")
    assert len(taps) == 2
    assert WARDEN.left < taps[0][0] < WARDEN.right and taps[0][1] > WARDEN.top + 0.7 * (WARDEN.bottom - WARDEN.top)
    assert taps[1] == _middle(FLIES_AT, CLOUD)  # the Warden with the cloud, not the boot


def test_with_a_ground_army_he_is_picked_to_walk(monkeypatch):
    assert _set(monkeypatch, "ground")[1] == _middle(WALKS_AT, BOOT)
    assert _set(monkeypatch, "air", how="ground")[1] == _middle(WALKS_AT, BOOT)  # (set by hand: always walks)


def test_off_or_the_army_not_known_nothing_is_tapped(monkeypatch):
    assert _set(monkeypatch, "air", how="off") == []
    assert _set(monkeypatch, None) == []
    assert _set(monkeypatch, "air", names={T.WARDEN_GROUND: BOOT}) == []  # (no picture of the flying one)


def test_a_picker_that_shows_neither_is_shut_again(monkeypatch):
    game = _Game()
    game.tap = lambda x, y, jitter=0: game.taps.append((x, y))  # (the picker never opens)
    monkeypatch.setattr(attack, "warden_card", lambda g, singles: WARDEN)
    monkeypatch.setattr(attack, "army_kind", lambda g, cards, counts: "air")
    monkeypatch.setattr(attack, "read_count", lambda *a: None)
    monkeypatch.setattr(attack, "_wait", lambda *a, **k: None)
    attack.set_warden_mode(game, Config(), [DRAGON, WARDEN], [WARDEN])
    assert len(game.taps) == 2 and game.taps[0] == game.taps[1]  # the button, then the button again


def _picker(walks, flies):
    """The picker's screen with these two icons drawn on the two Wardens."""
    screen = np.full((920, 1177, 3), (40, 90, 60), np.uint8)
    for (left, top), icon in ((WALKS_AT, walks), (FLIES_AT, flies)):
        screen[top:top + icon.shape[0], left:left + icon.shape[1]] = icon
    return screen


def test_a_cloud_drawn_a_little_differently_is_still_found():
    # 1 Dec: the cloud matched its own picture at 0.83 only (0.85 was the bar), so the
    # Warden was never set to fly. Noise here brings it to about the same.
    noise = np.random.default_rng(7).normal(0, 40, CLOUD.shape)
    faded = np.clip(CLOUD.astype(float) + noise, 0, 255).astype(np.uint8)
    game = _Game()
    at = attack.warden_pick(game, _picker(BOOT, faded), WARDEN, "air")
    assert at == _middle(FLIES_AT, CLOUD)


def test_a_boot_is_never_taken_for_the_cloud():
    game = _Game()
    assert attack.warden_pick(game, _picker(BOOT, BOOT), WARDEN, "air") is None
    assert attack.warden_pick(game, _picker(CLOUD, CLOUD), WARDEN, "ground") is None
