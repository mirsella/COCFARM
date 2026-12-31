"""Pictures, touches and questions to the phone's services through one process kept running as root.

``RootTool.java`` of the app does what ``screencap``, ``input``, ``wm`` and ``dumpsys`` do. Starting ``su`` and
one of those each time took about 0.2 s; asking the process that already runs takes a hundredth, and 0.07 s for
a picture of the whole screen.
"""

from __future__ import annotations

import contextlib
import logging
import re
import select
import struct
import subprocess
import threading
import time

from farmbot import panel
from farmbot.device import DeviceError

log = logging.getLogger(__name__)

SCRIPT = f"CLASSPATH=$(pm path {panel.APP} | head -n 1 | cut -d: -f2) exec app_process / {panel.APP}.RootTool"
TIMEOUT = 30.0  # seconds for an answer
PIPE = 1 << 20  # bytes: a picture is 10 MB
LOSSES = 3  # lost this often, it isn't started again
# The commands it carries out itself: a single one, its words without anything a shell would read.
PLAIN = re.compile(r"(input|wm|dumpsys)((?: [\w.,:/=-]+)+)")
SERVICES = {"input": "cmd input", "wm": "cmd window", "dumpsys": "dump"}


class NoTool(DeviceError):
    """It doesn't run: what was asked wasn't done, and can be asked another way."""


def request(line: str) -> str | None:
    """What to ask for the shell command ``line``; None for one that needs a shell."""
    plain = PLAIN.fullmatch(line)
    return SERVICES[plain[1]] + plain[2] if plain else None


class RootTool:
    def __init__(self, root: tuple[str, ...]):
        self._root = root
        self._lock = threading.Lock()  # (one answer at a time, whichever thread asks)
        self._losses = 0
        self._process: subprocess.Popen | None = None
        self._start()

    def _start(self) -> None:
        try:
            self._process = subprocess.Popen([*self._root, SCRIPT], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                             stderr=subprocess.DEVNULL, bufsize=0, pipesize=PIPE)
        except OSError as exc:
            self._lost(exc)

    def _lost(self, why: object) -> None:
        self._losses += 1
        log.warning("The phone's quick pictures and touches stopped (%s): %s", why,
                    "the slower commands are used from now on" if self._losses >= LOSSES else "starting them again")
        self._end()

    def _end(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        for pipe in (process.stdin, process.stdout):
            with contextlib.suppress(OSError):
                pipe.close()
        try:
            process.wait(timeout=1)
            return
        except subprocess.TimeoutExpired:
            log.debug("The root tool didn't end with its input")
        try:  # root's: this app may not end it, root may
            subprocess.run([*self._root, f"kill -9 {process.pid}"], capture_output=True, timeout=5, check=False)
            process.wait(timeout=1)
        except (OSError, subprocess.TimeoutExpired) as exc:
            log.warning("The root tool still runs (process %d): %s", process.pid, exc)

    def _exactly(self, size: int, until: float) -> bytearray:
        data, got = bytearray(size), 0
        view, pipe = memoryview(data), self._process.stdout
        while got < size:
            if not select.select([pipe], [], [], max(0.0, until - time.monotonic()))[0]:
                raise OSError("no answer")
            read = pipe.readinto(view[got:])
            if not read:
                raise OSError("it ended")
            got += read
        return data

    def ask(self, what: str) -> bytearray:
        """Its answer to ``what`` (see RootTool.java). ``NoTool`` when it wasn't asked at all; any other
        ``DeviceError`` may come after it was done."""
        with self._lock:
            if self._process is None and self._losses < LOSSES:
                self._start()
            if self._process is None:
                raise NoTool("the root tool doesn't run")
            until = time.monotonic() + TIMEOUT
            try:
                self._process.stdin.write(what.encode() + b"\n")
            except OSError as exc:
                self._lost(exc)
                raise NoTool(f"the root tool ended: {exc}") from exc
            try:
                size, = struct.unpack(">i", self._exactly(4, until))
                answer = self._exactly(abs(size), until)
            except OSError as exc:
                self._lost(exc)
                raise DeviceError(f"the root tool didn't answer: {exc}") from exc
        if size < 0:
            raise DeviceError(f"{what}: {answer.decode(errors='replace')}")
        return answer

    def close(self) -> None:
        with self._lock:
            self._losses = LOSSES
            self._end()
