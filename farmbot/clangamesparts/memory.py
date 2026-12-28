"""A challenge on the board, what a look at it came to, and what's kept between looks."""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from farmbot import gameslearn
from farmbot.clangamesparts.telling import classify, key_of, need_of
from farmbot.clangamesparts.timings import LOOK_AGAIN

log = logging.getLogger("farmbot.tasks.clan_games")  # (its lines keep the name they had in clan_games.py)


@dataclass
class Tile:
    """One challenge on the board."""

    point: tuple[int, int]  # its picture's middle (tapped to open it)
    points: int | None
    art: np.ndarray  # its picture
    unit: str | None = None  # the donate picture it shows ("lava_hound"), for a unit's challenge
    name: str = ""
    text: str = ""
    kind: str | None = None
    page: int = 0  # 0: the board as it opens, 1: scrolled to its end (13 challenges don't fit at once)
    builder: bool = False  # a Builder Base challenge (its card's frame is dark teal)
    size: float = 1.0  # how big it's drawn, against the pictures


@dataclass
class Visit:
    """What a look at the board came to, and when to look again (s)."""

    started: str = ""  # the challenge started
    traded: bool = False  # one was started and trashed for a new one
    going: bool = False  # a challenge was going already
    capped: bool = False  # the player's score is full
    wait: float = LOOK_AGAIN
    kind: str | None = None  # what the challenge going (or started) is: "stars", "destroy"...
    name: str = ""


@dataclass
class Memory:
    """What the bot keeps between looks: challenges told before (by their
    picture and points: tapping each one costs a look with OCR), and what
    the army had."""

    known: list[tuple[np.ndarray, int | None, str, str, str | None]] = field(default_factory=list)
    army: dict[str, bool] = field(default_factory=dict)
    army_read: float | None = None  # game clock when the army was looked at
    heroes: tuple[str, ...] = ()  # the heroes in the last home battle fought for a challenge ("king"...)
    last_heroes: tuple = ()  # the last battle's alone (not kept in the file)
    hero_levels: dict[str, int] = field(default_factory=dict)  # by the village export ("barbarian_king": 74)
    going: tuple[str, str | None] | None = None  # the challenge going: its name and kind
    going_points: int | None = None  # what it's worth
    sure: bool = False  # ``going`` was seen this run (one kept from before is looked at once: it may be stale)
    score: int | None = None  # your score as last read, plus challenges done since (it doesn't always read)
    first_score: int | None = None  # the first one read off the board since the bot started (not kept)
    progress: int | None = None  # how far the challenge going was, as last seen (its note, or the board)
    idle: int = 0  # its battles since it last went on (no note after them)
    unread: bool = False  # it looked stuck, but the board's count didn't read
    poor: bool = False  # one was just traded in because the board had nothing worth much (``least_rate``)
    army_due: bool = False  # the one that was going is over (done, trashed or run out), since this was last put back
    completed: bool = False  # its note said "Completed!"
    attempt: dict | None = None  # the challenge going, as it'll be learned: its row so far
    learned: gameslearn.Learned | None = None  # how long challenges took (every account's)
    town_hall: int | None = None  # this account's, and what it attacks with: kept in the row
    army_name: str = ""
    explore: float = 1.0  # how much more one never played here is worth (over 1: new ones are tried first)
    now: Callable[[], float] = time.time

    def began(self, tile: "Tile") -> None:
        """``tile``'s challenge was started: its row begins."""
        self.attempt = {"key": key_of(tile.name, self.learned), "name": tile.name, "text": tile.text, "kind": tile.kind,
                        "points": tile.points, "need": need_of(tile.text), "town_hall": self.town_hall,
                        "army": self.army_name, "battles": 0, "seconds": 0.0, "last": self.now(),
                        "score": self.score}

    def _tick(self) -> None:
        now = self.now()
        self.attempt["seconds"] += min(max(now - self.attempt["last"], 0.0), STRETCH)
        self.attempt["last"] = now

    def saw_heroes(self, out) -> None:
        """The heroes of a battle just fought. The battle before's still count:
        now and then a hero's card isn't told."""
        self.heroes = tuple(sorted(set(out) | set(self.last_heroes)))
        self.last_heroes = tuple(out)

    def battle(self) -> None:
        """One of its battles was fought."""
        if self.attempt is not None:
            self._tick()
            self.attempt["battles"] += 1

    def ended(self, result: str, why: str = "", lost: float = 0.0) -> None:
        """The challenge is over: its row is kept. ``lost``: seconds it
        costs after (none can start for a while after a trash)."""
        if self.attempt is None:
            return
        self._tick()
        row, self.attempt = self.attempt, None
        minutes = (row.pop("seconds") + lost) / 60
        row.pop("last"), row.pop("score")
        row.update(minutes=round(minutes, 1), result=result, why=why)
        row["town_hall"] = self.town_hall if row.get("town_hall") is None else row["town_hall"]
        row["army"] = row.get("army") or self.army_name
        log.info("Clan Games: %r %s after %d battle(s), %.1f min%s", row["name"], result, row["battles"], minutes,
                 f" ({why})" if why else "")
        if self.learned is not None:
            self.learned.add(row)

    def new_going(self, what: tuple[str, str | None] | None, points: int | None = None) -> None:
        """Another challenge is going (or none): its progress starts over."""
        self.army_due = self.army_due or (self.going is not None and what != self.going)
        self.sure = False
        self.going, self.going_points, self.progress, self.idle, self.unread = what, points, None, 0, False
        self.completed = False

    def recall(self, tile: Tile) -> bool:
        """Fills in ``tile``'s challenge from one seen before with the same
        picture and points. False if none was."""
        sig = _signature(tile.art)
        for known, points, name, text, kind in self.known:
            if points == tile.points and float(np.abs(known - sig).mean()) < 6:
                tile.name, tile.text = name, text
                tile.kind = classify(name, text, tile.unit, tile.builder)  # (as now: the rules may have changed since)
                return True
        return False

    def forget(self, tile: Tile) -> None:
        """Drops what's kept for ``tile``'s picture and points: its window said another name."""
        sig = _signature(tile.art)
        self.known = [k for k in self.known if k[1] != tile.points or float(np.abs(k[0] - sig).mean()) >= 6]

    def keep(self, tile: Tile) -> None:
        """Remembers ``tile``'s challenge (the last 120 are kept)."""
        self.known.append((_signature(tile.art), tile.points, tile.name, tile.text, tile.kind))
        del self.known[:-120]

    def save(self, path: Path | None, ends: datetime | None) -> None:
        """Kept beside the profile, for these games (``ends``): a restart
        doesn't open every challenge again."""
        if path is None:
            return
        data = {"ends": ends.isoformat() if ends else None, "going": list(self.going) if self.going else None,
                "going_points": self.going_points, "score": self.score, "progress": self.progress,
                "idle": self.idle, "attempt": self.attempt, "heroes": list(self.heroes),
                "known": [{"picture": sig.astype(int).ravel().tolist(), "points": points, "name": name,
                           "text": text, "kind": kind} for sig, points, name, text, kind in self.known]}
        try:
            Path(path).write_text(json.dumps(data), encoding="utf-8")
        except OSError as e:
            log.debug("Clan Games: couldn't keep what's known: %s", e)

    @classmethod
    def load(cls, path: Path | None, ends: datetime | None) -> "Memory":
        """What was kept: the challenges told apart (whichever month's), and
        for these games (``ends``) the score and the challenge going."""
        memory = cls()
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8")) if path and Path(path).is_file() else None
        except (OSError, ValueError):
            data = None
        if not isinstance(data, dict):
            return memory
        try:
            for k in data.get("known") or []:
                sig = np.array(k["picture"], np.float32).reshape(16, 16)
                memory.known.append((sig, k.get("points"), k.get("name", ""), k.get("text", ""), k.get("kind")))
            if data.get("ends") != (ends.isoformat() if ends else None):
                return memory  # (last month's score, and what was going then: over)
            going = data.get("going")
            memory.going = (going[0], going[1]) if going else None
            memory.going_points, memory.score = data.get("going_points"), data.get("score")
            memory.progress, memory.idle = data.get("progress"), int(data.get("idle") or 0)
            memory.heroes = tuple(h for h in data.get("heroes") or () if isinstance(h, str))
            attempt = data.get("attempt")
            if isinstance(attempt, dict) and {"key", "name", "battles", "seconds", "last", "score"} <= attempt.keys():
                memory.attempt = attempt
        except (KeyError, TypeError, ValueError):
            return cls()
        return memory


def memory_path(village_path: str | Path | None) -> Path | None:
    """Beside the village export: ``x.village.json`` -> ``x.clan_games.json``."""
    if village_path is None:
        return None
    p = Path(village_path)
    return p.with_name(p.name.replace("village", "clan_games") if "village" in p.name else p.stem + ".clan_games.json")


def _signature(art: np.ndarray) -> np.ndarray:
    grey = cv2.cvtColor(art, cv2.COLOR_BGR2GRAY) if art.ndim == 3 else art
    return cv2.resize(grey, (16, 16), interpolation=cv2.INTER_AREA).astype(np.float32)


STRETCH = 10 * 60  # s between two of its battles, at most: a break or a stopped bot isn't the challenge's time


def _same_picture(a: np.ndarray, b: np.ndarray) -> bool:
    return float(np.abs(_signature(a) - _signature(b)).mean()) < 6
