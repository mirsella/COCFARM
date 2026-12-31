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
from farmbot.roottool import NoTool, RootTool, request
from farmbot.touch import decode_raw

log = logging.getLogger(__name__)

ROOT = ("su", "-c")  # and a script: runs it as root
SETTINGS = "farmbot.toml"
SHIPPED = "shipped.toml"  # an updated app's own settings, unpacked beside the player's (LocalBot.java)
TIMEOUT = 30.0  # seconds for a command
GUARD_LOOKS = 8  # looks 0.1 s apart, before a touch, at a popup that's going away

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
        self._tool = RootTool(ROOT)
        self._shoots = True  # until its pictures fail: Android may have changed how they're taken
        super().__init__("", package)

    def close(self) -> None:
        super().close()
        self._tool.close()

    def _find(self) -> str:
        if root("id -u").strip() != b"0":
            raise DeviceError("TwinHalls isn't given root: allow it in KernelSU")
        return "this phone"

    def _shell_command(self, script: str) -> list[str]:
        return [*ROOT, script]

    def _adb(self, *args: str) -> bytes:
        return self._call([], args)  # (no connection to lose: asked again, a touch could be made twice)

    def _send(self, command: list[str], args: tuple[str, ...]) -> bytes:
        line = " ".join(args[1:])  # (adb joins the words of "shell" and "exec-out" the same way)
        asked = request(line)
        if asked is not None:
            try:
                return self._tool.ask(asked)
            except DeviceError as exc:
                if asked.startswith("cmd input") and not isinstance(exc, NoTool):
                    raise  # (it may have been made)
        return root(line)

    def _looked(self, ours: str) -> str:
        try:
            windows = self._tool.ask("dump input")
        except DeviceError as exc:  # (nothing touched yet: the shell may still do it)
            raise NoTool(str(exc)) from exc
        return phone.in_front(windows.decode(errors="replace"), self.package, ours)

    def _windows(self) -> str:
        try:
            return self._looked(panel.WINDOW)
        except NoTool:
            return super()._windows()

    def _touch_game(self, command: list[str], line: str, under: bool) -> bytes:
        asked, finger = request(line), self._finger
        if asked is None:
            return super()._touch_game(command, line, under)
        ours = "no window" if under else panel.WINDOW
        try:
            front = self._looked(ours)
            if front.startswith("over ") and phone.COPIED in front:
                root(phone.CLOSE_COPIED)
            for _ in range(GUARD_LOOKS):
                if not (front.startswith("over ") and (phone.COPIED in front or panel.WINDOW in front)):
                    break
                time.sleep(0.1)
                front = self._looked(ours)
            if front != "game" or self._finger != finger:
                raise DeviceError(f"{phone.REFUSED}: {front if front != 'game' else 'somebody touched the screen'}")
            return self._tool.ask(asked)
        except NoTool as exc:
            if self._finger != finger:  # (a look that hangs takes a while to give up)
                raise DeviceError(f"{phone.REFUSED}: somebody touched the screen") from exc
            return super()._touch_game(command, line, under)

    def push_bytes(self, data: bytes, remote: str) -> None:
        root(f"cat > {remote}", data)

    def _picture(self) -> np.ndarray:
        time.sleep(max(0.0, self._touched + phone.FRAME_LAG - time.monotonic()))
        self.watch()
        if self._shoots:
            try:
                image = decode_raw(self._tool.ask("shot"))
                if image is not None:
                    return image
                raise DeviceError("a picture of another kind")
            except NoTool:
                pass
            except DeviceError as exc:
                log.warning("Pictures are taken the slower way from now on: %s", exc)
                self._shoots = False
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
                    phone.serve(cfg, path, device, PanelHere, self._stop, self._leave, start=False,
                                ends=True)
                finally:
                    device.close()
            except Exception:
                log.exception("The bot ended with an error")
                raise
