"""The player tag as the game shows it: profile (the badge at the top left) →
Settings, under the account's name beside the round arrows. Plain letters on
plain blue, whatever emoji the name has, and no clipboard needed (the village
export, ``farmbot/tasks/export.py``, has it exactly, but goes through the
PC's clipboard, which an emulator may not share).

Read with OCR, so a letter may be off: it's kept apart from an exact tag
(:func:`identity.tag_read`) and compared as one (:func:`identity.same_tag`)."""

from __future__ import annotations

import logging

import cv2
import numpy as np

from farmbot import accounts, identity
from farmbot.game import Game, T
from farmbot.tasks.village import close_all_windows

log = logging.getLogger(__name__)

PROFILE_AT = (68, 75)  # the player's level badge, top left (as tasks/export.py)
NEEDED = (T.SETTINGS_TAB, T.SWITCH_ACCOUNT)
# Where the tag is from the middle of the round arrows: x, y, w, h.
TAG_AREA = (-258, 2, 218, 24)
ZOOMS = (6, 4, 8, 3, 5)  # read so many times bigger, till two readings agree
ROOM = 30  # px round it

# Timings, in seconds.
SETTINGS_TIMEOUT = 4  # for the profile window, then the settings, to show
REST = 0.5  # the window at rest


def can_read(game: Game) -> bool:
    """The buttons' pictures it goes by are there."""
    return all(game.has(name) for name in NEEDED)


def read(game: Game) -> str:
    """The tag of the account playing, as read (:func:`identity.tag_read`),
    or "". Leaves the village as it found it, with the windows closed."""
    if not can_read(game):
        return ""
    try:
        tab = None
        for _ in range(2):  # (a popup may take the first tap)
            game.tap(*PROFILE_AT)
            tab = game.wait_for(T.SETTINGS_TAB, timeout=SETTINGS_TIMEOUT)
            if tab is not None:
                break
        if tab is None:
            log.info("Player tag: the profile didn't open")
            return ""
        game.tap_match(tab)
        if game.wait_for(T.SWITCH_ACCOUNT, timeout=SETTINGS_TIMEOUT) is None:
            log.info("Player tag: no Supercell ID in Settings to read it beside")
            return ""
        game.wait(REST)
        screen = game.refresh()
        arrows = game.find(T.SWITCH_ACCOUNT)
        return in_picture(screen, arrows.x, arrows.y) if arrows is not None else ""
    finally:
        close_all_windows(game)


def in_picture(screen: np.ndarray, x: int, y: int) -> str:
    """The tag on the Settings page ``screen``, its round arrows' middle at ``x``, ``y``."""
    dx, dy, w, h = TAG_AREA
    area = screen[max(y + dy, 0):y + dy + h, max(x + dx, 0):x + dx + w]
    if not area.size:
        return ""
    light = cv2.normalize(cv2.cvtColor(area, cv2.COLOR_BGR2GRAY), None, 0, 255, cv2.NORM_MINMAX)
    readings: list[str] = []
    for zoom, picture in [(zoom, 255 - light) for zoom in ZOOMS] + [(zoom, light) for zoom in ZOOMS]:
        big = cv2.resize(picture, None, fx=zoom, fy=zoom, interpolation=cv2.INTER_CUBIC)
        big = cv2.copyMakeBorder(big, ROOM, ROOM, ROOM, ROOM, cv2.BORDER_REPLICATE)
        reading = identity.tag_read(accounts.read_text(big))
        if reading and any(identity.same_tag(reading, before) for before in readings):
            return reading
        if reading:
            readings.append(reading)
    log.info("Player tag: couldn't be read in Settings")
    return ""
