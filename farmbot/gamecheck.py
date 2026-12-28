"""Is Clash of Clans installed on the emulator, and is an account logged in?

Installed: the package is on the device. Logged in: the game reaches a
village (its Battle button shows), which only happens once an account is
signed in; a fresh install stops at the login screens instead.
"""

from __future__ import annotations

import logging
import time
from typing import Callable

from farmbot.device import Device, DeviceError
from farmbot.game import Game, T

log = logging.getLogger(__name__)

LOGIN_TIMEOUT = 90.0  # seconds to wait for a village after starting the game
BOOT_TIMEOUT = 60.0  # seconds to wait for an emulator just opened to say what's installed


def installed(device: Device, package: str, timeout: float = BOOT_TIMEOUT, sleep: Callable[[float], None] = time.sleep,
              clock: Callable[[], float] = time.monotonic) -> bool | None:
    """Whether ``package`` is installed on ``device``. None if it can't say
    within ``timeout``: an emulator still starting answers adb before it
    knows its apps."""
    deadline = clock() + timeout
    while True:
        try:
            if f"package:{package}" in device.shell("pm", "list", "packages", package).split():
                return True
            if device.shell("getprop", "sys.boot_completed").strip() == "1":
                return False
        except DeviceError as exc:
            log.debug("Couldn't ask what's installed: %s", exc)
        if clock() >= deadline:
            return None
        sleep(3)


def in_a_village(game: Game) -> bool:
    """Whether the screen shows a village (home or builder base)."""
    game.refresh()
    return any(game.has(n) and game.find(n) is not None for n in (T.BATTLE, T.BB_BATTLE))


def logged_in(game: Game, package: str, timeout: float = LOGIN_TIMEOUT,
              clock: Callable[[], float] = time.monotonic) -> bool:
    """Start the game if needed and wait for a village. False if none shows
    within ``timeout`` (not logged in, or a popup/update in the way)."""
    if game.device.foreground_package() != package:
        game.device.start_app(package)
    deadline = clock() + timeout
    while True:
        if in_a_village(game):
            return True
        if clock() >= deadline:
            return False
        game.wait(3)


def why_not(game: Game) -> str:
    """What keeps the village from showing: "login" (no account signed in),
    "maintenance", "language" (Android isn't in English, so the game
    probably isn't), "display" (a device COCFARM doesn't set up, on another
    screen size or density), or "" (not known)."""
    from farmbot import display, language, screens

    screen = screens.identify(game)
    if screen is screens.Screen.LOGIN:
        return "login"
    if screen is screens.Screen.MAINTENANCE:
        return "maintenance"
    if not language.is_english(language.android_language(game.device)):
        return "language"
    return "display" if display.check(game.device, fix=False) else ""
