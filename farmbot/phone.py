"""A real Android phone, played from this PC over adb (USB or Wi-Fi).

``device.mode = "phone"``, with the phone's hardware serial number as
``device.serial``. All the looking and thinking happens here: the phone only
runs the game, films its screen (scrcpy's server, whose H.264 stream is
decoded on the PC: a screenshot over Wi-Fi takes seconds) and takes the
touches. The phone must be rooted, or allow adb to write to its touchscreen.

Somebody owns this phone and may pick it up: every touch is sent with a check,
in the same shell call, that Clash of Clans is the focused window. While
something else is in front, or the controls on the phone say Pause
(farmbot/panel.py), the bot stands still wherever it is, its clock stopped, and
carries on from there afterwards.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import math
import os
import random
import re
import signal
import socket
import struct
import subprocess
import threading
import time
import urllib.request
from collections import defaultdict
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import IO, Any

import cv2
import numpy as np

from farmbot import accounts, history, panel, redact
from farmbot import game as game_module
from farmbot.bot import Bot
from farmbot.config import BatteryConfig, Config, DeviceConfig
from farmbot.device import AdbDevice, DeviceError, _run
from farmbot.game import REFERENCE_HEIGHT, Game, GameLeft, GameNotInFront, Stopped
from farmbot.geometry import Rect
from farmbot.history import AttackRecord
from farmbot.tasks.search import Loot
from farmbot.touch import EV_SYN, WRITTEN, TouchScreen, parse_touchscreen
from farmbot.vision import TemplateLibrary, Vision

log = logging.getLogger(__name__)

SCRCPY_VERSION = "5.2"
SCRCPY_URL = f"https://github.com/Genymobile/scrcpy/releases/download/v{SCRCPY_VERSION}/scrcpy-server-v{SCRCPY_VERSION}"
SCRCPY_SHA256 = "24c077cb675b72adfa759e9d46a561585201a999fba172e196de85c71aae7e56"
SCRCPY_JAR = "/data/local/tmp/cocfarm-scrcpy.jar"
CACHE = Path.home() / ".cache" / "cocfarm"

MAX_FPS = 10
BIT_RATE = 8_000_000
STREAM_START = 15.0  # seconds for the phone to start filming
FRAME_LAG = 0.25  # seconds from a touch to the first frame that can show what it did
QUIET = 2.0  # seconds without a new frame (a still screen, or a dead connection) before the phone is asked
QUIET_RESTART = 20.0  # ...before the filming is started afresh, in case it hangs

FIND_TIMEOUT = 300.0  # seconds to wait for the phone to come back (Wi-Fi adb drops now and then)
FIND_EVERY = 3.0
AWAY_LOOK = 2.0  # seconds between looks at a phone somebody is using
AWAY_BRIEF = 5.0  # a wait shorter than this (a popup) changed nothing in the game: the touch is still right
AWAY_DARK = 20.0  # ...and in one longer than this the screen isn't filmed
PLAYER_QUIET = 10.0  # seconds without a finger on the screen before the bot goes on
PLAYER_SAID = f"You're touching the screen: the bot goes on {PLAYER_QUIET:.0f} s after your last touch"
CONTROLS_LATE = 0.5  # seconds from a finger's tap on the controls until they've said so
WRITTEN_LATE = 1.0  # seconds a touch the bot wrote to the touchscreen may take to be heard back
BACK_WAIT = 1.0  # seconds given to the way back to the game (the notifications sliding off)
# Whether the game shows what it did before: the share of a small grey picture that changed. The same
# battle two minutes on gave up to 0.16, another screen 0.33 and more.
LOOK_SIZE = (80, 36)
LOOK_CHANGED = 25
LOOK_SAME = 0.25
BATTLE_BACK = 10.0  # seconds given to a battle to show again (the clouds before it, its second base)

# Says "game" when a touch would reach the game: its own window has the focus, and no other
# window that takes touches lies over it (the clipboard's and notifications' popups do without
# taking the focus, and a tap on Battle would press their Share). Else what's in the way: "app"
# or "over" and the window's name, or "none" between two apps. Overlays as small as
# a game bar's edge handle are let through, being always there; a window's touchable part comes
# in pieces, all counted (the clipboard's popup starts with a sliver).
IN_FRONT = r"""in_front() {
  dumpsys input | sed '1,/^ *FocusedWindows:/d' |
    grep -E "^ *(displayId=0, name=|[0-9]+: name=.*, displayId=0,)" | {
    read -r top
    case $top in
      *result=*|"") echo none; return;;
      *[\ :]%(package)s/*) ;;
      *) echo "app ${top#*name=}"; return;;
    esac
    while read -r window; do
      case $window in
        *"%(ours)s"*|displayId=*|*NOT_VISIBLE*|*NOT_TOUCHABLE*|*SPY*|*"touchableRegion=<empty>"*) continue;;
        *[\ :]%(package)s/*) echo game; return;;
      esac
      region=${window#*touchableRegion=}
      set -- $(echo "${region%%%%, ownerPid*}" | tr -cs '0-9-' ' ')
      area=0
      while [ $# -ge 4 ]; do
        area=$((area + ($3 - $1) * ($4 - $2)))
        shift 4
      done
      [ $area -lt %(small)d ] && continue
      window=${window#*name=}
      echo "over ${window%%%%, id=*}"
      return
    done
    echo none
  }
}
"""
SMALL_OVERLAY = 20_000  # px²
WINDOW_LINE = re.compile(r"^ *(displayId=0, name=|[0-9]+: name=.*, displayId=0,)")
# Android's popup for a text just copied (on a computer too, with KDE Connect) lies over the
# bottom left corner, where Battle and the first cards are. This closes it without a touch.
COPIED = "ClipboardOverlay"
CLOSE_COPIED = "am broadcast -a android.intent.action.CLOSE_SYSTEM_DIALOGS >/dev/null"
# Before a touch: the game must be in front, that popup closed first (it takes 0.3 s to go) and
# the controls out of the touch's way, if they were asked aside.
GUARD = f"""front=$(in_front)
case $front in "over "*{COPIED}*) {CLOSE_COPIED};; esac
for _ in 1 2 3 4 5 6 7 8; do
  case $front in "over "*{COPIED}*|"over "*{panel.WINDOW}*) sleep 0.1; front=$(in_front);; *) break;; esac
done
[ "$front" = game ] || {{ echo "$front" >&2; exit 42; }}
"""
# All along: closes it as soon as it shows, so it hides nothing either, and says when the game
# is left for another window ("left") and when it's back. It ends with its input: when the bot
# closes it, stops or loses the phone.
WATCH = f"""case $(in_front) in game|"over "*) echo back;; *) echo left;; esac
logcat -b events -v brief -T 1 -e "{COPIED}.*reportDrawFinished|Focus (leaving|entering) .*%(package)s/" |
while read -r line; do
  case $line in
    *{COPIED}*) {CLOSE_COPIED}; echo closed;;
    *"Focus leaving"*) echo left;;
    *) echo back;;
  esac
done &
cat >/dev/null
pkill -P $$
"""
CLIPBOARD_FILE = "/data/local/tmp/cocfarm-clipboard"
CLIPBOARD_TOOL = f"CLASSPATH=$(pm path {panel.APP} | head -n 1 | cut -d: -f2) app_process / {panel.APP}.ClipboardTool "
REFUSED = "failed (42)"
# The shell commands that touch the phone: injected input, and events written to the touchscreen.
TOUCHES = re.compile(r"\binput (tap|swipe|text|keyevent|motionevent)\b|(>|of=) ?/dev/input/")

# Screen pixels per sp the system dialogs' pictures were taken at, and the player name's
# cutting scale (both COCFARM-Android's, measured there).
DIALOG_PICTURE_SP = 2.06
NAME_UI_SCALE = 1.18

SIZES_FILE = "phone_sizes.json"  # what was measured on this screen: the UI scale and the pictures' sizes
BATTERY_EVERY = 60.0
RESUME_MARGIN = 5  # % battery, or °C: how far back it must come before farming carries on


def _adb(*args: str, timeout: float = 30) -> str:
    return _run(["adb", *args], timeout).decode(errors="replace")


def find_phone(hardware_serial: str) -> str | None:
    """adb's name for the phone, which over Wi-Fi changes with each
    connection (an address and port, or an mDNS name)."""
    for line in _adb("devices").splitlines()[1:]:
        name, _, state = line.partition("\t")
        if state.strip() != "device":
            continue
        try:
            if _adb("-s", name, "shell", "getprop", "ro.serialno", timeout=10).strip() == hardware_serial:
                return name
        except DeviceError as exc:
            log.debug("%s didn't answer: %s", name, exc)
    return None


def _package(window: str) -> str:
    """The app a window belongs to, from its name ("" for the system's own)."""
    app = re.search(r"([\w.]+)/", window)
    return app[1] if app else ""


def _write(path: Path, data: bytes) -> None:
    """The whole file or none of it: one cut short would be there for every later run."""
    temp = path.with_name(f".{path.name}.tmp{os.getpid()}")
    temp.write_bytes(data)
    os.replace(temp, path)


def scrcpy_server() -> Path:
    """scrcpy's server, downloaded once and checked."""
    path = CACHE / f"scrcpy-server-v{SCRCPY_VERSION}"
    if not path.is_file():
        log.info("Downloading %s", SCRCPY_URL)
        with urllib.request.urlopen(SCRCPY_URL, timeout=60) as answer:
            data = answer.read()
        if hashlib.sha256(data).hexdigest() != SCRCPY_SHA256:
            raise DeviceError(f"{SCRCPY_URL} isn't the file expected (SHA-256 differs)")
        CACHE.mkdir(parents=True, exist_ok=True)
        _write(path, data)
    return path


class ScreenStream:
    """The phone's screen as scrcpy's server films it, decoded on a thread.
    A frame only comes when the screen changes, so the newest one is what
    it shows now (:meth:`latest`)."""

    def __init__(self, serial: str, screen_off: bool = False):
        import av

        self._decoder = av.CodecContext.create("h264", "r")
        self._decoder.thread_count = 1  # (more threads hold frames back)
        self._changed = threading.Condition()
        self._frame = None
        self._image: np.ndarray | None = None
        self.seen = 0.0  # when the newest frame came (monotonic)
        self.error = ""
        self._serial = serial
        self._video: socket.socket | None = None
        self._control: socket.socket | None = None
        self._port = ""
        self._server: subprocess.Popen | None = None
        try:
            self._open(screen_off)
        except BaseException:
            self.close()
            raise
        threading.Thread(target=self._read, name="screen", daemon=True).start()

    def _open(self, screen_off: bool) -> None:
        name = f"{random.getrandbits(31):08x}"
        _adb("-s", self._serial, "push", str(scrcpy_server()), SCRCPY_JAR)
        self._port = _adb("-s", self._serial, "forward", "tcp:0", f"localabstract:scrcpy_{name}").strip()
        self._server = subprocess.Popen(
            [
                "adb",
                "-s",
                self._serial,
                "shell",
                f"CLASSPATH={SCRCPY_JAR} app_process / com.genymobile.scrcpy.Server {SCRCPY_VERSION} scid={name} "
                f"log_level=warn tunnel_forward=true audio=false clipboard_autosync=false send_device_meta=false "
                f"control={str(screen_off).lower()} max_fps={MAX_FPS} video_bit_rate={BIT_RATE}",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        deadline = time.monotonic() + STREAM_START
        while True:
            # adb takes the connection before the server listens, then drops it: the
            # server's first byte is what says it's really there.
            sock = socket.create_connection(("127.0.0.1", int(self._port)), timeout=STREAM_START)
            try:
                if sock.recv(1):
                    self._video = sock
                    break
            except OSError as exc:
                log.debug("The phone's screen stream isn't up yet: %s", exc)
            sock.close()
            if self._server.poll() is not None:
                raise DeviceError(f"the phone couldn't film its screen: {self._said()}")
            if time.monotonic() > deadline:
                raise DeviceError("the phone didn't start filming its screen")
            time.sleep(0.1)
        if screen_off:
            self._control = socket.create_connection(("127.0.0.1", int(self._port)), timeout=STREAM_START)
            self._control.sendall(bytes([10, 0]))  # SET_DISPLAY_POWER: the panel off, the phone still awake
        self._video.settimeout(None)

    def _said(self) -> str:
        assert self._server is not None and self._server.stdout is not None
        return self._server.stdout.read().decode(errors="replace").strip()[-500:] or "no reason given"

    def _exactly(self, size: int) -> bytes:
        assert self._video is not None
        data = bytearray()
        while len(data) < size:
            chunk = self._video.recv(size - len(data))
            if not chunk:
                raise DeviceError("the phone stopped filming its screen")
            data += chunk
        return bytes(data)

    def _read(self) -> None:
        import av

        config = b""
        try:
            self._exactly(4)  # the codec
            while True:
                head = self._exactly(12)
                if head[0] & 0x80:  # the screen turned: its new size, which the frames carry too
                    continue
                flags, size = struct.unpack(">QI", head)
                data = self._exactly(size)
                if flags & (1 << 62):  # the decoder's settings: they go with the next frame
                    config = data
                    continue
                packet, config = av.Packet(config + data), b""
                for frame in self._decoder.decode(packet):
                    with self._changed:
                        self._frame, self._image, self.seen = (frame, None, time.monotonic())
                        self._changed.notify_all()
        except (DeviceError, OSError, av.FFmpegError) as exc:
            with self._changed:
                self.error = str(exc) or type(exc).__name__
                self._changed.notify_all()

    def latest(self) -> np.ndarray:
        """The newest frame, as BGR. The caller may draw on it."""
        with self._changed:
            if not self._changed.wait_for(lambda: self._frame is not None or self.error, STREAM_START):
                raise DeviceError("the phone's screen stream shows nothing")
            if self.error:
                raise DeviceError(f"the phone's screen stream ended: {self.error}")
            if self._image is None:
                self._image = self._frame.to_ndarray(format="bgr24")
            return self._image.copy()

    def close(self) -> None:
        """Stop filming (the screen comes back on)."""
        for sock in (self._control, self._video):
            if sock is not None:
                try:
                    if sock is self._control:
                        sock.sendall(bytes([10, 1]))
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError as exc:
                    log.debug("Closing the screen stream: %s", exc)
                sock.close()
        if self._server is not None:
            try:
                self._server.wait(3)
            except subprocess.TimeoutExpired:
                self._server.terminate()
        if self._port:
            try:
                _adb("-s", self._serial, "forward", "--remove", f"tcp:{self._port}", timeout=5)
            except DeviceError as exc:
                log.debug("Removing the screen stream's port: %s", exc)


def in_front(windows: str, package: str, ours: str) -> str:
    """What the shell's ``in_front`` says (:data:`IN_FRONT`), from what ``dumpsys input`` printed."""
    focused = re.search(r"^ *FocusedWindows:.*$", windows, re.MULTILINE)
    lines = [] if focused is None else [
        line.strip() for line in windows[focused.end():].splitlines() if WINDOW_LINE.match(line)]
    if not lines or "result=" in lines[0]:
        return "none"
    game = re.compile(rf"[ :]{re.escape(package)}/")
    if not game.search(lines[0]):
        return "app " + lines[0].split("name=", 1)[-1]
    for window in lines[1:]:
        if (ours in window or window.startswith("displayId=")
                or any(word in window for word in ("NOT_VISIBLE", "NOT_TOUCHABLE", "SPY", "touchableRegion=<empty>"))):
            continue
        if game.search(window):
            return "game"
        edges = [int(n) for n in re.findall(r"-?\d+", window.split("touchableRegion=", 1)[-1].split(", ownerPid")[0])]
        if sum((right - left) * (bottom - top) for left, top, right, bottom
               in zip(*(edges[n::4] for n in range(4)), strict=False)) >= SMALL_OVERLAY:
            return "over " + window.split("name=", 1)[-1].split(", id=")[0]
    return "none"


class _Watch:
    """A script kept running on the phone; ``_hear`` is given all it says. It must end with its input."""

    def __init__(self, shell: Callable[[str], list[str]], script: str):
        self._shell, self._script = shell, script
        self._closed = threading.Event()
        self._process: subprocess.Popen | None = None
        self._thread = threading.Thread(target=self._keep, name=type(self).__name__, daemon=True)
        self._thread.start()

    def _hear(self, said: IO[bytes]) -> None:
        raise NotImplementedError

    def _keep(self) -> None:
        while not self._closed.is_set():
            self._process = subprocess.Popen(
                self._shell(self._script), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
            )
            assert self._process.stdout is not None
            self._hear(self._process.stdout)
            self._process.wait()
            self._closed.wait(FIND_EVERY)  # (the phone was lost: it's looked for again)

    def close(self) -> None:
        self._closed.set()
        process = self._process
        if process is not None and process.stdin is not None:
            with contextlib.suppress(OSError):
                process.stdin.close()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
        self._thread.join(FIND_EVERY)


class WindowWatch(_Watch):
    """Closes the phone's clipboard popup whenever it shows, and tells ``on_front`` whether the
    game is the window in front, each time that changes (:data:`WATCH`)."""

    def __init__(self, shell: Callable[[str], list[str]], script: str, on_front: Callable[[bool], None]):
        self._on_front = on_front
        super().__init__(shell, script)

    def _hear(self, said: IO[bytes]) -> None:
        for line in said:
            if line.strip() == b"closed":
                log.info("Closed the phone's clipboard popup")
            else:
                self._on_front(line.strip() == b"back")


class FingerWatch(_Watch):
    """Calls ``on_finger`` for each move of a finger on the touchscreen ``touch``. What the bot writes
    there comes back too: ``writing`` tells when that may be."""

    def __init__(self, shell: Callable[[str], list[str]], touch: TouchScreen, writing: Callable[[], bool],
                 on_finger: Callable[[], None]):
        self._event = struct.Struct("<qqHHi" if touch.event_size == 24 else "<iiHHi")
        self._writing, self._on_finger = writing, on_finger
        super().__init__(shell, f"cat {touch.path} &\ncat >/dev/null\npkill -P $$")

    def _hear(self, said: IO[bytes]) -> None:
        while len(event := said.read(self._event.size)) == self._event.size:
            *_, kind, code, _ = self._event.unpack(event)
            if kind != EV_SYN and ((kind, code) not in WRITTEN or not self._writing()):
                self._on_finger()


class PhoneClipboard:
    """The phone's clipboard, where the game copies its village export: read and set by the COCFARM app's
    ``ClipboardTool.java``, run as the shell."""

    def __init__(self, device: AdbDevice):
        self._device = device

    def _run(self, what: str) -> str:
        return self._device.shell(CLIPBOARD_TOOL + what)

    def available(self) -> bool:
        return bool(self._device.shell(f"pm path {panel.APP} || true").strip())

    def text(self) -> str | None:
        try:
            return self._run("get") or None
        except DeviceError as exc:
            log.info("The phone's clipboard couldn't be read: %s", exc)
            return None

    def set_text(self, text: str) -> bool:
        try:
            self._device.push_bytes(text.encode(), CLIPBOARD_FILE)
            self._run(f"set < {CLIPBOARD_FILE}; said=$?; rm -f {CLIPBOARD_FILE}; exit $said")
        except DeviceError as exc:
            log.info("The phone's clipboard couldn't be put back: %s", exc)
            return False
        return True


class PhoneDevice(AdbDevice):
    """farmbot's Device on a real phone."""

    def __init__(
        self, hardware_serial: str, package: str, screen_off: bool = False, stop: threading.Event | None = None
    ):
        self.hardware_serial = hardware_serial
        self.package = package
        # What's in front, the controls not counted; and with them, for a touch where they are.
        self._in_front, self._in_front_all = (
            IN_FRONT % {"package": package, "small": SMALL_OVERLAY, "ours": ours}
            for ours in (panel.WINDOW, "no window")
        )
        self.screen_off = screen_off
        self.panel: panel.Panel | None = None
        self.clipboard = PhoneClipboard(self)
        self.stop = stop or threading.Event()  # (the game's: a wait here ends with it too)
        self.hold = ""  # why the phone itself mustn't play now, for its battery ("": it may)
        self.played = False  # the game has been in front, and the bot didn't close it: another app is somebody's doing
        self._left = threading.Event()  # another window took the game's place
        self._away = 0.0  # seconds spent waiting for them
        self._look: np.ndarray | None = None  # the last picture given, small
        # In a battle: whether a picture shows one still (see screens.battling).
        self.battle_shows: Callable[[np.ndarray], bool] | None = None
        self._stream: ScreenStream | None = None
        self._watches: list[_Watch] = []
        self._touched = 0.0  # when the last touch was sent (monotonic)
        self._written = 0.0  # until when the touchscreen may say what the bot wrote there
        self._finger = 0.0  # when somebody last touched the screen
        self._frame_input: tuple[float, float] | None = None
        self._asked = 0.0  # when a quiet phone last answered
        self.took: dict[str, list[float]] = defaultdict(lambda: [0, 0.0])  # pictures and touches: how many, seconds
        super().__init__(self._find(), server_port=0)  # the usual adb server: it holds the phone's pairing
        # A string here is how the bot knows it plays on a phone (farmbot.hud.on_phone).
        self.phone_name = self.shell("getprop", "ro.product.marketname").strip() or "phone"
        log.info("Using the phone %s (%s)", self.phone_name, self.serial)

    # The connection.

    def _find(self) -> str:
        deadline = time.monotonic() + FIND_TIMEOUT
        waiting = False
        while (name := find_phone(self.hardware_serial)) is None:
            if time.monotonic() > deadline:
                raise DeviceError(f"the phone {self.hardware_serial} isn't connected to adb")
            if not waiting:
                log.warning("The phone %s isn't connected to adb: waiting for it", self.hardware_serial)
                waiting = True
            if self.stop.wait(FIND_EVERY):
                raise Stopped
        return name

    def connect(self, afresh: bool = False) -> None:
        self.stop_filming()
        self.serial = self._find()

    def stop_filming(self) -> None:
        if self._stream is not None:
            self._stream.close()
            self._stream = None

    def watch(self) -> None:
        """Watch the phone's windows, and for a finger on its screen, until :meth:`close`."""
        if self._watches:
            return
        touch = parse_touchscreen(self.shell("getevent", "-p"), 24)  # (first: it may fail, and is tried again then)
        script = self._in_front + WATCH % {"package": self.package}
        self._watches.append(WindowWatch(self._shell_command, script, self._front_changed))
        if touch is None:
            log.warning("The phone's touchscreen isn't found: the bot won't notice somebody touching the screen")
            return
        self._watches.append(FingerWatch(
            self._shell_command, touch, lambda: time.monotonic() < self._written, self._finger_moved))

    def _front_changed(self, game: bool) -> None:
        if not game:
            self._left.set()
        if self.panel is not None:
            self.panel.tell(show=game)  # (over the game only)

    def _finger_moved(self) -> None:
        self._finger = time.monotonic()

    @property
    def player_touch(self) -> float:
        """Last player input, excluding the bot's own taps."""
        return self._finger

    def close(self) -> None:
        """Stop filming the screen, and watching it."""
        self.stop_filming()
        while self._watches:
            self._watches.pop().close()

    # The screen.

    def _screencap(self) -> np.ndarray:
        self._stand_by()
        observed = self._finger, self._away
        with self._timed("pictures"):
            image = self._picture()
        self._frame_input = observed
        self._look = _small(image)
        return image

    @contextlib.contextmanager
    def _timed(self, what: str) -> Iterator[None]:
        since = time.monotonic()
        yield
        self.took[what][0] += 1
        self.took[what][1] += time.monotonic() - since

    def _picture(self) -> np.ndarray:
        time.sleep(max(0.0, self._touched + FRAME_LAG - time.monotonic()))
        for attempt in (1, 2):
            try:
                self.watch()
                if self._stream is None:
                    self._stream = ScreenStream(self.serial, self.screen_off)
                    self._asked = time.monotonic()
                self._still_there(self._stream)
                return self._stream.latest()
            except (DeviceError, OSError) as exc:
                if attempt == 2:
                    raise DeviceError(f"no picture from the phone: {exc}") from exc
                log.info("Lost the phone's screen (%s): starting it again", exc)
                self.connect()
        raise AssertionError("unreachable")

    def _still_there(self, stream: ScreenStream) -> None:
        """A still screen sends no frames, and neither does a lost phone: ask it."""
        now = time.monotonic()
        quiet = now - max(stream.seen, self._asked)
        if stream.seen and now - stream.seen > QUIET_RESTART:
            raise DeviceError(f"no new frame for {now - stream.seen:.0f} s")
        if stream.seen and quiet > QUIET:
            _adb("-s", self.serial, "shell", "true", timeout=5)
            self._asked = time.monotonic()

    # The phone's shell.

    def _shell_command(self, script: str) -> list[str]:
        """What runs ``script`` on the phone."""
        return ["adb", "-s", self.serial, "shell", script]

    def _send(self, command: list[str], args: tuple[str, ...]) -> bytes:
        return super()._call(command, args)

    # The touches.

    def _call(self, command: list[str], args: tuple[str, ...]) -> bytes:
        line = " ".join(args[1:])
        if args[0] != "shell" or not TOUCHES.search(line):
            return self._send(command, args)
        return self._guarded_touch(command[: -len(args)], line)

    def tap_once(self, x: int, y: int) -> None:
        """A payment cannot wait for the player and then use the old coordinates."""
        self._guarded_touch(
            [self.adb_path, *self._server, "-s", self.serial],
            f"input tap {int(x)} {int(y)}",
            once=True,
        )

    def _guarded_touch(
        self, command: list[str], line: str, *, once: bool = False
    ) -> bytes:
        for attempt in (1,) if once else (1, 2):
            if not once:
                self._stand_by()
            controls = self.panel
            where = panel.points(line)
            under = controls is not None and controls.bounds is not None and (where is None or controls.covers(where))
            if "/dev/input/" in line:
                self._written = math.inf
            try:
                with controls.aside() if controls is not None and under else contextlib.nullcontext():
                    if once:
                        if self.stop.is_set():
                            raise Stopped
                        if self._held() or self._left.is_set() or self._frame_input != (self._finger, self._away):
                            raise GameLeft("Payment cancelled: the phone was used since the last picture")
                        self._frame_input = None
                    with self._timed("touches"):
                        answer = self._touch_game(command, line, under)
                self._touched = time.monotonic()
                return answer
            except DeviceError as exc:
                if REFUSED not in str(exc):
                    raise
                log.debug("Touch %d refused: %s", attempt, exc)
            finally:
                self._written = min(self._written, time.monotonic() + WRITTEN_LATE)
            self._left.set()
        raise GameNotInFront("the game wasn't in front: not touching the screen")

    def _touch_game(self, command: list[str], line: str, under: bool) -> bytes:
        """Carries out ``line`` if it would reach the game (:data:`GUARD`). ``under``: the controls count too."""
        guarded = ("shell", (self._in_front_all if under else self._in_front) + GUARD + line)
        return self._send([*command, *guarded], guarded)

    def _windows(self) -> str:
        return self.shell(self._in_front + "in_front")

    def _front(self) -> tuple[str, str]:
        """What a touch would reach now (:data:`IN_FRONT`), and the name of what's in the way."""
        what, _, name = self._windows().strip().partition(" ")
        return what, name.strip("'")

    def _unguarded(self, line: str) -> None:
        """Keys pressed whatever is in front (:meth:`_call` checks for the game first)."""
        args = ("shell", line)
        self._send([self.adb_path, *self._server, "-s", self.serial, *args], args)

    def _asleep(self) -> bool:
        """The screen is off, or shows a screen saver: nobody's using the phone."""
        # (Some phones also have it as a number, further down.)
        return bool(re.search(r"\bmWakefulness=(?!Awake)[A-Z]", self.shell("dumpsys", "power")))

    def _wake(self) -> bool:
        """Puts the screen on, at the home screen. False behind a lock that wants its code."""
        log.info("The phone's screen is off: waking it")
        self._unguarded("input keyevent KEYCODE_WAKEUP; wm dismiss-keyguard; sleep 1; input keyevent KEYCODE_HOME")
        self.stop.wait(BACK_WAIT)
        if "KeyguardShowing=true" not in self.shell("dumpsys", "activity", "activities"):
            return True
        log.warning("The phone is locked: the game is opened once it's unlocked")
        if self.panel is not None:
            self.panel.alert("Unlock the phone", "It's time to play again: that starts once the phone is unlocked.")
        return False

    def _launcher(self) -> str:
        if not hasattr(self, "_home"):
            out = self.shell(
                "cmd package resolve-activity --brief -c android.intent.category.HOME -a android.intent.action.MAIN"
            ).strip()
            self._home = out.splitlines()[-1].split("/")[0] if "/" in out else ""
        return self._home

    # Standing still while somebody has the phone.

    def clock(self) -> float:
        """The bot's clock: it stands still while the bot does."""
        return time.monotonic() - self._away

    def _touching(self) -> bool:
        """Somebody touched the screen just now. (A tap on the controls isn't one: it says what it wants.)"""
        if self.panel is not None and self._finger < self.panel.used + CONTROLS_LATE:
            return False
        return time.monotonic() < self._finger + PLAYER_QUIET

    def _held(self) -> bool:
        """Whether to wait for somebody: their finger, Pause on the controls, or those unfolded."""
        controls = self.panel
        return self._touching() or (controls is not None and (controls.paused.is_set() or controls.open.is_set()))

    def _alive(self) -> bool:
        return bool(self.shell("pidof", self.package, "||", "true").strip())

    def _stand_by(self) -> None:
        """Wait while the game isn't the bot's to play. It's as if nothing had happened when the
        game still shows what it did, or the battle being fought; ``GameLeft`` when it shows
        something else."""
        if not self._held() and not (self.played and self._left.is_set()):
            return
        since = time.monotonic()
        there = self._wait_for_player()
        waited = time.monotonic() - since
        self._away += waited
        if not there:
            self.played = False
            raise GameNotInFront("the game closed")
        if waited < AWAY_BRIEF or self._look is None or not self.played:
            return
        time.sleep(BACK_WAIT)
        changed = float((cv2.absdiff(_small(self._picture()), self._look) > LOOK_CHANGED).mean())
        log.info("Back after %.0f s (%.0f%% of the screen changed)", waited, changed * 100)
        if changed > LOOK_SAME:
            if not self._battle_goes_on():
                raise GameLeft(f"The game was left for {waited:.0f} s and shows something else now")
            self._stand_by()  # (touched again while that was looked at)

    def _battle_goes_on(self) -> bool:
        """A battle never waits: it shows again after a while, however much it has changed."""
        if self.battle_shows is None:
            return False
        until = time.monotonic() + BATTLE_BACK
        while not self.battle_shows(self._picture()):
            if time.monotonic() > until:
                return False
            if self.stop.wait(1.0):
                raise Stopped
        log.info("The battle is still on: going on with it")
        return True

    def _wait_for_player(self) -> bool:
        """Wait until the game is in front, and the controls on the phone don't hold it. False
        if it closed by itself (its process gone, the home screen left)."""
        since = time.monotonic()
        told = ""
        text = self.panel.text() if self.panel is not None else ""
        try:
            while True:
                if self.stop.is_set():
                    raise Stopped
                self._left.clear()  # (before the look: what leaves after it sets it again)
                what, name = self._front() if self.played else ("game", "")
                if what == "app" and not told and _package(name) == self._launcher() and not self._alive():
                    return False
                if what == "game" and not self._held():
                    return True
                why = "" if what in ("game", "none") else name
                if why and why != told:
                    log.info("%s is in front of the game: waiting", why)
                    told = why
                    if self.panel is not None:
                        self.panel.tell(phase="away")
                if not why and not told and self._touching():
                    told = "a finger"
                    log.info("Somebody's touching the screen: waiting until %.0f s after the last touch", PLAYER_QUIET)
                    if self.panel is not None:
                        self.panel.tell(phase="away", text=PLAYER_SAID)
                if not why and not told and self.panel is not None and self.panel.open.is_set():
                    told = "the controls"
                    log.info("The controls are open on the phone: waiting")
                if time.monotonic() - since > AWAY_DARK:
                    self.stop_filming()
                self.stop.wait(0.3 if time.monotonic() - since < AWAY_LOOK else AWAY_LOOK)
        finally:
            if self.panel is not None:
                self.panel.tell(phase="playing", text=text)

    def _touchscreen(self) -> TouchScreen | None:
        found = super()._touchscreen()
        if not found:
            return found
        # The phone can be turned round between two touches; both ways are the same size.
        # (Streaming the screen adds a display of its own, never turned and listed first.)
        turned = re.search(
            r"^ *Display: mDisplayId=0\b(?:(?!^ *Display: mDisplayId=).)*?^ +mRotation=(\d)\b",
            self.shell("dumpsys window displays"),
            re.MULTILINE | re.DOTALL,
        )
        if turned is None:
            raise DeviceError("the phone didn't say which way its screen is turned")
        self._touch = replace(found, rotation=int(turned[1]))
        return self._touch

    # The game.

    def foreground_package(self) -> str:
        self._stand_by()
        what, name = self._front()
        if what in ("game", "over"):  # (a popup over the game: it still runs in front)
            self.played = True
            return self.package
        if what == "app" and self.played:
            self._left.set()
            self._stand_by()
            return self.package
        return _package(name)

    def start_app(self, package: str) -> None:
        """Opens the game, from the home screen only: another app in front is somebody's. A phone
        that went to sleep meanwhile (a break) is woken."""
        told = locked = False
        while True:
            self._stand_by()
            if not locked and self._asleep():
                locked = not self._wake()
            what, name = self._front()
            if what in ("game", "over"):
                self.played = True
                return
            if (what == "none" and not locked) or _package(name) == self._launcher():
                break
            if not told:
                log.info("%s is in front: opening the game once it's left", name)
                told = True
            if self.stop.wait(AWAY_LOOK):
                raise Stopped
        super().start_app(package)

    def stop_app(self, package: str) -> None:
        for step in (self._stand_by, self._go_home):
            try:
                step()
            except GameNotInFront as exc:  # (somebody closed it, or left it on another screen)
                log.info("Closing the game all the same: %s", exc)
        super().stop_app(package)

    def close_game(self) -> bool:
        """The run is done: close the game, unless somebody's using it. Another app in front stays there."""
        if self._held():
            log.info("The game stays open: somebody's using it")
            return False
        try:
            self._go_home()
            super().stop_app(self.package)
        except Stopped:
            log.info("The game stays open: stopped by hand")
            return False
        except (DeviceError, GameNotInFront) as exc:
            log.warning("Couldn't close the game: %s", exc)
            return False
        log.info("Closed the game: the run is done")
        return True

    def _go_home(self) -> None:
        """What the game was opened over would come to the front once it's closed, and look like somebody's app."""
        shown = self._front()[0] in ("game", "over")
        self.played = False
        if shown:
            self.shell("input", "keyevent", "KEYCODE_HOME")

    def refocus_app(self, package: str) -> bool:
        if self._front()[0] != "game":
            return False
        self.played = False  # (it's the bot that leaves it)
        try:
            return super().refocus_app(package)
        finally:
            self._left.clear()

    def dialog_scale(self) -> float:
        """The size of the phone's own dialogs, to their pictures'."""
        density = int(self.shell("wm", "density").strip().rsplit(" ", 1)[-1])
        font = self.shell("settings", "get", "system", "font_scale").strip()
        return round(density / 160 * (float(font) if font not in ("", "null") else 1.0) / DIALOG_PICTURE_SP, 3)

    def battery(self) -> tuple[int, bool, float]:
        """The charge in %, whether it's plugged in, and its temperature in °C. (Asked from a thread of
        its own, so not through :meth:`shell`: finding a lost phone again is the bot's thread's.)"""
        out = _run(self._shell_command("dumpsys battery"), 10).decode(errors="replace")
        level, heat = (re.search(rf"^ *{name}: (\d+)", out, re.MULTILINE) for name in ("level", "temperature"))
        if level is None or heat is None:
            raise DeviceError("the phone didn't say how its battery is")
        return int(level[1]), " powered: true" in out, int(heat[1]) / 10


def _small(image: np.ndarray) -> np.ndarray:
    return cv2.resize(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), LOOK_SIZE, interpolation=cv2.INTER_AREA)


def open_device(cfg: DeviceConfig, stop: threading.Event | None = None) -> PhoneDevice:
    """The phone ``cfg.serial`` names by its hardware serial number (``adb
    shell getprop ro.serialno``), waited for until ``stop``."""
    return PhoneDevice(cfg.serial, cfg.package, cfg.phone_screen_off, stop)


# Reading text.

_reader = None
_reading = threading.Lock()


def read_text(image: np.ndarray) -> list[tuple[Rect, str]]:
    """The lines of text on ``image``, read by RapidOCR: ``farmbot.redact``'s
    reader where there's no Windows to read them."""
    global _reader
    with _reading:
        if _reader is None:
            from rapidocr import RapidOCR

            _reader = RapidOCR(params={"Global.use_cls": False, "Global.log_level": "warning"})
        found = _reader(image)
    if found.boxes is None:
        return []
    pieces = [
        (Rect(*cv2.boundingRect(np.asarray(box, np.float32))), text.strip())
        for box, text in zip(found.boxes, found.txts)
    ]
    return _lines(pieces)


def _lines(pieces: list[tuple[Rect, str]]) -> list[tuple[Rect, str]]:
    """The pieces of text that stand side by side, joined into lines, top
    down (RapidOCR splits a line at its wider gaps)."""
    lines: list[tuple[Rect, str]] = []
    for box, text in sorted(pieces, key=lambda p: p[0].x):
        for n, (line, before) in enumerate(lines):
            high = min(line.h, box.h)
            apart = abs((line.y + line.h / 2) - (box.y + box.h / 2))
            if apart < high / 2 and box.x - (line.x + line.w) < high * 1.2:
                top, bottom = min(line.y, box.y), max(line.y + line.h, box.y + box.h)
                right = max(line.x + line.w, box.x + box.w)
                lines[n] = (Rect(line.x, top, right - line.x, bottom - top), f"{before} {text}")
                break
        else:
            lines.append((box, text))
    return sorted(lines, key=lambda line: line[0].y)


# What was measured on this screen, kept between runs.


class Sizes:
    """The UI scale, and the pictures seen at their own size (each then ruled
    out in a look or two, not a search through a dozen sizes), per screen size."""

    def __init__(self, path: Path, game: Game, screen: tuple[int, int]):
        self.path, self.game = path, game
        self._screen = "%dx%d" % (max(screen), min(screen))  # (the game is always held sideways)
        try:
            self._saved = json.loads(path.read_text("utf-8")) if path.is_file() else {}
        except ValueError as exc:
            log.warning("%s doesn't read (%s): measuring the screen afresh", path, exc)
            self._saved = {}
        if not isinstance(self._saved, dict):
            log.warning("Invalid phone calibration; measuring the screen afresh")
            self._saved = {}
        mine = self._saved.get(self._screen, {})
        if not isinstance(mine, dict) or not isinstance(mine.get("ui_scale", 0), (float, int)):
            log.warning("Invalid calibration for %s; measuring the screen afresh", self._screen)
            mine = {}
        if 0.5 <= mine.get("ui_scale", 0) <= 1.6:
            game.ui_scale = game.ui_scale or mine["ui_scale"]
        from farmbot.mobile.screens import restore_inset
        value = restore_inset(game, mine)
        if value is not None:
            h = round(REFERENCE_HEIGHT / game.ui_scale)
            w = round(h * max(screen) / min(screen))
            game.__dict__.setdefault("_hud_insets", {})[w, h] = value
        if isinstance(mine.get("own_size"), list) and game.ui_scale == mine.get("ui_scale"):
            for name in mine["own_size"]:
                if isinstance(name, str):
                    game.vision.scales.setdefault(name, 1.0)

    def save(self) -> None:
        """Save what was learned since the last time, if anything."""
        game = self.game
        if not game.ui_scale:
            return
        own = sorted(n for n, v in game.vision.scales.items() if v == 1.0 and n not in game.picture_scales)
        now = {"ui_scale": game.ui_scale, "own_size": own}
        if getattr(game, "screen", None) is not None:
            inset = getattr(game, "_hud_insets", {}).get(game.size)
            if inset is not None:
                now["inset"] = inset
        if self._saved.get(self._screen) != now:
            self._saved[self._screen] = now
            _write(self.path, json.dumps(self._saved, indent=1).encode())


# The battery.


def power_hold(cfg: BatteryConfig, percent: int, charging: bool, celsius: float, held: str = "") -> str:
    """Why the phone shouldn't play now ("": it may). ``held``: the reason it
    already waits for, which needs a margin before it carries on."""
    if cfg.only_while_charging and not charging:
        return "not charging"
    if percent < cfg.pause_below + (RESUME_MARGIN if held.startswith("battery") else 0) and cfg.pause_below > 0:
        return f"battery at {percent}%"
    if cfg.pause_above > 0 and celsius > cfg.pause_above - (RESUME_MARGIN if held.startswith("hot") else 0):
        return f"hot ({celsius:.0f}°C)"
    return ""


def _watch_battery(device: PhoneDevice, cfg: BatteryConfig, done: threading.Event) -> None:
    """Keeps ``device.hold`` up to date."""
    while True:
        try:
            why = power_hold(cfg, *device.battery(), device.hold)
        except DeviceError as exc:
            log.warning("Couldn't read the phone's battery: %s", exc)
        else:
            if why and not device.hold:
                log.warning("Pausing for the phone (%s)", why)
            elif device.hold and not why:
                log.info("The phone is all right again: carrying on")
            device.hold = why
        if done.wait(BATTERY_EVERY):
            return


# Where things are on a phone's screen once it's scaled to the buttons' size, from
# COCFARM-Android (measured at 2400 x 1080; a camera hole's inset is added by farmbot/hud.py).
# The settings' own defaults are the PC's window's.
VIEW_AREA = (400, 100, -378, -233)  # (see game.VIEW_AREA: a phone's buttons and troop bar reach further in)
PLACES = {
    # Just inside the map's edge, outside any base: the zoomed-out map always shows at the same place. (The PC's
    # lines ran past it here: three sides of four were refused on 31 Dec, two on 1 Jan.)
    "attack": {
        "deploy_lines_width": 1718,
        "deploy_lines": {
            "nw": [225, 313, 520, 92],
            "ne": [1194, 92, 1489, 313],
            "sw": [225, 395, 414, 537],
            "se": [1300, 537, 1489, 395],
        },
    },
    "regions": {
        "own_gold": [-215, 25, 150, 32],  # wide enough for 9 digits
        "own_elixir": [-215, 78, 150, 32],
        "own_dark": [-215, 130, 150, 32],
        "loot_gold": [68, 92, 126, 34],  # clear of the coin (read as a 1) and of a boost's cupcake
        "loot_elixir": [68, 134, 126, 34],
        "loot_dark": [68, 175, 126, 34],
    },
    "bar": {
        "band": [0, -130, 0, 110],
        "card_width": 96,
        "edge_contrast": 15,  # the cards' edges are fainter than the PC's
        "siege_hue": [85, 98],  # a siege machine's card is 94; the Minion Prince's blue reached 100
    },
}


def use_phone_places(cfg: Config) -> None:
    """The phone's places for what the settings leave at the PC's defaults."""
    usual = Config()
    for part, places in PLACES.items():
        for name, place in places.items():
            if getattr(getattr(cfg, part), name) == getattr(getattr(usual, part), name):
                setattr(getattr(cfg, part), name, place)


def make_game(
    cfg: Config, stop: threading.Event | None = None, device: PhoneDevice | None = None
) -> tuple[PhoneDevice, Game]:
    """The phone (``device``, if it's already open) and the game on it, set up for its screen."""
    use_phone_places(cfg)
    redact.reader = redact.reader or read_text
    accounts.hud_height = REFERENCE_HEIGHT  # the player name is where the HUD puts it, not the screen's height
    accounts.name_ui_scale = NAME_UI_SCALE  # and cut at one fixed scale, so a name always looks the same
    game_module.VIEW_AREA = VIEW_AREA
    device = device or open_device(cfg.device)
    device.stop = stop or device.stop
    game = Game(
        device,
        Vision(TemplateLibrary(cfg.bot.templates), cfg.bot.threshold),
        stop_event=stop,
        clock=device.clock,
        ui_scale=cfg.device.ui_scale,
        window_scale=cfg.device.window_scale,
        picture_scales=cfg.device.picture_scales,
    )
    game.dialog_scale = device.dialog_scale()
    return device, game


class Tally:
    """What a run did, for the phone."""

    def __init__(self) -> None:
        self.home: list[AttackRecord] = []
        self.builder: list[Loot | None] = []  # what each battle there gained (None: not read)
        self.builder_interrupted = 0
        self.details = []

    def builder_done(self, battle: dict) -> None:
        interrupted = battle.get("interrupted", False)
        self.builder_interrupted += int(interrupted)
        self.builder.append(None if interrupted else battle["gained"])
        row = {k: battle.get(k) for k in ("player", "stages", "seconds", "stars", "damage", "strategy")}
        self.details.append(row)

    def did(self, bot: Bot, progress: dict | None = None) -> dict[str, Any]:
        """One result per attack, including interrupted attacks with incomplete details."""
        villages = []
        home = [None if r.interrupted else history.credited(r.gained, r.search_cost) for r in self.home]
        builder = [history.credited(g) for g in self.builder]
        home_rows = [dict(r.detail, stars=r.stars, damage=r.damage) for r in self.home]
        for name, gains, rows, detailed in (
            ("Home village", home, home_rows, any(r.detail for r in self.home)),
            ("Builder Base", builder, self.details, any(d.get("stages") for d in self.details)),
        ):
            if not gains:
                continue
            won = history.sum_loot(gains)
            summary = dict(name=name, battles=len(gains), gold=won.gold, elixir=won.elixir, dark=won.dark)
            villages.append(summary)
            for metric in ("stars", "damage"):
                known = [r[metric] for r in rows if r.get(metric) is not None]
                if known:
                    average = sum(known) / len(known)
                    summary[metric] = round(average, 1) if metric == "stars" else round(average)
            if detailed or progress is not None:
                results = summary["results"] = []
                for i, g in enumerate(gains):
                    row = rows[i].copy() if i < len(rows) else {}
                    row.setdefault("player", None)
                    row["credited"] = [g.gold, g.elixir, g.dark] if g is not None else None
                    results.append(row)
        score, first = bot.games_score()
        games = None if score is None else {"score": score, "gained": None if first is None else score - first}
        # (Its labels begin with an emoji. How long it ran is in its start and end.)
        other = [f"{label.split(' ', 1)[-1]}: {value}" for label, value in bot.session_fields() if "Ran for" not in label]
        fees = sum(r.search_cost for r in self.home)
        if fees:
            other.append(f"Search fees: {fees:,} gold")
        interrupted = sum(r.interrupted for r in self.home) + self.builder_interrupted
        if interrupted:
            other.append(f"Loot excluded after player input: {interrupted}")
        result = {"villages": villages, "games": games, "other": other}
        if progress is not None:
            from farmbot.mobile.totals import summarize
            result["totals"] = summarize(villages, progress["transfers"])
            players = {r["player"] for v in villages for r in v["results"]}
            players.update(r.get("player") for k in ("started", "transfers") for r in progress[k])
            if len(players) > 1 or players - {progress.get("player")}:
                other.append("Run totals include all accounts. Loot uses identified results only.")
            for name in progress.get("unverified", []):
                other.append(f"{name}: payment unverified. Further spending paused.")
        return result


CLAN_GAMES_FULL = 10_000  # points: a player can't earn more


def _in_words(run: dict[str, Any]) -> list[str]:
    """What ``run`` did, a line for each thing."""
    lines = [f"Played for {(run['end'] - run['start']) // 60_000} min"]
    for total in run.get("totals", []):
        amounts = [f"{total[k]:+,} {k}" for k in ("gold", "elixir", "dark") if total[k]]
        if total["excluded"]:
            amounts.append(f"{total['excluded']} unverified")
        lines.append(total["name"] + " total: " + (", ".join(amounts) or "0"))
    for village in run["villages"]:
        battles = village["battles"]
        loot = [f"{village[k]:+,} {k}" for k in ("gold", "elixir", "dark") if village[k]]
        lines.append(f"{village['name']}: " + ", ".join([f"{battles} battle{'' if battles == 1 else 's'}", *loot]))
        averages = []
        if "stars" in village:
            averages.append(f"{village['stars']} stars")
        if "damage" in village:
            averages.append(f"{village['damage']}% damage")
        if averages:
            lines.append("On average " + ", ".join(averages))
    if run["games"] is not None:
        gained = run["games"]["gained"]
        lines.append(f"Clan Games: {run['games']['score']:,} points" + ("" if gained is None else f" ({gained:+,})"))
        if run["games"]["score"] >= CLAN_GAMES_FULL:
            lines[-1] += ". That's all of them: the rewards are yours to pick once the games are over"
    for job in run.get("progress", {}).get("started", []):
        lines.append(f"{job['name']}: spent {job['cost']:,} {job['resource']}")
    return lines + run["other"]


def _play(cfg: Config, device: PhoneDevice, stop: threading.Event, run: dict[str, Any], how: str = "start") -> str:
    """One run of the bot, until it's done or stopped. Its last words. ``run`` is kept up to date (see
    ``farmbot/panel.py``). ``how``: as in ``panel.Panel.how``."""
    done = threading.Event()
    from farmbot.mobile import visit
    from farmbot.mobile.session import Session, protect

    protect(cfg)
    _, game = make_game(cfg, stop, device)
    sizes = Sizes(Path(cfg.home) / SIZES_FILE, game, device.screen_size())
    last, tally = "", Tally()
    device.took.clear()

    def note() -> None:
        progress = game.mobile.snapshot()
        run.update(tally.did(bot, progress), end=_now_ms(), full=bot.storage_full, progress=progress)

    def status(text: str) -> None:
        nonlocal last
        last = text
        log.info("Status: %s", text)
        sizes.save()
        if device.panel is not None:
            note()
            device.panel.tell(text=text, run=dict(run))

    threading.Thread(target=_watch_battery, args=(device, cfg.battery, done), name="battery", daemon=True).start()
    bot = Bot(game, cfg, on_status=status, on_attack=tally.home.append, on_builder=tally.builder_done)
    game.mobile = Session(bot)
    bot.past_full, bot.queue_only = how == "continue", how == "queue"
    bot.hold = lambda: device.hold
    try:
        bot.run()
    finally:
        done.set()
        note()
        visit.remember(game.mobile)
        log.info("This run: %s", "; ".join(_in_words(run)))
        log.info("Time the phone took: %s", ", ".join(f"{n} {what} {s:.1f} s" for what, (n, s) in device.took.items()))
        sizes.save()
        device.stop_filming()
    return last


def _now_ms() -> int:
    return int(time.time() * 1000)


def _use_setting(cfg: Config, path: Path, key: str, value: str) -> None:
    """A setting changed on the phone: kept (in the profile in use, if there's one), then for the run going.
    Raises ValueError if it doesn't go with the others."""
    kept = accounts.load_active(path)
    panel.change(kept, key, value)
    accounts.save_active(kept, path)
    panel.change(cfg, key, value)
    log.info("Set on the phone: %s = %s", key, value)


def run(cfg: Config, path: Path) -> None:
    """Farm on the phone until it's done, or stopped with Ctrl+C. With the controls on the
    phone (``device.phone_panel``), then wait for Start there, and so on until Ctrl+C.
    ``path``: the settings' file, for what's changed there."""
    stop, leave = threading.Event(), threading.Event()

    def interrupted(*_: object) -> None:
        leave.set()
        stop.set()

    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, interrupted)
    try:
        device = open_device(cfg.device, stop)
    except Stopped:
        return
    if not cfg.device.phone_panel:
        try:
            _play(cfg, device, stop, {"start": _now_ms()})
        finally:
            device.close()
        return

    try:
        serve(cfg, path, device, lambda on_set: panel.Panel(lambda: device.serial, on_set), stop, leave)
    finally:
        device.close()


def serve(
    cfg: Config,
    path: Path,
    device: PhoneDevice,
    show: Callable[[Callable[[str, str], None]], panel.Panel],
    stop: threading.Event,
    leave: threading.Event,
    start: bool = True,
    ends: bool = False,
) -> None:
    """Run the bot whenever the controls on the phone (``show`` puts them there) say Start, until
    ``leave``. ``start``: the first run needs no Start, only the controls (they'd be busy with
    the app's own bot: two bots never play at once). ``ends``: it's over once a run is done and the
    game closed (``bot.close_when_done``, or a visit for the upgrades alone)."""

    def on_set(key: str, value: str) -> None:
        try:
            _use_setting(cfg, path, key, value)
        except (ValueError, OSError) as exc:
            log.warning("Couldn't set %s to %s: %s", key, value, exc)
            controls.alert("Setting not changed", str(exc))
        controls.tell(settings=panel.offered(cfg))

    controls = device.panel = show(on_set)
    controls.on_stop = stop.set
    controls.tell(phase="waiting", text="Ready", settings=panel.offered(cfg))
    try:
        with contextlib.suppress(DeviceError):  # (gone for a moment: the first picture starts it)
            device.watch()
        while True:
            while not (leave.is_set() or controls.start.wait(0.5) or (start and controls.ready.is_set())):
                pass
            start = False
            controls.start.clear()
            stop.clear()
            if leave.is_set():  # (set before ``stop`` is, so neither is missed)
                return
            run: dict[str, Any] = {"start": _now_ms(), "end": _now_ms(), "ended": "", "full": False,
                                   "villages": [], "games": None, "other": []}
            controls.tell(phase="playing", text="Starting", run=dict(run), settings=panel.offered(cfg))
            try:
                last = _play(cfg, device, stop, run, controls.how).removeprefix("Stopped: ")
                last = last[:1].upper() + last[1:]  # ("Storage full...": it shows that it stopped)
                title = "Stopped" if stop.is_set() else "Done"
            except Exception as exc:
                log.exception("The run ended with an error")
                title, last = "Stopped by a problem", str(exc)
            log.info("%s: %s", title, last)
            controls.start.clear()  # (Start tapped twice: the second one was for this run too)
            run["ended"] = {"Done": last, "Stopped": title}.get(title, f"{title}: {last}")
            controls.tell(phase="waiting", text=run["ended"], run=run)
            if not stop.is_set():
                controls.alert(title, "\n".join([last, *_in_words(run)]))
            if title == "Done" and (cfg.bot.close_when_done or controls.how == "queue"):
                if device.close_game() and ends:
                    return
    finally:
        controls.close()
