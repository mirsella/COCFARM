"""Modes: how an account plays (Farm, Dark elixir, War, Donate only...), saved
under a name and picked on the Dashboard.

A mode keeps the account's army and attack settings (``[attack]``, the
army recipe with them), its search settings (``[search]``: the loot
minimums, attacking on or off) and the switches in ``SWITCHES``: which
village, war and ranked battles, donating. Everything else (upgrades,
walls, the schedule...) belongs to the account whatever its mode.

Each account keeps its own modes, in ``<profile>.modes.json`` beside its
profile (``modes.json`` beside the settings file before any account was
seen): ``{"active": "Farm", "modes": {"Farm": {...}, ...}, "given": [...]}``.
The mode in use follows the settings: a change to them is kept in it
(``capture``). A mode can be copied to another account. ``given``: the
built-in modes added since that the account was offered (``DARK``), so one
it deleted doesn't come back.

War and ranked battles can be fought with another mode (war.strategy,
ranked.strategy naming it): its attack settings and army for those battles
only, nothing saved (``fight_config``).
"""

from __future__ import annotations

import copy
import json
import logging
import os
import threading
from dataclasses import asdict, fields, replace
from pathlib import Path

from farmbot.config import Config, SearchConfig, _merge

log = logging.getLogger(__name__)

FILE = "modes.json"
MAX_NAME = 40
# The settings a mode switches besides [attack] and [search].
SWITCHES = ("bot.mode", "bot.auto_first", "war.enabled", "war.strategy", "ranked.enabled", "ranked.strategy",
            "clan.donate", "clan.request_troops", "capital.raid", "clan_games.enabled")
FARM, WAR, RANKED, DONATE, BUILDER, BOTH = "Farm", "War", "Ranked", "Donate only", "Builder only", "Both villages"
DARK = "Dark elixir"  # dark elixir runs (attack.dark_run), on bases with at least MIN_DARK
MIN_DARK = 3_000


def path_for(settings: str | Path, profile: str = "", config: Config | None = None) -> Path:
    """The modes file of ``profile`` (without one: the farm's own, in its
    folder, ``config.home``, or beside the settings file ``settings``), where
    its village export is kept too."""
    if not profile:
        if getattr(config, "home", None) is not None:
            from farmbot import instances

            return instances.resolve(config, FILE)
        return Path(settings).with_name(FILE)
    from farmbot.accounts import Profiles

    return Profiles.beside(settings).folder / f"{profile}.{FILE}"


def beside_village(village: str | Path | None) -> Path | None:
    """The modes file kept beside an account's village export
    (``x.village.json`` -> ``x.modes.json``)."""
    if village is None:
        return None
    p = Path(village)
    if p.name.endswith("village.json"):
        return p.with_name(p.name[:-len("village.json")] + FILE)
    return p.with_name(FILE)


def clean_name(name: str) -> str:
    """``name`` with its spaces tidied and cut to length. Raises ValueError
    if nothing is left."""
    name = " ".join(str(name).split())[:MAX_NAME]
    if not name:
        raise ValueError("give the mode a name")
    return name


class Store:
    """An account's modes, as read from its file."""

    def __init__(self, path: Path, active: str = "", modes: dict[str, dict] | None = None,
                 given: list[str] | None = None, whole: bool = True):
        self.path = path
        self.active = active
        self.modes: dict[str, dict] = modes or {}
        self.given: list[str] = given or []  # built-in modes offered to an account that had modes already
        self.whole = whole  # nothing in the file was left out as unusable

    def names(self) -> list[str]:
        return list(self.modes)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")  # (the farm and the window both save)
        temp.write_text(json.dumps({"active": self.active, "modes": self.modes, "given": self.given}, indent=1,
                                   ensure_ascii=False), encoding="utf-8")
        os.replace(temp, self.path)


def load(path: Path) -> Store:
    """The modes at ``path``: none if the file is missing or unreadable."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Store(Path(path))
    except (OSError, ValueError) as exc:
        log.warning("Modes not read from %s: %s", path, exc)
        return Store(Path(path))
    if not isinstance(data, dict):
        return Store(Path(path))
    saved = data.get("modes")
    modes = {str(k): v for k, v in saved.items() if isinstance(v, dict)} if isinstance(saved, dict) else {}
    active = str(data.get("active") or "")
    given = data.get("given")
    given = [name for name in given if isinstance(name, str)] if isinstance(given, list) else []
    whole = isinstance(saved, dict) and len(modes) == len(saved) and (not active or active in modes)
    return Store(Path(path), active if active in modes else "", modes, given, whole)


def _get(config: Config, path: str):
    section, key = path.split(".", 1)
    return getattr(getattr(config, section), key)


def snapshot(config: Config) -> dict:
    """``config``'s mode settings, as a mode keeps them."""
    return {"attack": asdict(config.attack), "search": asdict(config.search),
            "set": {path: copy.deepcopy(_get(config, path)) for path in SWITCHES}}


def apply(config: Config, data: dict) -> Config:
    """A copy of ``config`` with the mode ``data``'s settings in place (what
    it doesn't have: today's defaults for its attack and search settings,
    ``config``'s own switches). Raises ValueError for one that can't be."""
    from farmbot import setups

    new = copy.deepcopy(config)
    if isinstance(data.get("attack"), dict):
        new.attack = setups.attack_of(data["attack"])
    if isinstance(data.get("search"), dict):
        search = SearchConfig()
        known = {f.name for f in fields(SearchConfig)}
        _merge(search, {k: v for k, v in data["search"].items() if k in known}, "search.")
        new.search = search
    switches = data.get("set") if isinstance(data.get("set"), dict) else {}
    for path, value in switches.items():
        if path not in SWITCHES:
            continue
        section, key = path.split(".", 1)
        was = getattr(getattr(new, section), key)
        if type(value) is not type(was):
            raise ValueError(f"{path} must be {type(was).__name__}")
        setattr(getattr(new, section), key, value)
    new.validate()
    return new


def starting(config: Config) -> dict[str, dict]:
    """The modes an account starts with, made from its settings now."""
    def made(**changes) -> dict:
        new = copy.deepcopy(config)
        for path, value in changes.items():
            section, key = path.split("__", 1)
            setattr(getattr(new, section), key, value)
        return snapshot(new)

    modes = {
        FARM: made(search__maintain_only=False, bot__mode="home"),
        # (Nothing may let a base with less dark elixir through: no other minimum, none lowered on a
        # long search, and no battle for the Star Bonus or the league bonus, which take any base.)
        DARK: made(search__maintain_only=False, bot__mode="home", attack__dark_run=True, attack__star_bonus=False,
                   attack__league_bonus=False, search__min_gold=0, search__min_elixir=0,
                   search__min_dark=max(MIN_DARK, config.search.min_dark), search__minimums_by_hand=True,
                   search__match_any=False, search__min_loot_reach=0.0, search__lower_after=0),
        WAR: made(search__maintain_only=True, bot__mode="home", war__enabled=True, war__strategy="auto",
                  ranked__enabled=False),
        RANKED: made(search__maintain_only=True, bot__mode="home", ranked__enabled=True, ranked__strategy="auto",
                     war__enabled=False),
        DONATE: made(search__maintain_only=True, bot__mode="home", clan__donate=True, war__enabled=False,
                     ranked__enabled=False),
        BUILDER: made(bot__mode="builder"),
    }
    if config.bot.stop_when_full:  # (Auto switch goes on to the other village once these are full)
        modes[BOTH] = made(search__maintain_only=False, bot__mode="auto")
    return modes


def ensure(path: Path, config: Config) -> Store:
    """The account's modes, the starting ones made (Farm in use) if it has
    none yet. An account with modes from before ``DARK`` is given that one,
    once: the mode in use and the others stay as they are."""
    store = load(path)
    if store.modes:
        return _give_new(store, config)
    store.modes = starting(config)
    store.active, store.given = FARM, [DARK]
    try:
        store.save()
    except OSError as exc:
        log.warning("Modes not saved to %s: %s", path, exc)
    return store


def _give_new(store: Store, config: Config) -> Store:
    """``store`` with ``DARK`` added, unless it was given already (deleted
    since, maybe). A mode of the account's own by that name counts as it.
    It's made from the Farm mode: the one in use may be War, with its army."""
    if DARK in store.given or not store.whole:
        return store  # (not whole: saving would lose for good what couldn't be read)
    if DARK not in store.modes:
        try:
            made = starting(apply(config, store.modes[FARM]))
        except (KeyError, ValueError, TypeError, AttributeError):  # (no Farm mode, or one that can't be used)
            made = starting(config)
        store.modes[DARK] = made[DARK]
    store.given.append(DARK)
    try:
        store.save()
    except OSError as exc:
        log.warning("The \"%s\" mode not added to %s: %s", DARK, store.path, exc)
        return load(store.path)  # (not offered: picked, it wouldn't be in the file; tried again next time)
    return store


def capture(config: Config, path: Path) -> None:
    """Keep ``config``'s mode settings in the account's mode in use (none:
    nothing kept)."""
    store = load(path)
    if not store.active:
        return
    now = snapshot(config)
    if store.modes.get(store.active) == now:
        return
    store.modes[store.active] = now
    store.save()


def save_as(path: Path, name: str, config: Config) -> str:
    """Save (or replace) the mode ``name`` with ``config``'s settings, and
    use it; its cleaned-up name."""
    name = clean_name(name)
    store = load(path)
    store.modes[name] = snapshot(config)
    store.active = name
    store.save()
    return name


def use(path: Path, name: str, config: Config) -> Config:
    """The settings of ``config`` in the mode ``name``, which is now the one
    in use (the one before keeps ``config``'s settings). Raises KeyError
    for a mode that isn't saved, ValueError for one that can't be used."""
    store = load(path)
    if name not in store.modes:
        raise KeyError(name)
    new = apply(config, store.modes[name])
    if store.active and store.active != name:
        store.modes[store.active] = snapshot(config)
    store.active = name
    store.save()
    return new


def rename(path: Path, old: str, new: str) -> str:
    new = clean_name(new)
    store = load(path)
    if old not in store.modes:
        raise KeyError(old)
    if new != old and new in store.modes:
        raise ValueError(f"there is already a mode \"{new}\"")
    store.modes = {(new if k == old else k): v for k, v in store.modes.items()}
    if store.active == old:
        store.active = new
    store.save()
    return new


def delete(path: Path, name: str) -> None:
    """Deletes the mode ``name`` (the one in use can't be: ValueError)."""
    store = load(path)
    if name == store.active:
        raise ValueError("the mode in use can't be deleted: pick another one first")
    if store.modes.pop(name, None) is not None:
        store.save()


def copy_to(source: Path, name: str, target: Path) -> bool:
    """Copy the mode ``name`` to another account's modes (``target``),
    replacing one of that name. True if it replaced one."""
    data = load(source).modes.get(name)
    if data is None:
        raise KeyError(name)
    store = load(target)
    had = name in store.modes
    store.modes[name] = copy.deepcopy(data)
    store.save()
    return had  # (if it's that account's mode in use, its settings are to be made the mode's: ``apply``)


def fight_config(config: Config, path: Path | None, name: str, key: str) -> tuple[Config, bool] | None:
    """The settings war or ranked battles are fought with when they use the
    account's mode ``name``: its attack settings (and army recipe) in place
    of ``config``'s, and whether the mode fights them with the built-in war
    strategy (its ``key``, war.strategy or ranked.strategy, "auto"). None
    if the account has no such mode."""
    if path is None:
        return None
    data = load(path).modes.get(name)
    if data is None:
        return None
    from farmbot import setups

    attack = setups.attack_of(data["attack"]) if isinstance(data.get("attack"), dict) else config.attack
    switches = data.get("set") if isinstance(data.get("set"), dict) else {}
    return replace(config, attack=attack), switches.get(key) == "auto"
