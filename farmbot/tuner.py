"""Learn from my battles (``bot.learn_attacks``): the bot finds out by itself
which attack settings do better for this account and this army.

In its own farming and Star Bonus battles it tries one small change at a
time (``tunerparts/knobs.py``): half the battles with it, half without, two
by two in a random order, until the number planned is in; then
``tunerparts/judge.py`` says whether it did better. If it did, it's used
from then on; if not, the settings stay as they are, and the next is tried.

The settings themselves are never written: each battle is fought with a
copy (:func:`begin`), and what was learned is kept in a file of its own
beside the account's village data (``x.tuner.json``), for the army, the Town
Hall and the settings it was learned with. Another army, or a setting
changed, starts afresh; what was learned is there again when they're back.

Wars, ranked battles, raids, Clan Games challenges, league bonus farming
and dark elixir runs are left alone, as are farming battles the commander
plans (it changes the same settings). A battle that failed, lost its
connection or was taken over, or whose result wasn't read, isn't counted:
the next one takes its place, on the same side.
"""

from __future__ import annotations

import copy
import json
import logging
import random
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, replace
from pathlib import Path
from typing import TYPE_CHECKING

from farmbot import commander
from farmbot.config import AttackConfig, Config
from farmbot.tunerparts import judge, words
from farmbot.tunerparts.judge import NEW, OWN
from farmbot.tunerparts.knobs import BY_NAME, FARM, FARMING_ONLY, KNOBS, STARS, UNRELATED

if TYPE_CHECKING:
    from farmbot.game import Game
    from farmbot.tasks.search import Loot

log = logging.getLogger(__name__)

LOCK = threading.RLock()  # the bot writes the file, the window's buttons too
LONGEST = 600.0  # s: a battle longer than this hung, and a longer gap between two was a break
KEPT = 8  # armies and settings whose battles are kept, the last used
LOST_MORE = 6  # battles lost with the change beyond those without it: it's given up (the change may be why)
OUT_OF_USE = 5  # battles in a row a change can't matter in (a hero upgrading): its trial makes way for another
TAIL = 200_000  # bytes at the end of the commander's log where the last battle is looked for


def path_for(village_path: str | Path | None) -> Path | None:
    """Beside the village data: ``x.village.json`` -> ``x.tuner.json``."""
    if village_path is None:
        return None
    p = Path(village_path)
    return p.with_name(p.name[:-len("village.json")] + "tuner.json" if p.name.endswith("village.json")
                       else p.stem + ".tuner.json")


def load(path: Path | None) -> dict:
    """What the account's file holds (an empty start without one)."""
    try:
        state = json.loads(Path(path).read_text(encoding="utf-8")) if path is not None else {}
    except FileNotFoundError:
        state = {}
    except (OSError, ValueError) as exc:
        log.warning("Learn from my battles: %s can't be read (%s): starting afresh", path, exc)
        state = {}
    if not isinstance(state, dict) or not isinstance(state.get("setups"), list):
        state = {}
    return {"army": None, "maybe": None, "town_hall": None, "current": {}, "setups": [], **state}


def _save(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = path.with_name(path.name + ".new")
    fresh.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    fresh.replace(path)  # (never half written)


# -- the army, and what a trial belongs to -------------------------------------
def army_of(game: Game, record: dict) -> dict:
    """The army of the battle just fought, as the commander's log has it."""
    army = record.get("army") or {}
    return {"units": army.get("units") or {}, "spells": army.get("spells") or {}, "heroes": army.get("heroes") or [],
            "unknown": army.get("unknown") or 0, "scrolls": bool(getattr(game, "bar_page", 0)),
            "far_quakes": bool(getattr(game, "quake_screen", 0))}


def same_army(a: dict, b: dict) -> bool:
    """The same troops and spells, in about the same numbers (a count can be
    misread by a little, or not at all). Not the heroes: one upgrading is
    missing for days, from both sides alike."""
    for part in ("units", "spells"):
        if set(a[part]) != set(b[part]):
            return False
        for name, count in a[part].items():
            other = b[part][name]
            if count is not None and other is not None and abs(count - other) > max(2, 0.25 * max(count, other)):
                return False
    return a["unknown"] == b["unknown"]


def settings_of(cfg: Config, kind: str) -> dict:
    """The settings a battle of ``kind`` is fought with, those other than
    COCFARM's own (so a setting added by an update changes nothing here)."""
    left_out = UNRELATED | (FARMING_ONLY if kind == STARS else set())
    usual = asdict(AttackConfig())
    found = {k: v for k, v in asdict(cfg.attack).items() if k not in left_out and v != usual[k]}
    for section in ("redline", "zone"):
        if not getattr(cfg, section).enabled:
            found[section] = False
    habits = sorted(h for h in ("battle_rhythm", "few_sides", "hold_deploy", "end_spread") if cfg.human.uses(h))
    return {**found, "habits": habits}


def _setup(state: dict, cfg: Config, kind: str) -> dict:
    """What's kept for this army, Town Hall and settings (new if nothing is)."""
    settings = json.loads(json.dumps(settings_of(cfg, kind)))  # (as the file gives them back)
    for setup in state["setups"]:
        if (setup["kind"] == kind and setup["settings"] == settings and setup["town_hall"] == state["town_hall"]
                and same_army(setup["army"], state["army"])):
            state["setups"].remove(setup)
            state["setups"].append(setup)  # (the last used, last)
            break
    else:
        setup = {"id": uuid.uuid4().hex[:8], "kind": kind, "army": copy.deepcopy(state["army"]),
                 "town_hall": state["town_hall"], "settings": settings, "wins": [], "done": {}, "trial": None}
        state["setups"].append(setup)
        del state["setups"][:-KEPT]
    state["current"][kind] = setup["id"]
    return setup


def _with(attack: AttackConfig, changes: dict) -> AttackConfig:
    return replace(attack, **changes)


def _pick(setup: dict, own: AttackConfig, users: AttackConfig, army: dict) -> dict | None:
    """The next change to try: one not tried yet that matters here."""
    for knob in KNOBS:
        if setup["kind"] not in knob.kinds or not knob.applies(own, army):
            continue
        now = getattr(own, knob.name)
        for value in knob.tries:
            if value in (now, getattr(users, knob.name)) or f"{knob.name}={value}" in setup["done"]:
                continue
            return {"id": uuid.uuid4().hex[:8], "knob": knob.name, "value": value, "was": now, "order": [],
                    "rows": [], "open": None, "lost": {OWN: 0, NEW: 0}, "idle": 0}
    return None


def _finish(setup: dict, outcome: str, found: judge.Verdict | None = None) -> None:
    """The trial is over: kept short, its battles forgotten."""
    trial, setup["trial"] = setup["trial"], None
    told = {"outcome": outcome, "battles": len(trial["rows"])}
    if found is not None and all(map(lambda v: abs(v) < 1e6, (found.gain, found.low, found.high))):
        told.update(gain=round(found.gain, 4), low=round(found.low, 4), high=round(found.high, 4))
    setup["done"][f"{trial['knob']}={trial['value']}"] = told
    what = words.say(trial["knob"], trial["value"])
    if outcome == "better":
        setup["wins"].append({"knob": trial["knob"], "value": trial["value"], "was": trial["was"],
                              "at": time.time(), **told})
        log.info("Learn from my battles: %s", words.learned(setup["kind"], setup["wins"][-1]))
    else:
        log.info("Learn from my battles: no gain from %s after %d battles: back to %s", what, told["battles"],
                 words.say(trial["knob"], trial["was"]))


def _lost(setup: dict) -> None:
    """The battle begun last wasn't counted. A change that loses many more than the settings do is given up."""
    trial = setup["trial"]
    trial["lost"][trial["open"]] += 1
    trial["open"] = None
    if trial["lost"][NEW] - trial["lost"][OWN] >= LOST_MORE:
        _finish(setup, "worse")


# -- a battle --------------------------------------------------------------
def kind_of(cfg: Config, for_bonus: bool, dark: bool, games: bool) -> str | None:
    """Which kind of battle this is to learn from, or None: not one.
    ``games``: a Clan Games challenge is going."""
    if not cfg.bot.learn_attacks or dark or games or planned_by_commander(cfg):
        return None
    if for_bonus:
        return STARS
    return None if cfg.attack.league_bonus else FARM


def planned_by_commander(cfg: Config) -> bool:
    """The commander plans farming battles: it sets waves, funnel and hero walk itself."""
    return commander.wanted(cfg, commander.FARMING) in ("plan", "full")


class Battle:
    """One battle: the settings to fight it with (``cfg``), and its result
    taken in once it's over (:meth:`done`)."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.path: Path | None = None  # None: not one to learn from
        self.game: Game | None = None
        self.kind = ""
        self.setup = self.trial = ""  # which trial it counts for ("": none; only the army is looked at)
        self.side = ""
        self.knob, self.value = "", None  # the setting tried, and what it is in this battle
        self.base: AttackConfig = cfg.attack  # the settings without the change
        self.started = 0.0
        self.gap: float | None = None  # s since the battle before
        self.drops = 0  # connections lost before it

    def done(self, taken: float | None) -> None:
        """The battle is over, the share ``taken`` of its loot. Never fails the round."""
        if self.path is None:
            return
        try:
            with LOCK:
                self._done(taken)
        except Exception as exc:  # noqa: BLE001 - learning is never worth a round
            log.warning("Learn from my battles: this battle wasn't counted (%s)", exc, exc_info=True)

    def _done(self, taken: float | None) -> None:
        game = self.game
        now = game.clock()
        game.tuner_battle_ended = now
        state = load(self.path)
        setup = next((s for s in state["setups"] if s["id"] == self.setup), None)
        if setup is not None and (setup["trial"] or {}).get("id") != self.trial:
            setup = None  # (forgotten meanwhile, in the window)
        record = last_record(self.cfg, getattr(game, "commander_battle", ""))
        army = army_of(game, record) if record is not None else None
        if army is None or not army["units"] and not army["unknown"]:
            why = "its army wasn't read"
        elif not self._known(state, army):
            why = "the army isn't the one from before"
        else:
            why = self._wrong(record, army, taken, now)
        if setup is not None:
            if why:
                log.info("Learn from my battles: this battle doesn't count: %s", why)
                _lost(setup)
            else:
                self._count(setup, taken, now)
        _save(self.path, state)

    def _known(self, state: dict, army: dict) -> bool:
        """Whether ``army`` is the one the trials are for. Another one is
        believed once two battles in a row show it (one may be a misread)."""
        if state["army"] is not None and same_army(state["army"], army):
            state["maybe"] = None
            state["army"].update({k: army[k] for k in ("heroes", "scrolls", "far_quakes")})
            return True
        if state["army"] is None or state["maybe"] is not None and same_army(state["maybe"], army):
            state["army"], state["maybe"] = army, None
        else:
            state["maybe"] = army
        return False

    def _wrong(self, record: dict, army: dict, taken: float | None, now: float) -> str:
        """Why the battle can't be counted ("": it can). The same for both
        sides, and nothing of how well it went."""
        game, found = self.game, getattr(self.game, "last_result", None)
        if getattr(game, "connection_drops", 0) != self.drops:
            return "the connection was lost"
        if getattr(game, "deploy_failed", None):
            return "the army didn't go down"
        if found is None or found.damage is None:
            return "its result wasn't read"
        if self.kind == FARM and taken is None:
            return "its loot wasn't read"
        if not 0 < now - self.started < LONGEST:
            return "it took too long"
        if self.setup:
            knob = BY_NAME[self.knob]
            if record.get("settings", {}).get(knob.name, self.value) != self.value:
                return "it was fought with other settings"
            if not knob.applies(self.base, army):
                return "the change does nothing with the army it had"
        return ""

    def _count(self, setup: dict, taken: float | None, now: float) -> None:
        trial, found = setup["trial"], self.game.last_result
        trial["open"] = None
        trial["rows"].append({"side": self.side, "damage": found.damage, "stars": found.stars,
                              "share": None if taken is None else round(min(max(taken, 0.0), 1.0), 4),
                              "seconds": round(now - self.started, 1),
                              "gap": None if self.gap is None else round(self.gap, 1)})
        over = judge.verdict(self.kind, trial["rows"])
        if over is not None:
            _finish(setup, over.outcome, over)


def last_record(cfg: Config, battle: str) -> dict | None:
    """The commander's line on the battle just fought (it writes one after
    every battle, whoever planned it): its army and settings as they were."""
    path = commander.path(cfg)
    if path is None or not battle:
        return None
    try:
        with path.open("rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - TAIL))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        if battle in line:
            try:
                found = json.loads(line)
            except ValueError:
                continue
            if found.get("what") == "result" and found.get("battle") == battle:
                return found
    return None


def fills_storages(target: Loot | None, room: dict[str, int] | None) -> bool:
    """The base holds enough to fill the storages: the battle may be left for
    that, which says nothing about how it was fought."""
    return bool(room) and target is not None and all(getattr(target, k) >= space for k, space in room.items())


def begin(game: Game, cfg: Config, path: Path | None, kind: str | None, town_hall: int | None = None,
          target: Loot | None = None, room: dict[str, int] | None = None,
          rng: random.Random | None = None) -> Battle:
    """The battle about to be fought, with the settings to fight it with:
    ``cfg`` with what was learned over it and, on one side of a trial, the
    change being tried. ``cfg`` itself is left as it is."""
    battle = Battle(cfg)
    if kind is None or path is None or not cfg.bot.history:  # (the army is known from the log beside the history)
        return battle
    try:
        with LOCK:
            _begin(battle, game, cfg, Path(path), kind, town_hall, target, room, rng or random.Random())
    except Exception as exc:  # noqa: BLE001 - learning is never worth a round
        log.warning("Learn from my battles: this battle is fought with your settings (%s)", exc, exc_info=True)
        return Battle(cfg)
    return battle


def _begin(battle: Battle, game: Game, cfg: Config, path: Path, kind: str, town_hall: int | None,
           target: Loot | None, room: dict[str, int] | None, rng: random.Random) -> None:
    now, ended = game.clock(), getattr(game, "tuner_battle_ended", None)
    battle.path, battle.game, battle.kind, battle.started = path, game, kind, now
    battle.gap = now - ended if ended is not None and 0 <= now - ended < LONGEST else None
    battle.drops = getattr(game, "connection_drops", 0)
    state = load(path)
    state["town_hall"] = town_hall or state["town_hall"]
    if state["army"] is None or state["maybe"] is not None:
        _save(path, state)
        return  # (this battle shows the army)
    setup = _setup(state, cfg, kind)
    own = _with(cfg.attack, {w["knob"]: w["value"] for w in setup["wins"]})
    if setup["trial"] and setup["trial"]["open"]:
        _lost(setup)  # (it never came back: failed, stopped, or taken over)
    trial = setup["trial"]
    if trial and not BY_NAME[trial["knob"]].applies(own, state["army"]):
        trial["idle"] += 1
        if trial["idle"] >= OUT_OF_USE:  # (tried again from the start, when it matters again)
            setup["trial"] = trial = None
    elif trial:
        trial["idle"] = 0
    if trial is None:
        trial = setup["trial"] = _pick(setup, own, cfg.attack, state["army"])
        if trial is not None:
            log.info("Learn from my battles: %s", words.trying(kind, trial))
    attack = own
    if trial and not trial["idle"] and not (kind == FARM and fills_storages(target, room)):
        done = len(trial["rows"])
        if len(trial["order"]) <= done:  # two battles, one of each, in a random order
            trial["order"] += rng.sample([OWN, NEW], 2)
        battle.side = trial["open"] = trial["order"][done]
        battle.setup, battle.trial, battle.knob, battle.base = setup["id"], trial["id"], trial["knob"], own
        battle.value = trial["value"] if battle.side == NEW else trial["was"]
        attack = _with(own, {battle.knob: battle.value})
        log.info("Learn from my battles: this battle with %s (battle %d of %d)", words.say(battle.knob, battle.value),
                 done + 1, 2 * judge.PLAN[kind])
    battle.cfg = copy.copy(cfg)  # (not dataclasses.replace: the farm's folder is set on it)
    battle.cfg.attack = attack
    _save(path, state)


# -- the window --------------------------------------------------------------
def status(path: Path | None, cfg: Config) -> list[str]:
    """What it's trying and what it learned, a line each, for the army and
    settings of the last battles."""
    if planned_by_commander(cfg):
        return [words.on_hold()]
    state = load(path)
    lines = []
    for kind in (FARM, STARS):
        setup = _current(state, cfg, kind)
        if setup is None:
            continue
        lines += [words.learned(kind, win) for win in setup["wins"]]
        if setup["trial"]:
            lines.append(words.trying(kind, setup["trial"]))
        elif setup["done"]:
            lines.append(words.finished(kind, len(setup["done"])))
    return lines or [words.waiting()]


def _current(state: dict, cfg: Config, kind: str) -> dict | None:
    """The last battles' setup, if the settings are still the ones it's for."""
    setup = next((s for s in state["setups"] if s["id"] == state["current"].get(kind)), None)
    if setup is None or setup["settings"] != json.loads(json.dumps(settings_of(cfg, kind))):
        return None
    return setup


def wins(path: Path | None, cfg: Config) -> list[dict]:
    """The changes in use, the last learned last."""
    state = load(path)
    return [w for kind in (FARM, STARS) for w in (_current(state, cfg, kind) or {}).get("wins", [])]


def _change(path: Path, change: Callable[[dict], None]) -> Callable[[], None]:
    """Changes the file; gives back what puts it as it was."""
    with LOCK:
        before = path.read_bytes() if path.exists() else None
        change(state := load(path))
        _save(path, state)

    def put_back() -> None:
        with LOCK:
            if before is not None:
                path.write_bytes(before)

    return put_back


def undo_last(path: Path, cfg: Config) -> Callable[[], None] | None:
    """The change learned last is no longer used, nor tried again with this
    army. What puts it back; None: there was none."""
    def drop(state: dict) -> None:
        setups = [s for s in (_current(state, cfg, kind) for kind in (FARM, STARS)) if s and s["wins"]]
        setup = max(setups, key=lambda s: s["wins"][-1]["at"])
        win = setup["wins"].pop()
        setup["done"][f"{win['knob']}={win['value']}"]["outcome"] = "undone"
        setup["trial"] = None  # (it was fought with that change on both sides)

    return _change(path, drop) if wins(path, cfg) else None


def forget(path: Path) -> Callable[[], None]:
    """Everything learned with this account forgotten. What puts it back."""
    def clear(state: dict) -> None:
        army, town_hall = state["army"], state["town_hall"]
        state.clear()
        state.update(army=army, maybe=None, town_hall=town_hall, current={}, setups=[])

    return _change(path, clear)
