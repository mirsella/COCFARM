"""Who may open the browser page (farmbot/web.py): the PIN and the signed-in devices.

With a PIN (Settings → App → PIN and devices), a device types it once. Wrong
ones make that device wait, longer each time, and after :data:`WRONG_ALL` of
them from anyone no PIN is taken until it's allowed again on the PC. With no
PIN every device that reaches the page is let in, and web.py lets those on
other devices only look. This PC's own browser gets a one-time ticket.

Either way the browser is given a random key in a cookie. Only the key's hash
and the PIN's slow, salted one are kept here (``web-devices.json`` beside the
settings). A PIN is short, so that file could still be used to work it out:
it never leaves this PC. A device stays signed in, also when COCFARM starts
again, until it's signed out here or there, or a new PIN signs all of them out.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import math
import os
import secrets
import threading
import time
from collections.abc import Callable
from pathlib import Path

log = logging.getLogger(__name__)

FILE = "web-devices.json"
PIN_LENGTH = (4, 8)  # digits
WRONG_EACH = 5  # wrong PINs from one device before it has to wait
WAIT, LONGEST_WAIT = 60, 3600  # seconds: the first wait, doubled at each wrong PIN after it, up to this
WRONG_ALL = 20  # wrong PINs from everyone before no PIN is taken any more
TICKET_LASTS = 60  # seconds
COOKIE_LASTS = 400 * 86400  # seconds: the most a browser keeps one; each look at the page starts it again
MOST = 20  # devices (the one unseen the longest makes room)
SEEN_EVERY = 3600  # seconds between writes of when a device was last seen


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def form_key(key: str) -> str:
    """What the page's forms carry for the device with ``key``: made from it, but it can't be turned back."""
    return hmac.new(key.encode("utf-8", "replace"), b"cocfarm form", hashlib.sha256).hexdigest()


def pin_problem(pin: str) -> str:
    """Why ``pin`` can't be the PIN ("": it can)."""
    least, most = PIN_LENGTH
    if not (pin.isascii() and pin.isdecimal() and least <= len(pin) <= most):
        return f"Use {least} to {most} digits."
    steps = {int(b) - int(a) for a, b in zip(pin, pin[1:], strict=False)}
    if steps in ({0}, {1}, {-1}) or pin[:2] * (len(pin) // 2) == pin:
        return "That one is too easy to guess: pick another."
    return ""


def _slow_hash(pin: str, salt: str) -> str:
    return hashlib.scrypt(pin.encode("utf-8", "replace"), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1).hex()


def device_name(agent: str) -> str:
    """What to call a browser, from what it says it is. Only ever these words: the text itself is the visitor's."""
    kind = next((name for word, name in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android device"),
                                         ("Windows", "Windows PC"), ("Macintosh", "Mac or iPad"),
                                         ("Linux", "Linux PC")) if word in agent), "Unknown device")
    browser = next((name for word, name in (("Edg", "Edge"), ("OPR/", "Opera"), ("Firefox", "Firefox"),
                                            ("FxiOS", "Firefox"), ("CriOS", "Chrome"), ("Chrome", "Chrome"),
                                            ("Safari", "Safari")) if word in agent), "")
    return f"{kind}, {browser}" if browser else kind


class Devices:
    """The PIN, if there is one, and the signed-in devices. Safe from any thread."""

    def __init__(self, path: str | Path | None = None, now: Callable[[], float] = time.time):
        self.path, self.now = Path(path) if path else None, now
        self._lock = threading.RLock()
        self._pin: tuple[str, str] | None = None  # (salt, hash)
        self._wrong: dict[str, tuple[int, float]] = {}  # address -> (wrong PINs, when it may try again)
        self._wrong_all = 0  # (kept in the file too: starting COCFARM again gives no new tries)
        self._tickets: dict[str, float] = {}  # hash -> when it runs out
        self._all: dict[str, dict] = {}  # the key's hash -> {name, since, seen}
        try:
            if self.path and self.path.exists():
                kept = json.loads(self.path.read_text("utf-8"))
                if pin := kept["pin"]:
                    self._pin = (bytes.fromhex(pin["salt"]).hex(), bytes.fromhex(pin["hash"]).hex())
                self._wrong_all = int(kept["wrong"])
                self._all = {str(k): {"name": str(d["name"])[:60], "since": float(d["since"]), "seen": float(d["seen"])}
                             for k, d in kept["devices"].items()}
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            log.warning("The dashboard's PIN and devices not read: %s", exc)
            # There may have been a PIN: nobody gets in by typing until a new one is set, or none, on the PC.
            self._pin, self._wrong_all, self._all = self._pin or ("00", ""), WRONG_ALL, {}

    def _save(self) -> None:
        if self.path is None:
            return
        temp = self.path.with_suffix(".tmp")
        pin = {"salt": self._pin[0], "hash": self._pin[1]} if self._pin else None
        try:
            temp.write_text(json.dumps({"pin": pin, "wrong": self._wrong_all, "devices": self._all}), "utf-8")
            os.replace(temp, self.path)
        except OSError as exc:
            log.warning("The dashboard's PIN and devices not saved: %s", exc)

    # ---- the PIN
    @property
    def has_pin(self) -> bool:
        return self._pin is not None

    def set_pin(self, pin: str) -> str:
        """Makes ``pin`` the PIN ("": none) and signs every device out. Why it can't be, or ""."""
        if pin and (problem := pin_problem(pin)):
            return problem
        salt = secrets.token_hex(16)
        with self._lock:
            self._pin = (salt, _slow_hash(pin, salt)) if pin else None
            self._wrong, self._wrong_all = {}, 0
            self.sign_out_all()
        return ""

    @property
    def locked(self) -> bool:
        """Too many wrong PINs: none is taken until :meth:`allow`."""
        return self._pin is not None and self._wrong_all >= WRONG_ALL

    def allow(self) -> None:
        """PINs are taken again (the button on the PC)."""
        with self._lock:
            self._wrong, self._wrong_all = {}, 0
            self._save()

    def wait(self, address: str) -> int:
        """Seconds until a PIN from ``address`` is looked at (0: now)."""
        with self._lock:
            return max(0, math.ceil(self._wrong.get(address, (0, 0.0))[1] - self.now()))

    def use_pin(self, typed: str, name: str, address: str) -> str | None:
        """The new device's key, if ``typed`` is the PIN and ``address`` may try."""
        digits = "".join(c for c in typed if c in "0123456789")
        with self._lock:  # (one at a time, so a crowd gets no more tries than one)
            if self._pin is None or self.locked or self.wait(address) or not digits:
                return None
            if hmac.compare_digest(_slow_hash(digits[:64], self._pin[0]), self._pin[1]):
                self._wrong_all -= self._wrong.pop(address, (0, 0.0))[0]  # (its own slips, not the others')
                return self._sign_in(name)
            wrong = self._wrong.get(address, (0, 0.0))[0] + 1
            wait = min(WAIT * 2 ** (wrong - WRONG_EACH), LONGEST_WAIT) if wrong >= WRONG_EACH else 0
            self._wrong[address] = (wrong, self.now() + wait)
            self._wrong_all += 1
            self._save()
            if self.locked:
                log.warning("Dashboard in a browser: %d wrong PINs, so none is taken until you allow it in Settings", WRONG_ALL)
            return None

    def let_in(self, name: str) -> str | None:
        """A key for a device without a PIN, if there is none."""
        with self._lock:
            return None if self._pin else self._sign_in(name)

    # ---- signing in
    def new_ticket(self) -> str:
        """For this PC's own browser: signs it in once, right away."""
        ticket = secrets.token_urlsafe(32)
        with self._lock:
            self._tickets = {t: end for t, end in self._tickets.items() if end > self.now()}
            self._tickets[_hash(ticket)] = self.now() + TICKET_LASTS
        return ticket

    def use_ticket(self, ticket: str, name: str) -> str | None:
        with self._lock:
            end = self._tickets.pop(_hash(ticket), 0)
            return self._sign_in(name) if end > self.now() else None

    def _sign_in(self, name: str) -> str:
        key, now = secrets.token_urlsafe(32), self.now()
        while len(self._all) >= MOST:
            del self._all[min(self._all, key=lambda k: self._all[k]["seen"])]
        self._all[_hash(key)] = {"name": name, "since": now, "seen": now}
        self._save()
        log.info("Dashboard in a browser: signed in: %s", name)
        return key

    # ---- signed in
    def who(self, key: str) -> str | None:
        """The name of the device with ``key``, if it's signed in."""
        with self._lock:
            device = self._all.get(_hash(key)) if key else None
            if device is None:
                return None
            if self.now() - device["seen"] > SEEN_EVERY:
                device["seen"] = self.now()
                self._save()
            return device["name"]

    def list(self) -> list[tuple[str, str, float, float]]:
        """(id, name, signed in, last seen) of each, the last seen first."""
        with self._lock:
            return sorted(((k, d["name"], d["since"], d["seen"]) for k, d in self._all.items()),
                          key=lambda d: -d[3])

    def sign_out(self, id_: str) -> None:
        with self._lock:
            if self._all.pop(id_, None):
                self._save()

    def leave(self, key: str) -> None:
        """The device with ``key`` signs itself out."""
        self.sign_out(_hash(key))

    def sign_out_all(self) -> None:
        with self._lock:
            self._all, self._tickets = {}, {}
            self._save()
