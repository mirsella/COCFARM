"""The bot on the very phone it plays on, inside the COCFARM app (``android/``): no computer.

The app runs :class:`Run` with its own Python, in a folder laid out as COCFARM's is on a
computer. The bot is the one of ``farmbot/phone.py``, controls included; only its ways to the
phone are shorter: root's shell for adb's, ``screencap`` for a filmed screen, the app's own text
recognition for RapidOCR's.
"""

from __future__ import annotations

import logging
import os
import re
import socket
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np

from farmbot import panel, phone, redact
from farmbot.accounts import load_active
from farmbot.cli import LOG_FILE, log_to_file
from farmbot.config import Config, load_config, new_settings, save_config
from farmbot.device import AdbDevice, DeviceError
from farmbot.geometry import Rect

log = logging.getLogger(__name__)

ROOT = ("su", "-c")  # and a script: runs it as root
SETTINGS = "farmbot.toml"
SHIPPED = "shipped.toml"  # an updated app's own settings, unpacked beside the player's (LocalBot.java)
TIMEOUT = 30.0  # seconds for a command

# ML Kit misreads a short count ("0/9" as "6/0", "0/10000" as "o/100o0") at the size that suits the other
# readers: a picture less than SMALL px high is given BIGGER times larger (22 of 22 read, against 12).
SMALL = 250
BIGGER = 1.5
COUNT = re.compile(r"\W*(?=.*\d)[\doOQDlI|][\doOQDlI|., ]*/[\doOQDlI|., ]+")  # a whole line
DIGITS = str.maketrans("oOQDlI|", "0000111")

_one = threading.Lock()  # a run that's ending has the phone until it has ended


class Reader(Protocol):
    """The app's text recognition (LocalBot.java): a line "x\\ty\\tw\\th\\ttext" for each piece of text."""

    def read(self, rgba: bytes, width: int, height: int) -> str: ...


def root(script: str, data: bytes = b"") -> bytes:
    """Runs ``script`` as root, ``data`` its input."""
    try:
        done = subprocess.run([*ROOT, script], input=data, capture_output=True, timeout=TIMEOUT, check=False)
    except OSError as exc:
        raise DeviceError(f"no root on this phone: {exc}") from exc
    except subprocess.TimeoutExpired as exc:
        raise DeviceError(f"root's shell timed out: {script[-200:]}") from exc
    if done.returncode:
        raise DeviceError(f"root's shell failed ({done.returncode}): {done.stderr.decode(errors='replace').strip()}")
    return done.stdout


class ThisPhone(phone.PhoneDevice):
    """The phone the bot runs on."""

    def __init__(self, package: str):
        super().__init__("", package)

    def _find(self) -> str:
        if root("id -u").strip() != b"0":
            raise DeviceError("TwinHalls isn't given root: allow it in KernelSU")
        return "this phone"

    def _shell_command(self, script: str) -> list[str]:
        return [*ROOT, script]

    def _send(self, command: list[str], args: tuple[str, ...]) -> bytes:
        return root(" ".join(args[1:]))  # (adb joins the words of "shell" and "exec-out" the same way)

    def push_bytes(self, data: bytes, remote: str) -> None:
        root(f"cat > {remote}", data)

    def _picture(self) -> np.ndarray:
        time.sleep(max(0.0, self._touched + phone.FRAME_LAG - time.monotonic()))
        self.watch()
        return AdbDevice._screencap(self)


class PanelHere(panel.Panel):
    """The controls, in the same app."""

    SILENT = "The app's controls don't answer (%s): trying again"

    def __init__(self, on_set: Callable[[str, str], None]):
        super().__init__(lambda: "", on_set)

    def _talk(self) -> None:
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(panel.ANSWER)
            sock.connect("\0" + panel.SOCKET)
            self._listen(sock)


def text_reader(app: Reader) -> Callable[[np.ndarray], list[tuple[Rect, str]]]:
    """``farmbot.redact``'s reader, from the app's."""

    def lines(image: np.ndarray) -> list[tuple[Rect, str]]:
        scale = BIGGER if image.shape[0] < SMALL else 1.0
        if scale != 1.0:
            image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        height, width = image.shape[:2]
        turned = cv2.COLOR_GRAY2RGBA if image.ndim == 2 else cv2.COLOR_BGR2RGBA
        pieces = []
        for line in app.read(cv2.cvtColor(image, turned).tobytes(), width, height).splitlines():
            *box, text = line.split("\t", 4)
            if COUNT.fullmatch(text):
                text = text.translate(DIGITS)
            pieces.append((Rect(*(round(int(v) / scale) for v in box)), text.strip()))
        return phone._lines(pieces)

    return lines


def _settings(path: Path) -> Config:
    """The player's settings. After an update of the app, those its own have and the player's don't
    are added to them, once."""
    cfg, shipped = load_config(path), path.with_name(SHIPPED)
    if shipped.is_file():
        added = new_settings(cfg, path, shipped)
        if added:
            save_config(cfg, path)
            log.info("New in this version's settings: %s", ", ".join(added))
        shipped.unlink()
    return load_active(path)


class Run:
    """The bot, as long as the app shows its controls."""

    def __init__(self) -> None:
        self._stop, self._leave = threading.Event(), threading.Event()

    def leave(self) -> None:
        """End it, wherever it is."""
        self._leave.set()
        self._stop.set()

    def play(self, home: str, reader: Reader) -> None:
        """Play whenever the controls say Start, until :meth:`leave`. ``home``: COCFARM's folder
        (settings, pictures, logs). Raises when it can't play here."""
        with _one:
            os.chdir(home)
            if not any(isinstance(handler, logging.FileHandler) for handler in logging.getLogger().handlers):
                logging.getLogger().setLevel(logging.INFO)
                log_to_file(LOG_FILE)
            try:
                path = Path(home) / SETTINGS
                cfg = _settings(path)
                cfg.home = Path(home)
                redact.reader = text_reader(reader)
                device = ThisPhone(cfg.device.package)
                try:
                    phone.serve(cfg, path, device, PanelHere, self._stop, self._leave, start=False)
                finally:
                    device.close()
            except Exception:
                log.exception("The bot ended with an error")
                raise
