"""You, playing in the emulator's own window: the farm gives way.

A click or a key press while this farm's emulator window is in front counts
as yours: the bot's taps go to Android over ADB, never through Windows, so
they can't be taken for one. ``Watcher`` looks for them on a thread of its
own; ``Game`` asks before every tap and wait (``Game.hands_off``) and raises
``TakenOver``, and the bot waits until you've left the window alone for
``bot.manual_wait`` minutes, then begins a new round from what's on screen.

Windows only. Without ADB the bot's taps are real mouse clicks, so it can't
tell them from yours: it isn't used then.
"""

from __future__ import annotations

import logging
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from farmbot.config import DeviceConfig

log = logging.getLogger(__name__)

POLL = 0.03  # s between looks at the keys while the emulator is in front
IDLE_POLL = 0.05  # ...and while it isn't: the click that brings it to the front is down about 0.08
ASK_AGAIN = 10.0  # s before an emulator window that wasn't this farm's is asked about again (it may be starting)
PLAYERS = ("mumu", "dnplayer", "ldplayer", "hd-player")  # how the emulators' window programs' names begin
KEYS = range(0x01, 0xFF)  # every key and mouse button


def is_player(path: Path | None) -> bool:
    """Whether the program at ``path`` is an emulator's window."""
    return path is not None and path.name.lower().startswith(PLAYERS)


def player_pids(cfg: DeviceConfig) -> set[int] | None:
    """The process of ``cfg``'s emulator window. None: any emulator's
    (device.mode "manual": its address doesn't say which window it is)."""
    if cfg.mode == "mumu":
        from farmbot import mumu

        install = mumu.find_install()
        found = mumu.instances(install) if install is not None else []
        return {i.pid for i in found if i.index == cfg.mumu_index and i.pid}
    if cfg.mode == "ldplayer":
        from farmbot import ldplayer

        install = ldplayer.pick_install(cfg, ldplayer.find_installs())
        found = ldplayer.instances(install) if install is not None else []
        return {i.pid for i in found if i.index == cfg.ldplayer_index and i.pid > 0}
    if cfg.mode == "bluestacks":
        from farmbot import bluestacks

        install = bluestacks.find_install()
        instance = install.instance(cfg.bluestacks_instance) if install is not None else None
        main = install.instance("") if install is not None else None
        if instance is None:
            return set()
        return {pid for pid, shown in bluestacks.players()
                if (shown or (main.name if main else "")).lower() == instance.name.lower()}
    return None


class Windows:
    """What the watcher asks of Windows."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        self._user32 = ctypes.WinDLL("user32")  # (its own copy: window.py declares types on another)
        self._user32.GetForegroundWindow.restype = wintypes.HWND
        self._user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        self._user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        self._user32.GetAsyncKeyState.restype = ctypes.c_short
        self._pid = wintypes.DWORD()
        self._byref = ctypes.byref

    def front(self) -> int:
        """The process of the window in front (0: none)."""
        self._pid.value = 0
        self._user32.GetWindowThreadProcessId(self._user32.GetForegroundWindow(), self._byref(self._pid))
        return self._pid.value

    def path(self, pid: int) -> Path | None:
        """The program of process ``pid``."""
        from farmbot import ports

        return ports.process_path(pid)

    def keys(self) -> tuple[frozenset[int], frozenset[int]]:
        """The keys and mouse buttons held down now, and those pressed since
        the last look (a touchpad's tap is over between two: 23 Dec, 11 of 40
        presses of 10 ms were seen held)."""
        states = {k: self._user32.GetAsyncKeyState(k) for k in KEYS}
        return (frozenset(k for k, s in states.items() if s & 0x8000),
                frozenset(k for k, s in states.items() if s & 0x0001))


def _aside(work: Callable[[], None]) -> None:
    threading.Thread(target=work, name="whose emulator", daemon=True).start()


class Watcher:
    """When you last clicked or typed in this farm's emulator (``last``, by ``clock``)."""

    def __init__(self, pids: Callable[[], set[int] | None], windows: Windows,
                 clock: Callable[[], float] = time.monotonic,
                 aside: Callable[[Callable[[], None]], None] = _aside) -> None:
        self._pids, self._windows, self._clock, self._aside = pids, windows, clock, aside
        self.last: float | None = None
        self._ours: dict[int, bool] = {}  # process -> whether it's this farm's emulator window
        self._asked: dict[int, float] = {}
        self._asking: set[int] = set()  # processes the emulator's tool is being asked about
        self._maybe: dict[int, float] = {}  # process -> a click in it before the answer came
        self._held: frozenset[int] | None = None  # held at the last look (None: the window wasn't in front then)
        self._over = threading.Event()

    def left(self, seconds: float) -> float:
        """Seconds until you've left the emulator alone for ``seconds`` (0: you have)."""
        last = self.last
        return 0.0 if last is None else max(0.0, last + seconds - self._clock())

    def clear(self) -> None:
        """Forget your last click: the farm may go on."""
        self.last = None

    def _is_ours(self, pid: int) -> bool | None:
        """Whether ``pid``'s window is this farm's emulator (None: being asked)."""
        if not pid:
            return False
        if pid in self._asking:
            return None
        if self._ours.get(pid) or self._clock() - self._asked.get(pid, -ASK_AGAIN) < ASK_AGAIN:
            return self._ours.get(pid, False)
        self._asked[pid] = self._clock()
        if not is_player(self._windows.path(pid)):
            self._ours[pid] = False
            return False
        self._asking.add(pid)
        self._aside(lambda: self._ask(pid))
        return self._ours.get(pid) if pid not in self._asking else None

    def _ask(self, pid: int) -> None:
        """Asks the emulator's own tool, which takes a second or two (MuMu's
        1.2 to 1.7 s, 23 Dec): a click made meanwhile counts once it says yes."""
        ours = False
        try:
            pids = self._pids()
            ours = pids is None or pid in pids
        except Exception as exc:  # noqa: BLE001 - (its tool not answering, say): asked again later
            log.debug("Couldn't tell whose emulator window it is: %s", exc)
        self._ours[pid] = ours
        self._asking.discard(pid)

    def look(self) -> bool:
        """One look. True while this farm's emulator window is in front, or may be."""
        pid = self._windows.front()
        ours = self._is_ours(pid)
        if ours is False:
            self._held = None
            self._maybe.pop(pid, None)
            return False
        down, pressed = self._windows.keys()
        # As the window comes to the front, a key held (an Alt+Tab, say) or pressed before wasn't pressed in
        # it. A mouse button held is: the click that brought it to the front was on it.
        new = (down - self._held) | pressed if self._held is not None else {k for k in down if k <= 0x06}
        if new:
            self._maybe[pid] = self._clock()
        self._held = down
        if ours and pid in self._maybe:
            self.last = self._maybe.pop(pid)
        return True

    def run(self) -> None:
        """Looks until :meth:`stop` (the thread's work)."""
        while not self._over.is_set():
            try:
                front = self.look()
            except Exception as exc:  # noqa: BLE001 - (an emulator's tool not answering, say): looked again
                log.debug("Couldn't look for your clicks: %s", exc)
                front = False
            self._over.wait(POLL if front else IDLE_POLL)

    def stop(self) -> None:
        """Ends the thread."""
        self._over.set()


def watch(cfg: DeviceConfig, device: object) -> Watcher | None:
    """A watcher at work for the farm's emulator, or None where there can't be one."""
    from farmbot.window import WindowDevice

    if sys.platform != "win32":
        return None
    if isinstance(device, WindowDevice):
        log.warning("Pause while you play in the emulator needs ADB: without it the bot's taps are mouse clicks too")
        return None
    watcher = Watcher(lambda: player_pids(cfg), Windows())
    threading.Thread(target=watcher.run, name="your clicks", daemon=True).start()
    return watcher
