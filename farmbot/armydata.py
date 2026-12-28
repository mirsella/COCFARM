"""What the bot has kept about an account's army: the army it last saw and the
space its camps hold (``<account>.army.json``), beside the village export."""

from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path

from farmbot.army import Entry, Have, kind_of

_KINDS = ("units", "spells", "siege_machines", "heroes")


def load(path: Path) -> dict:
    """The kept data, or {} when there is no file or it is broken."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    # Android 0.19 used "own" for [id, count] pairs. The player's saved army
    # in 1.16 uses the same key for dictionaries. Migrate on the next write.
    own = data.get("own")
    if isinstance(own, list) and own and all(isinstance(row, list) and len(row) == 2 for row in own):
        data.setdefault("restored", data.pop("own"))
    return data


def _rows(entries: list | None) -> set[tuple[int, int]]:
    """An army's troops, spells and siege machines, to compare (heroes aren't always read)."""
    return {(e["id"], e["count"]) for e in entries or [] if kind_of(e["id"]) != "hero"}


def about_to_change(path: Path, old: list[Entry], today: date) -> None:
    """The bot is about to change My Army, which is ``old``: kept as the
    player's own ("own", to go back to) unless the bot made it itself, or
    left it half built (the game closed on it, say)."""
    kept = load(path)
    if not kept.get("changing") and _rows(old) != _rows(kept.get("made")):
        _write(path, {**kept, "own": old, "changing": True}, today)
    else:
        _write(path, {**kept, "changing": True}, today)


def changed(path: Path, now: list[Entry], made: bool, today: date) -> None:
    """My Army is ``now``: the bot's (``made``), or the old one, put back."""
    kept = load(path)
    kept.pop("changing", None)
    _write(path, {**kept, "made": now} if made else kept, today)


def own(path: Path) -> list[Entry]:
    """The player's army from before the bot changed it; [] if none is kept."""
    from farmbot.config import clean_army

    return clean_army(load(path).get("own") or [])


def army_file(village: object) -> Path:
    """Kept beside the village export: ``x.village.json`` -> ``x.army.json``."""
    p = Path(village)
    return p.with_name(p.name[:-len("village.json")] + "army.json" if p.name.endswith("village.json")
                       else p.stem + ".army.json")


def save(path: Path, *, army: list[Entry] | None = None, space: dict[str, int] | None = None,
         given_up: list | None = None, restored: list | None = None, today: date) -> None:
    """Merges into the file: what isn't passed stays as it was.
    ``given_up``: the shared army (attack.army as [id, count] pairs) the
    bot stopped trying to build on this account; [] forgets it. ``restored``: the
    army (as those pairs) put back since a Clan Games challenge last ended;
    [] forgets it (it's put back again)."""
    path = Path(path)
    kept = load(path)
    if army is not None:
        kept["army"] = army
    if space is not None:
        kept["space"] = space
    if given_up:
        kept["given_up"] = given_up
    elif given_up is not None:
        kept.pop("given_up", None)
    if restored:
        kept["restored"] = restored
    elif restored is not None:
        kept.pop("restored", None)
    _write(path, kept, today)


def _write(path: Path, kept: dict, today: date) -> None:
    path = Path(path)
    kept["read_on"] = today.isoformat()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(kept, indent=1), encoding="utf-8")
    os.replace(temp, path)


def have(village_json: Path, army_json: Path) -> Have:
    """What the account owns (every id in the village export's troops, spells,
    siege machines and heroes) and its army space; None for what isn't known."""
    units = None
    try:
        export = json.loads(Path(village_json).read_text(encoding="utf-8")).get("export")
    except (OSError, ValueError, AttributeError):
        export = None
    if isinstance(export, dict):
        units = {row["data"] for kind in _KINDS for row in export.get(kind) or []
                 if isinstance(row, dict) and isinstance(row.get("data"), int)}
    space = load(army_json).get("space")
    return Have(units=units, space=space if isinstance(space, dict) else None)
