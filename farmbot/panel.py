"""The controls over the game on the phone, for a bot that runs elsewhere.

The phone's TwinHalls app draws them (``RemoteService`` in ``android/``) and knows
nothing of the game: it shows the state it's told, and tells what was tapped.
Both talk in lines of JSON over a socket on the phone, reached through adb.

To the app: ``{"state": {phase, text, run, settings, show}}`` (only what changed; ``run``: the run
going or the last one, which the app keeps for its history: when it started and was last heard of,
in ms, how it ``ended``, whether ``full`` storages ended it, and what it did: ``villages`` with their
``name``, ``battles`` and loot (and ``stars`` and ``damage`` on average), the ``score`` and points ``gained`` in the
Clan ``games``, and ``other`` things in words),
``{"aside": true}`` (let touches through to the game), ``{"alert": {title, text}}``,
``{"bye": true}``. From it: ``{"do": "start" | "continue" | "queue" | "stop" | "pause" | "resume"}``,
``{"set": {key, value}}``, ``{"open": bool}`` (its controls are unfolded),
``{"bounds": [left, top, right, bottom]}``, ``{"unseen": bool}`` (whether pictures of the
screen leave it out).
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
import socket
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

from farmbot.device import DeviceError, _run

log = logging.getLogger(__name__)

APP = "org.cocfarm.marble"
SERVICE = f"{APP}/.RemoteService"
SHOW = f"{APP}.REMOTE_SHOW"
SOCKET = "cocfarm-panel"
WINDOW = f"{APP}/remote"  # its window's name, among the phone's windows

RETRY = 3.0  # seconds before a lost panel is looked for again
ANSWER = 5.0  # seconds for the app to take the connection
NEAR = 12  # px round the controls where a touch asks them aside too


class Panel:
    """The controls on the phone, kept there as long as this lives. ``serial`` gives adb's name
    for the phone (over Wi-Fi it changes); ``on_set`` is told a setting's new value."""

    SILENT = ("The controls on the phone don't answer (%s): waiting for them. The app's own bot may be playing "
              "(Close in its notification ends it), or the app isn't allowed to display over other apps. "
              "To play without them: phone_panel = false, under [device]")

    def __init__(self, serial: Callable[[], str], on_set: Callable[[str, str], None]):
        self._serial, self._on_set = serial, on_set
        self.paused = threading.Event()  # Pause was tapped
        self.open = threading.Event()  # unfolded: somebody's reading or tapping it
        self.start = threading.Event()  # Start was tapped
        # ...with "continue": full storages don't stop this run; "queue": it only starts upgrades.
        self.how = "start"
        self.ready = threading.Event()  # they have answered, or the phone hasn't the app
        self.on_stop: Callable[[], None] = lambda: None
        self.used = 0.0  # when something was last tapped there (monotonic)
        self.bounds: tuple[int, int, int, int] | None = None
        self._state: dict[str, Any] = {}
        self._phase = "waiting"
        self._sock: socket.socket | None = None
        self._sending = threading.Lock()
        self._closed = threading.Event()
        self._told_missing = False
        self._thread = threading.Thread(target=self._keep, name="panel", daemon=True)
        self._thread.start()

    # What it shows.

    def tell(self, **state: Any) -> None:
        """Show ``state``: ``phase`` ("waiting", "playing", "away"), ``text``, ``run``,
        ``settings``. While Pause is on, the phase shown is "paused"."""
        with self._sending:
            self._phase = state.pop("phase", self._phase)
            state["phase"] = "paused" if self.paused.is_set() and self._phase != "waiting" else self._phase
            news = {k: v for k, v in state.items() if self._state.get(k) != v}
            self._state.update(news)
            if news:
                self._send({"state": news})

    def text(self) -> str:
        """The text shown."""
        return self._state.get("text", "")

    def alert(self, title: str, text: str) -> None:
        """A notification that stays."""
        with self._sending:
            self._send({"alert": {"title": title, "text": text}})

    @contextlib.contextmanager
    def aside(self) -> Iterator[None]:
        """The controls let touches through meanwhile."""
        with self._sending:
            self._send({"aside": True})
        try:
            yield
        finally:
            with self._sending:
                self._send({"aside": False})

    def covers(self, points: list[tuple[int, int]]) -> bool:
        """Whether one of ``points`` (the screen's pixels) lies under the controls."""
        if self.bounds is None:
            return False
        left, top, right, bottom = self.bounds
        return any(left - NEAR <= x <= right + NEAR and top - NEAR <= y <= bottom + NEAR for x, y in points)

    def close(self) -> None:
        """Take the controls off the phone."""
        self._closed.set()
        with self._sending:
            self._send({"bye": True})
            if self._sock is not None:
                with contextlib.suppress(OSError):
                    self._sock.shutdown(socket.SHUT_RDWR)
        self._thread.join(ANSWER)

    # The connection.

    def _send(self, message: dict[str, Any]) -> None:
        """(With ``_sending`` held.) Lost with the connection: the next one starts with the whole state."""
        if self._sock is None:
            return
        try:
            self._sock.sendall(json.dumps(message, ensure_ascii=False).encode() + b"\n")
        except OSError as exc:
            log.debug("The phone's controls didn't get %s: %s", list(message), exc)

    def _keep(self) -> None:
        told = False
        while not self._closed.is_set():
            try:
                self._talk()
            except (DeviceError, OSError, ValueError) as exc:
                if self.ready.is_set() or told or self._closed.is_set():
                    log.debug("The controls on the phone: %s", exc)
                else:
                    log.warning(self.SILENT, exc)
                    told = True
            with self._sending:
                self._sock = None
            self.bounds = None
            self.open.clear()  # (nobody can fold them any more)
            self._closed.wait(RETRY)

    def _adb(self, *args: str) -> str:
        return _run(["adb", "-s", self._serial(), *args], timeout=15).decode(errors="replace")

    def _talk(self) -> None:
        """Show the controls, then listen to them until they or the phone are gone."""
        if not self._adb("shell", f"pm list packages {APP}").strip():
            if not self._told_missing:
                log.warning("The TwinHalls app (android/) isn't on the phone: playing without controls there")
                self._told_missing = True
            self.ready.set()
            self._closed.wait(60)
            return
        self._adb("shell", f"am start-foreground-service -n {SERVICE} -a {SHOW}")
        port = int(self._adb("forward", "tcp:0", f"localabstract:{SOCKET}"))
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=ANSWER) as sock:
                self._listen(sock)
        finally:
            with contextlib.suppress(DeviceError):
                self._adb("forward", "--remove", f"tcp:{port}")

    def _listen(self, sock: socket.socket) -> None:
        lines = sock.makefile("r", encoding="utf-8")
        first = lines.readline()  # (adb takes the connection even when the app doesn't)
        if not first:
            raise DeviceError("the app didn't answer")
        sock.settimeout(None)
        with self._sending:
            self._sock = sock
            self._send({"state": self._state})
        log.info("The controls are on the phone")
        self.ready.set()
        self._hear(json.loads(first))
        for line in lines:
            self._hear(json.loads(line))

    def _hear(self, said: dict[str, Any]) -> None:
        if "do" in said or "set" in said or said.get("open"):  # (a touch on the game folds them: no use of them)
            self.used = time.monotonic()
        if "open" in said:
            (self.open.set if said["open"] else self.open.clear)()
        if "bounds" in said:
            self.bounds = tuple(said["bounds"])
        if said.get("unseen") is False:
            log.warning("The phone's controls show in the bot's pictures: they hide what's under them")
        if "set" in said:
            self._on_set(str(said["set"]["key"]), str(said["set"]["value"]))
        what = said.get("do")
        if what:
            log.info("On the phone: %s", what)
        if what == "pause":
            self.paused.set()
        elif what in ("resume", "start", "continue", "queue", "stop"):
            self.paused.clear()
        if what in ("start", "continue", "queue"):
            self.how = what
            self.start.set()
        elif what == "stop":
            self.on_stop()
        if what:
            self.tell()


def points(command: str) -> list[tuple[int, int]] | None:
    """Where an ``input`` command touches the screen (None: it can't be told, as for
    events written to the touchscreen)."""
    if "/dev/input/" in command:
        return None
    found: list[tuple[int, int]] = []
    for kind, numbers in re.findall(r"\binput (tap|swipe|motionevent \w+)((?: +\d+){2,})", command):
        n = [int(v) for v in numbers.split()]
        found += [(n[0], n[1]), (n[2], n[3])] if kind == "swipe" and len(n) >= 4 else [(n[0], n[1])]
    return found


# The settings offered there.

ON_OFF = [["true", "On"], ["false", "Off"]]
SETTINGS: list[tuple[str, str, list[list[str]]]] = [
    ("bot.mode", "Play in", [["auto", "Both"], ["home", "Home"], ["builder", "Builder"]]),
    ("bot.star_bonus_only", "Daily Star Bonuses", ON_OFF),
    ("bot.farm_for_builders", "Farm for idle Home builders after bonuses", ON_OFF),
    ("bot.treasury_near_full", "Collect Treasury at 80%", ON_OFF),
    ("upgrade.enabled", "Home upgrades and helpers", ON_OFF),
    ("upgrade.buildings", "Upgrade existing buildings", ON_OFF),
    ("upgrade.lab", "Research troops and spells", ON_OFF),
    ("upgrade.pets", "Upgrade pets", ON_OFF),
    ("upgrade.apprentice", "Assign Builder’s Apprentice", ON_OFF),
    ("upgrade.lab_assistant", "Assign Lab Assistant", ON_OFF),
    ("upgrade.alchemist", "Alchemist: fullest to emptiest", ON_OFF),
    ("builder.upgrade", "Builder Base upgrades", ON_OFF),
    ("ranked.enabled", "Tournament attacks", ON_OFF),
    ("builder.scout_pekka", "Choose P.E.K.K.A. entry", ON_OFF),
    ("bot.full_share", "Stop at storage", [["0.75", "75%"], ["0.9", "90%"], ["0.99", "Full"]]),
    ("bot.finish_star_bonus", "Earn the Star Bonus first", ON_OFF),
    ("clan_games.enabled", "Clan Games", ON_OFF),
    ("clan_games.extra_battles", "Extra battles for the games", ON_OFF),
    ("bot.close_when_done", "Close Clash when done", ON_OFF),
    ("schedule.enabled", "Playing hours and breaks", ON_OFF),
    ("battery.pause_below", "Pause at battery", [["10", "10%"], ["20", "20%"], ["40", "40%"]]),
]


def offered(cfg: Any) -> list[dict[str, Any]]:
    """The settings as the panel shows them."""
    shown = []
    for key, label, choices in SETTINGS:
        if key.startswith("upgrade.") and key != "upgrade.enabled" and not cfg.upgrade.enabled:
            continue
        if key == "bot.farm_for_builders" and not (cfg.bot.star_bonus_only and cfg.upgrade.enabled
                                                   and cfg.upgrade.buildings and cfg.bot.mode != "builder"):
            continue
        if cfg.bot.star_bonus_only and key in ("bot.full_share", "bot.finish_star_bonus"):
            continue
        if key == "clan_games.extra_battles" and not cfg.clan_games.enabled:
            continue
        part, name = key.split(".")
        value = getattr(getattr(cfg, part), name)
        shown.append(
            {
                "key": key,
                "label": label,
                "choices": choices,
                "value": str(value).lower() if isinstance(value, bool) else str(value),
            }
        )
    return shown


def change(cfg: Any, key: str, value: str) -> None:
    """Set one of :data:`SETTINGS` to one of its choices. ValueError for anything else."""
    choices = next((c for k, _, c in SETTINGS if k == key), [])
    if value not in (c[0] for c in choices):
        raise ValueError(f"not a setting offered on the phone: {key} = {value!r}")
    part, name = key.split(".")
    if key == "upgrade.enabled" and value == "true":
        # A legacy PC profile can have all four on. The phone control only
        # authorizes existing buildings, research, pets and the free helpers.
        cfg.upgrade.heroes = cfg.upgrade.town_hall = cfg.upgrade.new_buildings = cfg.upgrade.equipment = False
    old = getattr(getattr(cfg, part), name)
    setattr(getattr(cfg, part), name, value == "true" if isinstance(old, bool) else type(old)(value))
