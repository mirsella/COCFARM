"""The army list: the armies saved by name and the game's recipes read, behind one dropdown.

Kept in ``armies.json`` beside the settings file, shared by every profile:
``{"version": 1, "armies": {name: entries}, "recipes": {profile: {"read":
iso-date or None, "list": [[name, entries or None, unreadable]]}}}``. A
recipe's entries are None while it hasn't been read (or couldn't be).
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

FILE = "armies.json"
VERSION = 1
MAX_NAME = 40
DEFAULT_NAME = "My army"
OWN_NAME = "The army you had before"  # the player's, from before the bot changed it (armydata.own)


@dataclass
class Choice:
    kind: str  # "none" | "army" | "recipe" | "unsaved" | "builtin" (a strategy's) | "own" (OWN_NAME)
    name: str  # "" for none
    army: list | None  # entries; None = a recipe not read (or couldn't be read)
    unreadable: bool = False  # a recipe read but whose totals didn't add up


def path_for(settings: str | Path) -> Path:
    """The army list's file, beside the settings file ``settings``."""
    return Path(settings).with_name(FILE)


def empty() -> dict:
    return {"version": VERSION, "armies": {}, "recipes": {}}


def _shaped(data) -> bool:
    if not isinstance(data, dict) or not isinstance(data.get("armies"), dict) or not isinstance(data.get("recipes"), dict):
        return False
    for entries in data["armies"].values():
        if not isinstance(entries, list):
            return False
    for rec in data["recipes"].values():
        if not isinstance(rec, dict) or not isinstance(rec.get("list"), list):
            return False
        for item in rec["list"]:
            if not isinstance(item, list) or len(item) != 3 or not isinstance(item[0], str):
                return False
    return True


def load(path: Path) -> dict:
    """The list at ``path``; empty if the file is missing. A file that can't be
    read is kept aside as ``armies.json.bad`` and the list starts empty."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return empty()
    except (OSError, ValueError) as exc:
        log.warning("Army list not read from %s: %s", path, exc)
        _set_aside(path)
        return empty()
    if not _shaped(data):
        log.warning("Army list in %s has the wrong shape", path)
        _set_aside(path)
        return empty()
    data.setdefault("version", VERSION)
    return data


def _set_aside(path: Path) -> None:
    try:
        path.replace(path.with_name(path.name + ".bad"))
    except OSError as exc:
        log.warning("Army list %s not kept aside: %s", path, exc)


def save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)  # (never half written)


def _clean(name: str) -> str:
    name = " ".join(str(name).split())[:MAX_NAME]
    if not name:
        raise ValueError("give the army a name")
    return name


def unique(data: dict, name: str, *, exclude: str | None = None) -> str:
    """``name`` cleaned up, with " 2", " 3"... if an army already has it
    (or a built-in strategy's: ``strategies.bringing`` goes by the name)."""
    from farmbot import strategies

    name = _clean(name)
    taken = {k for k in data["armies"] if k != exclude} | set(strategies.BY_NAME) | {OWN_NAME}
    if name not in taken:
        return name
    n = 2
    while True:
        suffix = f" {n}"
        candidate = name[: MAX_NAME - len(suffix)].rstrip() + suffix
        if candidate not in taken:
            return candidate
        n += 1


def add_army(data: dict, name: str, entries: list) -> str:
    name = unique(data, name)
    data["armies"][name] = [dict(e) for e in entries]
    return name


def _same(a: list, b: list) -> bool:
    def units(entries: list) -> list:
        return sorted((e.get("id"), e.get("count")) for e in entries if isinstance(e, dict))

    return units(a) == units(b)


def keep(data: dict, name: str, entries: list) -> str:
    """``entries`` in the list, under ``name`` or the name the same army has there; its name."""
    return next((n for n, there in data["armies"].items() if _same(there, entries)), None) or add_army(data, name, entries)


def rename(data: dict, old: str, new: str) -> str:
    if old not in data["armies"]:
        raise ValueError(f'no army called "{old}"')
    new = unique(data, new, exclude=old)
    if new != old:
        data["armies"] = {(new if k == old else k): v for k, v in data["armies"].items()}
    return new


def delete(data: dict, name: str) -> None:
    data["armies"].pop(name, None)


def _plain(text: str) -> str:
    from farmbot.tasks.recipes import plain

    return plain(text)


def set_recipes(data: dict, profile: str, read: list, keep: list[str], today) -> None:
    """Replace ``profile``'s recipes with ``read`` ((name, entries or None,
    unreadable)); names in ``keep`` that weren't found stay, as not read."""
    items = [[n, None if e is None else [dict(x) for x in e], bool(u)] for n, e, u in read]
    have = {_plain(i[0]) for i in items}
    for name in keep:
        if name and _plain(name) not in have:
            items.append([name, None, False])
            have.add(_plain(name))
    data["recipes"][profile] = {"read": today.isoformat(), "list": items}


def note_recipe(data: dict, profile: str, name: str) -> None:
    """List recipe ``name`` as not read yet, if ``profile`` has none by that name."""
    rec = data["recipes"].setdefault(profile, {"read": None, "list": []})
    if all(_plain(i[0]) != _plain(name) for i in rec["list"]):
        rec["list"].append([name, None, False])


def _recipe_choice(item: list) -> Choice:
    return Choice("recipe", item[0], item[1], bool(item[2]))


def choices(data: dict, profile: str, builtin: list[tuple[str, list]] = (), own: list | None = None) -> list[Choice]:
    """The dropdown: none, the army the player had (``own``), the saved
    armies A to Z, ``profile``'s recipes in the game's order, then the
    built-in strategies' armies (``builtin``: name, entries)."""
    out = [Choice("none", "", None)]
    if own:
        out.append(Choice("own", OWN_NAME, own))
    for name in sorted(data["armies"], key=str.casefold):
        out.append(Choice("army", name, data["armies"][name]))
    for item in data["recipes"].get(profile, {}).get("list", []):
        out.append(_recipe_choice(item))
    return out + [Choice("builtin", name, entries) for name, entries in builtin]


def picked(data: dict, profile: str, attack) -> Choice:
    """What the dropdown shows for these attack settings."""
    from farmbot import strategies

    if attack.army:
        if strategies.bringing(attack) is not None:
            return Choice("builtin", attack.army_name, attack.army)
        if attack.army_name == OWN_NAME:
            return Choice("own", OWN_NAME, attack.army)
        saved = data["armies"].get(attack.army_name)
        if saved is not None and saved == attack.army:
            return Choice("army", attack.army_name, saved)
        return Choice("unsaved", attack.army_name, attack.army)
    if attack.recipe:
        for item in data["recipes"].get(profile, {}).get("list", []):
            if _plain(item[0]) == _plain(attack.recipe):
                return _recipe_choice(item)
        return Choice("recipe", attack.recipe, None)
    return Choice("none", "", None)


def apply(attack, choice: Choice) -> None:
    """Make ``choice`` the attack settings' army: exactly one of army and recipe."""
    if choice.kind not in ("recipe", "none"):
        attack.army = [dict(e) for e in choice.army or []]
        attack.army_name = choice.name
        attack.recipe = ""
    elif choice.kind == "recipe":
        attack.recipe = choice.name
        attack.army = []
        attack.army_name = ""
    else:
        attack.army, attack.army_name, attack.recipe = [], "", ""


def adopt(data: dict, profile: str, attack) -> bool:
    """The upgrade from settings that predate the list: a typed recipe is listed
    (not read yet) and an army without a name is saved as "My army". True if
    ``data`` changed. With both set the army stays picked (the bot let it win)."""
    changed = False
    if attack.recipe:
        before = json.dumps(data["recipes"].get(profile))
        note_recipe(data, profile, attack.recipe)
        changed = before != json.dumps(data["recipes"].get(profile))
    if attack.army and not attack.army_name:
        before = len(data["armies"])
        attack.army_name = keep(data, DEFAULT_NAME, attack.army)
        changed = changed or len(data["armies"]) != before
    return changed
