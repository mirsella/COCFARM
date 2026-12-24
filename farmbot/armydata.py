"""What the bot has kept about an account's army: the army it last saw and the
space its camps hold (``<account>.army.json``), beside the village export."""

from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path

from farmbot.army import Entry, Have

_KINDS = ("units", "spells", "siege_machines", "heroes")


def load(path: Path) -> dict:
    """The kept data, or {} when there is no file or it is broken."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def army_file(village: object) -> Path:
    """Kept beside the village export: ``x.village.json`` -> ``x.army.json``."""
    p = Path(village)
    return p.with_name(p.name[:-len("village.json")] + "army.json" if p.name.endswith("village.json")
                       else p.stem + ".army.json")


def save(path: Path, *, army: list[Entry] | None = None, space: dict[str, int] | None = None,
         given_up: list | None = None, own: list | None = None, today: date) -> None:
    """Merges into the file: what isn't passed stays as it was.
    ``given_up``: the shared army (attack.army as [id, count] pairs) the
    bot stopped trying to build on this account; [] forgets it. ``own``: the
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
    if own:
        kept["own"] = own
    elif own is not None:
        kept.pop("own", None)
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
